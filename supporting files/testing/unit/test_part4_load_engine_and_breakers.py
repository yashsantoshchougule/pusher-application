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
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
import uuid

from aiohttp import web
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.core import circuit_breakers, load_engine, target_service
from backend.core.circuit_breakers import BreakerState, compute_min_conn_drops, evaluate_circuit_breakers
from backend.core.config import settings
from backend.core.crash_diagnosis import bucket_for_latency, classify_error_code, coarse_latency_distribution, compute_crash_diagnosis, histogram_percentile
from backend.core.database import db_get_run, db_list_dlq, db_save_run, get_sqlite_connection, init_local_sqlite_tables
from backend.core.dry_run_control import DryRunCapacityError, DryRunControl, active_dry_runs, register_dry_run
from backend.core.http_runner import AiohttpLoadClient, ERROR_PREVIEW_BYTES, extract_same_origin_assets, is_cdn_cache_hit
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
from backend.core.worker_process import (
    MAX_BREAKER_SAMPLES_PER_FLUSH,
    _ProcessWorkerRunner,
    calculate_active_vus,
    worker_active_target,
)
from backend.main import app


def _reset_sqlite(tmp_path, monkeypatch) -> None:
    db_file = tmp_path / "part4_test.db"
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(settings, "offline_dev", True)
    monkeypatch.setattr(settings, "database_path", db_file)
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_publishable_key", "")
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


@pytest.mark.asyncio
@pytest.mark.parametrize("database_failed", [False, True])
async def test_committed_guard_revocations_cancel_running_work(database_failed):
    manager = RunManager()
    revoked = SimpleNamespace(owner_id="one", guard_id="pg-one", status="RUNNING", is_sandbox=False, emergency_stop=AsyncMock())
    healthy = SimpleNamespace(owner_id="two", guard_id="pg-two", status="RUNNING", is_sandbox=False, emergency_stop=AsyncMock())
    manager._runs.update(one=revoked, two=healthy)
    dry = DryRunControl(owner_id="one", guard_id="pg-one")
    register_dry_run(dry)
    lookup = AsyncMock(return_value={"pg-one"}, side_effect=TimeoutError if database_failed else None)
    try:
        await manager.reconcile_guard_revocations(SimpleNamespace(burned_guard_ids=lookup))
    finally:
        active_dry_runs.discard(dry)
    lookup.assert_awaited_once_with({"pg-one", "pg-two"})
    revoked.emergency_stop.assert_awaited_once()
    if database_failed:
        healthy.emergency_stop.assert_awaited_once()
        assert dry.reason == "guard_verification_unavailable"
    else:
        healthy.emergency_stop.assert_not_awaited()
        assert dry.reason == "guard_revoked"


