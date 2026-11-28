"""Backend configuration, container cgroup RAM detection, and strict production env guards."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT_DIR / ".env"

MAX_RAM_BUDGET_MB = 4 * 1024
MIN_RAM_FLOOR_MB = 51
_CGROUP_V2_PATH = Path("/sys/fs/cgroup/memory.max")
_CGROUP_V1_PATH = Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")


def read_linux_cgroup_memory_mb(
    v2_path: Path = _CGROUP_V2_PATH,
    v1_path: Path = _CGROUP_V1_PATH,
) -> int | None:
    """Return Linux container memory limit in MB when cgroup limits are configured."""
    for path in (v2_path, v1_path):
        try:
            raw = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not raw or raw.lower() == "max":
            continue
        try:
            limit_bytes = int(raw)
        except ValueError:
            continue
        # Filter out kernel sentinel values (~2^63) indicating unlimited cgroup v1
        if 0 < limit_bytes < (1 << 60):
            return max(1, int(limit_bytes // (1024 * 1024)))
    return None


def effective_host_ram_mb(
    psutil_total_mb: int,
    cgroup_limit_mb: int | None = None,
) -> int:
    """Clamp reported RAM against container cgroup quota so PaaS/Docker nodes never OOMKill."""
    if cgroup_limit_mb is not None and cgroup_limit_mb > 0:
        return max(1, min(int(psutil_total_mb), int(cgroup_limit_mb)))
    return max(1, int(psutil_total_mb))


def max_safe_ram_budget_mb(total_ram_mb: int, cgroup_limit_mb: int | None = None) -> int:
    """Apply 75% effective-RAM rule capped at 4,096 MB (memory_management.md Rule 3.1)."""
    effective_mb = effective_host_ram_mb(total_ram_mb, cgroup_limit_mb)
    return min(MAX_RAM_BUDGET_MB, int(effective_mb * 0.75))


class Settings(BaseSettings):
    # Supabase & PostgreSQL Persistence
    database_url: str = Field(default="", alias="DATABASE_URL")
    require_postgres: bool = Field(default=False, alias="PUSHER_REQUIRE_POSTGRES")
    db_pool_min_size: int = Field(default=2, ge=1, le=50, alias="DB_POOL_MIN_SIZE")
    db_pool_max_size: int = Field(default=20, ge=1, le=100, alias="DB_POOL_MAX_SIZE")

    supabase_url: str = Field(default="", alias="SUPABASE_URL")
    supabase_publishable_key: str = Field(default="", alias="SUPABASE_PUBLISHABLE_KEY")
    supabase_secret_key: str = Field(default="", alias="SUPABASE_SECRET_KEY")
    supabase_jwt_secret: str = Field(default="", alias="SUPABASE_JWT_SECRET")
    supabase_jwks_url: str = Field(default="", alias="SUPABASE_JWKS_URL")

    # OAuth Configuration
    google_client_id: str = Field(default="", alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", alias="GOOGLE_CLIENT_SECRET")
    github_client_id: str = Field(default="", alias="GITHUB_CLIENT_ID")
    github_client_secret: str = Field(default="", alias="GITHUB_CLIENT_SECRET")

    # Application Mode & Host Settings
    pusher_mode: str = Field(default="local_dev", alias="PUSHER_MODE")
    port: int = Field(default=8000, ge=1, le=65535, alias="PORT")
    host: str = Field(default="127.0.0.1", alias="HOST")
    database_path: Path | None = Field(default=None, alias="PUSHER_DB_PATH")
    offline_dev: bool = Field(default=False, alias="PUSHER_OFFLINE_DEV")
    sandbox_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:8080", "http://localhost:8080"],
        alias="PUSHER_SANDBOX_ORIGINS",
    )

    # Multi-Tenant Fair-Use Ceilings
    per_tenant_max_ram_mb: int = Field(default=1024, ge=MIN_RAM_FLOOR_MB, le=MAX_RAM_BUDGET_MB, alias="PUSHER_PER_TENANT_MAX_RAM_MB")
    per_tenant_max_vus: int = Field(default=2250, ge=1, alias="PUSHER_PER_TENANT_MAX_VUS")

    # Strict CORS Origins (zero wildcards)
    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        alias="ALLOWED_ORIGINS",
    )

    auth_rate_limit_per_minute: int = 60
    jwks_cache_ttl_seconds: int = 3600

    model_config = {
        "env_file": str(ENV_FILE) if ENV_FILE.exists() else None,
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }

    @field_validator("pusher_mode")
    @classmethod
    def _normalize_mode(cls, value: str) -> str:
        return value.strip().lower()

    @property
    def is_production(self) -> bool:
        return self.pusher_mode.strip().lower() == "production"

    @property
    def uses_postgres(self) -> bool:
        return self.database_url.strip().lower().startswith(("postgresql://", "postgres://"))

    def resolved_sqlite_path(self) -> Path:
        if self.database_path is not None:
            return self.database_path.resolve()
        return (ROOT_DIR / "backend" / "pusher_runs.db").resolve()


def validate_database_settings(cfg: Settings) -> None:
    """Validate hosted PostgreSQL configuration before opening a connection."""
    if cfg.is_production and not cfg.uses_postgres:
        raise RuntimeError(
            "PUSHER_MODE=production requires a valid PostgreSQL DATABASE_URL (Supabase pooler); SQLite is prohibited."
        )
    if cfg.require_postgres and not cfg.uses_postgres:
        raise RuntimeError("Set DATABASE_URL to the Supabase PostgreSQL connection string. For a local sandbox, use --offline.")
    if cfg.database_url.strip() and not cfg.uses_postgres:
        raise RuntimeError("DATABASE_URL must be a PostgreSQL connection string.")
    if cfg.uses_postgres and any(placeholder in unquote(cfg.database_url).lower() for placeholder in (
        "[your-database-password]", "your-db-password", "[your-password]",
    )):
        raise RuntimeError("Replace the database password placeholder in DATABASE_URL before connecting.")
    if cfg.db_pool_min_size > cfg.db_pool_max_size:
        raise RuntimeError("DB_POOL_MIN_SIZE cannot exceed DB_POOL_MAX_SIZE.")


def validate_runtime_settings(cfg: Settings) -> None:
    """Validate full startup configuration before serving production traffic."""
    if cfg.pusher_mode not in {"local_dev", "production"}:
        raise RuntimeError("PUSHER_MODE must be local_dev or production.")
    validate_database_settings(cfg)
    if cfg.is_production:
        if cfg.offline_dev:
            raise RuntimeError("PUSHER_OFFLINE_DEV=true is strictly forbidden when PUSHER_MODE=production.")
        if not cfg.supabase_url.strip() or not cfg.supabase_jwks_url.strip():
            raise RuntimeError("PUSHER_MODE=production requires SUPABASE_URL and SUPABASE_JWKS_URL.")
        if not _valid_web_url(cfg.supabase_url.rstrip("/"), https_only=True, origin_only=True) or not _valid_web_url(
            cfg.supabase_jwks_url, https_only=True, origin_only=False,
        ):
            raise RuntimeError("Configure valid HTTPS URLs for Supabase Auth and JWKS.")
        if not cfg.allowed_origins:
            raise RuntimeError("Configure at least one HTTPS browser origin in ALLOWED_ORIGINS.")
    if any(not _valid_web_url(value, https_only=cfg.is_production, origin_only=True) for value in cfg.allowed_origins):
        raise RuntimeError("ALLOWED_ORIGINS must contain exact web origins. Production requires HTTPS.")


def _valid_web_url(value: str, *, https_only: bool, origin_only: bool) -> bool:
    if any(char.isspace() or ord(char) < 32 for char in value) or any(char in value for char in ("*", "\\", "?", "#")):
        return False
    try:
        url = urlsplit(value)
        schemes = {"https"} if https_only else {"http", "https"}
        return (
            url.scheme in schemes and bool(url.hostname) and url.username is None
            and url.port != 0 and (not origin_only or (not url.path and not url.netloc.endswith(":")))
        )
    except ValueError:
        return False


settings = Settings()
