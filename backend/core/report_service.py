"""Read owner-scoped reports and normalize persisted run data for the console."""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
import re
from itertools import groupby
from statistics import mean
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from backend.core.database import db_compare_run_rows, db_dashboard_runs, db_get_run, db_list_runs_page, db_soft_delete_runs, get_postgres_repository
from backend.core.db_async import run_db_read, run_db_write
from backend.core.db_shared import decode_json_field, target_template, to_utc_iso
from backend.core.logging_utils import redact_sensitive_text
from backend.core.capacity import MILLISECOND_METRICS_SCOPE

HISTORY_BYTES = 25_000
SUMMARY_NUMBERS = ("target_vus", "peak_vus", "duration_sec", "elapsed_sec", "peak_rps", "avg_rps", "total_requests")
COMPARISON_METRICS = ("knee_vus", "peak_rps", "p95_ms", "error_pct")
_HTTP_ERROR = re.compile(r"http_[45](?:[0-9]{2}|xx)")
_PART_ERROR_REASONS = {
    "timeout": "The request exceeded its timeout.",
    "conn_reset": "The connection was reset.",
    "conn_refused": "The target refused the connection.",
    "network_error": "A network error prevented the request from completing.",
    "dns_error": "The hostname could not be resolved.",
    "ssl_error": "The TLS connection failed.",
    "response_too_large": "The response exceeded the size limit.",
    "extraction_failed": "The response was missing a required journey value.",
    "unexpected_status": "The HTTP response did not match the expected status.",
    "invalid_request": "The request did not meet validation requirements.",
    "unsupported_content_encoding": "The response used an unsupported encoding.",
    "ssrf_blocked": "The destination did not meet the target policy.",
    "unknown_error": "The request failed without a recorded cause.",
}


def _number(value: Any) -> int | float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def report_p95_exceeded(report: Mapping[str, Any]) -> bool:
    """Return True when the run's P95 latency exceeded or was noted above its SLA ceiling."""
    if report.get("p95_sla_exceeded"):
        return True
    ceiling = _number(report.get("effective_p95_ceiling_ms"))
    if ceiling is None or ceiling <= 0:
        return False
    p95 = _number(report.get("p95_ms"))
    if p95 is not None and p95 > ceiling:
        return True
    latency = report.get("latency_breakdown")
    if isinstance(latency, Mapping):
        lat_p95 = _number(latency.get("p95_ms"))
        if lat_p95 is not None and lat_p95 > ceiling:
            return True
    points = report.get("timeline_points")
    if isinstance(points, list):
        return any((_number(pt.get("p95_ms")) or 0) > ceiling for pt in points if isinstance(pt, Mapping))
    return False


def _text(value: Any, limit: int = 256) -> str:
    return redact_sensitive_text(str(value or ""))[:limit]


def _text_list(values: Any, *, item_limit: int = 240, max_items: int = 10) -> list[str]:
    if not isinstance(values, list):
        return []
    out = [_text(item, item_limit) for item in values if item is not None and str(item).strip()]
    return out[:max_items]


def _target(value: Any, limit: int = 2048) -> str:
    try:
        parsed = urlsplit(target_template(value))
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))[:limit]
    except ValueError:
        pass
    return ""


def summarize_run(row: dict[str, Any], *, compact: bool = False) -> dict[str, Any]:
    has_samples = bool(row.get("total_requests")) or row.get("metrics_scope") not in {"whole_run", MILLISECOND_METRICS_SCOPE}
    reason = _text(row.get("capacity_reason"), 160 if compact else 256)
    legacy_observed = row.get("metrics_scope") == "whole_run" and reason.startswith((
        "Highest observed throughput", "Latency/error inflection appeared",
    ))
    measured = _number(row.get("knee_vus")) if row.get("capacity_checked") else None
    return {
        "run_id": row["run_id"],
        "project_name": _text(row.get("project_name"), 80),
        "target_url": _target(row.get("target_url"), 256 if compact else 2048),
        "mode": _text(row.get("mode"), 40),
        "verdict": _text(row.get("verdict"), 24),
        "status_label": _text(row.get("status_label"), 120),
        "created_at": to_utc_iso(row.get("created_at")),
        **{field: _number(row.get(field)) for field in SUMMARY_NUMBERS},
        "p95_ms": _number(row.get("p95_ms")) if has_samples else None,
        "error_pct": _number(row.get("error_pct")) if has_samples else None,
        "effective_p95_ceiling_ms": _number(row.get("effective_p95_ceiling_ms")),
        "p95_warn_only": bool(row["p95_warn_only"]) if row.get("p95_warn_only") is not None else None,
        "p95_sla_exceeded": (bool(row["p95_sla_exceeded"]) if row.get("p95_sla_exceeded") is not None else None) if has_samples else False,
        "knee_vus": None if legacy_observed else measured,
        "best_observed_vus": measured if legacy_observed else None,
        "capacity_reason": f"Historical result. Best observed interval: {measured} VUs." if legacy_observed else reason,
    }