@pytest.mark.asyncio
async def test_expired_coordination_lease_prevents_any_worker_dispatch():
    runner = _ProcessWorkerRunner(
        {"target_url": "https://example.invalid", "lease_deadline": SimpleNamespace(value=time.monotonic() - 1)},
        thread_queue.Queue(),
        asyncio.Event(),
    )
    runner._active_vu_limit = 1
    client = SimpleNamespace(execute_request=AsyncMock())
    await runner._vu_worker(client, 0)
    client.execute_request.assert_not_awaited()
    assert runner.trip_reason == "TRIPPED (Run coordination lease expired)"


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
    assert calculate_active_vus("capacity_rush", 200, 30, 3) == 200
    assert calculate_active_vus("capacity_rush", 300, 30, 2) == 30
    assert calculate_active_vus("capacity_rush", 300, 30, 3.1) == 300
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

    # Rolling p95 must stay elevated continuously for P95_SUSTAINED_BREACH_SEC before tripping
    p95_state = BreakerState()
    v_p95, _ = evaluate_circuit_breakers(
        p95_state, [], now=100.0, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 is None and p95_state.p95_breach_since == 100.0
    v_p95, _ = evaluate_circuit_breakers(
        p95_state, [], now=102.0, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 is None
    # Recovering below ceiling clears the sustained breach timer
    v_p95, _ = evaluate_circuit_breakers(
        p95_state, [], now=102.5, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 is None and p95_state.p95_breach_since is None
    # Re-crossing starts a fresh timer and trips once sustained past P95_SUSTAINED_BREACH_SEC
    evaluate_circuit_breakers(
        p95_state, [], now=110.0, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    v_p95, _ = evaluate_circuit_breakers(
        p95_state, [], now=112.5, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 is None
    v_p95, reason_p95 = evaluate_circuit_breakers(
        p95_state, [], now=113.1, active_vus=50, rolling_total=25, rolling_failed=0,
        rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=20000.0,
    )
    assert v_p95 == "TRIPPED" and "8000ms" in (reason_p95 or "") and "3.1s" in (reason_p95 or "")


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


def test_live_journey_snapshot_keeps_the_latest_http_observation() -> None:
    engine = LoadEngine(owner_id="step-fixture", target_url="https://example.invalid", target_vus=1,
                        use_journey=True, journey_steps=[{"name": "First", "path": "/one?private=fixture"}])
    for status, observed in [(204, 50.0), (200, 40.0), (0, 0.0)]:
        engine._consume_delta({"type": "delta", "total": 1, "failed": int(not status),
                               "step_deltas": {0: [1, int(not status), 12, 12, 12, status, observed]}})
    assert engine.snapshot()["step_metrics"] == [{
        "step_order": 1, "name": "First", "method": "GET", "path": "/one", "total": 3,
        "failed": 1, "avg_ms": 12.0, "min_ms": 12, "max_ms": 12, "last_status": 204,
    }]


def test_crash_diagnosis_and_histogram_percentile() -> None:
    precise = {bucket_for_latency(3.1): 97, bucket_for_latency(70.0): 3}
    assert histogram_percentile(precise, 95.0) == 3.0
    assert histogram_percentile(precise, 99.0) == 70.0
    # Negative overflow remainder rank must clamp to index 0 (never wrap to samples[-1])
    assert histogram_percentile({10: 9, "b_over": 1}, 95.0, overflow_latencies=[10500.0, 14500.0, 19900.0]) == 10500.0
    assert coarse_latency_distribution(precise)["b50"] == 97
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
async def test_run_manager_dual_vu_ram_quotas_per_tenant_caps_and_guard_hook(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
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
async def test_stop_returns_before_persistence_and_reserves_owner(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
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


def test_load_start_api_blocks_sixth_start(tmp_path, monkeypatch):
    _reset_sqlite(tmp_path, monkeypatch)
    owner = "offline:operator"
    manager = RunManager()
    monkeypatch.setattr("backend.api.load_router.run_manager", manager)
    monkeypatch.setattr("backend.api.auth_deps.offline_connection", lambda _request: True)
    dest = httpx.URL("http://127.0.0.1:8000/api/sandbox/target")
    guard = SimpleNamespace(guard_id="PG-api-fixture", expires_at=time.time() + 600, project_name="Fixture", requires_target_query=False)
    monkeypatch.setattr("backend.api.load_router.async_verified_destination", AsyncMock(return_value=(dest, guard)))
    monkeypatch.setattr(LoadEngine, "start", lambda engine: setattr(engine, "status", "RUNNING"))

    body = {"virtual_users": 1, "ram_limit_mb": 100, "is_sandbox": True}
    with TestClient(app) as client:
        assert client.post("/api/load/start", json={**body, "guard_id": "wrong"}).status_code == 403
        for _ in range(5):
            reply = client.post("/api/load/start", json=body)
            assert reply.status_code == 200, reply.json()
            assert client.post("/api/load/start", json=body).status_code == 409
            engine = manager.get_owner_run(owner)
            client.portal.call(manager.release_owner, owner, engine)

        denied = client.post("/api/load/start", json=body)
        assert denied.status_code == 429
        assert denied.json()["code"] == "load_test_quota_exceeded"
        assert int(denied.headers["Retry-After"]) > 0
        assert denied.json()["retry_at"] > time.time()
        assert manager.get_owner_run(owner) is None


@pytest.mark.asyncio
async def test_guard_revoked_while_quota_is_recorded_does_not_start_workers(monkeypatch):
    manager = RunManager()
    engine = LoadEngine(owner_id="quota-race", guard_id="quota-race-guard",
                        target_url="https://example.invalid", target_vus=1, ram_limit_mb=100)

    async def admit(*_args):
        await manager.stop_owner_guard_runs(engine.owner_id, engine.guard_id)
        return True

    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr("backend.core.run_manager.get_postgres_repository", lambda: None)
    monkeypatch.setattr("backend.core.run_manager.run_db_write", admit)
    with pytest.raises(HostCapacityExceededError, match="Guard is no longer available"):
        await manager.reserve_and_start(engine.owner_id, engine, target_vus=1, ram_limit_mb=100)
    assert engine.status == "IDLE"
    assert manager.get_owner_run(engine.owner_id) is None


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


def test_worker_record_result_preserves_failures_and_5xx_reset_past_flush_cap() -> None:
    runner = _ProcessWorkerRunner(
        {"target_url": "https://example.invalid"},
        thread_queue.Queue(),
        threading.Event(),
    )
    for _ in range(MAX_BREAKER_SAMPLES_PER_FLUSH):
        runner._record_result(
            {"status_code": 200, "latency_ms": 5.0, "error_code": "", "ok": True},
            method="GET",
            path="/",
            part_name="GET /",
        )

    runner._record_result(
        {"status_code": 0, "latency_ms": 5.0, "error_code": "conn_reset", "ok": False},
        method="GET",
        path="/",
        part_name="GET /",
    )
    for _ in range(2):
        runner._record_result(
            {"status_code": 500, "latency_ms": 5.0, "error_code": "http_5xx", "ok": False},
            method="GET",
            path="/",
            part_name="GET /",
        )
    # 200 OK immediately after 500s must still be retained so consecutive_5xx resets accurately.
    runner._record_result(
        {"status_code": 200, "latency_ms": 5.0, "error_code": "", "ok": True},
        method="GET",
        path="/",
        part_name="GET /",
    )
    runner._record_result(
        {"status_code": 429, "latency_ms": 5.0, "error_code": "http_429", "ok": False},
        method="GET",
        path="/",
        part_name="GET /",
    )

    samples = runner._d_breaker_samples
    assert len(samples) == MAX_BREAKER_SAMPLES_PER_FLUSH
    assert [s["status_code"] for s in samples[-5:]] == [0, 500, 500, 200, 429]
    assert samples[-5]["error_code"] == "conn_reset"

    state = BreakerState()
    verdict, _reason = evaluate_circuit_breakers(
        state,
        samples,
        now=time.time(),
        active_vus=100,
        rolling_total=MAX_BREAKER_SAMPLES_PER_FLUSH + 5,
        rolling_failed=4,
        rolling_timeouts=0,
        rolling_p95_ms=10.0,
        max_error_pct=5.0,
        p95_ceiling_ms=1500.0,
    )
    assert verdict is None
    assert state.consecutive_5xx == 0
    assert len(state.conn_drop_timestamps) == 1
    assert len(state.rate_429_timestamps) == 1


@pytest.mark.asyncio
async def test_finish_run_broadcasts_ws_telemetry_with_timeline(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    engine = LoadEngine(
        owner_id="ws-timeline-user",
        target_url="https://example.invalid",
        target_vus=1,
        duration_sec=2,
        use_multiprocess=False,
        enforce_disconnect_guard=False,
    )
    engine.status = "RUNNING"
    engine.start_time = time.time()
    engine._last_second_recorded = 0
    engine._consume_delta({
        "type": "delta",
        "total": 25,
        "failed": 5,
        "timeouts": 0,
        "status_4xx": 5,
        "buckets": {"lt_10": 25},
        "breaker_samples": [],
    })
    ws_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=8)
    register_ws_watcher("ws-timeline-user", ws_queue)
    try:
        await engine._finish_run()
        payload = ws_queue.get_nowait()
        assert payload["status"] == "COMPLETED"
        assert payload["error_pct"] == 20.0
        assert len(payload["timeline_points"]) >= 1
        assert payload["timeline_points"][0]["error_pct"] == 20.0
    finally:
        unregister_ws_watcher("ws-timeline-user", ws_queue)


@pytest.mark.asyncio
async def test_loopback_rolling_error_rate_threshold_trips_and_passes(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    counter = {"idx": 0}

    async def handle_mixed(_req: web.Request) -> web.Response:
        pos = counter["idx"] % 20
        counter["idx"] += 1
        # 3 out of every 20 responses (15.0%) fail with 404, isolating rolling error-rate behavior.
        if pos in {6, 13, 19}:
            return web.Response(status=404, text="not found")
        return web.json_response({"ok": True})

    web_app = web.Application()
    web_app.router.add_get("/mixed", handle_mixed)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    base_url = f"http://127.0.0.1:{port}/mixed"

    ws_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
    register_ws_watcher("error-rate-user", ws_queue)
    try:
        tripped = LoadEngine(
            owner_id="error-rate-user",
            target_url=base_url,
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=4,
            duration_sec=5,
            ram_limit_mb=200,
            max_error_pct=10.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        tripped.start()
        await asyncio.wait_for(tripped.wait_until_done(), timeout=4.0)

        assert tripped.verdict == "TRIPPED"
        assert "Error Rate" in (tripped.trip_reason or "")
        assert tripped.total_requests >= 20
        assert tripped.failed_requests >= 3

        messages = []
        while not ws_queue.empty():
            messages.append(ws_queue.get_nowait())
        completed_msgs = [m for m in messages if m.get("run_id") == tripped.run_id and m.get("status") == "COMPLETED"]
        assert completed_msgs and completed_msgs[-1]["timeline_points"]
        assert completed_msgs[-1]["error_pct"] > 10.0

        counter["idx"] = 0
        passed = LoadEngine(
            owner_id="error-rate-user",
            target_url=base_url,
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=2,
            duration_sec=1,
            ram_limit_mb=200,
            max_error_pct=20.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        passed.start()
        await asyncio.wait_for(passed.wait_until_done(), timeout=4.0)

        assert passed.verdict == "PASSED"
        assert passed.total_requests >= 20
        snap = passed.snapshot(include_timeline=True)
        assert 10.0 < snap["error_pct"] <= 20.0
        assert len(snap["timeline_points"]) >= 1
    finally:
        unregister_ws_watcher("error-rate-user", ws_queue)
        await runner.cleanup()


@pytest.mark.asyncio
async def test_loopback_transient_p95_spike_recovers_and_sustained_trips(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    state = {"idx": 0, "mode": "transient"}

    async def handle_latency(_req: web.Request) -> web.Response:
        pos = state["idx"]
        state["idx"] += 1
        if state["mode"] == "transient":
            # Brief spike above the 150ms ceiling before settling back to fast responses.
            if 20 <= pos < 24:
                await asyncio.sleep(0.22)
        else:
            await asyncio.sleep(0.22)
        return web.json_response({"ok": True})

    web_app = web.Application()
    web_app.router.add_get("/latency", handle_latency)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    base_url = f"http://127.0.0.1:{port}/latency"

    try:
        transient = LoadEngine(
            owner_id="latency-user",
            target_url=base_url,
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=4,
            duration_sec=2,
            ram_limit_mb=200,
            p95_ceiling_ms=150.0,
            request_timeout_sec=5.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        transient.start()
        async with asyncio.timeout(5.0):
            while transient.status != "COMPLETED":
                await asyncio.sleep(0.05)

        assert transient.verdict == "PASSED"
        assert transient.total_requests >= 24

        state["idx"] = 0
        state["mode"] = "sustained"
        sustained = LoadEngine(
            owner_id="latency-user",
            target_url=base_url,
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=8,
            duration_sec=8,
            ram_limit_mb=200,
            p95_ceiling_ms=150.0,
            request_timeout_sec=5.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        seen_elevated = False
        sustained.start()
        async with asyncio.timeout(7.5):
            while sustained.status != "COMPLETED":
                if sustained.snapshot()["p95_breach_sec"] > 0:
                    seen_elevated = True
                await asyncio.sleep(0.1)

        assert seen_elevated
        assert sustained.verdict == "TRIPPED"
        assert "Latency p95" in (sustained.trip_reason or "")
        assert sustained.snapshot()["p95_breach_sec"] == 0.0
    finally:
        await runner.cleanup()


def test_extract_same_origin_assets_enforces_origin_lock_and_limits() -> None:
    html_doc = """
    <html><head>
      <link rel="stylesheet" href="/plus-one/_next/static/app.css">
      <link rel="canonical" href="https://example.test/plus-one/other">
      <script src="/plus-one/_next/static/main.js"></script>
      <script src="https://evil.invalid/tracker.js"></script>
    </head><body>
      <img src="/_next/image?url=%2Fhero.webp&amp;w=640&amp;q=75">
      <img src="data:image/png;base64,AAA">
    </body></html>
    """
    assets = extract_same_origin_assets(
        html_doc,
        "https://example.test/plus-one/discover",
        ("https", "example.test", 443),
        allow_local=False,
    )
    assert assets == [
        "https://example.test/plus-one/_next/static/main.js",
        "https://example.test/plus-one/_next/static/app.css",
        "https://example.test/_next/image?url=%2Fhero.webp&w=640&q=75",
    ]


@pytest.mark.asyncio
async def test_browser_simulation_quota_and_loopback_asset_waterfall(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    from backend.core.database import db_get_run
    from backend.core.report_service import prepare_report
    from backend.core.system_limits import calculate_max_allowed_vus

    assert calculate_max_allowed_vus(500, browser_simulation=False) == 2250
    assert calculate_max_allowed_vus(500, browser_simulation=True) == 1285

    rm = RunManager()
    monkeypatch.setattr(
        "backend.core.run_manager.host_ram_snapshot",
        lambda: {"max_safe_ram_mb": 4096, "max_worker_vus": 7000, "per_tenant_max_ram_mb": 4096, "per_tenant_max_vus": 7000},
    )
    too_many = LoadEngine(
        owner_id="bw-quota",
        target_url="https://example.invalid",
        target_vus=1400,
        ram_limit_mb=500,
        browser_simulation=True,
        enforce_disconnect_guard=False,
    )
    with pytest.raises(TenantQuotaExceededError, match="1285"):
        await rm.reserve_and_start("bw-quota", too_many, target_vus=1400, ram_limit_mb=500)

    hits: dict[str, int] = {"html": 0, "css": 0, "js": 0, "img": 0, "cookies_seen": 0}

    async def handle_page(_req: web.Request) -> web.Response:
        hits["html"] += 1
        body = (
            "<html><head>"
            '<link rel="stylesheet" href="/static/site.css">'
            '<script src="/static/app.js"></script>'
            '<script src="https://cross-origin.invalid/ignored.js"></script>'
            '</head><body><img src="/img/hero?w=640&amp;q=75"></body></html>'
        )
        return web.Response(
            text=body,
            content_type="text/html",
            headers={"Set-Cookie": "vu_session=ok123; Path=/; HttpOnly"},
        )

    async def handle_asset(kind: str, req: web.Request) -> web.Response:
        hits[kind] += 1
        if "vu_session=ok123" in req.headers.get("Cookie", ""):
            hits["cookies_seen"] += 1
        return web.Response(body=b"A" * 4096, content_type="application/octet-stream")

    async def handle_css(req: web.Request) -> web.Response:
        return await handle_asset("css", req)

    async def handle_js(req: web.Request) -> web.Response:
        return await handle_asset("js", req)

    async def handle_img(req: web.Request) -> web.Response:
        return await handle_asset("img", req)

    web_app = web.Application()
    web_app.router.add_get("/app", handle_page)
    web_app.router.add_get("/static/site.css", handle_css)
    web_app.router.add_get("/static/app.js", handle_js)
    web_app.router.add_get("/img/hero", handle_img)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        engine = LoadEngine(
            owner_id="bw-loopback-user",
            target_url=f"http://127.0.0.1:{port}/app",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=2,
            duration_sec=1,
            ram_limit_mb=500,
            max_error_pct=5.0,
            browser_simulation=True,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        engine.start()
        async with asyncio.timeout(5.0):
            while engine.status != "COMPLETED" or not (engine.report_saved or engine.report_save_failed):
                await asyncio.sleep(0.05)

        assert engine.verdict == "PASSED"
        assert hits["html"] >= 2
        assert hits["css"] >= 2 and hits["js"] >= 2 and hits["img"] >= 2
        assert hits["cookies_seen"] >= 6
        snap = engine.snapshot()
        assert snap["browser_simulation"] is True
        row = db_get_run(engine.run_id, "bw-loopback-user")
        assert row is not None
        report = prepare_report(row)
        assert report["browser_simulation"] is True
        assert any(part["name"] == "Page Assets (CSS/JS/Media)" for part in report["failure_breakdown"])
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_p95_warn_only_marks_over_ceiling_without_tripping(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    from backend.core.database import db_get_run
    from backend.core.report_service import prepare_report

    warn_state = BreakerState()
    for ts in (100.0, 102.0, 104.5, 110.0):
        v, r = evaluate_circuit_breakers(
            warn_state, [], now=ts, active_vus=50, rolling_total=25, rolling_failed=0,
            rolling_timeouts=0, rolling_p95_ms=8500.0, max_error_pct=25.0, p95_ceiling_ms=5000.0,
            warn_on_p95=True,
        )
        assert v is None and r is None
    assert warn_state.p95_over_ceiling_ever is True

    async def handle_slow(_req: web.Request) -> web.Response:
        await asyncio.sleep(0.18)
        return web.json_response({"ok": True})

    web_app = web.Application()
    web_app.router.add_get("/slow", handle_slow)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        engine = LoadEngine(
            owner_id="p95-warn-user",
            target_url=f"http://127.0.0.1:{port}/slow",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=8,
            duration_sec=4,
            ram_limit_mb=200,
            p95_ceiling_ms=100.0,
            p95_warn_only=True,
            request_timeout_sec=5.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        engine.start()
        async with asyncio.timeout(7.0):
            while engine.status != "COMPLETED":
                await asyncio.sleep(0.05)

        assert engine.verdict == "PASSED"
        snap = engine.snapshot()
        assert snap["p95_warn_only"] is True
        assert snap["p95_sla_exceeded"] is True
        row = db_get_run(engine.run_id, "p95-warn-user")
        assert row is not None
        report = prepare_report(row)
        assert report["p95_warn_only"] is True and report["p95_sla_exceeded"] is True

        # Even if fewer than MIN_ROLLING_SAMPLES complete and final cumulative p95_ms falls under ceiling,
        # observing P95 over ceiling during live telemetry / 1s buckets latches p95_sla_exceeded persistently.
        transient = LoadEngine(
            owner_id="p95-transient-user",
            target_url=f"http://127.0.0.1:{port}/slow",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=4,
            duration_sec=4,
            ram_limit_mb=200,
            p95_ceiling_ms=100.0,
            p95_warn_only=True,
            request_timeout_sec=5.0,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        transient.status = "RUNNING"
        transient.start_time = time.time() - 1.0
        transient._consume_delta({
            "type": "delta",
            "worker_id": 0,
            "active_vus": 4,
            "total": 4,
            "failed": 0,
            "timeouts": 0,
            "latency_buckets": [(bucket_for_latency(240.0), 4)],
        })
        assert transient.snapshot()["p95_sla_exceeded"] is True
        transient._consume_delta({
            "type": "delta",
            "worker_id": 0,
            "active_vus": 4,
            "total": 100,
            "failed": 0,
            "timeouts": 0,
            "latency_buckets": [(bucket_for_latency(20.0), 100)],
        })
        await transient._finish_run()
        saved_transient = db_get_run(transient.run_id, "p95-transient-user")
        assert saved_transient is not None
        assert saved_transient["p95_ms"] <= 100.0
        assert saved_transient["p95_sla_exceeded"] in (1, True)
        assert prepare_report(saved_transient)["p95_sla_exceeded"] is True
    finally:
        await runner.cleanup()


def test_single_process_browser_simulation_uses_browser_vu_ram_weight() -> None:
    std_engine = LoadEngine(
        owner_id="ram-std",
        target_url="https://example.invalid",
        target_vus=40,
        ram_limit_mb=150,
        browser_simulation=False,
        use_multiprocess=False,
    )
    std_engine._consume_delta({"type": "delta", "worker_id": 0, "active_vus": 40, "total": 10, "failed": 0, "timeouts": 0})
    assert std_engine.snapshot()["ram_mb"] == 58.0  # 50 + 0.20 * 40

    browser_engine = LoadEngine(
        owner_id="ram-browser",
        target_url="https://example.invalid",
        target_vus=40,
        ram_limit_mb=150,
        browser_simulation=True,
        use_multiprocess=False,
    )
    browser_engine._consume_delta({"type": "delta", "worker_id": 0, "active_vus": 40, "total": 10, "failed": 0, "timeouts": 0})
    assert browser_engine.snapshot()["ram_mb"] == 64.0  # 50 + 0.35 * 40


@pytest.mark.asyncio
async def test_post_run_recent_telemetry_cache_preserves_timeline_for_recovery(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    monkeypatch.setattr("backend.api.auth_deps.operator_deletion", AsyncMock(return_value=None))
    monkeypatch.setattr("backend.api.load_router.operator_deletion", AsyncMock(return_value=None))

    from backend.api.load_router import run_manager

    owner = "supabase:timeline-owner"
    engine = LoadEngine(owner_id=owner, target_url="https://example.invalid", target_vus=2, ram_limit_mb=100)
    engine.status = "COMPLETED"
    engine.verdict = "PASSED"
    engine.timeline_points = [
        {"sec": 0, "active_vus": 2, "rps": 12, "p95_ms": 18.0, "error_pct": 0.0},
        {"sec": 1, "active_vus": 2, "rps": 14, "p95_ms": 21.0, "error_pct": 0.0},
    ]

    async with run_manager._lock:
        run_manager._runs[owner] = engine
        run_manager._reserved_vus[owner] = 2
        run_manager._reserved_ram_mb[owner] = 100
    await run_manager.release_owner(owner, engine)

    try:
        full_cached = run_manager.recent_telemetry(owner)
        assert full_cached is not None and len(full_cached["timeline_points"]) == 2
        compact_cached = run_manager.recent_telemetry(owner, include_timeline=False)
        assert compact_cached is not None and "timeline_points" not in compact_cached
        # Compact read must not mutate cached entry
        assert len(run_manager.recent_telemetry(owner, include_timeline=True)["timeline_points"]) == 2

        async def _fake_verify(_token: str) -> AuthenticatedUser:
            return AuthenticatedUser(user_id="timeline-owner", email="t@example.com", email_confirmed=True, claims={"exp": time.time() + 120})

        with TestClient(app) as client:
            monkeypatch.setattr("backend.api.auth_deps.jwks_verifier.verify_token", _fake_verify)
            headers = {"Authorization": "Bearer valid_tok"}
            with_tl = client.get("/api/load/status?include_timeline=true", headers=headers).json()["telemetry"]
            without_tl = client.get("/api/load/status", headers=headers).json()["telemetry"]
            assert len(with_tl["timeline_points"]) == 2
            assert "timeline_points" not in without_tl

            with client.websocket_connect("/api/load/ws", subprotocols=["bearer", "valid_tok"], headers={"Origin": settings.allowed_origins[0]}) as ws:
                frame = ws.receive_json()
                assert frame["run_id"] == engine.run_id
                assert len(frame["timeline_points"]) == 2
    finally:
        run_manager.forget_telemetry(owner)


@pytest.mark.asyncio
async def test_load_engine_dlq_strips_target_query_and_recovers_on_next_save(tmp_path, monkeypatch) -> None:
    _reset_sqlite(tmp_path, monkeypatch)
    real_save = db_save_run
    async with _loopback_http_server() as base_url:
        monkeypatch.setattr("backend.core.load_engine.db_save_run", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("transient db error")))
        failed_engine = LoadEngine(
            owner_id="dlq-query-owner",
            target_url=f"{base_url}/ok?token=dlq_secret_tok",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=2,
            duration_sec=1,
            ram_limit_mb=100,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        failed_engine.start()
        await asyncio.wait_for(failed_engine.wait_until_done(), timeout=5.0)
        assert failed_engine.report_save_failed is True

        pending = db_list_dlq("pending")
        assert len(pending) == 1
        assert pending[0]["entity_id"] == failed_engine.run_id
        assert "dlq_secret_tok" not in pending[0]["payload_json"]

        monkeypatch.setattr("backend.core.load_engine.db_save_run", real_save)
        ok_engine = LoadEngine(
            owner_id="dlq-query-owner",
            target_url=f"{base_url}/ok",
            is_sandbox=True,
            traffic_mode="steady_crowd",
            target_vus=2,
            duration_sec=1,
            ram_limit_mb=100,
            use_multiprocess=False,
            enforce_disconnect_guard=False,
        )
        ok_engine.start()
        await asyncio.wait_for(ok_engine.wait_until_done(), timeout=5.0)
        assert not db_list_dlq("pending")
        recovered = db_get_run(failed_engine.run_id, "dlq-query-owner")
        assert recovered is not None and "?" not in recovered["target_url"]


@pytest.mark.asyncio
async def test_worker_runner_wake_event_gating_and_micro_stagger() -> None:
    runner_small = _ProcessWorkerRunner(
        {"worker_id": 1, "worker_count": 2, "worker_vu_cap": 10, "target_vus": 20, "target_url": "https://example.invalid"},
        thread_queue.Queue(),
        asyncio.Event(),
    )
    assert runner_small._stagger_delay(5) == 0.0

    runner_mid = _ProcessWorkerRunner(
        {"worker_id": 1, "worker_count": 2, "worker_vu_cap": 64, "target_vus": 128, "target_url": "https://example.invalid"},
        thread_queue.Queue(),
        asyncio.Event(),
    )
    assert runner_mid._stagger_delay(3) == ((1 * 17 + 3) % 64) * 0.004

    runner_large = _ProcessWorkerRunner(
        {"worker_id": 2, "worker_count": 4, "worker_vu_cap": 250, "target_vus": 1000, "target_url": "https://example.invalid"},
        thread_queue.Queue(),
        asyncio.Event(),
    )
    assert runner_large._stagger_delay(80) == ((2 * 17 + 80) % 250) * 0.004

    stop_ev = asyncio.Event()
    runner = _ProcessWorkerRunner(
        {"worker_id": 0, "worker_count": 1, "worker_vu_cap": 2, "target_vus": 2, "target_url": "https://example.invalid"},
        thread_queue.Queue(),
        stop_ev,
    )
    vu_hits = {0: 0, 1: 0}

    class _RecordingClient:
        async def execute_request(self, *_args, **kwargs):
            # Track by current URL cache-buster sequence tag (<epoch>_<vu_index>_<seq>)
            url = str(_args[1]) if len(_args) > 1 else ""
            if "_0_" in url:
                vu_hits[0] += 1
            elif "_1_" in url:
                vu_hits[1] += 1
            await asyncio.sleep(0.005)
            return {"status_code": 200, "latency_ms": 2.0, "bytes_discarded": 16, "ok": True}

    client = _RecordingClient()
    runner._active_vu_limit = 0
    runner._ensure_workers(client, runner._vu_worker, 2)
    await asyncio.sleep(0.04)
    assert vu_hits[0] >= 1 and vu_hits[1] >= 1

    # Scale down: VU 1 pauses cleanly on _vu_wake_event without cancelling its task
    runner._ensure_workers(client, runner._vu_worker, 1)
    await asyncio.sleep(0.02)
    paused_hits = vu_hits[1]
    await asyncio.sleep(0.05)
    assert vu_hits[1] == paused_hits
    assert len(runner._worker_tasks) == 2

    # Scale back up: _wake_workers() resumes VU 1 immediately
    runner._ensure_workers(client, runner._vu_worker, 2)
    await asyncio.sleep(0.05)
    assert vu_hits[1] > paused_hits

    runner._trigger_trip("STOPPED (Done)")
    await asyncio.gather(*runner._worker_tasks, return_exceptions=True)
