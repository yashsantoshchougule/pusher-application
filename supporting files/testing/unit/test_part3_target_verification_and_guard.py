"""Part 3 automated tests: SSRF blocklist, port/obfuscated IP bans, PinnedSafeResolver, 8 KB probe, and 48h Guard."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import socket
import time
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
import httpcore
import httpx
import jwt
import pytest

from backend.core import config as cfg_mod
from backend.core import database as db_mod
from backend.core import http_runner, target_policy, target_service
from backend.core.dry_run_control import DryRunControl, active_dry_runs, cancel_guard_dry_runs
from backend.core.jwks_verifier import jwks_verifier
from backend.main import app


@pytest.fixture()
def isolated_part3_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "part3_pusher.db"
    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(cfg_mod.settings, "database_url", "")
    monkeypatch.setattr(cfg_mod.settings, "database_path", db_file)
    monkeypatch.setattr(cfg_mod.settings, "offline_dev", False)
    monkeypatch.setattr(cfg_mod.settings, "supabase_url", "https://auth.example.invalid")
    monkeypatch.setattr(cfg_mod.settings, "supabase_publishable_key", "")
    monkeypatch.setattr(cfg_mod.settings, "supabase_jwt_secret", "part3-test-hmac-secret-32-bytes-minimum")
    monkeypatch.setattr(jwks_verifier, "_expected_issuer", "https://auth.example.invalid/auth/v1")
    db_mod.init_local_sqlite_tables()
    return db_file


def _auth_headers(sub: str = "alice") -> dict[str, str]:
    now = int(time.time())
    tok = jwt.encode(
        {
            "sub": sub,
            "email": f"{sub}@example.com",
            "aud": "authenticated",
            "iss": "https://auth.example.invalid/auth/v1",
            "exp": now + 3600,
            "email_confirmed_at": now - 10,
        },
        cfg_mod.settings.supabase_jwt_secret,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {tok}"}


def test_unverified_project_name_does_not_dispatch_http(isolated_part3_db, monkeypatch) -> None:
    detector = AsyncMock()
    monkeypatch.setattr("backend.api.target_router.detect_project_name", detector)
    with TestClient(app) as client:
        response = client.post(
            "/api/target/detect-name", json={"target_url": "https://example.com"}, headers=_auth_headers("metadata"),
        )
    assert response.status_code == 200
    assert response.json()["source"] == "hostname"
    detector.assert_not_awaited()


def test_ownership_timeout_releases_probe_capacity(isolated_part3_db, monkeypatch) -> None:
    async def slow_check(**_kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr("backend.api.target_router._VERIFY_PROBE_TIMEOUT", 0.01)
    monkeypatch.setattr("backend.api.target_router.verify_target_handshake", slow_check)
    with TestClient(app) as client:
        auth = _auth_headers("timed-metadata")
        payload = {"target_url": "https://example.com"}
        response = client.post("/api/target/verify", headers=auth, json=payload)
        assert response.status_code == 504
        monkeypatch.setattr(
            "backend.api.target_router.verify_target_handshake", AsyncMock(return_value=(False, "Fixture", 0)),
        )
        response = client.post("/api/target/verify", headers=auth, json=payload)
        assert response.status_code == 400
        assert response.json()["detail"] == "Fixture"


@pytest.mark.asyncio
async def test_production_verified_actions_require_guard_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "production")
    store = target_service.ActiveTargetStore(owner_id="supabase:operator", defer_load=True)
    store.populate_target_fields(
        target_url="https://example.com", guard_id="PG-CURRENT", bypass_secret="fixture",
        issued_at=int(time.time()), expires_at=int(time.time()) + 60,
        creator_device_id="device-a", expected_file_sha256="fixture",
    )
    store.is_verified = True
    monkeypatch.setattr(target_service, "async_active_target", AsyncMock(return_value=store))
    monkeypatch.setattr(target_service, "async_is_guard_burned", AsyncMock(return_value=None))
    revoke = AsyncMock()
    monkeypatch.setattr(store, "async_revoke", revoke)

    with pytest.raises(target_policy.DestinationError, match="required"):
        await target_service.async_verified_destination("", False)
    revoke.assert_not_awaited()
    target, _ = await target_service.async_verified_destination("", False, "device-a")
    assert target.host == "example.com"
    with pytest.raises(target_policy.DestinationError, match="revoked"):
        await target_service.async_verified_destination("", False, "device-b")
    revoke.assert_awaited_once_with("PG-CURRENT", "DEVICE_MISMATCH_VIOLATION", target_service.hash_device_id("device-b"))


def test_ssrf_blocks_obfuscated_ips_private_ranges_and_non_web_ports() -> None:
    bad_urls = [
        "https://[malformed",
        "http://127.0.0.1/admin",
        "http://localhost/health",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://10.0.0.5/",
        "http://172.16.10.2/",
        "http://192.168.1.50/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0x7f000001/",
        "http://2130706433/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "https://api.example.com:22/",
        "https://api.example.com:3306/",
        "https://api.example.com:5432/",
        "https://api.example.com:6379/",
        "https://api.example.com:27017/",
    ]
    for bad in bad_urls:
        with pytest.raises(target_policy.DestinationError):
            target_policy.parse_target(bad)

    for ok in ("http://api.example.com", "https://api.example.com:8443/v1", "http://api.example.com:8080/health"):
        parsed = target_policy.parse_target(ok)
        assert parsed.scheme in ("http", "https")


@pytest.mark.asyncio
async def test_pinned_safe_resolver_and_checked_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    assert http_runner.SSRFPinnedResolver is http_runner.PinnedSafeResolver
    loop = asyncio.get_running_loop()
    answer = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    resolver_mock = AsyncMock(return_value=answer)
    monkeypatch.setattr(loop, "getaddrinfo", resolver_mock)

    pinned = http_runner.PinnedSafeResolver(is_sandbox=False, dns_cache_ttl=60.0)
    first = await pinned.resolve("example.invalid", 443)
    second = await pinned.resolve("example.invalid", 443)
    assert first[0]["host"] == "93.184.216.34"
    assert second[0]["host"] == "93.184.216.34"
    assert resolver_mock.await_count == 1
    await pinned.close()

    # Rebinding to metadata/loopback must fail
    resolver_mock.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]
    uncached = http_runner.PinnedSafeResolver(is_sandbox=False, dns_cache_ttl=0.0)
    with pytest.raises(target_policy.DestinationError, match="prohibited"):
        await uncached.resolve("example.invalid", 443)

    # CheckedNetworkBackend dials resolved public IP directly
    net = target_policy.CheckedNetworkBackend(False)
    resolver_mock.return_value = answer
    with patch.object(httpcore.AnyIOBackend, "connect_tcp", new_callable=AsyncMock) as dial:
        await net.connect_tcp("example.invalid", 443)
        dial.assert_awaited_once_with("93.184.216.34", 443, local_address=None, socket_options=None)

    # _SSRFCheckedTCPConnector rejects literal private IPv4/IPv6
    connector = http_runner._SSRFCheckedTCPConnector(is_sandbox=False, dns_cache_ttl=60.0)
    try:
        with pytest.raises(target_policy.DestinationError, match="prohibited"):
            await connector._resolve_host("127.0.0.1", 80)
        with pytest.raises(target_policy.DestinationError, match="prohibited"):
            await connector._resolve_host("::ffff:127.0.0.1", 80)
    finally:
        await connector.close()


@pytest.mark.asyncio
async def test_detect_project_name_8kb_cap_and_single_https_upgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.scheme == "http":
            return httpx.Response(301, headers={"Location": "https://shop.example.invalid/"})
        big_html = (
            '<html><head><meta property="og:site_name" content="VeriBite Cloud">'
            "<title>Ignored</title></head><body>" + ("A" * 32000) + "</body></html>"
        )
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text=big_html)

    monkeypatch.setattr(
        target_service,
        "target_client",
        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    detected = await target_service.detect_project_name("http://shop.example.invalid")
    assert detected == {"project_name": "VeriBite Cloud", "source": "meta"}
    assert seen_urls == ["http://shop.example.invalid", "https://shop.example.invalid/"]

    # Cross-domain redirect must fall back cleanly instead of following evil.invalid
    def cross_domain(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.invalid/"})

    monkeypatch.setattr(
        target_service,
        "target_client",
        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(cross_domain)),
    )
    fallback = await target_service.detect_project_name("http://shop.example.com")
    assert fallback == {"project_name": "Shop Example", "source": "hostname"}


def test_full_guard_lifecycle_quota_kill_first_device_burn_and_isolation(
    isolated_part3_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target_service, "resolve_addresses", AsyncMock(return_value=["93.184.216.34"]))
    target_app = FastAPI()

    @target_app.get("/spa-fallback")
    async def spa_fallback():
        return HTMLResponse("<!DOCTYPE html><html><body>SPA</body></html>", status_code=200)

    monkeypatch.setattr(
        target_service,
        "target_client",
        lambda *a, **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=target_app)),
    )

    alice = _auth_headers("alice")
    bob = _auth_headers("bob")
    dev_a = {"X-Pusher-Device-ID": "DEV-ALICE-001"}
    dev_b = {"X-Pusher-Device-ID": "DEV-FOREIGN-999"}
    secret_url = "https://target.example.invalid/orders?token=super_secret_query"
    clean_url = "https://target.example.invalid/orders"

    with TestClient(app) as client:
        # 1. Generate Guard #1 (query secret stripped from DB & response)
        g1 = client.post("/api/target/generate-guard", headers={**alice, **dev_a}, json={"target_url": secret_url})
        assert g1.status_code == 200
        g1_data = g1.json()
        assert g1_data["target_url"] == clean_url
        assert g1_data["requires_target_query"] is True
        assert "super_secret_query" not in g1.text

        # Kill-First rule: cannot generate #2 before killing #1 (409)
        conflict = client.post("/api/target/generate-guard", headers={**alice, **dev_a}, json={"target_url": clean_url})
        assert conflict.status_code == 409

        # 2. Load generated pusher_guard.py into target_app and verify
        guard_path = tmp_path / "pusher_guard.py"
        guard_path.write_text(g1_data["content"], encoding="utf-8")
        spec = importlib.util.spec_from_file_location("guard_mod", guard_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.setup_pusher_guard(target_app)

        # Reject HTML fallback response if guard not mounted / SPA intercepts
        monkeypatch.setattr(
            target_service,
            "target_client",
            lambda *a, **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, headers={"Content-Type": "text/html"}, text="<!DOCTYPE html><html></html>"))
            ),
        )
        html_fail = client.post(
            "/api/target/verify",
            headers={**alice, **dev_a},
            json={"target_url": secret_url, "guard_id": g1_data["guard_id"]},
        )
        assert html_fail.status_code == 400
        assert "HTML" in html_fail.json()["detail"]

        # Restore real target_app ASGI transport -> verify passes
        monkeypatch.setattr(
            target_service,
            "target_client",
            lambda *a, **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=target_app)),
        )
        ver = client.post(
            "/api/target/verify",
            headers={**alice, **dev_a},
            json={"target_url": secret_url, "guard_id": g1_data["guard_id"]},
        )
        assert ver.status_code == 200
        assert ver.json()["is_verified"] is True
        assert ver.json()["remaining_seconds"] > 170000

        # An automatic DNS preview must leave the existing Guard alone.
        preview = client.post(
            "/api/target/validate-url",
            headers={**alice, **dev_b},
            json={"target_url": clean_url, "include_metadata": False},
        )
        assert preview.status_code == 200
        assert preview.json()["ready"] and preview.json()["detected_project_source"] == "hostname"
        assert client.get("/api/target/status", headers=alice).json()["guard_id"] == g1_data["guard_id"]
        assert db_mod.db_is_guard_burned(g1_data["guard_id"]) is None

        # Bob is completely isolated
        assert client.get("/api/target/status", headers=bob).json()["guard_id"] is None

        # Cross-device verify triggers permanent burn (403)
        foreign = client.post(
            "/api/target/verify",
            headers={**alice, **dev_b},
            json={"target_url": secret_url, "guard_id": g1_data["guard_id"]},
        )
        assert foreign.status_code == 403
        assert db_mod.db_is_guard_burned(g1_data["guard_id"])["burn_reason"] == "DEVICE_MISMATCH_VIOLATION"

        # 3. Generate #2 and #3 (kill each first), then 4th hits 429 rate limit
        # Clear active target pointer after cross-device burn (already cleared) -> generate #2
        g2 = client.post("/api/target/generate-guard", headers={**alice, **dev_a}, json={"target_url": clean_url})
        assert g2.status_code == 200
        assert g2.json()["revoked_count"] == 1
        revoked = client.post("/api/target/kill", headers={**alice, **dev_a})
        assert revoked.status_code == 200 and revoked.json()["revoked_count"] == 2
        alice_status = client.get("/api/target/status", headers=alice).json()
        assert alice_status["last_revoked_guard_id"] == g2.json()["guard_id"]
        assert alice_status["last_burn_reason"] == "MANUAL_USER_KILL"
        bob_status = client.get("/api/target/status", headers=bob).json()
        assert bob_status["revoked_count"] == 0
        assert bob_status["last_revoked_guard_id"] is None

        g3 = client.post("/api/target/generate-guard", headers={**alice, **dev_a}, json={"target_url": clean_url})
        assert g3.status_code == 200
        assert g3.json()["daily_generations_used"] == 3
        assert client.post("/api/target/kill", headers={**alice, **dev_a}).status_code == 200

        g4 = client.post("/api/target/generate-guard", headers={**alice, **dev_b}, json={"target_url": clean_url})
        assert g4.status_code == 429

        # Query secret never reached SQLite file on disk
        assert b"super_secret_query" not in isolated_part3_db.read_bytes()


def test_production_mode_locks_sandbox_and_dry_run_cancels_on_burn(
    isolated_part3_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.api.auth_deps.operator_deletion", AsyncMock(return_value=None))
    dry = DryRunControl(owner_id="supabase:alice", guard_id="PG-DRY-1")
    active_dry_runs.add(dry)
    try:
        cancel_guard_dry_runs("PG-DRY-1", expired=False)
        assert dry.reason == "guard_revoked"
    finally:
        active_dry_runs.discard(dry)

    class _StubRepo:
        async def get_active_target(self, user_id: str):
            return {"target_url": "", "is_sandbox": False}

        async def get_daily_generations_count(self, device_hash: str, cutoff: float, user_id: str) -> int:
            return 0

        async def is_guard_burned(self, guard_id: str | None):
            return None

        async def count_owned_revoked_guards(self, user_id: str) -> int:
            assert user_id == "supabase:alice"
            return 0

    with TestClient(app) as client:
        monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "production")
        monkeypatch.setattr(target_service, "get_postgres_repository", lambda: _StubRepo())
        status_resp = client.get("/api/target/status", headers=_auth_headers("alice"))
        assert status_resp.status_code == 200
        assert status_resp.json()["sandbox_url"] is None

        val = client.post(
            "/api/target/validate-url",
            headers=_auth_headers("alice"),
            json={"target_url": "http://127.0.0.1:8000/api/sandbox/target", "is_sandbox": True},
        )
        assert val.status_code == 200
        assert val.json()["valid"] is False
        assert "local development" in val.json()["message"]


def test_renamed_duplicate_guard_preserves_sha256_and_verifies_strictly(
    isolated_part3_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target_service, "resolve_addresses", AsyncMock(return_value=["93.184.216.34"]))
    target_url = "https://target.example.invalid/health"
    headers = {**_auth_headers("alice"), "X-Pusher-Device-ID": "DEV-ALICE-001"}

    with TestClient(app) as client:
        g1 = client.post("/api/target/generate-guard", headers=headers, json={"target_url": target_url})
        assert g1.status_code == 200
        assert client.post("/api/target/kill", headers=headers).status_code == 200

        g2 = client.post("/api/target/generate-guard", headers=headers, json={"target_url": target_url})
        assert g2.status_code == 200
        g2_data = g2.json()

        app_dir = tmp_path / "deployed_app"
        app_dir.mkdir()
        dup_path = app_dir / "pusher_guard (12).py"
        dup_path.write_text(g2_data["content"], encoding="utf-8")
        guard_path = dup_path.replace(app_dir / "pusher_guard.py")

        spec = importlib.util.spec_from_file_location("pusher_guard", guard_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        target_app = FastAPI()
        mod.setup_pusher_guard(target_app)

        monkeypatch.setattr(
            target_service,
            "target_client",
            lambda *a, **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=target_app)),
        )
        ver = client.post(
            "/api/target/verify",
            headers=headers,
            json={"target_url": target_url, "guard_id": g2_data["guard_id"]},
        )
        assert ver.status_code == 200
        assert ver.json()["is_verified"] is True

        # Strict tamper check still rejects any modified file contents.
        tampered = app_dir / "tampered_guard.py"
        tampered.write_text(g2_data["content"] + "\n# tampered byte", encoding="utf-8")
        tspec = importlib.util.spec_from_file_location("tampered_guard", tampered)
        assert tspec and tspec.loader
        tmod = importlib.util.module_from_spec(tspec)
        with pytest.raises(RuntimeError, match="PUSHER GUARD LOCKED"):
            tspec.loader.exec_module(tmod)


def test_expired_48h_guard_auto_burns_on_generate_instead_of_409(
    isolated_part3_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target_service, "resolve_addresses", AsyncMock(return_value=["93.184.216.34"]))
    target_url = "https://target.example.invalid/health"
    headers = {**_auth_headers("alice"), "X-Pusher-Device-ID": "DEV-ALICE-001"}

    with TestClient(app) as client:
        g1 = client.post("/api/target/generate-guard", headers=headers, json={"target_url": target_url})
        assert g1.status_code == 200
        g1_id = g1.json()["guard_id"]

        # Simulate > 48h elapsed before /status or /verify was called
        conn = db_mod.get_sqlite_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE active_target_state SET expires_at = ? WHERE user_id = ?;",
                    (int(time.time()) - 60, "supabase:alice"),
                )
        finally:
            conn.close()

        g2 = client.post("/api/target/generate-guard", headers=headers, json={"target_url": target_url})
        assert g2.status_code == 200
        assert g2.json()["guard_id"] != g1_id
        burned = db_mod.db_is_guard_burned(g1_id)
        assert burned is not None
        assert burned["burn_reason"] == "EXPIRED_48H"


@pytest.mark.asyncio
async def test_async_burn_guard_id_uses_async_active_target_without_sqlite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _PgRepo:
        async def get_active_target(self, user_id: str):
            return {"target_url": "https://api.example.com", "guard_id": "PG-EXP-1", "is_sandbox": False}

        async def burn_guard(self, *, guard_id: str, burn_reason: str, creator_device_hash=None, offending_device_hash=None):
            return {"guard_id": guard_id, "burn_reason": burn_reason}

    monkeypatch.setattr(target_service, "get_postgres_repository", lambda: _PgRepo())
    monkeypatch.setattr(
        target_service,
        "get_sqlite_connection",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("SQLite must not be hit in async Postgres mode")),
    )
    monkeypatch.setattr(
        target_service,
        "active_target",
        lambda: (_ for _ in ()).throw(AssertionError("sync active_target() must not be called by async_burn_guard_id")),
    )

    owner_tok = target_service.request_owner.set("supabase:pg-alice")
    scope_tok = target_service.target_scope.set(None)
    try:
        store = await target_service.async_active_target()
        assert len(store.generation_timestamps) == 0

        res = await target_service.async_burn_guard_id("PG-EXP-1", "EXPIRED_48H", "devhash")
        assert res["burn_reason"] == "EXPIRED_48H"
        assert "PG-EXP-1" in store.revoked_guard_ids
        assert store.last_revoked_guard_id == "PG-EXP-1"
        assert store.last_burn_reason == "EXPIRED_48H"
    finally:
        target_service.target_scope.reset(scope_tok)
        target_service.request_owner.reset(owner_tok)
