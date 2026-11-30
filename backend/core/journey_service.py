"""Parameterized multi-step API journey validation, template rendering, dry-run execution, and transient secret hygiene."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import math
import random
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit
import uuid

from pydantic import BaseModel, Field, field_validator

from backend.core.database import (
    db_get_journey,
    db_save_journey,
    db_save_journey_dry_run,
    get_postgres_repository,
)
from backend.core.db_async import run_db_read, run_db_write
from backend.core.dry_run_control import DryRunControl, active_dry_runs, register_dry_run
from backend.core.http_runner import AiohttpLoadClient, INVALID_HEADER_VALUE, MAX_BODY_BYTES

ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"})
MAX_JOURNEY_STEPS = 10
TRANSPORT_HEADERS = frozenset({
    "host", "connection", "keep-alive", "content-length", "transfer-encoding", "upgrade",
    "trailer", "te", "expect", "proxy-authorization", "proxy-connection", "accept-encoding",
    "x-pusher-guard-id", "x-pusher-run-id",
})
SECRET_HEADER_NAMES = frozenset({"authorization", "cookie", "set-cookie", "x-api-key", "x-auth-token", "proxy-authorization"})

_RANDOM_INT_RE = re.compile(r"\{\{\s*random_int\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)\s*\}\}")
_UUID_RE = re.compile(r"\{\{\s*uuid\s*\}\}")
_VU_ID_RE = re.compile(r"\{\{\s*vu_id\s*\}\}")
_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
_KEY_PATH_RE = re.compile(r"^[A-Za-z0-9_.]{1,128}$")
_HEADER_NAME_RE = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]{1,128}")


class JourneyStepModel(BaseModel):
    """Validated user-defined HTTP step inside a multi-step API journey."""

    step_id: str = Field(default="", max_length=128)
    name: str = Field(..., min_length=1, max_length=80)
    method: str = Field(default="GET")
    path: str = Field(default="/", max_length=1024)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = Field(default=None)
    expected_status: int = Field(default=200, ge=100, le=599)
    extract_json_key: str = Field(default="", max_length=128)
    requires_body: bool = False
    requires_query: bool = False
    required_headers: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("method")
    @classmethod
    def _validate_method(cls, value: str) -> str:
        upper = (value or "GET").strip().upper()
        if upper not in ALLOWED_METHODS:
            raise ValueError(f"Unsupported HTTP method '{upper}'. Allowed: {', '.join(sorted(ALLOWED_METHODS))}.")
        return upper

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        raw = (value or "/").strip()
        if any(ord(ch) < 32 for ch in raw):
            raise ValueError("Journey path must not contain control characters.")
        if raw.startswith(("http://", "https://")):
            parsed = urlsplit(raw)
            rebuilt = parsed.path or "/"
            if parsed.query:
                rebuilt += f"?{parsed.query}"
            raw = rebuilt
        if not raw.startswith("/"):
            raw = f"/{raw}"
        return raw

    @field_validator("headers")
    @classmethod
    def _validate_headers(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 20:
            raise ValueError("A journey step may define at most 20 custom headers.")
        cleaned: dict[str, str] = {}
        names: set[str] = set()
        for k, v in value.items():
            key = str(k).strip()
            val = str(v)
            lower = key.lower()
            if not _HEADER_NAME_RE.fullmatch(key) or lower in TRANSPORT_HEADERS or lower in names:
                raise ValueError("Journey header name is invalid, duplicated, or reserved.")
            if INVALID_HEADER_VALUE.search(val) or len(val) > 2048:
                raise ValueError("Journey header value is invalid.")
            cleaned[key] = val
            names.add(lower)
        return cleaned

    @field_validator("body")
    @classmethod
    def _validate_body(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if len(value.encode("utf-8")) > MAX_BODY_BYTES:
            raise ValueError("Journey step body exceeds the 4 KiB maximum.")
        return value

    @field_validator("extract_json_key")
    @classmethod
    def _validate_extract_key(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and not _KEY_PATH_RE.fullmatch(cleaned):
            raise ValueError("extract_json_key may only contain letters, digits, underscores, and dots.")
        return cleaned


@dataclass(frozen=True)
class CompiledJourneyStep:
    step_id: str
    name: str
    method: str
    path: str
    headers: dict[str, str]
    body: str | None
    expected_status: int
    extract_json_key: str
    has_templates: bool


def compile_journey_step(step: JourneyStepModel | Mapping[str, Any], index: int = 1) -> CompiledJourneyStep:
    """Compile a journey step into an immutable structure optimized for hot worker loops."""
    model = step if isinstance(step, JourneyStepModel) else JourneyStepModel(**step)
    step_id = model.step_id or f"step_{index}"
    joined = model.path + (model.body or "") + "".join(model.headers.values())
    has_templates = "{{" in joined and "}}" in joined
    return CompiledJourneyStep(
        step_id=step_id,
        name=model.name,
        method=model.method,
        path=model.path,
        headers=dict(model.headers),
        body=model.body,
        expected_status=model.expected_status,
        extract_json_key=model.extract_json_key,
        has_templates=has_templates,
    )


def validate_journey_steps(steps: Sequence[JourneyStepModel | Mapping[str, Any]]) -> list[JourneyStepModel]:
    """Validate sequence length (<= 10 steps) and return normalized JourneyStepModel objects."""
    if len(steps) > MAX_JOURNEY_STEPS:
        raise ValueError(f"Journeys may contain at most {MAX_JOURNEY_STEPS} sequential steps.")
    validated: list[JourneyStepModel] = []
    step_ids: set[str] = set()
    for idx, raw in enumerate(steps, start=1):
        model = raw if isinstance(raw, JourneyStepModel) else JourneyStepModel(**raw)
        if not model.step_id:
            model = model.model_copy(update={"step_id": f"step_{idx}_{int(time.time() * 1000)}"})
        if model.step_id in step_ids:
            raise ValueError("Journey step IDs must be unique.")
        step_ids.add(model.step_id)
        validated.append(model)
    return validated


def render_journey_value(template: str, extracted_vars: Mapping[str, str], vu_index: int = 0) -> str:
    """Substitute {{uuid}}, {{random_int(min, max)}}, {{vu_id}}, and {{extracted_var}} tokens."""
    if "{{" not in template:
        return template

    rendered = _UUID_RE.sub(lambda _m: str(uuid.uuid4()), template)
    rendered = _RANDOM_INT_RE.sub(
        lambda m: str(random.randint(min(int(m.group(1)), int(m.group(2))), max(int(m.group(1)), int(m.group(2))))),
        rendered,
    )
    rendered = _VU_ID_RE.sub(str(vu_index), rendered)

    def _replace_var(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in extracted_vars:
            return str(extracted_vars[key])
        return match.group(0)

    return _VAR_RE.sub(_replace_var, rendered)


def extract_json_path(payload: Any, dotted_key: str) -> str | None:
    """Walk a dotted JSON key path (supporting dict keys and integer list indices) to a scalar value."""
    if not dotted_key:
        return None
    cur = payload
    for part in dotted_key.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        elif isinstance(cur, Sequence) and not isinstance(cur, (str, bytes)) and part.isdigit():
            idx = int(part)
            if 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return None
        else:
            return None
    if cur is None or isinstance(cur, (dict, list)):
        return None
    return str(cur)


def evaluate_journey_response(
    step: CompiledJourneyStep, result: Mapping[str, Any], extracted_vars: dict[str, str],
) -> str:
    """Return a stable failure code or an empty string for a completed step."""
    status_code = int(result["status_code"])
    transport_error = str(result.get("error_code") or "")
    if not status_code or (transport_error and not transport_error.startswith("http_")):
        return transport_error or "network_error"
    if status_code != step.expected_status:
        return "unexpected_status"
    if step.extract_json_key:
        try:
            value = extract_json_path(json.loads(result.get("captured_text") or ""), step.extract_json_key)
        except (ValueError, RecursionError):
            value = None
        if value is None:
            return "extraction_failed"
        extracted_vars[step.extract_json_key] = value
    return ""


def merge_transient_step_inputs(
    stored_steps: Sequence[dict[str, Any]],
    runtime_steps: Sequence[JourneyStepModel | dict[str, Any]] | None = None,
    runtime_inputs: Mapping[str, dict[str, Any]] | None = None,
) -> list[JourneyStepModel]:
    """Overlay request-scoped volatile secrets/bodies onto scrubbed persistent journey templates."""
    merged: list[JourneyStepModel] = []
    inputs_map = runtime_inputs or {}
    for idx, step in enumerate(stored_steps if runtime_steps is None else (), start=1):
        step_copy = dict(step)
        step_id = str(step_copy.get("step_id") or f"step_{idx}")
        override = inputs_map.get(step_id) or inputs_map.get(step_copy.get("name", "")) or {}
        if isinstance(override, Mapping):
            headers = dict(step_copy.get("headers") or {})
            if isinstance(override.get("headers"), Mapping):
                headers.update({str(k): str(v) for k, v in override["headers"].items()})
            step_copy["headers"] = headers
            if override.get("body") is not None:
                step_copy["body"] = str(override["body"])
            if override.get("path_query"):
                q = str(override["path_query"]).lstrip("?")
                base_path = str(step_copy.get("path") or "/").split("?", 1)[0]
                step_copy["path"] = f"{base_path}?{q}" if q else base_path
        merged.append(JourneyStepModel(**step_copy))
    validated = validate_journey_steps(runtime_steps if runtime_steps is not None else merged)
    for step in validated:
        available_headers = {key.lower() for key, value in step.headers.items() if value}
        if (
            (step.requires_body and not step.body)
            or (step.requires_query and not urlsplit(step.path).query)
            or any(name.lower() not in available_headers for name in step.required_headers)
        ):
            raise ValueError("Provide the transient inputs required by the saved journey steps.")
    return validated


class JourneyStore:
    """Async repository adapter storing scrubbed journey templates while holding zero raw secrets in DB."""

    async def async_get_journey(self, owner_id: str) -> dict[str, Any]:
        repo = get_postgres_repository()
        if repo is None:
            return await run_db_read(db_get_journey, owner_id)
        return await repo.get_journey(owner_id)

    async def async_save_journey(
        self,
        use_journey: bool,
        steps: Sequence[JourneyStepModel | dict[str, Any]],
        owner_id: str,
    ) -> dict[str, Any]:
        validated = validate_journey_steps(steps)
        payload = [step.model_dump() for step in validated]
        repo = get_postgres_repository()
        if repo is None:
            return await run_db_write(db_save_journey, bool(use_journey), payload, owner_id)
        return await repo.save_journey(bool(use_journey), payload, owner_id)

    async def async_save_dry_run(self, dry_run_data: list[dict[str, Any]] | None, owner_id: str) -> None:
        repo = get_postgres_repository()
        if repo is None:
            await run_db_write(db_save_journey_dry_run, dry_run_data, owner_id)
        else:
            await repo.save_journey_dry_run(dry_run_data, owner_id)


async def execute_dry_run(
    base_target: str,
    is_sandbox: bool,
    steps: Sequence[JourneyStepModel | dict[str, Any]],
    *,
    owner_id: str = "default_test_user",
    guard_id: str | None = None,
    guard_expires_at: float = math.inf,
    timeout_sec: float = 5.0,
) -> dict[str, Any]:
    """Execute one deterministic 1-VU journey dry-run without logging or persisting secrets."""
    validated = validate_journey_steps(steps)
    compiled = [compile_journey_step(s, index=idx) for idx, s in enumerate(validated, start=1)]
    started = time.monotonic()
    control = DryRunControl(owner_id=owner_id, guard_id=guard_id, guard_expires_at=guard_expires_at)
    register_dry_run(control)

    results: list[dict[str, Any]] = []
    extracted_vars: dict[str, str] = {}
    all_passed = True
    base = urlsplit(base_target)
    normalized_base = f"{base.scheme}://{base.netloc}/"

    try:
        remaining_guard = max(0.0, guard_expires_at - time.time()) if math.isfinite(guard_expires_at) else 30.0
        async with asyncio.timeout(min(30.0, remaining_guard)) as timer:
            control.timer = timer
            async with AiohttpLoadClient(base_target, is_sandbox=is_sandbox, timeout=timeout_sec, connections=8) as client:
                for step in compiled:
                    if control.reason is not None:
                        all_passed = False
                        break
                    rel_path = render_journey_value(step.path, extracted_vars, vu_index=0).lstrip("/")
                    full_url = urljoin(normalized_base, rel_path)
                    req_headers = {
                        k: render_journey_value(v, extracted_vars, vu_index=0)
                        for k, v in step.headers.items()
                    }
                    req_body = (
                        render_journey_value(step.body, extracted_vars, vu_index=0)
                        if step.body is not None
                        else None
                    )
                    need_capture = bool(step.extract_json_key)
                    res = await client.execute_request(
                        step.method,
                        full_url,
                        headers=req_headers,
                        body=req_body,
                        capture=need_capture,
                    )
                    status_code = int(res["status_code"])
                    error = evaluate_journey_response(step, res, extracted_vars)
                    ok = not error

                    if not ok:
                        all_passed = False

                    results.append({
                        "step_id": step.step_id,
                        "name": step.name,
                        "method": step.method,
                        "path": step.path.split("?", 1)[0],
                        "status_code": status_code,
                        "expected_status": step.expected_status,
                        "ok": ok,
                        "latency_ms": float(res["latency_ms"]),
                        "bytes_discarded": int(res["bytes_discarded"]),
                        "extracted_key": step.extract_json_key,
                        "extracted_key_found": bool(step.extract_json_key) and ok,
                        "error": error,
                    })
                    if not ok:
                        break
    except TimeoutError:
        all_passed = False
        reason = control.reason or "dry_run_timeout"
        results.append({
            "step_id": "dry_run_control",
            "name": "Dry Run Control",
            "method": "SYSTEM",
            "path": "/",
            "status_code": 0,
            "expected_status": 200,
            "ok": False,
            "latency_ms": 0.0,
            "bytes_discarded": 0,
            "extracted_key": "",
            "extracted_key_found": False,
            "error": reason,
        })
    finally:
        control.done.set()
        active_dry_runs.discard(control)

    return {
        "passed": all_passed and len(results) == len(compiled),
        "aborted_reason": control.reason,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        "steps": results,
    }


def sandbox_default_journey_steps() -> list[dict[str, Any]]:
    """Return local_dev demo API journey steps hitting built-in /api/sandbox/* endpoints."""
    return [
        {
            "step_id": "sandbox_login",
            "name": "Sandbox Login",
            "method": "POST",
            "path": "/api/sandbox/login",
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"username": "demo_vu_{{vu_id}}", "nonce": "{{uuid}}"}),
            "expected_status": 200,
            "extract_json_key": "token",
        },
        {
            "step_id": "sandbox_items",
            "name": "Browse Catalog",
            "method": "GET",
            "path": "/api/sandbox/items?page={{random_int(1, 5)}}",
            "headers": {"Authorization": "Bearer {{token}}"},
            "body": None,
            "expected_status": 200,
            "extract_json_key": "",
        },
        {
            "step_id": "sandbox_checkout",
            "name": "Submit Checkout",
            "method": "POST",
            "path": "/api/sandbox/checkout",
            "headers": {"Authorization": "Bearer {{token}}", "Content-Type": "application/json"},
            "body": json.dumps({"item_id": "sku_{{random_int(100, 999)}}", "qty": 1}),
            "expected_status": 200,
            "extract_json_key": "",
        },
    ]
