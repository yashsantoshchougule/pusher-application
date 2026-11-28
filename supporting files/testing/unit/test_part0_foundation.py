"""Part 0 foundation guardrails, dependency lock, and boundary verification tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[3]

BANNED_PACKAGES = {
    "playwright",
    "puppeteer",
    "selenium",
    "pyppeteer",
    "chromium",
    "openai",
    "anthropic",
    "langchain",
    "llama-index",
    "chromadb",
    "stripe",
}


def test_required_part0_files_and_directories_exist() -> None:
    required_paths = [
        ROOT / ".gitignore",
        ROOT / ".env.example",
        ROOT / ".python-version",
        ROOT / "pyproject.toml",
        ROOT / "uv.lock",
        ROOT / "backend" / "__init__.py",
        ROOT / "backend" / "requirements.txt",
        ROOT / "backend" / "api" / "__init__.py",
        ROOT / "backend" / "core" / "__init__.py",
        ROOT / "migrations" / "versions",
        ROOT / "frontend" / ".env.example",
        ROOT / "frontend" / "package.json",
        ROOT / "frontend" / "package-lock.json",
        ROOT / "frontend" / "src" / "components",
        ROOT / "frontend" / "src" / "lib",
        ROOT / "frontend" / "src" / "pages",
        ROOT / "frontend" / "src" / "utils",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required_paths if not p.exists()]
    assert missing == [], f"Missing Part 0 deliverables: {missing}"


def test_gitignore_blocks_secrets_local_dbs_and_artifacts() -> None:
    content = (ROOT / ".gitignore").read_text(encoding="utf-8")
    required_entries = {
        ".env",
        ".env.local",
        ".env.*.local",
        "*.db",
        "*.sqlite",
        "*.sqlite3",
        ".venv/",
        "node_modules/",
        "frontend/node_modules/",
        "frontend/dist/",
        "__pycache__/",
        "*.pyc",
        ".pytest_cache/",
        "*.log",
        "pusher_guard*.py",
        "*.hprof",
        "*.heapsnapshot",
    }
    lines = {line.strip() for line in content.splitlines() if line.strip() and not line.strip().startswith("#")}
    missing = sorted(required_entries - lines)
    assert missing == [], f".gitignore missing required entries: {missing}"


def test_env_examples_isolate_secrets_and_client_vars() -> None:
    backend_env = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "PUSHER_MODE=local_dev",
        "PUSHER_OFFLINE_DEV=false",
        "DATABASE_URL=",
        "SUPABASE_URL=",
        "SUPABASE_JWKS_URL=",
        "ALLOWED_ORIGINS=",
    ):
        assert key in backend_env, f".env.example missing {key}"

    frontend_env = (ROOT / "frontend" / ".env.example").read_text(encoding="utf-8")
    frontend_keys = [
        line.split("=", 1)[0].strip()
        for line in frontend_env.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    ]
    assert "VITE_SUPABASE_URL" in frontend_keys
    assert "VITE_SUPABASE_ANON_KEY" in frontend_keys
    for key in frontend_keys:
        assert key.startswith("VITE_"), f"Frontend env var must use VITE_ prefix: {key}"
        for forbidden_secret in ("SECRET", "PASSWORD", "DATABASE_URL", "JWT"):
            assert forbidden_secret not in key, f"Forbidden secret key {key} in frontend/.env.example"


def test_pyproject_and_package_json_enforce_stack_and_yagni_bans() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject["project"]["dependencies"]
    dev_deps = pyproject["dependency-groups"]["dev"]
    all_py = "\n".join([*deps, *dev_deps]).lower()

    for required in ("aiohttp", "asyncpg", "fastapi", "reportlab", "psutil", "pyjwt", "uvicorn", "pytest"):
        assert required in all_py, f"pyproject.toml missing required dependency {required}"

    for banned in BANNED_PACKAGES:
        assert not re.search(rf"\b{re.escape(banned)}\b", all_py), f"Banned package '{banned}' found in pyproject.toml"

    assert pyproject["tool"]["pytest"]["ini_options"]["testpaths"] == ["supporting files/testing/unit"]

    pkg = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    all_js_deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    for required_js in ("react", "react-dom", "vite", "tailwindcss", "@supabase/supabase-js", "lucide-react"):
        assert required_js in all_js_deps, f"frontend/package.json missing {required_js}"

    for banned in BANNED_PACKAGES:
        assert all(banned not in name.lower() for name in all_js_deps), f"Banned JS package '{banned}' found"


def test_no_test_files_inside_application_source_trees() -> None:
    for source_dir in (ROOT / "backend", ROOT / "frontend" / "src"):
        bad_files = [
            str(p.relative_to(ROOT))
            for p in source_dir.rglob("*")
            if p.is_file() and (
                p.name.startswith("test_")
                or p.name.endswith(("_test.py", ".test.js", ".test.jsx", ".test.mjs", ".spec.js", ".spec.jsx"))
            )
        ]
        assert bad_files == [], f"Tests must reside in supporting files/testing/, found: {bad_files}"