def _timeline(row: dict[str, Any]) -> list[dict[str, int | float]]:
    raw = decode_json_field(row.get("timeline_points_json"), []) or decode_json_field(row.get("timeseries_json"), [])
    if not isinstance(raw, list):
        return []
    points = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        point = {
            "sec": entry.get("sec", entry.get("t", entry.get("elapsed_sec", index))),
            "active_vus": entry.get("active_vus", entry.get("vus")),
            "rps": entry.get("rps", entry.get("live_rps")),
            "p95_ms": entry.get("p95_ms"),
            "error_pct": entry.get("error_pct"),
        }
        points.append({field: max(0, _number(value) or 0) for field, value in point.items()})
    points.sort(key=lambda point: point["sec"])
    return points


def _parts(raw: Any, *, journey: bool = False, ceiling: float = 1500) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [
        {
            "name": _text(part.get("part_name") or part.get("name"), 80),
            "method": _text(part.get("method"), 10),
            "path": _endpoint(part.get("path")),
            **{field: _number(part.get(field)) for field in (
                "total", "failed", "avg_ms", "p95_ms", "error_pct", "first_err_sec", "first_err_vus",
            )},
            **({field: _number(part.get(field)) for field in ("step_order", "last_status")} if journey else {}),
            **({} if journey else _part_diagnosis(part, ceiling)),
        }
        for part in raw[:10] if isinstance(part, dict)
    ]


def _part_diagnosis(part: dict[str, Any], ceiling: float) -> dict[str, Any]:
    raw_codes = part.get("codes")
    codes = {
        code: count for code, count in raw_codes.items()
        if type(code) is str and (code in _PART_ERROR_REASONS or _HTTP_ERROR.fullmatch(code))
        and type(count) is int and count > 0
    } if isinstance(raw_codes, dict) else {}
    codes = dict(sorted(codes.items(), key=lambda item: (-item[1], item[0]))[:8])
    primary = next(iter(codes), "")
    errors = _number(part.get("error_pct"))
    p95 = _number(part.get("p95_ms"))
    slow = p95 is not None and p95 > ceiling * 0.8
    failed = _number(part.get("failed"))
    health = None
    if errors is not None or p95 is not None:
        if (errors is not None and errors >= 5) or (p95 is not None and p95 > ceiling):
            health = "Failing"
        elif failed or slow:
            health = "Degraded"
        else:
            health = "Healthy"
    if primary.startswith("http_"):
        reason = f"The endpoint returned HTTP {primary.removeprefix('http_')}."
    else:
        reason = _PART_ERROR_REASONS.get(primary)
    if not reason and slow:
        reason = "Response latency approached or exceeded the run ceiling."
    if not reason and failed:
        reason = "Requests failed without a recorded error code."
    return {"error_codes": codes, "health": health, "reason": reason}


def _endpoint(value: Any) -> str:
    path = target_template(value)
    if path.startswith("//"):
        return _target("https:" + path, 256)
    if "://" in path:
        return _target(path, 256)
    return _text(path, 256)


