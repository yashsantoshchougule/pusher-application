"""Validate the dedicated staging Compose configuration before starting it."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, unquote, urlsplit


ROOT = Path(__file__).resolve().parents[3]
PROJECT_REF = re.compile(r"[a-z0-9]{20}")
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS_HOST = re.compile(rf"(?:{DNS_LABEL}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?")


def validate_staging(model, *, hostname, project_ref, production_ref):
    """Return field-level errors without including any supplied values."""
    errors = []
    if not DNS_HOST.fullmatch(hostname) or len(hostname) > 253 or hostname.endswith(".localhost"):
        errors.append("Use a fully qualified staging hostname.")
    if not PROJECT_REF.fullmatch(project_ref) or not PROJECT_REF.fullmatch(production_ref):
        errors.append("Use exact staging and production Supabase project references.")
    if project_ref == production_ref:
        errors.append("Staging and production Supabase projects must be different.")

    services = model.get("services", {})
    backend = services.get("backend", {})
    console = services.get("console", {})
    env = backend.get("environment", {})
    auth_url = f"https://{project_ref}.supabase.co"
    public_key = env.get("SUPABASE_PUBLISHABLE_KEY") or ""
    secret_key = env.get("SUPABASE_SECRET_KEY") or ""
    if env.get("SUPABASE_URL") != auth_url or env.get("SUPABASE_JWKS_URL") != f"{auth_url}/auth/v1/.well-known/jwks.json":
        errors.append("SUPABASE_URL and SUPABASE_JWKS_URL must use the staging project.")
    if env.get("SUPABASE_JWT_SECRET"):
        errors.append("Use only the staging project's JWKS for token verification.")
    if not (
        public_key.startswith("sb_publishable_") and public_key.removeprefix("sb_publishable_") not in ("", "your_key_here")
        and secret_key.startswith("sb_secret_") and secret_key.removeprefix("sb_secret_") not in ("", "your_secret_key_here")
    ):
        errors.append("Set the staging Supabase publishable key and backend secret key.")
    if env.get("PUSHER_MODE") != "production" or env.get("PUSHER_OFFLINE_DEV") != "false":
        errors.append("The staging backend must use production mode with offline access disabled.")
    if env.get("ALLOWED_ORIGINS") != json.dumps([f"https://{hostname}"]):
        errors.append("ALLOWED_ORIGINS must contain only the staging HTTPS origin.")
    if backend.get("ports") or backend.get("network_mode") == "host":
        errors.append("Keep the staging backend on the private Compose network.")

    if console.get("environment") != {"PUSHER_DOMAIN": hostname, "SUPABASE_URL": auth_url}:
        errors.append("The console environment must contain only the staging hostname and public Auth URL.")
    if console.get("build", {}).get("args") != {
        "VITE_SUPABASE_URL": auth_url,
        "VITE_SUPABASE_ANON_KEY": public_key,
    }:
        errors.append("The console build must receive only the matching staging public Supabase settings.")

    if not valid_staging_dsn(env.get("DATABASE_URL") or "", project_ref):
        errors.append("DATABASE_URL must use the staging session pooler with sslmode=verify-full.")
    return errors


def valid_staging_dsn(dsn, project_ref):
    if not dsn or any(char.isspace() for char in dsn):
        return False
    try:
        url = urlsplit(dsn)
        options = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
        role, separator, ref = unquote(url.username or "").rpartition(".")
        password = unquote(url.password or "")
        return bool(
            url.scheme in ("postgresql", "postgres")
            and (url.hostname or "").endswith(".pooler.supabase.com")
            and url.port == 5432
            and separator and role and ref == project_ref
            and password and password.lower() not in ("your-db-password", "[your-database-password]", "[your-password]")
            and url.path == "/postgres" and not url.fragment
            and not (options.keys() - {"sslmode", "sslrootcert"})
            and options.get("sslmode") == ["verify-full"]
            and len(options.get("sslrootcert", [])) <= 1
        )
    except ValueError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--staging-project-ref", required=True)
    parser.add_argument("--production-project-ref", required=True)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.staging.local")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--up", action="store_true", help="Start the Compose stack after the checks pass.")
    action.add_argument("--check-database", action="store_true", help="Check the staging database without writing to it.")
    args = parser.parse_args(argv)

    env_file = args.env_file.resolve()
    if not env_file.is_file():
        print("Staging environment file is missing.", file=sys.stderr)
        return 1
    process_env = dict(os.environ, PUSHER_BACKEND_ENV_FILE=str(env_file))
    compose = ["docker", "compose", "--project-name", "pusher-staging", "--env-file", str(env_file),
               "--file", str(ROOT / "compose.yaml")]
    try:
        config = subprocess.run([*compose, "config", "--format", "json"], cwd=ROOT, env=process_env,
                                capture_output=True, text=True, encoding="utf-8", check=False)
        if config.returncode:
            print("Compose could not resolve the staging configuration. Check the environment file and required values.", file=sys.stderr)
            return 1
        model = json.loads(config.stdout)
    except (OSError, ValueError):
        print("Could not read the resolved staging Compose configuration.", file=sys.stderr)
        return 1

    errors = validate_staging(model, hostname=args.hostname, project_ref=args.staging_project_ref,
                              production_ref=args.production_project_ref)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("Staging preflight passed.", flush=True)
    if args.check_database:
        sys.path.insert(0, str(ROOT))
        try:
            from check_staging_database import check_database
        except ImportError:
            print("Run --check-database with the project's Python dependencies installed.", file=sys.stderr)
            return 1
        return check_database(model["services"]["backend"]["environment"]["DATABASE_URL"])
    if not args.up:
        return 0

    try:
        started = subprocess.run([*compose, "up", "-d", "--build", "--wait", "--wait-timeout", "120"],
                                 cwd=ROOT, env=process_env, capture_output=True, check=False)
    except OSError:
        print("Docker Compose could not start the staging services.", file=sys.stderr)
        return 1
    if started.returncode:
        print("Staging startup failed. Check container status and logs on the staging host.", file=sys.stderr)
        return 1
    print("Staging Compose services started.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
