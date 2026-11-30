"""Part 1 regressions for explicit PC-based local_app runtime, UI serving, safety gates, and RAM telemetry."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import importlib.util
import os
from pathlib import Path
import socket
import sys
import time
from types import SimpleNamespace

import aiohttp
from fastapi.testclient import TestClient
import httpx
import psutil
import pytest
import uvicorn

from backend import main as control_plane
from backend.api import auth_deps
from backend.core import config as config_mod
from backend.core import load_engine
from backend.core.desktop_updates import write_current
from backend.core.dry_run_control import active_dry_runs
from backend.core.jwks_verifier import AuthenticatedUser
from desktop.runtime import UpdateGate


def _load_synthetic_target():
    path = Path(__file__).resolve().parents[1] / "mocks" / "mock_target_server.py"
    spec = importlib.util.spec_from_file_location("mock_target_server", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.synthetic_target


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_local_app_settings_never_infer_postgres_or_offline_operator(monkeypatch, tmp_path):
    cfg = config_mod.Settings(
        _env_file=None,
        PUSHER_MODE="local_app",
        DATABASE_URL="postgresql://user:pass@db.example.invalid:5432/postgres",
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_JWKS_URL="https://example.supabase.co/auth/v1/.well-known/jwks.json",
        SUPABASE_PUBLISHABLE_KEY="sb_publishable_fixture",
        SUPABASE_SECRET_KEY="",
        HOST="127.0.0.1",
        PORT=4173,
        ALLOWED_ORIGINS=["http://127.0.0.1:4173"],
        PUSHER_APP_DATA_DIR=tmp_path,
    )
    assert cfg.is_local_app is True
    assert cfg.uses_postgres is False
    assert cfg.execution_location == "local_pc"
    assert cfg.runtime_profile == "local_pc"
    assert cfg.resolved_sqlite_path() == (tmp_path / "local_runtime.db").resolve()
    config_mod.validate_runtime_settings(cfg)

    with pytest.raises(RuntimeError, match="PUSHER_OFFLINE_DEV"):
        config_mod.validate_runtime_settings(cfg.model_copy(update={"offline_dev": True}))
    with pytest.raises(RuntimeError, match="PUSHER_REQUIRE_POSTGRES"):
        config_mod.validate_runtime_settings(cfg.model_copy(update={"require_postgres": True}))
    with pytest.raises(RuntimeError, match="loopback host"):
        config_mod.validate_runtime_settings(cfg.model_copy(update={"host": "0.0.0.0"}))
    with pytest.raises(RuntimeError, match="ALLOWED_ORIGINS"):
        config_mod.validate_runtime_settings(cfg.model_copy(update={"allowed_origins": []}))
    with pytest.raises(RuntimeError, match="loopback origins"):
        config_mod.validate_runtime_settings(
            cfg.model_copy(update={"allowed_origins": ["https://hosted.example.com"]})
        )
    with pytest.raises(RuntimeError, match="PUSHER_MODE"):
        config_mod.validate_runtime_settings(cfg.model_copy(update={"pusher_mode": "hosted_magic"}))

    if sys.platform == "win32":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        assert config_mod.default_app_data_dir() == tmp_path / "RampPilot"

    monkeypatch.setattr(auth_deps.settings, "pusher_mode", "local_app")
    monkeypatch.setattr(auth_deps.settings, "offline_dev", True)
    monkeypatch.setattr(auth_deps.settings, "host", "127.0.0.1")
    monkeypatch.setattr(auth_deps.settings, "allowed_origins", ["http://127.0.0.1:4173"])
    conn = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        url=SimpleNamespace(hostname="127.0.0.1"),
        headers={"origin": "http://127.0.0.1:4173"},
    )
    assert auth_deps.offline_connection(conn) is False


def test_single_origin_bundled_ui_serving_and_csp_boundaries(monkeypatch, tmp_path):
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "auth-art").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>RampPilot Local</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ramppilot');", encoding="utf-8")
    (dist_dir / "auth-art" / "morning-01.webp").write_bytes(b"RIFFdemo")
    (dist_dir / "pusher.webmanifest").write_text('{"name":"RampPilot"}', encoding="utf-8")
    (tmp_path / "secret.txt").write_text("do-not-serve", encoding="utf-8")

    app_data = tmp_path / "app_data"
    monkeypatch.setenv("PUSHER_UI_DIST_DIR", str(dist_dir))
    monkeypatch.setattr(control_plane.settings, "pusher_mode", "local_app")
    monkeypatch.setattr(control_plane.settings, "offline_dev", False)
    monkeypatch.setattr(control_plane.settings, "require_postgres", False)
    monkeypatch.setattr(control_plane.settings, "host", "127.0.0.1")
    monkeypatch.setattr(control_plane.settings, "port", 4173)
    monkeypatch.setattr(control_plane.settings, "allowed_origins", ["http://127.0.0.1:4173"])
    monkeypatch.setattr(control_plane.settings, "app_data_dir", app_data)
    monkeypatch.setattr(control_plane.settings, "database_path", None)
    monkeypatch.setattr(control_plane.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(control_plane.settings, "supabase_jwks_url", "https://example.supabase.co/auth/v1/.well-known/jwks.json")

    with TestClient(control_plane.app) as client:
        for route in ("/", "/auth/forgot", "/auth/recovery", "/terms"):
            res = client.get(route)
            assert res.status_code == 200
            assert "RampPilot Local" in res.text
            csp = res.headers["content-security-policy"]
            assert "default-src 'self'" in csp
            assert "ws://127.0.0.1:4173" in csp
            assert "https://example.supabase.co" in csp
            assert res.headers["x-frame-options"] == "DENY"

        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "max-age=31536000" in asset.headers["cache-control"]
        assert client.get("/auth-art/morning-01.webp").status_code == 200
        assert client.get("/pusher.webmanifest").status_code == 200
        assert client.get("/assets/%2e%2e/secret.txt").status_code == 404
        assert client.get("/unknown-route").status_code == 404

        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json() == {
            "status": "alive",
            "mode": "local_app",
            "runtime": "local_pc",
            "execution_location": "local_pc",
        }
        assert "default-src 'none'" in health.headers["content-security-policy"]

        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json()["database"] == "local_app_fixture"
        assert ready.json()["execution_location"] == "local_pc"

    monkeypatch.setattr(control_plane.settings, "pusher_mode", "production")
    monkeypatch.setattr(control_plane.settings, "database_url", "")
    probed = TestClient(control_plane.app)
    assert probed.get("/assets/app.js").status_code == 404
    root_json = probed.get("/").json()
    assert root_json["execution_location"] == "hosted"


@pytest.mark.asyncio
async def test_live_local_pc_execution_ws_reconnect_ram_and_safety_boundaries(monkeypatch, tmp_path):
    synthetic_target = _load_synthetic_target()
    app_data = tmp_path / "app_data"
    port = _free_loopback_port()
    local_origin = f"http://127.0.0.1:{port}"
    release = tmp_path / "0.1.0-beta.1"
    write_current(tmp_path, release.name)
    updater = SimpleNamespace(phase="current")
    update_gate = UpdateGate(control_plane.app, updater, tmp_path, release)
    saving_report = asyncio.Event()
    allow_report_save = asyncio.Event()

    async with synthetic_target() as (target_url, counters):
        monkeypatch.setattr(control_plane.settings, "pusher_mode", "local_app")
        monkeypatch.setattr(control_plane.settings, "offline_dev", False)
        monkeypatch.setattr(control_plane.settings, "require_postgres", False)
        monkeypatch.setattr(control_plane.settings, "database_url", "postgresql://fixture.invalid/ignored")
        monkeypatch.setattr(control_plane.settings, "host", "127.0.0.1")
        monkeypatch.setattr(control_plane.settings, "port", port)
        monkeypatch.setattr(control_plane.settings, "allowed_origins", [local_origin])
        monkeypatch.setattr(control_plane.settings, "sandbox_origins", [target_url])
        monkeypatch.setattr(control_plane.settings, "app_data_dir", app_data)
        monkeypatch.setattr(control_plane.settings, "database_path", None)
        monkeypatch.setattr(control_plane.settings, "supabase_url", "")
        monkeypatch.setattr(control_plane.settings, "supabase_jwks_url", "")

        async def _verify_token(token: str) -> AuthenticatedUser:
            exp = int(time.time()) + 3600
            if token == "token-owner-a":
                return AuthenticatedUser(
                    user_id="part1-owner-a",
                    email="a@example.invalid",
                    email_confirmed=True,
                    mfa_verified=True,
                    aal="aal2",
                    claims={"exp": exp},
                )
            if token == "token-owner-b":
                return AuthenticatedUser(
                    user_id="part1-owner-b",
                    email="b@example.invalid",
                    email_confirmed=True,
                    mfa_verified=True,
                    aal="aal2",
                    claims={"exp": exp},
                )
            raise AssertionError(f"Unexpected token {token}")

        monkeypatch.setattr(auth_deps.jwks_verifier, "verify_token", _verify_token)

        config = uvicorn.Config(
            update_gate,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        serve_task = asyncio.create_task(server.serve())
        owner_a_headers = {
            "Authorization": "Bearer token-owner-a",
            "Origin": local_origin,
            "X-Pusher-Device-ID": "DEV-PART1-TEST-A",
        }
        owner_b_headers = {
            "Authorization": "Bearer token-owner-b",
            "Origin": local_origin,
            "X-Pusher-Device-ID": "DEV-PART1-TEST-B",
        }

        try:
            async with httpx.AsyncClient(base_url=local_origin, timeout=5.0) as client:
                for _ in range(50):
                    with suppress(httpx.HTTPError):
                        res = await client.get("/healthz")
                        if res.status_code == 200:
                            break
                    await asyncio.sleep(0.1)
                else:
                    raise AssertionError("Local FastAPI uvicorn server failed to start on loopback.")

                # Process & listener identity: bound strictly on 127.0.0.1 in the local coordinator PID.
                proc_conns = psutil.Process(os.getpid()).net_connections(kind="tcp")
                assert any(
                    conn.status == psutil.CONN_LISTEN and conn.laddr.ip == "127.0.0.1" and conn.laddr.port == port
                    for conn in proc_conns
                )

                assert (await client.get("/api/system/memory")).status_code == 401
                assert (await client.get("/api/load/status")).status_code == 401
                no_device = await client.post(
                    "/api/target/verify",
                    headers={"Authorization": "Bearer token-owner-a", "Origin": local_origin},
                    json={"target_url": "https://example.invalid", "guard_id": "PG-MISSING", "is_sandbox": False},
                )
                assert no_device.status_code in (400, 403)

                verified = await client.post(
                    "/api/target/verify",
                    headers=owner_a_headers,
                    json={"target_url": f"{target_url}/fixture", "is_sandbox": True},
                )
                assert verified.status_code == 200
                verify_body = verified.json()
                assert verify_body["is_verified"] is True

                dry_run = await client.post(
                    "/api/journey/dry-run",
                    headers=owner_a_headers,
                    json={
                        "target_url": f"{target_url}/fixture",
                        "is_sandbox": True,
                        "steps": [{"name": "Fixture GET", "method": "GET", "path": "/fixture"}],
                    },
                )
                assert dry_run.status_code == 200
                assert dry_run.json()["steps"][0]["status_code"] == 200

                # Start real multiprocess local load engine run.
                started = await client.post(
                    "/api/load/start",
                    headers=owner_a_headers,
                    json={
                        "target_url": f"{target_url}/fixture",
                        "guard_id": verify_body["guard_id"],
                        "is_sandbox": True,
                        "mode": "steady_crowd",
                        "ram_limit_mb": 500,
                        "virtual_users": 4,
                        "duration_sec": 10,
                        "use_multiprocess": True,
                    },
                )
                assert started.status_code == 200
                start_body = started.json()
                assert start_body["started"] is True
                assert start_body["telemetry"]["execution_location"] == "local_pc"
                assert start_body["telemetry"]["coordinator_pid"] == os.getpid()

                # Another operator cannot view Owner A's running local test.
                other_status = await client.get("/api/load/status", headers=owner_b_headers)
                assert other_status.status_code == 200
                assert other_status.json()["active"] is False
                assert other_status.json()["telemetry"] is None

                # WebSocket origin enforcement & initial stream + reconnect.
                ws_url = f"ws://127.0.0.1:{port}/api/load/ws"
                ws_timeout = aiohttp.ClientWSTimeout(ws_close=2.0)
                async with aiohttp.ClientSession() as ws_session:
                    with pytest.raises((aiohttp.WSServerHandshakeError, aiohttp.ClientError, asyncio.TimeoutError)):
                        bad_ws = await asyncio.wait_for(
                            ws_session.ws_connect(
                                ws_url,
                                headers={"Origin": "https://evil.example"},
                                protocols=("bearer", "token-owner-a"),
                                timeout=ws_timeout,
                            ),
                            timeout=2.0,
                        )
                        try:
                            msg = await asyncio.wait_for(bad_ws.receive(), timeout=1.0)
                            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                                raise aiohttp.ClientError("WS closed by origin check")
                        finally:
                            await bad_ws.close()

                    async with ws_session.ws_connect(
                        ws_url,
                        headers={"Origin": local_origin},
                        protocols=("bearer", "token-owner-a"),
                        timeout=ws_timeout,
                    ) as ws1:
                        frame1 = await asyncio.wait_for(ws1.receive_json(), timeout=3.0)
                        assert frame1["execution_location"] == "local_pc"

                    async with ws_session.ws_connect(
                        ws_url,
                        headers={"Origin": local_origin},
                        protocols=("bearer", "token-owner-a"),
                        timeout=ws_timeout,
                    ) as ws2:
                        frame2 = await asyncio.wait_for(ws2.receive_json(), timeout=3.0)
                        assert frame2["run_id"] == start_body["run_id"]

                # Poll until worker RSS / traffic counters observe real local execution.
                deadline = time.monotonic() + 12.0
                latest_telemetry = None
                multi_core = (os.cpu_count() or 1) >= 2
                while time.monotonic() < deadline:
                    polled = (await client.get("/api/load/status", headers=owner_a_headers)).json()
                    latest_telemetry = polled["telemetry"]
                    rss_ready = (not multi_core) or latest_telemetry.get("ram_measurement") == "worker_rss"
                    if latest_telemetry and latest_telemetry.get("total_requests", 0) > 0 and rss_ready:
                        break
                    await asyncio.sleep(0.2)

                assert latest_telemetry is not None
                assert latest_telemetry["total_requests"] > 0
                assert counters["requests"] > 0
                assert latest_telemetry["coordinator_pid"] == os.getpid()
                assert latest_telemetry["ram_mb"] > 0
                if multi_core:
                    assert latest_telemetry["worker_mode"] == "multiprocess"
                    assert latest_telemetry["ram_measurement"] == "worker_rss"
                    worker_pids = latest_telemetry["worker_pids"]
                    assert len(worker_pids) >= 2 and all(pid != os.getpid() for pid in worker_pids)

                mem_payload = (await client.get("/api/system/memory", headers=owner_a_headers)).json()
                assert mem_payload["scope"] == "pc"
                assert mem_payload["source_label"] == "This PC"
                assert mem_payload["execution_location"] == "local_pc"
                assert mem_payload["coordinator_pid"] == os.getpid()

                stopped = await client.post("/api/load/stop", headers=owner_a_headers)
                assert stopped.status_code == 200
                stop_body = stopped.json()
                assert stop_body["stopped"] is True
                assert stop_body["status"] == "COMPLETED"
                assert stop_body["verdict"] == "STOPPED"
                assert "STOPPED" in stop_body["status_label"]

                release_deadline = time.monotonic() + 3.0
                while time.monotonic() < release_deadline:
                    status_after_stop = (await client.get("/api/load/status", headers=owner_a_headers)).json()
                    if not status_after_stop["active"] and "supabase:part1-owner-a" not in control_plane.run_manager._runs:
                        break
                    await asyncio.sleep(0.05)
                assert "supabase:part1-owner-a" not in control_plane.run_manager._runs

                # Shared-process run verifies estimated RAM reporting cleanly.
                shared_start = await client.post(
                    "/api/load/start",
                    headers=owner_a_headers,
                    json={
                        "target_url": f"{target_url}/fixture",
                        "guard_id": verify_body["guard_id"],
                        "is_sandbox": True,
                        "mode": "steady_crowd",
                        "ram_limit_mb": 250,
                        "virtual_users": 2,
                        "duration_sec": 5,
                        "use_multiprocess": False,
                    },
                )
                assert shared_start.status_code == 200
                shared_status = (await client.get("/api/load/status", headers=owner_a_headers)).json()["telemetry"]
                assert shared_status["worker_mode"] == "shared_process"
                assert shared_status["ram_measurement"] == "estimated"
                assert shared_status["worker_pids"] == [os.getpid()]

                write = load_engine.run_db_write

                async def delay_report_save(function, *args, **kwargs):
                    if function is load_engine.db_save_run:
                        saving_report.set()
                        await allow_report_save.wait()
                    return await write(function, *args, **kwargs)

                monkeypatch.setattr(load_engine, "run_db_write", delay_report_save)
                updater.phase = "waiting"
                assert not update_gate.ready_to_restart(
                    active_runs=control_plane.run_manager.has_active_runs(), dry_runs=bool(active_dry_runs)
                )
                shared_stop = (await client.post("/api/load/stop", headers=owner_a_headers)).json()
                assert shared_stop["stopped"] is True
                assert shared_stop["status"] == "COMPLETED"
                assert shared_stop["verdict"] == "STOPPED"
                await asyncio.wait_for(saving_report.wait(), timeout=3.0)
                engine = control_plane.run_manager.get_owner_run("supabase:part1-owner-a")
                assert engine is not None and not engine.report_saved
                assert not update_gate.ready_to_restart(
                    active_runs=control_plane.run_manager.has_active_runs(), dry_runs=bool(active_dry_runs)
                )
                allow_report_save.set()
                await asyncio.wait_for(engine.wait_until_done(), timeout=3.0)
                report = await client.get(f"/api/reports/{shared_stop['run_id']}", headers=owner_a_headers)
                assert report.status_code == 200 and report.json()["run_id"] == shared_stop["run_id"]
                assert update_gate.ready_to_restart(
                    active_runs=control_plane.run_manager.has_active_runs(), dry_runs=bool(active_dry_runs)
                )
                post_stop_status = (await client.get("/api/load/status", headers=owner_a_headers)).json()
                assert post_stop_status["active"] is False
                assert post_stop_status["telemetry"]["status"] == "COMPLETED"
        finally:
            allow_report_save.set()
            await control_plane.run_manager.stop_all()
            server.should_exit = True
            with suppress(asyncio.CancelledError):
                await serve_task