def prepare_report(row: dict[str, Any]) -> dict[str, Any]:
    report = summarize_run(row)
    diagnosis = decode_json_field(row.get("crash_summary_json"), None)
    diagnosis = diagnosis if isinstance(diagnosis, dict) else {}
    failure_breakdown = decode_json_field(row.get("failure_breakdown_json"), [])
    parts = _parts(failure_breakdown or diagnosis.get("failed_parts"), ceiling=_number(row.get("effective_p95_ceiling_ms")) or 1500)
    first_part = min((part for part in parts if part["first_err_sec"] is not None),
                     key=lambda part: part["first_err_sec"], default=None)
    latency = decode_json_field(row.get("latency_breakdown_json"), None)
    latency = latency if isinstance(latency, dict) else {}
    timeline = _timeline(row)
    progression = []
    for vus, stage in groupby(timeline, key=lambda point: point["active_vus"]):
        samples = list(stage)
        progression.append({
            "active_vus": vus,
            "first_sec": samples[0]["sec"],
            "last_sec": samples[-1]["sec"],
            "mean_sample_rps": round(mean(point["rps"] for point in samples), 1),
            "max_sample_p95_ms": max(point["p95_ms"] for point in samples),
            "max_sample_error_pct": max(point["error_pct"] for point in samples),
        })
    report.update({
        "metrics_scope": row.get("metrics_scope"),
        "started_at": to_utc_iso(row.get("started_at")),
        "ended_at": to_utc_iso(row.get("ended_at_iso")),
        "timeline_points": timeline,
        "vu_progression": progression,
        "step_metrics": _parts(decode_json_field(row.get("step_metrics_json"), []), journey=True),
        "failure_breakdown": parts,
        "crash_summary": {
            "headline": _text(diagnosis.get("headline")),
            "severity": _text(diagnosis.get("severity"), 24) or None,
            "dominant_failure_mode": _text(diagnosis.get("dominant_failure_mode"), 40) or None,
            "first_failure_second": first_part["first_err_sec"] if first_part else _number(diagnosis.get("first_failure_second")),
            "first_failure_vus": first_part["first_err_vus"] if first_part else _number(diagnosis.get("first_failure_vus")),
            "first_failure_part": (first_part["name"] or first_part["path"]) if first_part else None,
            "primary_cause": _text(diagnosis.get("primary_cause")),
            "evidence": _text_list(diagnosis.get("evidence"), item_limit=200),
            "recommendations": _text_list(diagnosis.get("recommendations"), item_limit=240),
        },
        "latency_breakdown": {
            key: _number(latency.get(key)) if report["p95_ms"] is not None else None
            for key in ("p50_ms", "p90_ms", "p95_ms", "p99_ms", "max_ms")
        },
        "linear_range": _text(row.get("linear_range")),
        "optimal_point": _text(row.get("optimal_point")),
        "cliff_point": _text(row.get("cliff_point")),
        "cdn_cache_warning": bool(row.get("cdn_cache_warning")),
        "cache_hit_pct": _number(row.get("cache_hit_pct")),
        **{field: _number(row.get(field)) for field in (
            "status_2xx", "status_3xx", "status_4xx", "status_429", "status_5xx",
            "status_other", "timeout_count", "network_error_count", "failed_requests",
            "effective_p95_ceiling_ms", "effective_max_error_pct", "ram_limit_mb",
            "request_timeout_sec", "ram_mb", "bytes_discarded_mb",
        )},
        "use_journey": bool(row["use_journey"]) if row.get("use_journey") is not None else None,
        "browser_simulation": bool(row["browser_simulation"]) if row.get("browser_simulation") is not None else None,
        "p95_warn_only": bool(row["p95_warn_only"]) if row.get("p95_warn_only") is not None else None,
        "p95_sla_exceeded": bool(row["p95_sla_exceeded"]) if row.get("p95_sla_exceeded") is not None else None,
    })
    return report


async def dashboard_scorecard(owner: str) -> dict[str, Any]:
    repo = get_postgres_repository()
    rows = await repo.dashboard_runs(owner) if repo else await run_db_read(db_dashboard_runs, owner)
    latest = rows.get("latest")
    passing = rows.get("passing")
    return {
        "latest": summarize_run(latest, compact=True) if latest else None,
        "scorecard": summarize_run(passing, compact=True) if passing else None,
    }


