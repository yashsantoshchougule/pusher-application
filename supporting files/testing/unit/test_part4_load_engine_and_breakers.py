"""Part 4 verification suite: multi-process load engine, traffic modes, journeys, circuit breakers, quotas, and WS security."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import queue as thread_queue
import socket
import sys
import threading
import time
from typing import Any
from unittest.mock import AsyncMock
import uuid

from aiohttp import web
from fastapi.testclient import TestClient
import pytest

from backend.core import circuit_breakers, load_engine, target_service
from backend.core.circuit_breakers import BreakerState, compute_min_conn_drops, evaluate_circuit_breakers
from backend.core.config import settings
from backend.core.crash_diagnosis import classify_error_code, compute_crash_diagnosis, histogram_percentile
from backend.core.database import get_sqlite_connection, init_local_sqlite_tables
from backend.core.dry_run_control import DryRunCapacityError, DryRunControl, active_dry_runs, register_dry_run
from backend.core.http_runner import AiohttpLoadClient, ERROR_PREVIEW_BYTES, is_cdn_cache_hit
from backend.core.journey_service import (
    JourneyStepModel,
    JourneyStore,
    execute_dry_run,
    merge_transient_step_inputs,
    render_journey_value,
    validate_journey_steps,
)
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.load_engine import LoadEngine, register_ws_watcher, unregister_ws_watcher
from backend.core.run_manager import HostCapacityExceededError, RunManager, TenantQuotaExceededError
from backend.core.target_policy import origin, parse_target
from backend.core.worker_process import _ProcessWorkerRunner, calculate_active_vus, worker_active_target
from backend.main import app


def _reset_sqlite(tmp_path, monkeypatch) -> None:
    db_file = tmp_path / "part4_test.db"
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(settings, "offline_dev", True)
    monkeypatch.setattr(settings, "database_path", db_file)
    monkeypatch.setattr(settings, "database_url", "")
    init_local_sqlite_tables()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@asynccontextmanager
async def _loopback_http_server() -> AsyncIterator[str]:
    """Spin up an in-process aiohttp test server covering OK, 10MB+ overflow, 403 WAF, 500, and CDN headers."""
    async def handle_ok(_req: web.Request) -> web.Response:
        return web.json_response({"ok": True, "token": "loop_tok_999"})

    async def handle_chunked(_req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200, headers={"Content-Type": "application/octet-stream"})
        await resp.prepare(_req)
        payload = b"A" * 8192
        for _ in range(12):  # 96 KB total
            await resp.write(payload)
        await resp.write_eof()
        return resp

    async def handle_too_large(req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200, headers={"Content-Type": "application/octet-stream"})
        await resp.prepare(req)
        chunk = b"X" * 65536
        # > 10 MB triggers abort threshold inside AiohttpLoadClient
        for _ in range(170):
            try:
                await resp.write(chunk)
            except Exception:
                break
        return resp

    async def handle_waf_403(_req: web.Request) -> web.Response:
        padding = "Z" * 3000
        return web.Response(
            status=403,
            text=f"<html>Cloudflare Attention Required | Ray ID: 12345 {padding}</html>",
            content_type="text/html",
        )

    async def handle_500(_req: web.Request) -> web.Response:
        return web.Response(status=500, text="upstream database exhausted")

    async def handle_waf_header(_req: web.Request) -> web.Response:
        return web.Response(status=403, headers={"cf-ray": "fixture"})

    async def handle_cdn(_req: web.Request) -> web.Response:
        return web.Response(
            status=200,
            text="cached body",
            headers={"CF-Cache-Status": "HIT", "X-Cache": "Hit from cloudfront", "Age": "120"},
        )

    async def handle_auth_item(req: web.Request) -> web.Response:
        if req.headers.get("Authorization") != "Bearer loop_tok_999":
            return web.Response(status=401, text="unauthorized")
        return web.json_response({"ok": True, "vu": req.query.get("vu", "0")})

    web_app = web.Application()
    web_app.router.add_get("/ok", handle_ok)
    web_app.router.add_get("/chunked", handle_chunked)
    web_app.router.add_get("/too-large", handle_too_large)
    web_app.router.add_get("/waf-403", handle_waf_403)
    web_app.router.add_get("/waf-header", handle_waf_header)
    web_app.router.add_get("/fail-500", handle_500)
    web_app.router.add_get("/cdn", handle_cdn)
    web_app.router.add_post("/login", handle_ok)
    web_app.router.add_get("/item", handle_auth_item)

    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def test_six_traffic_profiles_and_shard_distribution() -> None:
    assert calculate_active_vus("steady_crowd", 100, 30, 0) == 100
    assert calculate_active_vus("step_ramp", 100, 50, 1) == 20
    assert calculate_active_vus("step_ramp", 100, 50, 15) == 40
    assert calculate_active_vus("step_ramp", 100, 50, 45) == 100
    assert calculate_active_vus("spike_test", 100, 100, 10) == 25
    assert calculate_active_vus("spike_test", 100, 100, 50) == 100
    assert calculate_active_vus("spike_test", 100, 100, 85) == 25
    assert calculate_active_vus("stress_ladder", 100, 100, 0) == 10
    assert calculate_active_vus("stress_ladder", 100, 100, 100) == 100
    assert calculate_active_vus("soak_run", 100, 100, 50) == 80
    assert calculate_active_vus("capacity_rush", 200, 30, 1) == 20
    assert calculate_active_vus("capacity_rush", 200, 30, 30) == 200

    # Global allocation evenly split across 4 shards never exceeds target_vus
    shard_sum = sum(worker_active_target("steady_crowd", 103, 30, 5, wid, 4, 50) for wid in range(4))
    assert shard_sum == 103


def test_three_safety_circuit_breakers_and_high_vu_drop_tolerance() -> None:
    now = 1000.0
    # 1. The documented socket thresholds cap high-VU tolerance at 40 drops.
    assert compute_min_conn_drops(63) == 5
    assert compute_min_conn_drops(100) == 10
    assert compute_min_conn_drops(2500) == 40
    state = BreakerState()
    drops_below_threshold = [{"ts": now, "status_code": 0, "error_code": "conn_reset"} for _ in range(39)]
    v, _ = evaluate_circuit_breakers(
        state, drops_below_threshold, now=now, active_vus=2500, rolling_total=0, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=0.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v is None

    one_more_drop = [{"ts": now, "status_code": 0, "error_code": "conn_reset"}]
    v, reason = evaluate_circuit_breakers(
        state, one_more_drop, now=now, active_vus=2500, rolling_total=0, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=0.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v == "TRIPPED" and "Connection Drops" in (reason or "")

    # 2. Five consecutive 5xx trips; non-5xx resets streak
    state_5xx = BreakerState()
    samples_mix = [
        {"ts": now, "status_code": 500},
        {"ts": now, "status_code": 502},
        {"ts": now, "status_code": 200},  # resets consecutive streak
        {"ts": now, "status_code": 503},
        {"ts": now, "status_code": 500},
        {"ts": now, "status_code": 504},
        {"ts": now, "status_code": 500},
    ]
    v, _ = evaluate_circuit_breakers(
        state_5xx, samples_mix, now=now, active_vus=50, rolling_total=7, rolling_failed=6,
        rolling_timeouts=0, rolling_p95_ms=10.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v is None
    v, reason = evaluate_circuit_breakers(
        state_5xx, [{"ts": now, "status_code": 500}], now=now, active_vus=50, rolling_total=8, rolling_failed=7,
        rolling_timeouts=0, rolling_p95_ms=10.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v == "TRIPPED" and "5 Consecutive 5xx" in (reason or "")

    # 3. 3x 429 in 3s window + 403 WAF detection
    state_waf = BreakerState()
    v, _ = evaluate_circuit_breakers(
        state_waf,
        [{"ts": 10.0, "status_code": 429}, {"ts": 11.0, "status_code": 429}, {"ts": 14.5, "status_code": 429}],
        now=14.5, active_vus=20, rolling_total=3, rolling_failed=3,
        rolling_timeouts=0, rolling_p95_ms=10.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v is None  # first two 429s evicted after > 3s, only 14.5 remains
    v, reason = evaluate_circuit_breakers(
        state_waf,
        [{"ts": 15.0, "status_code": 429}, {"ts": 15.5, "status_code": 429}],
        now=15.5, active_vus=20, rolling_total=5, rolling_failed=5,
        rolling_timeouts=0, rolling_p95_ms=10.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v == "TRIPPED" and "429" in (reason or "")

    v, reason = evaluate_circuit_breakers(
        BreakerState(),
        [{"ts": now, "status_code": 403, "preview": "Cloudflare Ray ID blocked"}],
        now=now, active_vus=20, rolling_total=1, rolling_failed=1,
        rolling_timeouts=0, rolling_p95_ms=10.0, max_error_pct=5.0, p95_ceiling_ms=1500.0,
    )
    assert v == "TRIPPED" and "WAF" in (reason or "")

    # 4. Rolling ceilings capped at 25% error / 8000ms p95 + >30% timeout guard after >=20 samples
    v, reason = evaluate_circuit_breakers(
        BreakerState(), [], now=now, active_vus=50, rolling_total=25, rolling_failed=7,
        rolling_timeouts=0, rolling_p95_ms=500.0, max_error_pct=80.0, p95_ceiling_ms=20000.0,
    )
    assert v == "TRIPPED" and "25.0%" in (reason or "")

    v, reason = evaluate_circuit_breakers(
        BreakerState(), [], now=now, active_vus=50, rolling_total=25, rolling_failed=9,
        rolling_timeouts=9, rolling_p95_ms=400.0, max_error_pct=25.0, p95_ceiling_ms=15000.0,
    )
    assert v == "TRIPPED" and "Timeouts > 30%" in (reason or "")

    v_p95, reason_p95 = evaluate_circuit_breakers(
        BreakerState(), [], now=now, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 == "TRIPPED" and "8000ms" in (reason_p95 or "")


def test_engine_reports_cdn_floor_and_uses_ram_bound_worker_count(monkeypatch) -> None:
    monkeypatch.setattr("backend.core.load_engine.os.cpu_count", lambda: 8)
    monkeypatch.delenv("PUSHER_DISABLE_MULTIPROCESS", raising=False)
    engine = LoadEngine(
        owner_id="telemetry-test", target_url="https://example.invalid", target_vus=128,
        ram_limit_mb=250, use_multiprocess=True, worker_count=8,
    )
    assert not engine.use_multiprocess and engine.worker_count == 1
    for requests, hits, expected in [(19, 19, False), (20, 10, False), (21, 11, True)]:
        engine.total_requests, engine.cache_hit_count = requests, hits
        assert engine.snapshot()["cdn_cache_warning"] is expected
    engine._rolling.add_sample(ts=100, total=25, failed=0, timeouts=0, bucket_counts={})
    assert engine._rolling.current_stats(104)["total"] == 25
    assert engine._rolling.current_stats(106)["total"] == 0


def test_crash_diagnosis_and_histogram_percentile() -> None:
    buckets = {"b50": 90, "b250": 5, "b_over": 5}
    p95 = histogram_percentile(buckets, 95.0, overflow_latencies=[11000.0, 12000.0, 13000.0])
    assert p95 >= 250.0
    assert classify_error_code("", 429) == "http_429"
    assert classify_error_code("conn_reset", 0) == "conn_reset"

    diag = compute_crash_diagnosis({
        "verdict": "TRIPPED",
        "trip_reason": "TRIPPED (Server Overload: 5 Consecutive 5xx Responses)",
        "total_requests": 500,
        "status_5xx": 12,
        "error_pct": 2.4,
        "p95_ms": 420.0,
        "part_breakdown": [
            {"part_name": "Checkout", "failed": 12, "error_pct": 10.0, "p95_ms": 900.0, "first_err_sec": 4, "first_err_vus": 60}
        ],
    })
    assert diag["dominant_failure_mode"] == "server_5xx"
    assert diag["first_failure_second"] == 4
    assert diag["first_failure_vus"] == 60
    assert len(diag["failed_parts"]) == 1


@pytest.mark.asyncio
async def test_http_client_streaming_discard_10mb_abort_512b_preview_and_cdn() -> None:
    async with _loopback_http_server() as base_url:
        async with AiohttpLoadClient(base_url, is_sandbox=True, timeout=5.0, connections=16) as client:
            ok_chunk = await client.execute_request("GET", f"{base_url}/chunked", capture=False)
            assert ok_chunk["ok"] is True
            assert ok_chunk["bytes_discarded"] == 12 * 8192
            assert ok_chunk["captured_text"] == ""

            too_large = await client.execute_request("GET", f"{base_url}/too-large", capture=False)
            assert too_large["ok"] is False
            assert too_large["error_code"] == "response_too_large"

            waf = await client.execute_request("GET", f"{base_url}/waf-403", capture=False)
            assert waf["status_code"] == 403
            assert len(waf["preview"]) <= ERROR_PREVIEW_BYTES
            assert "Cloudflare" in waf["preview"]
            header_only = await client.execute_request("GET", f"{base_url}/waf-header")
            assert header_only["error_code"] == "http_403_waf"
            assert not header_only["preview"]

            cdn = await client.execute_request("GET", f"{base_url}/cdn", capture=True)
            assert cdn["cache_hit"] is True
            assert is_cdn_cache_hit({"CF-Cache-Status": "MISS"}) is False


@pytest.mark.asyncio
async def test_sandbox_transport_rejects_out_of_scope_targets_before_dispatch(monkeypatch) -> None:
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(settings, "port", 17820)
    base = "http://127.0.0.1:17820"
    async with AiohttpLoadClient(f"{base}/api/sandbox/target", is_sandbox=True) as client:
        def unexpected_dispatch(*_args, **_kwargs):
            pytest.fail("Out-of-scope request reached the HTTP client")

        monkeypatch.setattr(client._session, "request", unexpected_dispatch)
        for url in (f"{base}/unlisted-fixture", "http://127.0.0.1:17821/api/sandbox/target"):
            result = await client.execute_request("GET", url)
            assert result["error_code"] == "ssrf_blocked"


def test_api_body_limits_and_validation_redaction(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "offline_dev", True)
    monkeypatch.setattr("backend.main.MAX_API_BODY_BYTES", 8192)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        invalid = client.post("/api/journey/save", json={"steps": [{"name": "Step", "body": "private-fixture" * 340}]})
        assert invalid.status_code == 422
        assert "private-fixture" not in invalid.text
        oversized = client.post("/api/journey/save", content=b" " * 9000)
        assert oversized.status_code == 413
        streamed = client.post(
            "/api/journey/save", content=iter([b" " * 4500, b" " * 4500]),
            headers={"Content-Type": "application/json"},
        )
        assert streamed.status_code == 413


def test_dry_run_admission_bounds_owner_and_host() -> None:
    controls = [DryRunControl(owner_id=f"admission-test-{index}") for index in range(8)]
    try:
        register_dry_run(controls[0])
        with pytest.raises(DryRunCapacityError):
            register_dry_run(DryRunControl(owner_id=controls[0].owner_id))
        for control in controls[1:]:
            register_dry_run(control)
        with pytest.raises(DryRunCapacityError):
            register_dry_run(DryRunControl(owner_id="admission-test-other"))
    finally:
        for control in controls:
            active_dry_runs.discard(control)


@pytest.mark.asyncio
async def test_journey_templates_secret_scrubbing_and_dry_run_control(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)

    # Built-in dynamic tokens {{uuid}} and {{random_int(min, max)}} + {{vu_id}}
    u1 = render_journey_value("/orders/{{uuid}}/vu/{{vu_id}}/n/{{random_int(10, 20)}}", {"x": "1"}, vu_index=7)
    u2 = render_journey_value("/orders/{{uuid}}/vu/{{vu_id}}/n/{{random_int(10, 20)}}", {"x": "1"}, vu_index=7)
    assert u1 != u2  # fresh UUID each invocation
    parts = u1.split("/")
    uuid.UUID(parts[2])
    assert parts[4] == "7"
    assert 10 <= int(parts[6]) <= 20

    # Secret hygiene: raw Authorization & password body MUST NOT persist in DB
    store = JourneyStore()
    saved = await store.async_save_journey(
        True,
        [
            {
                "name": "Auth Step",
                "method": "POST",
                "path": "/login?secret_q=1",
                "headers": {"Authorization": "Bearer TOP_SECRET_JWT", "Content-Type": "application/json"},
                "body": '{"password":"secret_password"}',
                "expected_status": 200,
                "extract_json_key": "token",
            }
        ],
        "operator_a",
    )
    assert saved["steps"][0]["body"] is None
    assert "Authorization" in saved["steps"][0]["required_headers"]
    assert saved["steps"][0]["requires_body"] is True
    assert saved["steps"][0]["requires_query"] is True
    with pytest.raises(ValueError, match="transient inputs"):
        merge_transient_step_inputs(saved["steps"])

    # Real dry-run chaining login -> item with token extraction
    async with _loopback_http_server() as base_url:
        res = await execute_dry_run(
            base_url,
            True,
            [
                {"name": "Login", "method": "POST", "path": "/login", "expected_status": 200, "extract_json_key": "token"},
                {"name": "Item", "method": "GET", "path": "/item?vu={{vu_id}}", "headers": {"Authorization": "Bearer {{token}}"}, "expected_status": 200},
            ],
            owner_id="operator_a",
            guard_id="PG-DRY",
        )
        assert res["passed"] is True
        assert res["steps"][0]["extracted_key_found"] is True
        assert res["steps"][1]["status_code"] == 200
        missing = await execute_dry_run(
            base_url + "/ignored/base", True,
            [{"name": "Missing key", "path": "/ok", "extract_json_key": "missing"}],
            owner_id="operator_a",
        )
        assert missing["steps"][0]["error"] == "extraction_failed"
        assert not missing["passed"]
        negative = await execute_dry_run(
            base_url, True, [{"name": "Expected missing route", "path": "/missing", "expected_status": 404}],
            owner_id="operator_a",
        )
        assert negative["passed"]


@pytest.mark.asyncio
async def test_interrupted_journey_does_not_count_as_complete() -> None:
    stop = asyncio.Event()
    runner = _ProcessWorkerRunner(
        {
            "target_url": "https://example.invalid",
            "use_journey": True,
            "journey_steps": [{"name": "First", "path": "/one"}, {"name": "Second", "path": "/two"}],
        },
        thread_queue.Queue(),
        stop,
    )

    class InterruptedClient:
        async def execute_request(self, *_args, **_kwargs):
            stop.set()
            return {"status_code": 200}

    await runner._vu_journey_worker(InterruptedClient(), 0)
    assert runner._d_total == 1
    assert runner._d_successful_journeys == 0


@pytest.mark.asyncio
async def test_run_manager_dual_vu_ram_quotas_per_tenant_caps_and_guard_hook(monkeypatch) -> None:
    rm = RunManager()

    # Case A: Constrain host RAM so 2nd run breaches RAM even though VUs would fit
    monkeypatch.setattr(
        "backend.core.run_manager.host_ram_snapshot",
        lambda: {"max_safe_ram_mb": 300, "max_worker_vus": 10_000, "per_tenant_max_ram_mb": 300, "per_tenant_max_vus": 1000},
    )
    e1 = LoadEngine(owner_id="u1", target_url="http://127.0.0.1:8000/api/sandbox/target", is_sandbox=True, target_vus=10, ram_limit_mb=200, duration_sec=5, enforce_disconnect_guard=False)
    monkeypatch.setattr(e1, "start", lambda: None)
    e1.status = "RUNNING"
    await rm.reserve_and_start("u1", e1, target_vus=10, ram_limit_mb=200)

    e2 = LoadEngine(owner_id="u2", target_url="http://127.0.0.1:8000/api/sandbox/target", is_sandbox=True, target_vus=10, ram_limit_mb=150, duration_sec=5, enforce_disconnect_guard=False)
    with pytest.raises(HostCapacityExceededError):
        await rm.reserve_and_start("u2", e2, target_vus=10, ram_limit_mb=150)

    # Case B: Constrain worker VUs so 2nd run breaches VUs even though RAM would fit
    monkeypatch.setattr(
        "backend.core.run_manager.host_ram_snapshot",
        lambda: {"max_safe_ram_mb": 4096, "max_worker_vus": 100, "per_tenant_max_ram_mb": 4096, "per_tenant_max_vus": 100},
    )
    e3 = LoadEngine(owner_id="u3", target_url="http://127.0.0.1:8000/api/sandbox/target", is_sandbox=True, target_vus=95, ram_limit_mb=100, duration_sec=5, enforce_disconnect_guard=False)
    with pytest.raises(HostCapacityExceededError):
        await rm.reserve_and_start("u3", e3, target_vus=95, ram_limit_mb=100)

    # Guard stop hook halts matching guard_id run immediately
    e1.guard_id = "PG-REVOKED-1"
    stopped_called: list[str] = []

    async def _fake_stop(reason: str = ""):
        stopped_called.append(reason)
        e1.status = "COMPLETED"
        return {"stopped": True}

    monkeypatch.setattr(e1, "emergency_stop", _fake_stop)
    await rm.stop_owner_guard_runs("u1", "PG-OTHER")
    assert stopped_called == []
    await rm.stop_owner_guard_runs("u1", "PG-REVOKED-1")
    assert len(stopped_called) == 1

    # Production per-tenant cap violation raises TenantQuotaExceededError (422)
    monkeypatch.setattr(settings, "pusher_mode", "production")
    monkeypatch.setattr(settings, "per_tenant_max_ram_mb", 120)
    with pytest.raises(TenantQuotaExceededError):
        await rm.reserve_and_start("u4", e3, target_vus=20, ram_limit_mb=200)
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")

    await rm.release_owner("u1", e1)


@pytest.mark.asyncio
async def test_stop_returns_before_persistence_and_reserves_owner(monkeypatch) -> None:
    manager = RunManager()
    release_db = asyncio.Event()

    class SlowRepository:
        async def save_run(self, *_args):
            await release_db.wait()

    monkeypatch.setattr("backend.core.load_engine.get_postgres_repository", lambda: SlowRepository())
    engine = LoadEngine(owner_id="slow-save", target_url="https://example.invalid", target_vus=1, ram_limit_mb=100)
    monkeypatch.setattr(engine, "start", lambda: setattr(engine, "status", "RUNNING"))
    await manager.reserve_and_start("slow-save", engine, target_vus=1, ram_limit_mb=100)
    try:
        result = await manager.stop_owner_run("slow-save")
        assert result["stopped"]
        assert result["elapsed_ms"] < 200
        assert manager.get_owner_run("slow-save") is engine
        replacement = LoadEngine(owner_id="slow-save", target_url="https://example.invalid", target_vus=1, ram_limit_mb=100)
        with pytest.raises(HostCapacityExceededError):
            await manager.reserve_and_start("slow-save", replacement, target_vus=1, ram_limit_mb=100)
    finally:
        release_db.set()
        await engine.wait_until_done()
    assert manager.get_owner_run("slow-save") is None
    assert manager.recent_telemetry("slow-save")["run_id"] == engine.run_id
    assert manager.recent_telemetry("another-owner") is None


@pytest.mark.asyncio
async def test_live_load_engine_5xx_trip_emergency_stop_and_disconnect_guard(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)

    async with _loopback_http_server() as base_url:
        # 1. Live 5xx endpoint trips server overload breaker automatically
        engine_trip = LoadEngine(
            owner_id="breaker_user",
            target_url=f"{base_url}/fail-500",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=4,
            duration_sec=10,
            ram_limit_mb=100,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        engine_trip.start()
        await asyncio.wait_for(engine_trip.wait_until_done(), timeout=5.0)
        assert engine_trip.verdict == "TRIPPED"
        assert "5xx" in (engine_trip.status_label or "")

        # Verify persisted run row exists cleanly in SQLite
        conn = get_sqlite_connection()
        try:
            row = conn.execute("SELECT verdict, status_5xx FROM test_runs WHERE run_id = ?", (engine_trip.run_id,)).fetchone()
            assert row is not None
            assert row["verdict"] == "TRIPPED"
            assert int(row["status_5xx"]) >= 5
        finally:
            conn.close()

        # 2. Emergency stop completes in < 200 ms + DLQ fallback tested when persistence raises
        monkeypatch.setattr("backend.core.load_engine.db_save_run", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("db offline")))
        engine_stop = LoadEngine(
            owner_id="stop_user",
            target_url=f"{base_url}/ok",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=6,
            duration_sec=20,
            ram_limit_mb=100,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        engine_stop.start()
        await asyncio.sleep(0.15)
        stop_res = await engine_stop.emergency_stop()
        assert stop_res["stopped"] is True
        assert stop_res["elapsed_ms"] < 200.0
        await engine_stop.wait_until_done()

        conn = get_sqlite_connection()
        try:
            dlq_row = conn.execute("SELECT entity_id, error_message FROM failed_persistence_dlq WHERE entity_id = ?", (engine_stop.run_id,)).fetchone()
            assert dlq_row is not None
            assert dlq_row["error_message"] == "RuntimeError"
        finally:
            conn.close()

        # 3. Headless execution remains active. Once watched, HTTP polls renew its grace period.
        engine_disc = LoadEngine(
            owner_id="disc_user",
            target_url=f"{base_url}/ok",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=2,
            duration_sec=10,
            ram_limit_mb=100,
            use_multiprocess=False,
            disconnect_grace_sec=0.15,
            enforce_disconnect_guard=True,
        )
        engine_disc.start()
        await asyncio.sleep(0.20)
        assert engine_disc.status == "RUNNING"
        watcher = asyncio.Queue()
        register_ws_watcher("disc_user", watcher)
        try:
            engine_disc.note_client_attached()
        finally:
            unregister_ws_watcher("disc_user", watcher)
        for _ in range(3):
            await asyncio.sleep(0.06)
            engine_disc.note_client_contact()
        assert engine_disc.status == "RUNNING"
        await asyncio.wait_for(engine_disc.wait_until_done(), timeout=3.0)
        assert engine_disc.verdict == "STOPPED"
        assert "disconnected" in (engine_disc.status_label or "").lower()


@pytest.mark.asyncio
async def test_spawned_workers_stop_and_reap_on_loopback(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    monkeypatch.delenv("PUSHER_DISABLE_MULTIPROCESS", raising=False)
    monkeypatch.setattr("backend.core.load_engine.os.cpu_count", lambda: 2)

    async with _loopback_http_server() as base_url:
        engine = LoadEngine(
            owner_id="spawned-fixture", target_url=f"{base_url}/ok", is_sandbox=True,
            traffic_mode="steady_crowd", target_vus=2, ram_limit_mb=500,
            duration_sec=10, use_multiprocess=True, worker_count=2,
        )
        engine.start()
        try:
            assert engine.use_multiprocess and len(engine._processes) == 2
            async with asyncio.timeout(5):
                while engine.total_requests == 0:
                    await asyncio.sleep(0.05)
            result = await engine.emergency_stop()
            assert result["stopped"]
        finally:
            await engine.emergency_stop()
            await asyncio.wait_for(engine.wait_until_done(), timeout=5)
        assert not engine._processes
        assert engine.status == "COMPLETED"


@pytest.mark.asyncio
async def test_worker_loop_lag_pause_and_starvation_abort(monkeypatch) -> None:
    async with _loopback_http_server() as base_url:
        dq: thread_queue.Queue[dict[str, Any]] = thread_queue.Queue()
        stop_ev = asyncio.Event()
        runner = _ProcessWorkerRunner(
            {
                "worker_id": 0,
                "worker_count": 1,
                "worker_vu_cap": 2,
                "target_vus": 2,
                "duration_sec": 30,
                "traffic_mode": "steady_crowd",
                "target_url": f"{base_url}/ok",
                "is_sandbox": True,
            },
            dq,
            stop_ev,
        )

        # Simulate elapsed perf_counter jumping > 600ms lag per loop tick to verify >=150ms pause + >=5s abort
        fake_perf = [100.0]
        real_wait_for = asyncio.wait_for

        def _fake_perf_counter() -> float:
            val = fake_perf[0]
            fake_perf[0] += 0.90  # 0.90s jump over a 0.25s wait -> ~650ms simulated lag
            return val

        async def _fast_wait_for(awaitable, timeout):
            if timeout is not None and timeout > 1.0:
                return await real_wait_for(awaitable, timeout=timeout)
            awaitable.close()
            await asyncio.sleep(0.005)
            raise TimeoutError()

        monkeypatch.setattr("backend.core.worker_process.time.perf_counter", _fake_perf_counter)
        monkeypatch.setattr("backend.core.worker_process.asyncio.wait_for", _fast_wait_for)
        await real_wait_for(runner.run(), timeout=3.0)
        assert runner.scaling_paused is True
        assert runner.trip_reason == "STOPPED (Host event-loop starvation)"


def test_router_sandbox_production_lock_and_ws_origin_jwt_expiry(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    monkeypatch.setattr("backend.api.auth_deps.operator_deletion", AsyncMock(return_value=None))
    monkeypatch.setattr("backend.api.load_router.operator_deletion", AsyncMock(return_value=None))

    with TestClient(app) as client:
        # Production mode locks all /api/sandbox/* and /api/journey/sandbox-defaults to 404
        monkeypatch.setattr(settings, "pusher_mode", "production")
        monkeypatch.setattr(settings, "offline_dev", False)

        # Override JWT verifier cleanly for operator auth check
        async def _fake_verify(token: str) -> AuthenticatedUser:
            if token == "expired_tok":
                return AuthenticatedUser(user_id="u_ws", email="ws@example.com", email_confirmed=True, claims={"exp": str(int(time.time()) - 10)})
            return AuthenticatedUser(user_id="u_ws", email="ws@example.com", email_confirmed=True, claims={"exp": time.time() + 120})

        monkeypatch.setattr("backend.api.auth_deps.jwks_verifier.verify_token", _fake_verify)
        headers = {"Authorization": "Bearer valid_tok"}

        assert client.get("/api/sandbox/target").status_code == 404
        assert client.post("/api/sandbox/login").status_code == 404
        assert client.get("/api/sandbox/items").status_code == 404
        assert client.post("/api/sandbox/checkout").status_code == 404
        assert client.post("/api/journey/sandbox-defaults", headers=headers).status_code == 404
        assert client.post("/api/load/simulate-spike", headers=headers).status_code == 404
        assert client.post("/api/load/start", json={"is_sandbox": True}, headers=headers).status_code == 404

        # Cross-origin WebSocket connection MUST be rejected
        with pytest.raises(Exception):
            with client.websocket_connect("/api/load/ws", subprotocols=["bearer", "valid_tok"], headers={"Origin": "https://evil.example"}):
                pass

        # Expired JWT over valid Origin MUST be rejected
        with pytest.raises(Exception):
            with client.websocket_connect("/api/load/ws", subprotocols=["bearer", "expired_tok"], headers={"Origin": settings.allowed_origins[0]}):
                pass

        with pytest.raises(Exception):
            with client.websocket_connect("/api/load/ws?token=valid_tok", headers={"Origin": settings.allowed_origins[0]}):
                pass

        # Valid Origin + short-lived valid JWT connects cleanly and receives initial idle frame
        with client.websocket_connect("/api/load/ws", subprotocols=["bearer", "valid_tok"], headers={"Origin": settings.allowed_origins[0]}) as ws:
            assert ws.accepted_subprotocol == "bearer"
            msg = ws.receive_json()
            assert msg["status"] in {"IDLE", "RUNNING", "COMPLETED"}

        # Test HTTP traffic config + sandbox journey/load lifecycle in local_dev
        monkeypatch.setattr(settings, "pusher_mode", "local_dev")
        monkeypatch.setattr(settings, "offline_dev", False)
        cfg_save = client.post(
            "/api/traffic/config",
            headers=headers,
            json={"mode": "capacity_rush", "ram_limit_mb": 200, "virtual_users": 50, "duration_sec": 10},
        )
        assert cfg_save.status_code == 200
        assert cfg_save.json()["effective_p95_ceiling_ms"] == 1500.0
        assert cfg_save.json()["ram_vu_cap"] == 750

        sbx_ver = client.post(
            "/api/target/verify",
            headers=headers,
            json={"target_url": f"http://127.0.0.1:{settings.port}/api/sandbox/target", "is_sandbox": True},
        )
        assert sbx_ver.status_code == 200
        sbx_defaults = client.post("/api/journey/sandbox-defaults", headers=headers)
        assert sbx_defaults.status_code == 200
        assert len(sbx_defaults.json()["steps"]) == 3
        assert sbx_defaults.json()["steps"][0]["body"]
        assert "?" in sbx_defaults.json()["steps"][1]["path"]
        persisted = client.get("/api/journey", headers=headers).json()["steps"]
        assert persisted[0]["body"] is None and "?" not in persisted[1]["path"]
