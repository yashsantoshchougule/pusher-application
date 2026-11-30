"""Local verification for the admin DLQ and redacted alert events."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.api import admin_router, auth_deps, system_router
from backend.core import ops_monitor, system_limits
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.load_engine import LoadEngine
from backend.core.run_manager import RunManager
from backend import main as control_plane


def test_workspace_memory_reports_matching_usage_scope(monkeypatch):
    unit = system_limits.BYTES_PER_MB
    monkeypatch.setattr(system_limits.psutil, "virtual_memory", lambda: SimpleNamespace(total=8192 * unit, available=3072 * unit))
    monkeypatch.setattr(system_limits, "read_linux_cgroup_memory_mb", lambda: None)
    monkeypatch.setattr(system_limits, "cgroup_memory_usage", lambda: None)
    assert system_limits.server_memory_snapshot() == {
        "scope": "server", "total_mb": 8192, "used_mb": 5120, "available_mb": 3072,
    }
    monkeypatch.setattr(system_limits, "cgroup_memory_usage", lambda: (1024 * unit, 400 * unit))
    assert system_limits.server_memory_snapshot() == {
        "scope": "container", "total_mb": 1024, "used_mb": 400, "available_mb": 624,
    }
    monkeypatch.setattr(system_limits, "cgroup_memory_usage", lambda: None)
    monkeypatch.setattr(system_limits, "read_linux_cgroup_memory_mb", lambda: 1024)
    assert system_limits.server_memory_snapshot() == {
        "scope": "container", "total_mb": 1024, "used_mb": None, "available_mb": None,
    }


def test_workspace_memory_requires_an_operator(monkeypatch):
    service = FastAPI()
    service.include_router(system_router.router)
    monkeypatch.setattr(auth_deps, "offline_connection", lambda connection: False)
    with TestClient(service) as client:
        assert client.get("/api/system/memory").status_code == 401
        service.dependency_overrides[system_router.require_operator] = lambda: None
        assert client.get("/api/system/memory").status_code == 200


def test_local_app_memory_endpoints_report_pc_scope_and_pid(monkeypatch):
    unit = system_limits.BYTES_PER_MB
    monkeypatch.setattr(system_limits.psutil, "virtual_memory", lambda: SimpleNamespace(total=16384 * unit, available=10240 * unit))
    monkeypatch.setattr(system_limits, "read_linux_cgroup_memory_mb", lambda: None)
    monkeypatch.setattr(system_limits, "cgroup_memory_usage", lambda: None)
    monkeypatch.setattr(system_limits.settings, "pusher_mode", "local_app")
    monkeypatch.setattr(system_router.settings, "pusher_mode", "local_app")

    assert system_limits.server_memory_snapshot() == {
        "scope": "pc", "total_mb": 16384, "used_mb": 6144, "available_mb": 10240,
    }
    limits = system_limits.host_ram_snapshot()
    assert limits["execution_location"] == "local_pc"
    assert limits["source_label"] == "This PC"
    assert limits["pc_used_ram_mb"] == 6144

    service = FastAPI()
    service.include_router(system_router.router)
    service.dependency_overrides[system_router.require_operator] = lambda: None
    with TestClient(service) as client:
        pc_payload = client.get("/api/system/memory").json()
        assert pc_payload["scope"] == "pc"
        assert pc_payload["source_label"] == "This PC"
        assert pc_payload["execution_location"] == "local_pc"
        assert isinstance(pc_payload["coordinator_pid"], int) and pc_payload["coordinator_pid"] > 0

        monkeypatch.setattr(system_limits.settings, "pusher_mode", "production")
        monkeypatch.setattr(system_router.settings, "pusher_mode", "production")
        prod_payload = client.get("/api/system/memory").json()
        assert prod_payload["scope"] == "server"
        assert prod_payload["execution_location"] == "hosted"
        assert "coordinator_pid" not in prod_payload


def test_admin_dlq_mfa_and_redaction(monkeypatch):
    service = FastAPI()
    service.include_router(admin_router.router)
    user = AuthenticatedUser(user_id="operator", email_confirmed=True, aal="aal1")
    service.dependency_overrides[admin_router.get_verified_user] = lambda: user
    entries = [{
        "id": 1, "entity_type": "test_run", "status": "dead", "retry_count": 5,
        "created_at": None, "last_retry_at": None, "payload_json": "fixture-secret", "user_id": "private-user",
    }]
    list_dlq = AsyncMock(return_value=entries)
    retry_dlq = AsyncMock(side_effect=["replayed", None])
    monkeypatch.setattr(admin_router, "get_postgres_repository", lambda: type("Repo", (), {
        "list_dlq": list_dlq, "retry_dlq": retry_dlq,
    })())
    with TestClient(service) as client:
        assert client.get("/api/admin/dlq").status_code == 403
        user = user.model_copy(update={"app_metadata": {"role": "admin"}})
        assert client.post("/api/admin/dlq/1/retry").status_code == 403
        user = user.model_copy(update={"aal": "aal2"})
        response = client.get("/api/admin/dlq", params={"state": "dead"})
        assert response.status_code == 200
        assert "fixture-secret" not in response.text and "private-user" not in response.text
        assert response.json()["entries"][0]["retry_count"] == 5
        assert client.post("/api/admin/dlq/1/retry").json() == {"id": 1, "status": "replayed"}
        assert client.post("/api/admin/dlq/1/retry").status_code == 409
    list_dlq.assert_awaited_once_with("dead", 50)


@pytest.mark.asyncio
async def test_monitor_delivers_redacted_alerts_and_recovery(monkeypatch):
    monkeypatch.setattr(ops_monitor.settings, "ops_alert_webhook", "https://alerts.example.invalid/fixture")
    monkeypatch.setattr(ops_monitor, "get_pg_pool", lambda: None)
    memory = 90
    monkeypatch.setattr(ops_monitor, "_memory_percent", lambda: memory)
    monitor = ops_monitor.OpsMonitor()
    seen = []

    def receiver(request):
        seen.append(request.content.decode())
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
        monitor.observe_exception(RuntimeError("fixture-secret"))
        await monitor.sample(client)
        await monitor.sample(client)
        await monitor.sample(client)
        memory = 65
        await monitor.sample(client)
    assert len(seen) == 3
    assert "RuntimeError" in seen[0] and "fixture-secret" not in "".join(seen)
    assert "high_memory" in seen[1] and "triggered" in seen[1]
    assert "high_memory" in seen[2] and "recovered" in seen[2]


@pytest.mark.asyncio
async def test_frontend_failure_reports_are_authorized_redacted_and_retried(monkeypatch):
    service = FastAPI()
    service.include_router(system_router.router)
    monitor = ops_monitor.OpsMonitor()
    monkeypatch.setattr(system_router, "ops_monitor", monitor)
    monkeypatch.setattr(auth_deps, "offline_connection", lambda connection: False)
    monkeypatch.setattr(ops_monitor.settings, "ops_alert_webhook", "https://alerts.example.invalid/fixture")
    monkeypatch.setattr(ops_monitor, "get_pg_pool", lambda: None)
    monkeypatch.setattr(ops_monitor, "_memory_percent", lambda: 20)
    path = "/api/system/frontend-failure"

    with TestClient(service) as client:
        assert client.post(path, json={"view": "dashboard"}).status_code == 401
        service.dependency_overrides[system_router.require_operator] = lambda: None
        assert client.post(path, json={"view": "fixture-secret"}).status_code == 422
        assert client.post(path, json={"view": "dashboard", "stack": "fixture-secret"}).status_code == 422
        assert client.post(path, json={"view": "dashboard"}).status_code == 204
        assert client.post(path, json={"view": "dashboard"}).status_code == 204

    seen = []

    def receiver(request):
        seen.append(request.content.decode())
        return httpx.Response(503 if len(seen) == 1 else 200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await monitor.sample(client)
        await monitor.sample(client)
        await monitor.sample(client)

    assert len(seen) == 2
    assert seen[0] == seen[1]
    assert seen[1].count("frontend_render_failure") == 1
    assert "dashboard" in seen[1] and "fixture-secret" not in seen[1]


def test_production_readiness_includes_safety_watchers_and_workers(monkeypatch):
    monkeypatch.setattr(control_plane.settings, "pusher_mode", "production")
    monkeypatch.setattr(control_plane.settings, "database_url", "postgresql://fixture.invalid/db")
    ping = AsyncMock(return_value=True)
    monkeypatch.setattr(control_plane, "ping_pg_pool", ping)
    manager = RunManager()
    monkeypatch.setattr(control_plane, "run_manager", manager)
    watcher = SimpleNamespace(done=lambda: False)
    monkeypatch.setattr(control_plane.app.state, "safety_watchers", (watcher, watcher), raising=False)

    client = TestClient(control_plane.app)
    assert client.get("/readyz").status_code == 200
    watcher.done = lambda: True
    assert client.get("/readyz").json()["workers"] == "unavailable"
    assert client.get("/healthz").status_code == 200
    watcher.done = lambda: False
    manager._runs["fixture"] = SimpleNamespace(workers_healthy=lambda: False)
    response = client.get("/readyz")
    assert response.status_code == 503 and response.json()["workers"] == "unavailable"
    ping.return_value = False
    assert client.get("/readyz").json()["database"] == "unavailable"


@pytest.mark.asyncio
async def test_active_worker_failure_distinguishes_normal_exit():
    engine = LoadEngine.__new__(LoadEngine)
    engine.status = "RUNNING"
    loop = asyncio.get_running_loop()
    engine._monitor_task = loop.create_future()
    worker = loop.create_future()
    process = SimpleNamespace(exitcode=None)
    engine._embedded_tasks = [worker]
    engine._processes = [process]
    assert engine.workers_healthy()
    worker.set_result(None)
    process.exitcode = 0
    assert engine.workers_healthy()
    process.exitcode = 1
    assert not engine.workers_healthy()
    process.exitcode = 0
    engine._embedded_tasks = [loop.create_future()]
    engine._embedded_tasks[0].set_exception(RuntimeError("fixture"))
    assert not engine.workers_healthy()
    engine.status = "STOPPING"
    assert engine.workers_healthy()