async def list_history(owner: str, **filters: Any) -> dict[str, Any]:
    repo = get_postgres_repository()
    page = await repo.list_runs_page(owner, **filters) if repo else await run_db_read(db_list_runs_page, owner, **filters)
    runs = []
    size = 0
    cursor = page["next_cursor"]
    for raw in page["runs"]:
        summary = summarize_run(raw, compact=True)
        row_size = len(json.dumps(summary, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
        if runs and size + row_size >= HISTORY_BYTES - 1024:
            cursor = json.dumps([last["created_at"], last["run_id"]])
            break
        runs.append(summary)
        size += row_size
        last = raw
    return {"runs": runs, "next_cursor": cursor}


async def read_report(owner: str, run_id: str) -> dict[str, Any] | None:
    repo = get_postgres_repository()
    row = await repo.get_run(run_id, owner) if repo else await run_db_read(db_get_run, run_id, owner)
    return prepare_report(row) if row else None


async def compare_reports(owner: str, base: str, candidate: str) -> dict[str, Any] | None:
    repo = get_postgres_repository()
    rows = (
        await repo.compare_run_rows(owner, base, candidate)
        if repo else await run_db_read(db_compare_run_rows, owner, base, candidate)
    )
    runs = {row["run_id"]: row for row in rows}
    if base not in runs or candidate not in runs:
        return None
    before, after = summarize_run(runs[base]), summarize_run(runs[candidate])
    delta = {}
    for field in COMPARISON_METRICS:
        a, b = before[field], after[field]
        delta[field] = round(b - a, 2) if a is not None and b is not None else None
    relative = {
        key: round(100 * delta[key] / before[key], 1) if delta[key] is not None and before[key] > 0 else None
        for key in ("knee_vus", "peak_rps", "p95_ms")
    }
    warnings = [
        f"{label} differ between the two runs."
        for key, label in (
            ("target_url", "Target URLs"), ("mode", "Traffic modes"),
            ("target_vus", "Target VU counts"), ("duration_sec", "Configured durations"),
        )
        if before[key] != after[key]
    ]
    if before["verdict"] != "PASSED" or after["verdict"] != "PASSED":
        warnings.append("Both runs must finish with a passed verdict.")
    if runs[base].get("metrics_scope") != runs[candidate].get("metrics_scope") or any(
        delta[key] is None for key in ("p95_ms", "error_pct", "peak_rps")
    ):
        warnings.append("Both runs need measurements from the same metrics scope.")

    verdict = "UNAVAILABLE"
    if not warnings:
        throughput = relative["peak_rps"]
        latency = relative["p95_ms"]
        error_points = delta["error_pct"]
        if error_points > 2 or (latency is not None and (
            latency >= 25 or (latency >= 15 and delta["peak_rps"] <= 0)
        )):
            verdict = "REGRESSED"
        elif error_points <= 0 and delta["p95_ms"] <= 0 and (
            (throughput is not None and throughput >= 5) or (latency is not None and latency <= -5)
        ):
            verdict = "IMPROVED"
        else:
            verdict = "UNCHANGED"
    return {
        "before": before, "after": after, "delta": delta, "relative_change_pct": relative,
        "overall_verdict": verdict, "comparable": not warnings, "comparability_warnings": warnings,
    }


async def archive_history(owner: str) -> int:
    repo = get_postgres_repository()
    return await repo.soft_delete_runs(owner) if repo else await run_db_write(db_soft_delete_runs, owner)


async def clone_config(owner: str, run_id: str) -> dict[str, Any] | None:
    repo = get_postgres_repository()
    row = await repo.get_run(run_id, owner) if repo else await run_db_read(db_get_run, run_id, owner)
    if row is None:
        return None
    return {
        "project_name": _text(row.get("project_name"), 80),
        "target_url": _target(row.get("target_url")),
        "traffic": {
            "mode": row.get("mode"),
            "virtual_users": row.get("target_vus"),
            **{field: row[field] for field in (
                "ram_limit_mb", "duration_sec", "max_error_pct", "p95_ceiling_ms", "request_timeout_sec",
            ) if row.get(field) is not None},
            **({"cache_bust": bool(row["cache_bust"])} if row.get("cache_bust") is not None else {}),
            **({"browser_simulation": bool(row["browser_simulation"])} if row.get("browser_simulation") is not None else {}),
            **({"p95_warn_only": bool(row["p95_warn_only"])} if row.get("p95_warn_only") is not None else {}),
        },
    }
