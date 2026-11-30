import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest


spec = importlib.util.spec_from_file_location(
    "staging_preflight", Path(__file__).resolve().parents[1] / "verification" / "staging_preflight.py"
)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

HOST = "staging.example.invalid"
STAGING = "a" * 20
PRODUCTION = "b" * 20
AUTH = f"https://{STAGING}.supabase.co"
PUBLIC_KEY = "sb_publishable_staging-fixture"
SECRET_KEY = "sb_secret_staging-fixture"
DSN = (f"postgresql://postgres.{STAGING}:fixture%40pass@"
       "aws-0-stage.pooler.supabase.com:5432/postgres?sslmode=verify-full")


@pytest.fixture
def model():
    return {"services": {
        "backend": {"environment": {
            "DATABASE_URL": DSN, "SUPABASE_URL": AUTH,
            "SUPABASE_JWKS_URL": f"{AUTH}/auth/v1/.well-known/jwks.json",
            "SUPABASE_PUBLISHABLE_KEY": PUBLIC_KEY, "SUPABASE_SECRET_KEY": SECRET_KEY,
            "PUSHER_MODE": "production", "PUSHER_OFFLINE_DEV": "false",
            "ALLOWED_ORIGINS": json.dumps([f"https://{HOST}"]),
        }},
        "console": {
            "environment": {"PUSHER_DOMAIN": HOST, "SUPABASE_URL": AUTH},
            "build": {"args": {"VITE_SUPABASE_URL": AUTH, "VITE_SUPABASE_ANON_KEY": PUBLIC_KEY}},
        },
    }}


def validate(model, hostname=HOST, production_ref=PRODUCTION):
    return preflight.validate_staging(model, hostname=hostname, project_ref=STAGING, production_ref=production_ref)


def test_accepts_staging_config_and_rejects_production_project_or_invalid_hostname(model):
    assert validate(model) == []
    assert any("must be different" in error for error in validate(model, production_ref=STAGING))
    for hostname in ("localhost", "staging.localhost", "127.0.0.1", "https://staging.example.invalid"):
        assert any("staging hostname" in error for error in validate(model, hostname=hostname))


def test_accepts_provider_assigned_hostname(model):
    hostname = "vm-assigned.example.invalid"
    model["services"]["console"]["environment"]["PUSHER_DOMAIN"] = hostname
    model["services"]["backend"]["environment"]["ALLOWED_ORIGINS"] = json.dumps([f"https://{hostname}"])
    assert validate(model, hostname=hostname) == []


@pytest.mark.parametrize("dsn", [
    DSN.replace(STAGING, PRODUCTION), DSN.replace("verify-full", "require"),
    DSN.replace("5432", "6543"), DSN + "&sslmode=disable", DSN + "&host=example.invalid",
    DSN.replace("fixture%40pass", "your-db-password"), "postgresql://[invalid/path",
])
def test_rejects_mismatched_or_insecure_dsn(model, dsn):
    model["services"]["backend"]["environment"]["DATABASE_URL"] = dsn
    assert any("DATABASE_URL" in error for error in validate(model))


def test_auth_or_console_key_mismatch_is_rejected(model):
    env = model["services"]["backend"]["environment"]
    env["SUPABASE_JWKS_URL"] = f"https://{PRODUCTION}.supabase.co/jwks"
    env["SUPABASE_JWT_SECRET"] = "fixture-jwt-secret"
    model["services"]["console"]["build"]["args"]["VITE_SUPABASE_ANON_KEY"] = SECRET_KEY
    errors = validate(model)
    assert any("JWKS" in error for error in errors)
    assert any("token verification" in error for error in errors)
    assert any("public Supabase" in error for error in errors)
    assert all(SECRET_KEY not in error for error in errors)


def test_cli_uses_the_same_private_environment_before_start(tmp_path, monkeypatch, model, capsys):
    env_file = tmp_path / ".env.staging.local"
    env_file.touch()
    calls = []

    def compose(command, **kwargs):
        calls.append((command, kwargs["env"]["PUSHER_BACKEND_ENV_FILE"]))
        return CompletedProcess(command, 0, stdout=json.dumps(model))

    monkeypatch.setattr(preflight.subprocess, "run", compose)
    args = ["--hostname", HOST, "--staging-project-ref", STAGING, "--production-project-ref", PRODUCTION,
            "--env-file", str(env_file), "--up"]
    assert preflight.main(args) == 0
    assert calls[0][0][-3:] == ["config", "--format", "json"]
    assert calls[1][0][-6:] == ["up", "-d", "--build", "--wait", "--wait-timeout", "120"]
    assert calls[0][0][:-3] == calls[1][0][:-6]
    assert calls[0][1] == calls[1][1] == str(env_file)

    calls.clear()
    model["services"]["backend"]["environment"]["DATABASE_URL"] = "invalid"
    assert preflight.main(args) == 1
    assert len(calls) == 1
    assert SECRET_KEY not in capsys.readouterr().err

    monkeypatch.setattr(preflight.subprocess, "run", lambda *a, **kw: CompletedProcess(a, 1, stderr=SECRET_KEY))
    assert preflight.main(args) == 1
    assert SECRET_KEY not in capsys.readouterr().err
