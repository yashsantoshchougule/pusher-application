"""Shared pure helpers, UTC normalization, and secret-free sanitization for persistence."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import re
import time
from typing import Any

from backend.core.config import MAX_RAM_BUDGET_MB, MIN_RAM_FLOOR_MB

MAX_LOAD_TEST_STARTS = 5
LOAD_TEST_WINDOW_SECONDS = 86_400


class LoadTestQuotaExceededError(Exception):
    """The account has reached its rolling load-test start limit."""

    def __init__(self, retry_at: float, now: float) -> None:
        super().__init__(f"Load test limit reached. Each account can start {MAX_LOAD_TEST_STARTS} load tests per rolling 24 hours.")
        self.retry_at = math.ceil(retry_at)
        self.retry_after = max(1, math.ceil(retry_at - now))


class GuardQuotaExceededError(Exception):
    """Raised atomically when 3 guard generations are reached within 24 hours."""


class GuardActiveConflictError(Exception):
    """The operator's current Guard prevents issuance."""


class GuardIdentifierConflictError(Exception):
    """The newly generated Guard identifier is already reserved."""


def target_template(url: str) -> str:
    """Strip query strings and URL fragments before persisting target URLs."""
    return str(url or "").split("#", 1)[0].partition("?")[0]


def utc_now_iso() -> str:
    """Return current UTC timestamp in strict ISO-8601 format."""
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_datetime(value: Any) -> datetime | None:
    """Convert ISO-8601 strings, UNIX floats, or datetimes into UTC datetime objects."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def to_utc_iso(value: Any) -> str | None:
    """Normalize datetime/string values to UTC ISO-8601 strings."""
    dt = parse_utc_datetime(value)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt is not None else None


def clamp_ram_limit(value: Any, default: int = 500) -> int:
    """Clamp operator RAM ceilings uniformly between 51 MB and 4,096 MB."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(MIN_RAM_FLOOR_MB, min(parsed, MAX_RAM_BUDGET_MB))


