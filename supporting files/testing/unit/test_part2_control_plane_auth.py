"""Part 2 verification suite: FastAPI control plane, PyJWT JWKS, cgroup quotas, profile export/deletion, and logging."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
from pathlib import Path
import time
from unittest.mock import AsyncMock

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

from backend.api import auth_deps
from backend.core import config as cfg_mod
from backend.core import database as db_mod
from backend.core import system_limits
from backend.core.jwks_verifier import AuthError, JWKSVerifier, jwks_verifier
from backend.core.logging_utils import JsonLogFormatter, redact_sensitive_text, redact_user_id
from backend.core.security import SlidingWindowRateLimiter
from backend.core.supabase_admin import supabase_admin
from backend.main import app


@pytest.fixture()
def isolated_app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "part2_pusher.db"
    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(cfg_mod.settings, "database_url", "")
    monkeypatch.setattr(cfg_mod.settings, "database_path", db_file)
    monkeypatch.setattr(cfg_mod.settings, "offline_dev", False)
    monkeypatch.setattr(cfg_mod.settings, "supabase_url", "https://auth.example.invalid")
    monkeypatch.setattr(cfg_mod.settings, "supabase_publishable_key", "")
    monkeypatch.setattr(cfg_mod.settings, "supabase_jwks_url", "https://auth.example.invalid/auth/v1/.well-known/jwks.json")
    monkeypatch.setattr(cfg_mod.settings, "supabase_jwt_secret", "part2-test-hmac-secret-32-bytes-minimum")
    monkeypatch.setattr(cfg_mod.settings, "supabase_secret_key", "sb_secret_never_leak_this_key")
    monkeypatch.setattr(cfg_mod.settings, "google_client_id", "google-client-123")
    monkeypatch.setattr(cfg_mod.settings, "github_client_id", "github-client-456")
    monkeypatch.setattr(jwks_verifier, "_keys_by_kid", {})
    monkeypatch.setattr(jwks_verifier, "_expected_issuer", "https://auth.example.invalid/auth/v1")
    auth_deps.clear_auth_lookup_cache()
    db_mod.init_local_sqlite_tables()
    return db_file


def _make_hs256_token(
    sub: str = "user-123",
    *,
    email: str = "dev@pusher.example",
    email_confirmed: bool = True,
    exp_delta: int = 3600,
    aud: str = "authenticated",
    iss: str | None = None,
    secret: str | None = None,
    aal: str = "aal1",
    role: str = "authenticated",
    app_metadata: dict | None = None,
) -> str:
    now = int(time.time())
    claims: dict = {
        "sub": sub,
        "email": email,
        "role": role,
        "aud": aud,
        "iss": iss or "https://auth.example.invalid/auth/v1",
        "iat": now,
        "exp": now + exp_delta,
        "aal": aal,
        "user_metadata": {"first_name": "Ada", "last_name": "Lovelace"},
        "app_metadata": app_metadata or {},
    }
    if email_confirmed:
        claims["email_confirmed_at"] = now - 60
    return jwt.encode(claims, secret or cfg_mod.settings.supabase_jwt_secret, algorithm="HS256")


@pytest.mark.asyncio
async def test_jwks_verifier_rs256_cache_rotation_and_security(
    isolated_app_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_1 = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv_1.public_key()))
    jwk_1.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})

    priv_2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_2 = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv_2.public_key()))
    jwk_2.update({"kid": "kid-2", "use": "sig", "alg": "RS256"})

    responses = [{"keys": [jwk_1]}, {"keys": [jwk_1, jwk_2]}]
    fetch_calls = 0

    class _Resp:
        def __init__(self, data: dict) -> None:
            self._data = data

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._data

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str):
            nonlocal fetch_calls
            payload = responses[min(fetch_calls, len(responses) - 1)]
            fetch_calls += 1
            return _Resp(payload)

    verifier = JWKSVerifier()
    verifier._jwks_url = "https://auth.example.invalid/auth/v1/.well-known/jwks.json"
    verifier._expected_issuer = "https://auth.example.invalid/auth/v1"
    monkeypatch.setattr("backend.core.jwks_verifier.httpx.AsyncClient", _Client)

    tok1 = jwt.encode(
        {
            "sub": "rsa-user",
            "email": "rsa@example.com",
            "aud": "authenticated",
            "iss": "https://auth.example.invalid/auth/v1",
            "exp": int(time.time()) + 300,
            "email_confirmed_at": 1000,
            "aal": "aal2",
        },
        priv_1,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    user1 = await verifier.verify_token(tok1)
    assert user1.user_id == "rsa-user"
    assert user1.mfa_verified is True
    assert fetch_calls == 1

    # Second call uses cache; rotated kid-2 forces refresh once
    user1_cached = await verifier.verify_token(tok1)
    assert user1_cached.user_id == "rsa-user"
    assert fetch_calls == 1

    tok2 = jwt.encode(
        {
            "sub": "rsa-user-2",
            "aud": "authenticated",
            "iss": "https://auth.example.invalid/auth/v1",
            "exp": int(time.time()) + 300,
        },
        priv_2,
        algorithm="RS256",
        headers={"kid": "kid-2"},
    )
    user2 = await verifier.verify_token(tok2)
    assert user2.user_id == "rsa-user-2"
    assert fetch_calls == 2

    # Reject alg=none forgery
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "evil", "exp": int(time.time()) + 60}).encode()).decode().rstrip("=")
    with pytest.raises(AuthError, match="algorithm"):
        await verifier.verify_token(f"{header}.{payload}.")

    # Reject tampered, expired, and bad audience HS256 tokens
    with pytest.raises(AuthError, match="signature"):
        await verifier.verify_token(_make_hs256_token(secret="wrong-secret-0000000000000000000000"))
    with pytest.raises(AuthError, match="expired"):
        await verifier.verify_token(_make_hs256_token(exp_delta=-30))
    with pytest.raises(AuthError, match="audience"):
        await verifier.verify_token(_make_hs256_token(aud="other"))


@pytest.mark.asyncio
async def test_jwks_refresh_is_coalesced_and_expired_keys_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    verifier = JWKSVerifier()
    verifier._jwks_url = "https://auth.example.invalid/jwks"
    clock = [100.0]
    monkeypatch.setattr("backend.core.jwks_verifier.time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    keys = {"known": object()}
    download = AsyncMock(side_effect=[keys, {}, ValueError("provider unavailable")])
    monkeypatch.setattr(verifier, "_download_keys", download)

    assert await verifier.fetch_jwks() == keys
    assert await asyncio.gather(*(verifier.fetch_jwks(force_refresh=True) for _ in range(5))) == [{}] * 5
    assert download.await_count == 2
    assert await verifier.fetch_jwks() == {}
    clock[0] += verifier._ttl_seconds + 1
    for _ in range(2):
        with pytest.raises(AuthError, match="temporarily unavailable"):
            await verifier.fetch_jwks()
    assert download.await_count == 3


def test_auth_endpoints_security_headers_and_secret_masking(isolated_app_env: Path) -> None:
    token = _make_hs256_token("alice", email="alice@example.com")
    admin_token = _make_hs256_token("admin-1", app_metadata={"is_admin": True})
    unconfirmed_token = _make_hs256_token("unconfirmed", email_confirmed=False)

    with TestClient(app) as client:
        for prefix in ("/api/auth", "/api/v1/auth"):
            assert client.get(f"{prefix}/me").status_code == 401
            # Ambient cookies must never authenticate API endpoints (Bearer-only parity)
            client.cookies.set("sb-access-token", token)
            assert client.get(f"{prefix}/me").status_code == 401
            assert client.get(f"{prefix}/verified-only").status_code == 401
            client.cookies.clear()
            me = client.get(f"{prefix}/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 200
            assert me.json()["user_id"] == "alice"
            assert me.json()["first_name"] == "Ada"
            assert me.headers["X-Content-Type-Options"] == "nosniff"
            assert me.headers["X-Frame-Options"] == "DENY"
            assert "default-src 'none'" in me.headers["Content-Security-Policy"]
            assert "X-Request-ID" in me.headers

            oauth = client.get(f"{prefix}/oauth/config")
            assert oauth.status_code == 200
            assert oauth.json()["google_client_id"] == "google-client-123"
            assert oauth.json()["scopes"] == {
                "google": "openid email profile",
                "github": "read:user user:email",
            }
            assert oauth.json()["terms_version"] == "1"
            assert cfg_mod.settings.supabase_secret_key not in oauth.text

            sess = client.get("/api/session", headers={"Authorization": f"Bearer {token}"})
            assert sess.status_code == 200
            assert "terms_version" in sess.json()

            verified_resp = client.post(f"{prefix}/verify-token", json={"token": token})
            assert verified_resp.status_code == 200 and verified_resp.json()["valid"] is True

            assert client.get(f"{prefix}/verified-only", headers={"Authorization": f"Bearer {unconfirmed_token}"}).status_code == 403
            assert client.get(f"{prefix}/admin-only", headers={"Authorization": f"Bearer {token}"}).status_code == 403
            unconfirmed_admin = _make_hs256_token("admin-unconf", email_confirmed=False, app_metadata={"is_admin": True})
            assert client.get(f"{prefix}/admin-only", headers={"Authorization": f"Bearer {unconfirmed_admin}"}).status_code == 403
            assert client.get(f"{prefix}/admin-only", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 200
            mfa_locked = _make_hs256_token("mfa-alice", aal="aal1", app_metadata={"mfa_required": True})
            mfa_resp = client.post(f"{prefix}/verify-token", json={"token": mfa_locked})
            assert mfa_resp.status_code == 403
            assert 'error="mfa_required"' in mfa_resp.headers.get("WWW-Authenticate", "")


def _client_with_addr(target_app, *, base_url: str, client_addr: tuple[str, int]) -> TestClient:
    if "client" in inspect.signature(TestClient.__init__).parameters:
        return TestClient(target_app, base_url=base_url, client=client_addr)

    async def asgi_with_client(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": client_addr}
        await target_app(scope, receive, send)

    return TestClient(asgi_with_client, base_url=base_url)


def test_offline_dev_is_loopback_only_and_refused_in_production(
    isolated_app_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cfg_mod.settings, "offline_dev", True)
    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(cfg_mod.settings, "host", "127.0.0.1")

    with _client_with_addr(app, base_url="http://localhost:8000", client_addr=("127.0.0.1", 50000)) as local:
        resp = local.get("/api/session")
        assert resp.status_code == 200
        assert resp.json()["offline"] is True
        assert local.get("/api/session", headers={"Origin": "https://evil.invalid"}).status_code == 401

    with _client_with_addr(app, base_url="http://localhost:8000", client_addr=("198.51.100.10", 50000)) as remote:
        assert remote.get("/api/session").status_code == 401

    bad_prod = cfg_mod.Settings(
        PUSHER_MODE="production",
        PUSHER_OFFLINE_DEV=True,
        DATABASE_URL="postgresql://postgres:pw@db.example.com:6543/postgres",
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_JWKS_URL="https://example.supabase.co/auth/v1/.well-known/jwks.json",
    )
    with pytest.raises(RuntimeError, match="PUSHER_OFFLINE_DEV=true"):
        cfg_mod.validate_runtime_settings(bad_prod)


def test_startup_rejects_invalid_modes_and_origins() -> None:
    with pytest.raises(RuntimeError, match="PUSHER_MODE"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(_env_file=None, PUSHER_MODE="prod"))
    for origin in ("*", "https://console.example.com/path", "https://user@console.example.com", "https://example.com:99999"):
        with pytest.raises(RuntimeError, match="ALLOWED_ORIGINS"):
            cfg_mod.validate_runtime_settings(cfg_mod.Settings(_env_file=None, ALLOWED_ORIGINS=[origin]))
    prod_base = dict(
        _env_file=None,
        PUSHER_MODE=" PRODUCTION ",
        DATABASE_URL="postgresql://localhost/pusher",
        SUPABASE_URL="https://auth.example.com",
        SUPABASE_JWKS_URL="https://auth.example.com/auth/v1/jwks",
        SUPABASE_PUBLISHABLE_KEY="sb_publishable_prod_valid_key",
        SUPABASE_SECRET_KEY="sb_secret_prod_valid_key",
        ALLOWED_ORIGINS=["https://console.example.com"],
    )
    prod = cfg_mod.Settings(**prod_base)
    assert prod.pusher_mode == "production"
    cfg_mod.validate_runtime_settings(prod)

    with pytest.raises(RuntimeError, match="SUPABASE_PUBLISHABLE_KEY"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(**{**prod_base, "SUPABASE_PUBLISHABLE_KEY": ""}))
    with pytest.raises(RuntimeError, match="SUPABASE_PUBLISHABLE_KEY"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(**{**prod_base, "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_your_key_here"}))
    with pytest.raises(RuntimeError, match="SUPABASE_SECRET_KEY"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(**{**prod_base, "SUPABASE_SECRET_KEY": ""}))
    with pytest.raises(RuntimeError, match="SUPABASE_SECRET_KEY"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(**{**prod_base, "SUPABASE_SECRET_KEY": "sb_secret_your_secret_key_here"}))
    with pytest.raises(RuntimeError, match="SUPABASE_JWT_SECRET"):
        cfg_mod.validate_runtime_settings(cfg_mod.Settings(**{**prod_base, "SUPABASE_JWT_SECRET": "sb_secret_prod_valid_key"}))


def test_unhandled_errors_do_not_log_exception_values(isolated_app_env, monkeypatch, caplog) -> None:
    def fail() -> None:
        raise RuntimeError("unstructured synthetic secret")

    monkeypatch.setattr("backend.api.system_router.host_ram_snapshot", fail)
    monkeypatch.setattr(logging.getLogger("pusher.api"), "propagate", True)
    with TestClient(app) as client:
        response = client.get("/api/system/limits?data=synthetic-private", headers={"X-Request-ID": "invalid.id"})
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] != "invalid.id"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "synthetic" not in response.text
    assert "synthetic" not in caplog.text
    failures = [record for record in caplog.records if record.getMessage() == "unhandled_exception"]
    assert {record.request_id for record in failures} == {response.headers["X-Request-ID"]}
    assert all(record.error_type == "RuntimeError" for record in failures)


def test_cgroup_container_ram_clamping_and_system_limits(
    isolated_app_env: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v2 = tmp_path / "memory.max"
    v1 = tmp_path / "memory.limit_in_bytes"
    v2.write_text("max\n", encoding="utf-8")
    v1.write_text(str(9223372036854771712), encoding="utf-8")
    assert cfg_mod.read_linux_cgroup_memory_mb(v2, v1) is None

    v2.write_text(str(1024 * 1024 * 1024), encoding="utf-8")  # 1,024 MB container
    cgroup_mb = cfg_mod.read_linux_cgroup_memory_mb(v2, v1)
    assert cgroup_mb == 1024

    # Even if bare-metal psutil says 64 GB, effective RAM clamps to 1,024 MB -> 768 MB max safe
    assert cfg_mod.max_safe_ram_budget_mb(65536, cgroup_mb) == 768

    class _FakeMem:
        total = 64 * 1024 * 1024 * 1024

    monkeypatch.setattr(system_limits.psutil, "virtual_memory", lambda: _FakeMem())
    monkeypatch.setattr(system_limits, "read_linux_cgroup_memory_mb", lambda: 1024)

    with TestClient(app) as client:
        resp = client.get("/api/system/limits")
        assert resp.status_code == 200
        body = resp.json()
        assert body["psutil_ram_mb"] == 65536
        assert body["cgroup_ram_limit_mb"] == 1024
        assert body["total_system_ram_mb"] == 1024
        assert body["max_safe_ram_mb"] == 768
        assert body["min_ram_floor_mb"] == 51
        assert body["fd_cap_pct"] == 70
        assert body["per_tenant_max_ram_mb"] == 768


def test_system_limits_unlock_by_live_host_ram_and_respect_production_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _HostMem:
        def __init__(self, total_mb: int, available_mb: int) -> None:
            self.total = total_mb * 1024 * 1024
            self.available = available_mb * 1024 * 1024

    monkeypatch.setattr(system_limits, "read_linux_cgroup_memory_mb", lambda: None)
    local_settings = cfg_mod.Settings(pusher_mode="local_dev", offline_dev=True)
    monkeypatch.setattr(system_limits, "settings", local_settings)

    # 16 GB laptop with 6 GB free unlocks 2 GB and 4 GB cleanly in local_dev
    monkeypatch.setattr(system_limits.psutil, "virtual_memory", lambda: _HostMem(16384, 6144))
    full_host = system_limits.host_ram_snapshot()
    assert full_host["hardware_safe_ram_mb"] == 4096
    assert full_host["psutil_available_ram_mb"] == 6144
    assert full_host["max_safe_ram_mb"] == 4096
    assert full_host["per_tenant_max_ram_mb"] == 4096
    assert full_host["per_tenant_max_vus"] == full_host["max_worker_vus"]
    sched = full_host["traffic_schedule"]
    assert sched["spike_base_ratio"] == system_limits.SPIKE_BASE_RATIO
    assert sched["spike_start_progress"] == system_limits.SPIKE_START_PROGRESS
    assert sched["spike_end_progress"] == system_limits.SPIKE_END_PROGRESS
    assert sched["stress_start_ratio"] == system_limits.STRESS_START_RATIO
    assert sched["soak_ratio"] == system_limits.SOAK_RATIO

    # 16 GB laptop with 2,400 MB free unlocks 2,048 MB while locking 4,096 MB
    monkeypatch.setattr(system_limits.psutil, "virtual_memory", lambda: _HostMem(16384, 2400))
    busy_host = system_limits.host_ram_snapshot()
    assert busy_host["hardware_safe_ram_mb"] == 4096
    assert busy_host["max_safe_ram_mb"] == 2400
    assert busy_host["per_tenant_max_ram_mb"] == 2400

    # Production mode still enforces configured per-tenant quota
    prod_settings = cfg_mod.Settings(
        pusher_mode="production",
        offline_dev=False,
        database_url="postgresql://postgres:pass@db.example.com:5432/postgres",
        supabase_url="https://example.supabase.co",
        supabase_jwks_url="https://example.supabase.co/auth/v1/.well-known/jwks.json",
        per_tenant_max_ram_mb=1024,
    )
    monkeypatch.setattr(system_limits, "settings", prod_settings)
    prod_host = system_limits.host_ram_snapshot()
    assert prod_host["max_safe_ram_mb"] == 2400
    assert prod_host["per_tenant_max_ram_mb"] == 1024


def test_profile_crud_51mb_floor_export_and_account_deletion(
    isolated_app_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice_headers = {"Authorization": f"Bearer {_make_hs256_token('alice', email='alice@example.com')}"}
    bob_headers = {"Authorization": f"Bearer {_make_hs256_token('bob', email='bob@example.com')}"}

    delete_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(supabase_admin, "delete_user", delete_mock)

    with TestClient(app) as client:
        seeded = client.get("/api/profile", headers=alice_headers)
        assert seeded.status_code == 200
        assert seeded.json()["full_name"] == "Ada Lovelace"
        # 51 MB floor + strict max_length validation (422 rather than silent truncation)
        assert client.put("/api/profile", headers=alice_headers, json={"default_ram_ceiling_mb": 50}).status_code == 422
        for field_name, limit in (
            ("full_name", 100), ("username", 50), ("role_title", 80),
            ("organization", 100), ("github_username", 60), ("bio_notes", 1000),
        ):
            oversized = client.put("/api/profile", headers=alice_headers, json={field_name: "x" * (limit + 1)})
            assert oversized.status_code == 422, f"{field_name} exceeded {limit} chars without 422"
        ok = client.put(
            "/api/profile?user_key=spoofed",
            headers={**alice_headers, "X-User-Key": "spoofed"},
            json={"full_name": "Alice Perf", "organization": "Pusher Cloud", "default_ram_ceiling_mb": 51},
        )
        assert ok.status_code == 200
        assert ok.json()["user_key"] == "supabase:alice"
        assert ok.json()["default_ram_ceiling_mb"] == 51
        assert seeded.json()["contact_email"] == ""
        for invalid in ("not-an-email", "alice@example..com", "name <alice@example.com>"):
            assert client.put("/api/profile", headers=alice_headers, json={"contact_email": invalid}).status_code == 422
        contact = "ops+alice@example.com"
        changed = client.put("/api/profile", headers=alice_headers, json={
            "contact_email": contact, "email": "spoofed@example.com",
        }).json()
        assert changed["contact_email"] == contact and changed["email"] == "alice@example.com"
        assert db_mod.db_get_profile("spoofed") is None
        for avatar in ("http://example.test/avatar.png", "https://name:secret@example.test/avatar.png", "javascript:alert(1)"):
            assert client.put("/api/profile", headers=alice_headers, json={"avatar_url": avatar}).status_code == 422
        avatar = "https://example.test/avatar.png"
        assert client.put("/api/profile", headers=alice_headers, json={"avatar_url": avatar}).json()["avatar_url"] == avatar
        assert client.put("/api/profile", headers=alice_headers, json={"avatar_url": ""}).json()["avatar_url"] == ""

        default = client.get("/api/traffic/config", headers=alice_headers).json()
        assert default["ram_limit_mb"] == 51 and default["virtual_users"] <= 5 and not default["is_staged"]
        staged = client.post("/api/traffic/config", headers=alice_headers, json={"ram_limit_mb": 150}).json()
        assert staged["ram_limit_mb"] == 150 and staged["is_staged"]
        assert client.get("/api/traffic/config", headers=alice_headers).json()["ram_limit_mb"] == 150
        assert client.get("/api/traffic/config", headers=bob_headers).json()["ram_limit_mb"] != 51

        # Partial update preserves organization and email
        partial = client.put("/api/profile", headers=alice_headers, json={"full_name": "Alice Updated"})
        assert partial.status_code == 200
        assert partial.json()["organization"] == "Pusher Cloud"
        assert partial.json()["email"] == "alice@example.com"
        assert partial.json()["contact_email"] == contact
        assert client.get("/api/profile", headers=alice_headers).json()["full_name"] == "Alice Updated"

        # Tenant isolation from bob
        bob_prof = client.get("/api/profile", headers=bob_headers).json()
        assert bob_prof["user_key"] == "supabase:bob"
        assert bob_prof["full_name"] != "Alice Updated"
        assert bob_prof["contact_email"] == ""

        # Data export (Clause #85)
        for index in range(101):
            db_mod.db_save_run({"run_id": f"RUN-ALICE-EXP-{index}", "guard_id": "PG-1"}, "supabase:alice")
        exported = client.get("/api/profile/export", headers=alice_headers)
        assert exported.status_code == 200
        exp_data = exported.json()
        assert exp_data["operator_id"] == "supabase:alice"
        assert exp_data["profile"]["full_name"] == "Alice Updated"
        assert exp_data["profile"]["contact_email"] == contact
        assert len(exp_data["test_runs"]) == 101
        assert len({entry["run_id"] for entry in exp_data["test_runs"]}) == 101
        assert client.put("/api/profile", headers=alice_headers, json={"contact_email": ""}).json()["contact_email"] == ""

        # Burn guard tombstone survives account deletion (Clause #13 + #84)
        db_mod.db_burn_guard("PG-PERM-BURN", "MANUAL_KILL")
        db_mod.db_record_dlq("test_run", "failed-fixture", "supabase:alice", {}, "fixture")
        delete_mock.return_value = False
        assert client.delete("/api/profile", headers=alice_headers).status_code == 503
        assert client.get("/api/profile", headers=alice_headers).status_code == 200
        delete_mock.return_value = None
        assert client.delete("/api/profile", headers=alice_headers).status_code == 503
        assert client.get("/api/profile", headers=alice_headers).status_code == 403
        assert client.get("/api/auth/me", headers=alice_headers).status_code == 403
        assert db_mod.db_get_profile("supabase:alice") is not None
        delete_mock.reset_mock()
        delete_mock.return_value = True
        deleted = client.delete("/api/profile", headers=alice_headers)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert deleted.json()["supabase_auth_deleted"] is True
        delete_mock.assert_awaited_once_with("supabase:alice")
        assert db_mod.db_get_profile("supabase:alice") is None
        assert db_mod.db_is_guard_burned("PG-PERM-BURN") is not None
        assert not db_mod.db_list_dlq()
        assert client.get("/api/profile", headers=alice_headers).status_code == 403
        assert client.get("/api/profile", headers=bob_headers).status_code == 200


def test_healthz_readyz_rate_limiter_and_redacted_json_logs(
    isolated_app_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app) as client:
        assert client.get("/healthz").json()["status"] == "alive"
        assert client.get("/readyz").json() == {
            "status": "ready",
            "database": "local_dev_sqlite",
            "execution_location": "local_pc",
        }

        # Simulate PostgreSQL outage on /readyz -> 503
        monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "production")
        monkeypatch.setattr(cfg_mod.settings, "database_url", "postgresql://postgres:pw@db.example.com:6543/postgres")
        monkeypatch.setattr("backend.main.ping_pg_pool", AsyncMock(return_value=False))
        down = client.get("/readyz")
        assert down.status_code == 503
        assert down.json()["database"] == "unavailable"

    # Rate limiter bounded keys + blocking
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=60, max_tracked_keys=5)
    for idx in range(7):
        assert limiter.is_allowed(f"ip-{idx}") is True
    assert len(limiter._history) <= 5
    assert limiter.is_allowed("ip-6") is True
    assert limiter.is_allowed("ip-6") is True
    assert limiter.is_allowed("ip-6") is False

    # Structured JSON log scrubbing
    raw = "Authorization: Bearer super.jwt.token apikey=sb_secret_abc123 password=hunter2"
    scrubbed = redact_sensitive_text(raw)
    assert "super.jwt.token" not in scrubbed
    assert "sb_secret_abc123" not in scrubbed
    assert "hunter2" not in scrubbed

    formatter = JsonLogFormatter()
    record = logging.LogRecord("pusher.api", logging.INFO, __file__, 1, raw, (), None)
    record.user_id = redact_user_id("supabase:alice-uuid")
    record.request_id = "req-123"
    parsed = json.loads(formatter.format(record))
    assert parsed["user_id"].startswith("op:")
    assert "alice-uuid" not in parsed["user_id"]
    assert "super.jwt.token" not in parsed["msg"]


def test_mfa_assurance_enforced_server_side_for_rest_and_ws(
    isolated_app_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    monkeypatch.setattr(cfg_mod.settings, "supabase_publishable_key", "sb_publishable_mfa_test")
    aal1_tok = _make_hs256_token("alice", email="alice@example.com", aal="aal1")
    aal2_tok = _make_hs256_token("alice", email="alice@example.com", aal="aal2")
    claim_locked_tok = _make_hs256_token(
        "bob", email="bob@example.com", aal="aal1", app_metadata={"mfa_enabled": True}
    )

    lookups = 0

    class _MockResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "https://auth.example.invalid"), response=httpx.Response(self.status_code))

        def json(self) -> dict:
            return self._payload

    user_factors: list[dict] = [{"id": "fac-1", "factor_type": "totp", "status": "verified"}]
    fail_network = False

    class _MockClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str, headers: dict | None = None):
            nonlocal lookups
            lookups += 1
            if fail_network:
                raise httpx.ConnectError("gotrue down")
            return _MockResp(200, {"id": "alice", "email_confirmed_at": "2026-01-01T00:00:00Z", "factors": user_factors})

    monkeypatch.setattr("backend.api.auth_deps.httpx.AsyncClient", _MockClient)

    with TestClient(app) as client:
        # Claim/app_metadata flag rejects aal1 even without querying GoTrue
        claim_resp = client.get("/api/session", headers={"Authorization": f"Bearer {claim_locked_tok}"})
        assert claim_resp.status_code == 403
        assert 'error="mfa_required"' in claim_resp.headers.get("WWW-Authenticate", "")
        assert lookups == 0

        # Enrolled factor on Supabase rejects aal1 REST + WS
        for _ in range(2):
            denied = client.get("/api/session", headers={"Authorization": f"Bearer {aal1_tok}"})
            assert denied.status_code == 403
            assert 'error="mfa_required"' in denied.headers.get("WWW-Authenticate", "")
        assert lookups == 1  # cached cleanly for identical token digest
        assert client.get("/api/profile", headers={"Authorization": f"Bearer {aal1_tok}"}).status_code == 403

        with pytest.raises(Exception):
            with client.websocket_connect("/api/load/ws", subprotocols=["bearer", aal1_tok]):
                pass

        # Upgraded aal2 session succeeds cleanly with zero extra GoTrue factor calls
        ok = client.get("/api/session", headers={"Authorization": f"Bearer {aal2_tok}"})
        assert ok.status_code == 200
        assert ok.json()["mfa_verified"] is True
        assert lookups == 1

        # Production mode fails closed (503) if Supabase user factor lookup is unreachable
        auth_deps.clear_auth_lookup_cache()
        monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "production")
        monkeypatch.setattr("backend.api.auth_deps.operator_deletion", AsyncMock(return_value=None))
        fail_network = True
        down = client.get("/api/session", headers={"Authorization": f"Bearer {aal1_tok}"})
        assert down.status_code == 503