def clean_project_name(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()[:80]


def parse_history_cursor(cursor: str) -> tuple[float, str]:
    """Validate and decode keyset history pagination cursor [created_at, run_id]."""
    try:
        parsed = json.loads(cursor)
        if not isinstance(parsed, list) or len(parsed) != 2:
            raise ValueError
        stamp, run_id = parsed
        if (
            isinstance(stamp, bool)
            or not isinstance(stamp, (int, float))
            or not math.isfinite(float(stamp))
            or not isinstance(run_id, str)
            or not run_id
        ):
            raise ValueError
        return float(stamp), run_id
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid history cursor.") from exc


def journey_step_metadata(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip query strings and fragments from journey step paths before persistence."""
    if not isinstance(steps, list):
        return []
    return [
        {**step, "path": target_template(step["path"])} if isinstance(step.get("path"), str) else step
        for step in steps
        if isinstance(step, dict)
    ]


def extract_journey_inputs(step: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
    """Keep only safe header templates in DB; flag secret headers/bodies as runtime-only."""
    safe_headers: dict[str, str] = {}
    required_headers: set[str] = set(step.get("required_headers", []))
    headers = step.get("headers") or {}
    if isinstance(headers, dict):
        for name, value in headers.items():
            if isinstance(value, str) and (
                (
                    name.lower() == "content-type"
                    and value in {
                        "application/json",
                        "application/x-www-form-urlencoded",
                        "application/xml",
                        "text/plain",
                    }
                )
                or re.fullmatch(r"(?:Bearer )?\{\{[A-Za-z0-9_.-]+\}\}", value)
            ):
                safe_headers[name] = value
                required_headers.discard(name)
            else:
                required_headers.add(name)
    raw_path = str(step.get("path", "/"))
    return safe_headers, {
        "required_headers": sorted(required_headers),
        "requires_body": bool(step.get("requires_body")) or step.get("body") not in (None, ""),
        "requires_query": bool(step.get("requires_query")) or bool(raw_path.split("#", 1)[0].partition("?")[2]),
    }


def sanitize_dry_run_history(results: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not results:
        return None
    return [
        {key: value for key, value in step.items() if key != "error"}
        for step in journey_step_metadata(results)
    ]


def decode_json_field(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return fallback
    return fallback


def encode_json_field(value: Any, default_str: str = "null") -> str:
    if value is None:
        return default_str
    if isinstance(value, str):
        return value
    return json.dumps(value)


def normalize_active_target_row(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {
            "target_url": "",
            "project_name": "",
            "requires_target_query": False,
            "is_sandbox": False,
            "guard_id": None,
            "handshake_secret": None,
            "expected_file_sha256": None,
            "creator_device_hash": None,
            "bound_host_hash": None,
            "issued_at": None,
            "expires_at": None,
            "active_guard_active": False,
            "is_verified": False,
            "last_burn_reason": None,
            "last_revoked_guard_id": None,
        }
    raw_url = row.get("target_url") or ""
    return {
        "target_url": target_template(raw_url),
        "project_name": clean_project_name(row.get("project_name")),
        "requires_target_query": bool(row.get("requires_target_query"))
        or bool(raw_url.split("#", 1)[0].partition("?")[2]),
        "is_sandbox": bool(row.get("is_sandbox")),
        "guard_id": row.get("guard_id"),
        "handshake_secret": row.get("handshake_secret"),
        "expected_file_sha256": row.get("expected_file_sha256"),
        "creator_device_hash": row.get("creator_device_hash"),
        "bound_host_hash": row.get("bound_host_hash"),
        "issued_at": row.get("issued_at"),
        "expires_at": row.get("expires_at"),
        "active_guard_active": bool(row.get("active_guard_active")),
        "is_verified": bool(row.get("is_verified")),
        "last_burn_reason": row.get("last_burn_reason"),
        "last_revoked_guard_id": row.get("last_revoked_guard_id"),
    }


def normalize_traffic_config_row(row: dict[str, Any] | None, default_ram_mb: int | None = None) -> dict[str, Any]:
    if not row:
        return {
            "mode": "step_ramp",
            "ram_limit_mb": clamp_ram_limit(default_ram_mb, 500),
            "virtual_users": 100,
            "duration_sec": 30,
            "max_error_pct": 5.0,
            "p95_ceiling_ms": 1500.0,
            "request_timeout_sec": 5.0,
            "cache_bust": 1,
            "browser_simulation": 0,
            "p95_warn_only": 1,
            "is_staged": False,
        }
    return {
        "mode": row.get("mode") or "step_ramp",
        "ram_limit_mb": clamp_ram_limit(row.get("ram_limit_mb"), 500),
        "virtual_users": int(row.get("virtual_users") or 100),
        "duration_sec": int(row.get("duration_sec") or 30),
        "max_error_pct": float(row.get("max_error_pct") if row.get("max_error_pct") is not None else 5.0),
        "p95_ceiling_ms": float(row.get("p95_ceiling_ms") if row.get("p95_ceiling_ms") is not None else 1500.0),
        "request_timeout_sec": float(
            row.get("request_timeout_sec") if row.get("request_timeout_sec") is not None else 5.0
        ),
        "cache_bust": 1 if bool(row.get("cache_bust", True)) else 0,
        "browser_simulation": 1 if bool(row.get("browser_simulation", False)) else 0,
        "p95_warn_only": 1 if bool(row.get("p95_warn_only", True)) else 0,
        "is_staged": True,
    }


def normalize_profile_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "user_key": row["user_key"],
        "user_id": row.get("user_id") or row["user_key"],
        "email": row["email"],
        "contact_email": row.get("contact_email") or "",
        "full_name": row.get("full_name") or "",
        "username": row.get("username") or "",
        "role_title": row.get("role_title") or "",
        "organization": row.get("organization") or "",
        "github_username": row.get("github_username") or "",
        "avatar_url": row.get("avatar_url") or "",
        "bio_notes": row.get("bio_notes") or "",
        "default_ram_ceiling_mb": clamp_ram_limit(row.get("default_ram_ceiling_mb"), 500),
        "created_at": to_utc_iso(row.get("created_at")),
        "updated_at": to_utc_iso(row.get("updated_at")) or utc_now_iso(),
        "deleted_at": to_utc_iso(row.get("deleted_at")),
    }


def prepare_run_record(data: dict[str, Any], owner_id: str) -> dict[str, Any]:
    """Build normalized run persistence payload with stripped URLs and UTC timestamps."""
    now_epoch = time.time()
    step_metrics = decode_json_field(data.get("step_metrics") or data.get("step_metrics_json"), [])
    step_metrics = journey_step_metadata(step_metrics if isinstance(step_metrics, list) else [])

    timeseries = decode_json_field(data.get("timeseries") or data.get("timeseries_json"), [])
    steps = decode_json_field(data.get("steps") or data.get("steps_json"), [])
    failure_breakdown = decode_json_field(data.get("failure_breakdown") or data.get("failure_breakdown_json"), [])
    timeline_points = decode_json_field(data.get("timeline_points") or data.get("timeline_points_json"), [])
    crash_summary = decode_json_field(data.get("crash_summary") or data.get("crash_summary_json"), None)
    latency_breakdown = decode_json_field(data.get("latency_breakdown") or data.get("latency_breakdown_json"), None)

    return {
        "run_id": str(data["run_id"]),
        "user_id": owner_id,
        "timestamp": str(data.get("timestamp") or datetime.now(tz=timezone.utc).strftime("%H:%M:%S")),
        "target_url": target_template(data.get("target_url", "")),
        "project_name": clean_project_name(data.get("project_name")),
        "guard_id": str(data.get("guard_id") or "PG-ACTIVE"),
        "mode": str(data.get("mode") or "Steady Crowd"),
        "target_vus": int(data.get("target_vus", 100)),
        "peak_vus": int(data.get("peak_vus", 100)),
        "duration_sec": int(data.get("duration_sec", 60)),
        "elapsed_sec": int(data.get("elapsed_sec", 60)),
        "peak_rps": int(data.get("peak_rps", 0)),
        "avg_rps": int(data.get("avg_rps", 0)),
        "p95_ms": round(float(data.get("p95_ms") or 0.0), 1),
        "error_pct": round(float(data.get("error_pct") or 0.0), 1),
        "total_requests": int(data.get("total_requests", 0)),
        "status_2xx": int(data.get("status_2xx", 0)),
        "status_3xx": int(data.get("status_3xx") or 0),
        "status_4xx": int(data.get("status_4xx") or 0),
        "status_429": int(data.get("status_429", 0)),
        "status_5xx": int(data.get("status_5xx", 0)),
        "status_other": int(data.get("status_other") or 0),
        "timeout_count": int(data.get("timeout_count") or 0),
        "network_error_count": int(data.get("network_error_count") or 0),
        "failed_requests": int(data.get("failed_requests") or 0),
        "p95_ceiling_ms": float(data["p95_ceiling_ms"]) if data.get("p95_ceiling_ms") is not None else None,
        "max_error_pct": float(data["max_error_pct"]) if data.get("max_error_pct") is not None else None,
        "effective_p95_ceiling_ms": (
            float(data["effective_p95_ceiling_ms"]) if data.get("effective_p95_ceiling_ms") is not None else None
        ),
        "effective_max_error_pct": (
            float(data["effective_max_error_pct"]) if data.get("effective_max_error_pct") is not None else None
        ),
        "ram_limit_mb": int(data["ram_limit_mb"]) if data.get("ram_limit_mb") is not None else None,
        "request_timeout_sec": float(data["request_timeout_sec"]) if data.get("request_timeout_sec") is not None else None,
        "cache_bust": bool(data["cache_bust"]) if data.get("cache_bust") is not None else None,
        "browser_simulation": bool(data["browser_simulation"]) if data.get("browser_simulation") is not None else None,
        "p95_warn_only": bool(data["p95_warn_only"]) if data.get("p95_warn_only") is not None else None,
        "p95_sla_exceeded": bool(data["p95_sla_exceeded"]) if data.get("p95_sla_exceeded") is not None else None,
        "use_journey": bool(data["use_journey"]) if data.get("use_journey") is not None else None,
        "is_sandbox": bool(data["is_sandbox"]) if data.get("is_sandbox") is not None else None,
        "bytes_discarded_mb": float(data.get("bytes_discarded_mb", 0.0)),
        "cache_hit_count": int(data.get("cache_hit_count", 0) or 0),
        "cache_hit_pct": float(data.get("cache_hit_pct", 0.0) or 0.0),
        "cdn_cache_warning": bool(data.get("cdn_cache_warning", False)),
        "ram_mb": float(data.get("ram_mb", 50.0)),
        "verdict": str(data.get("verdict") or "PASSED"),
        "status_label": str(data.get("status_label") or "PASSED (Completed)"),
        "knee_vus": int(data.get("knee_vus", 0)),
        "knee_rps": int(data.get("knee_rps", 0)),
        "knee_p95_ms": round(float(data.get("knee_p95_ms") or 0.0), 1),
        "bottleneck_summary": str(data.get("bottleneck_summary") or "Completed successfully."),
        "capacity_reason": str(data.get("capacity_reason") or ""),
        "linear_range": str(data.get("linear_range") or ""),
        "optimal_point": str(data.get("optimal_point") or ""),
        "cliff_point": str(data.get("cliff_point") or ""),
        "latency_breakdown_json": encode_json_field(latency_breakdown, "null"),
        "steps_json": encode_json_field(steps if isinstance(steps, list) else [], "[]"),
        "started_at": parse_utc_datetime(data.get("started_at")),
        "ended_at_iso": parse_utc_datetime(data.get("ended_at_iso")),
        "metrics_scope": str(data.get("metrics_scope") or "legacy_window"),
        "capacity_checked": bool(data.get("capacity_checked")),
        "timeseries_json": encode_json_field(timeseries if isinstance(timeseries, list) else [], "[]"),
        "step_metrics_json": encode_json_field(step_metrics, "[]"),
        "failure_breakdown_json": encode_json_field(
            failure_breakdown if isinstance(failure_breakdown, list) else [], "[]"
        ),
        "crash_summary_json": encode_json_field(crash_summary if isinstance(crash_summary, dict) else None, "null"),
        "timeline_points_json": encode_json_field(
            timeline_points if isinstance(timeline_points, list) else [], "[]"
        ),
        "created_at": float(data.get("created_at") if data.get("created_at") is not None else now_epoch),
    }


TEST_RUN_INSERT_COLUMNS: tuple[str, ...] = (
    "run_id", "user_id", "timestamp", "target_url", "project_name", "guard_id", "mode",
    "target_vus", "peak_vus", "duration_sec", "elapsed_sec", "peak_rps", "avg_rps",
    "p95_ms", "error_pct", "total_requests", "status_2xx", "status_3xx", "status_4xx",
    "status_429", "status_5xx", "status_other", "timeout_count", "network_error_count",
    "failed_requests", "p95_ceiling_ms", "max_error_pct", "effective_p95_ceiling_ms",
    "effective_max_error_pct", "ram_limit_mb", "request_timeout_sec", "cache_bust", "browser_simulation",
    "p95_warn_only", "p95_sla_exceeded", "use_journey", "is_sandbox", "bytes_discarded_mb", "cache_hit_count",
    "cache_hit_pct", "cdn_cache_warning", "ram_mb", "verdict", "status_label",
    "knee_vus", "knee_rps", "knee_p95_ms", "bottleneck_summary", "capacity_reason",
    "linear_range", "optimal_point", "cliff_point", "latency_breakdown_json",
    "steps_json", "started_at", "ended_at_iso", "metrics_scope", "capacity_checked",
    "timeseries_json", "step_metrics_json", "failure_breakdown_json",
    "crash_summary_json", "timeline_points_json", "created_at",
)

TEST_RUN_JSONB_COLUMNS = frozenset({
    "latency_breakdown_json",
    "steps_json",
    "timeseries_json",
    "step_metrics_json",
    "failure_breakdown_json",
    "crash_summary_json",
    "timeline_points_json",
})


def test_run_insert_values(rec: dict[str, Any], *, sqlite_mode: bool = False) -> list[Any]:
    """Return ordered column values matching TEST_RUN_INSERT_COLUMNS for Postgres or SQLite."""
    values: list[Any] = []
    for col in TEST_RUN_INSERT_COLUMNS:
        val = rec[col]
        if sqlite_mode:
            if col in ("started_at", "ended_at_iso"):
                val = to_utc_iso(val)
            elif col in ("cache_bust", "use_journey", "is_sandbox"):
                val = None if val is None else int(val)
            elif col in ("cdn_cache_warning", "capacity_checked"):
                val = int(bool(val))
        values.append(val)
    return values


def format_journey_rows(step_rows: list[Any]) -> list[dict[str, Any]]:
    """Normalize persisted journey_steps rows without exposing stored raw secrets."""
    steps: list[dict[str, Any]] = []
    for row in step_rows:
        headers = decode_json_field(row["headers_json"], {})
        fields = decode_json_field(row["runtime_fields_json"], {})
        steps.append({
            "step_id": row["step_id"],
            "step_order": row["step_order"],
            "name": row["name"],
            "method": row["method"],
            "path": target_template(row["path"]),
            "headers": headers,
            "body": None,
            **fields,
            "expected_status": row["expected_status"],
            "extract_json_key": row["extract_json_key"],
        })
    return steps

