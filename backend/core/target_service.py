"""Target verification, 8 KB project name probe, and sealed 48h pusher_guard.py service."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
import difflib
import hashlib
import hmac
import html
import json
import re
import secrets
import time
from typing import Any
import urllib.parse
import zlib

import httpx

from backend.core.config import settings
from backend.core.database import (
    db_burn_guard,
    db_clear_current_guard,
    db_count_owned_revoked_guards,
    db_get_active_target,
    db_get_daily_generations_count,
    db_is_guard_burned,
    db_issue_guard_atomically,
    db_save_active_target,
    db_update_active_project_name,
    db_verify_current_guard,
    get_postgres_repository,
    get_sqlite_connection,
)
from backend.core.db_async import run_db_read, run_db_write
from backend.core.db_shared import GuardActiveConflictError, GuardIdentifierConflictError, GuardQuotaExceededError, clean_project_name
from backend.core.dry_run_control import cancel_guard_dry_runs
from backend.core.request_owner import request_owner
from backend.core.target_policy import (
    DestinationError,
    bound_target,
    origin,
    parse_target,
    resolve_addresses,
    sandbox_target,
    target_client,
)

_GUARD_STOP_HOOK: Callable[[str, str], Awaitable[None]] | None = None


def register_guard_stop_hook(hook: Callable[[str, str], Awaitable[None]]) -> None:
    """Register RunManager active-run stop callback when Part 4 load engine initializes."""
    global _GUARD_STOP_HOOK
    _GUARD_STOP_HOOK = hook


async def count_owned_revoked_guards(owner_id: str) -> int:
    repo = get_postgres_repository()
    if repo is None:
        return await run_db_read(db_count_owned_revoked_guards, owner_id)
    return await repo.count_owned_revoked_guards(owner_id)


async def stop_runs_for_revoked_guard(owner_id: str, guard_id: str | None) -> None:
    if guard_id and _GUARD_STOP_HOOK is not None:
        await _GUARD_STOP_HOOK(owner_id, guard_id)


def hash_device_id(device_id: str | None) -> str:
    """Return deterministic 16-char SHA-256 fingerprint prefix of incoming device ID."""
    if not device_id or not str(device_id).strip():
        device_id = "DEV-DEFAULT-CREATOR"
    return hashlib.sha256(str(device_id).strip().encode("utf-8")).hexdigest()[:16]


def normalize_guard_device(device_id: str | None) -> str | None:
    device = (device_id or "").strip()
    if len(device) > 256 or any(not 33 <= ord(char) <= 126 for char in device):
        raise DestinationError("The Guard device ID is invalid.")
    if not device and (settings.is_production or settings.is_local_app):
        raise DestinationError("A Guard device ID is required.")
    return device or None


def burn_guard_id(
    guard_id: str,
    reason: str,
    creator_device_hash: str | None = None,
    offending_device_hash: str | None = None,
) -> dict[str, Any]:
    """Synchronously record a burned Guard ID in local_dev tombstone registry."""
    if not guard_id:
        return {}
    res = db_burn_guard(
        guard_id=guard_id,
        burn_reason=reason,
        creator_device_hash=creator_device_hash,
        offending_device_hash=offending_device_hash,
    )
    cancel_guard_dry_runs(guard_id, expired=reason == "EXPIRED_48H")
    store = active_target()
    store.revoked_guard_ids.add(guard_id)
    store.last_revoked_guard_id = guard_id
    store.last_burn_reason = reason
    return res


async def async_burn_guard_id(
    guard_id: str,
    reason: str,
    creator_device_hash: str | None = None,
    offending_device_hash: str | None = None,
) -> dict[str, Any]:
    """Record a burned Guard ID cleanly across Postgres or local_dev fallback."""
    if not guard_id:
        return {}
    repo = get_postgres_repository()
    if repo is None:
        res = await run_db_write(
            db_burn_guard,
            guard_id=guard_id,
            burn_reason=reason,
            creator_device_hash=creator_device_hash,
            offending_device_hash=offending_device_hash,
        )
    else:
        res = await repo.burn_guard(
            guard_id=guard_id,
            burn_reason=reason,
            creator_device_hash=creator_device_hash,
            offending_device_hash=offending_device_hash,
        )
    cancel_guard_dry_runs(guard_id, expired=reason == "EXPIRED_48H")
    store = await async_active_target()
    store.revoked_guard_ids.add(guard_id)
    store.last_revoked_guard_id = guard_id
    store.last_burn_reason = reason
    return res


def is_guard_burned(guard_id: str | None) -> dict[str, Any] | None:
    return db_is_guard_burned(guard_id)


async def async_is_guard_burned(guard_id: str | None) -> dict[str, Any] | None:
    if not guard_id:
        return None
    repo = get_postgres_repository()
    if repo is None:
        return await run_db_read(db_is_guard_burned, guard_id)
    return await repo.is_guard_burned(guard_id)


class GuardRateLimitError(Exception):
    """Raised when daily guard generation limit (3/24h) is exceeded."""


class PersistentGenerationsList:
    def __init__(self, store: ActiveTargetStore) -> None:
        self.store = store

    def _get_items(self) -> list[float]:
        if get_postgres_repository() is not None:
            return []
        conn = get_sqlite_connection()
        try:
            cutoff = time.time() - self.store.RATE_LIMIT_WINDOW_SECONDS
            rows = conn.execute(
                """
                SELECT generated_at FROM guard_generation_log
                WHERE (creator_device_hash = ? OR user_id = ?) AND generated_at >= ? AND deleted_at IS NULL
                ORDER BY generated_at ASC;
                """,
                (self.store.creator_device_hash, self.store.owner_id, cutoff),
            ).fetchall()
            return [float(r["generated_at"]) for r in rows]
        finally:
            conn.close()

    def __len__(self) -> int:
        return len(self._get_items())

    def __iter__(self):
        return iter(self._get_items())


class PersistentRevokedSet:
    def __init__(self, store: ActiveTargetStore) -> None:
        self.store = store
        self._cache: set[str] = set()

    def _get_set(self) -> set[str]:
        if get_postgres_repository() is not None:
            return set(self._cache)
        conn = get_sqlite_connection()
        try:
            rows = conn.execute("SELECT guard_id FROM revoked_guard_ids;").fetchall()
            return {r["guard_id"] for r in rows} | self._cache
        finally:
            conn.close()

    def __contains__(self, item: object) -> bool:
        return item in self._get_set()

    def __len__(self) -> int:
        return len(self._get_set())

    def __iter__(self):
        return iter(self._get_set())

    def add(self, guard_id: str) -> None:
        self._cache.add(guard_id)


class PersistentIssuedSet:
    def __init__(self, store: ActiveTargetStore) -> None:
        self.store = store
        self._cache: set[str] = set()

    def _get_set(self) -> set[str]:
        if get_postgres_repository() is not None:
            return set(self._cache)
        conn = get_sqlite_connection()
        try:
            rows = conn.execute("SELECT guard_id FROM issued_guards;").fetchall()
            return {r["guard_id"] for r in rows} | self._cache
        finally:
            conn.close()

    def __contains__(self, item: object) -> bool:
        return item in self._get_set()

    def __len__(self) -> int:
        return len(self._get_set())

    def __iter__(self):
        return iter(self._get_set())

    def add(self, guard_id: str) -> None:
        self._cache.add(guard_id)


class ActiveTargetStore:
    MAX_DAILY_GUARD_GENERATIONS = 3
    RATE_LIMIT_WINDOW_SECONDS = 86400.0

    def __init__(self, owner_id: str = "default_test_user", *, defer_load: bool = False) -> None:
        self.owner_id = owner_id
        self.creator_device_id: str = "DEV-LOCAL-CREATOR"
        self.creator_device_hash: str = hash_device_id("DEV-LOCAL-CREATOR")
        self._guard_id: str | None = None
        self.target_url: str | None = None
        self.project_name: str = ""
        self.requires_target_query = False
        self.is_sandbox: bool = False
        self.bypass_secret: str | None = None
        self.expected_file_sha256: str | None = None
        self.bound_host_hash: str | None = None
        self.issued_at: int = 0
        self.expires_at: int = 0
        self.is_verified: bool = False
        self.active_guard_active: bool = False
        self.verified_at: int = 0
        self.last_burn_reason: str | None = None
        self.last_revoked_guard_id: str | None = None

        self.generation_timestamps = PersistentGenerationsList(self)
        self.revoked_guard_ids = PersistentRevokedSet(self)
        self.issued_guard_ids = PersistentIssuedSet(self)
        if not defer_load and get_postgres_repository() is None:
            self._load_from_db()

    @property
    def guard_id(self) -> str | None:
        return self._guard_id

    @guard_id.setter
    def guard_id(self, val: str | None) -> None:
        self._guard_id = val
        self._save_to_db()

    def _apply_state_dict(self, state: dict[str, Any]) -> None:
        self.target_url = state.get("target_url") or None
        self.project_name = clean_project_name(state.get("project_name"))
        self.requires_target_query = bool(state.get("requires_target_query", False))
        self.is_sandbox = bool(state.get("is_sandbox", False))
        self._guard_id = state.get("guard_id")
        self.bypass_secret = state.get("handshake_secret")
        self.expected_file_sha256 = state.get("expected_file_sha256")
        if state.get("creator_device_hash"):
            self.creator_device_hash = state["creator_device_hash"]
        self.bound_host_hash = state.get("bound_host_hash")
        self.issued_at = int(state.get("issued_at") or 0)
        self.expires_at = int(state.get("expires_at") or 0)
        self.is_verified = bool(state.get("is_verified", False))
        self.active_guard_active = bool(state.get("active_guard_active", False))
        self.verified_at = self.issued_at
        self.last_burn_reason = state.get("last_burn_reason")
        self.last_revoked_guard_id = state.get("last_revoked_guard_id")

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "target_url": self.target_url or "",
            "project_name": clean_project_name(getattr(self, "project_name", "")),
            "requires_target_query": self.requires_target_query,
            "is_sandbox": bool(getattr(self, "is_sandbox", False)),
            "guard_id": self._guard_id,
            "handshake_secret": self.bypass_secret,
            "expected_file_sha256": self.expected_file_sha256,
            "creator_device_hash": self.creator_device_hash,
            "bound_host_hash": self.bound_host_hash,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "active_guard_active": self.active_guard_active,
            "is_verified": self.is_verified,
            "last_burn_reason": self.last_burn_reason,
        }

    def _load_from_db(self) -> None:
        self._apply_state_dict(db_get_active_target(self.owner_id))

    def _save_to_db(self) -> None:
        if get_postgres_repository() is None:
            db_save_active_target(self.to_state_dict(), self.owner_id)

    async def async_load(self) -> None:
        repo = get_postgres_repository()
        if repo is None:
            state = await run_db_read(db_get_active_target, self.owner_id)
        else:
            state = await repo.get_active_target(self.owner_id)
        self._apply_state_dict(state)

    async def async_save_sandbox(self) -> bool:
        repo = get_postgres_repository()
        payload = self.to_state_dict()
        if repo is None:
            return await run_db_write(db_save_active_target, payload, self.owner_id, sandbox_only=True)
        return await repo.save_sandbox_target(payload, self.owner_id)

    async def async_revoke(self, guard_id: str, reason: str, offending_device_hash: str | None = None) -> None:
        result = await async_burn_guard_id(guard_id, reason, self.creator_device_hash, offending_device_hash)
        reason = result.get("burn_reason", reason)
        repo = get_postgres_repository()
        if repo is None:
            await run_db_write(db_clear_current_guard, self.owner_id, guard_id, reason)
        else:
            await repo.clear_current_guard(self.owner_id, guard_id, reason)
        self._clear_revoked_state(reason)
        await stop_runs_for_revoked_guard(self.owner_id, guard_id)

    async def async_require_creator_device(self, guard_id: str, device_id: str | None) -> None:
        device = normalize_guard_device(device_id)
        if device and hash_device_id(device) != self.creator_device_hash:
            await self.async_revoke(guard_id, "DEVICE_MISMATCH_VIOLATION", hash_device_id(device))
            raise DestinationError("Guard device security violation. The Guard was revoked.")

    def get_daily_generations_used(self) -> int:
        cutoff = time.time() - self.RATE_LIMIT_WINDOW_SECONDS
        return db_get_daily_generations_count(self.creator_device_hash, cutoff, self.owner_id)

    async def async_get_daily_generations_used(self) -> int:
        cutoff = time.time() - self.RATE_LIMIT_WINDOW_SECONDS
        repo = get_postgres_repository()
        if repo is None:
            return await run_db_read(db_get_daily_generations_count, self.creator_device_hash, cutoff, self.owner_id)
        return await repo.get_daily_generations_count(self.creator_device_hash, cutoff, self.owner_id)

    def get_daily_generations_remaining(self) -> int:
        return max(0, self.MAX_DAILY_GUARD_GENERATIONS - self.get_daily_generations_used())

    def check_generation_quota(self) -> None:
        if self.get_daily_generations_used() >= self.MAX_DAILY_GUARD_GENERATIONS:
            raise GuardRateLimitError(
                "Daily Guard generation limit reached (3 per 24 hours). Rate limit resets 24 hours after the earliest download."
            )

    def set_project_name(self, name: str) -> str:
        clean = clean_project_name(name)
        self.project_name = clean
        if get_postgres_repository() is None:
            db_update_active_project_name(clean, self.owner_id)
        return clean

    async def async_set_project_name(self, name: str) -> str:
        clean = clean_project_name(name)
        self.project_name = clean
        repo = get_postgres_repository()
        if repo is None:
            await run_db_write(db_update_active_project_name, clean, self.owner_id)
        else:
            await repo.update_active_project_name(clean, self.owner_id)
        return clean

    def populate_target_fields(
        self,
        *,
        target_url: str,
        guard_id: str,
        bypass_secret: str | None,
        issued_at: int,
        expires_at: int,
        creator_device_id: str | None = None,
        is_sandbox: bool = False,
        expected_file_sha256: str | None = None,
    ) -> None:
        self.set_target_template(parse_target(target_url, allow_local=is_sandbox))
        self.is_sandbox = is_sandbox
        self._guard_id = guard_id
        self.bypass_secret = bypass_secret
        self.expected_file_sha256 = expected_file_sha256
        self.creator_device_id = creator_device_id or "DEV-LOCAL-CREATOR"
        self.creator_device_hash = hash_device_id(self.creator_device_id)
        self.bound_host_hash = None
        self.issued_at = issued_at
        self.expires_at = expires_at
        self.is_verified = False
        self.active_guard_active = True
        self.verified_at = 0
        self.last_burn_reason = None

    def set_target(
        self,
        target_url: str,
        guard_id: str,
        bypass_secret: str | None,
        issued_at: int,
        expires_at: int,
        creator_device_id: str | None = None,
        is_sandbox: bool = False,
        expected_file_sha256: str | None = None,
    ) -> None:
        self.populate_target_fields(
            target_url=target_url,
            guard_id=guard_id,
            bypass_secret=bypass_secret,
            issued_at=issued_at,
            expires_at=expires_at,
            creator_device_id=creator_device_id,
            is_sandbox=is_sandbox,
            expected_file_sha256=expected_file_sha256,
        )
        self._save_to_db()

    def set_target_template(self, url: httpx.URL) -> None:
        self.target_url = str(url.copy_with(query=None))
        self.requires_target_query = bool(url.query)

    def mark_verified(self) -> None:
        self.is_verified = True
        self.active_guard_active = True
        self.verified_at = int(time.time())
        self._save_to_db()

    def _clear_revoked_state(self, burn_reason: str) -> None:
        self._guard_id = None
        self.bypass_secret = None
        self.expected_file_sha256 = None
        self.is_verified = False
        self.is_sandbox = False
        self.active_guard_active = False
        self.expires_at = 0
        self.last_burn_reason = burn_reason

    def kill(self, device_id: str | None = None) -> tuple[bool, str]:
        if not self.guard_id:
            return True, "No active Guard ID to kill."

        current_guard = self.guard_id
        incoming_hash = hash_device_id(device_id)
        if device_id and incoming_hash != self.creator_device_hash:
            burn_guard_id(current_guard, "DEVICE_MISMATCH_VIOLATION", self.creator_device_hash, incoming_hash)
            self._clear_revoked_state("DEVICE_MISMATCH_VIOLATION")
            self._save_to_db()
            return False, (
                f"DEVICE SECURITY VIOLATION: Guard ID {current_guard} is locked to its creator device. "
                "Cross-device access detected — Guard ID has been permanently killed, the 48h timer stopped, "
                "and this ID can never be used again."
            )

        burn_guard_id(current_guard, "MANUAL_USER_KILL", self.creator_device_hash)
        self._clear_revoked_state("MANUAL_USER_KILL")
        self._save_to_db()
        return True, "Active Guard ID revoked and permanently burned. Load testing locked until re-verified."

    async def async_kill(self, device_id: str | None = None) -> tuple[bool, str]:
        if not self.guard_id:
            return True, "No active Guard ID to kill."

        current_guard = self.guard_id
        incoming_hash = hash_device_id(device_id)
        if device_id and incoming_hash != self.creator_device_hash:
            await self.async_revoke(current_guard, "DEVICE_MISMATCH_VIOLATION", incoming_hash)
            return False, (
                f"DEVICE SECURITY VIOLATION: Guard ID {current_guard} is locked to its creator device. "
                "Cross-device access detected — Guard ID has been permanently killed, the 48h timer stopped, "
                "and this ID can never be used again."
            )

        await self.async_revoke(current_guard, "MANUAL_USER_KILL")
        return True, "Active Guard ID revoked and permanently burned. Load testing locked until re-verified."

    def get_remaining_seconds(self) -> int:
        if not self.is_verified or not self.active_guard_active or self.expires_at == 0:
            return 0
        now = int(time.time())
        rem = self.expires_at - now
        if rem <= 0:
            if self.guard_id and not is_guard_burned(self.guard_id):
                burn_guard_id(self.guard_id, "EXPIRED_48H", self.creator_device_hash)
            self.is_verified = False
            self.active_guard_active = False
            self.last_burn_reason = "EXPIRED_48H"
            self._save_to_db()
            return 0
        return rem

    async def async_get_remaining_seconds(self) -> int:
        if self.guard_id and self.expires_at > 0 and int(time.time()) >= self.expires_at:
            await self.async_revoke(self.guard_id, "EXPIRED_48H")
            return 0
        if not self.is_verified or not self.active_guard_active or self.expires_at == 0:
            return 0
        return max(0, self.expires_at - int(time.time()))


target_store = ActiveTargetStore(defer_load=True)
target_scope: ContextVar[ActiveTargetStore | None] = ContextVar("target_scope", default=None)


def active_target() -> ActiveTargetStore:
    owner = request_owner.get()
    if owner == "default_test_user":
        return target_store
    current = target_scope.get()
    if current is None:
        current = ActiveTargetStore(owner)
        target_scope.set(current)
    return current


async def async_active_target() -> ActiveTargetStore:
    owner = request_owner.get()
    if owner == "default_test_user":
        if get_postgres_repository() is not None:
            await target_store.async_load()
        return target_store
    current = target_scope.get()
    if current is None:
        current = ActiveTargetStore(owner, defer_load=True)
        await current.async_load()
        target_scope.set(current)
    return current


COMMON_DOMAINS = [
    "github.com",
    "gitlab.com",
    "vercel.app",
    "netlify.app",
    "onrender.com",
    "railway.app",
    "fly.dev",
    "herokuapp.com",
    "cloudflare.com",
    "google.com",
    "example.com",
]


class ValidationResult(dict):
    """Structured URL & SSRF validation result supporting dict & 3-tuple unpacking."""

    def __iter__(self):
        yield self.get("valid", False)
        yield self.get("message", "")
        yield self.get("resolved_ip", None)

    @property
    def valid(self) -> bool:
        return bool(self.get("valid", False))

    @property
    def reachable(self) -> bool:
        return bool(self.get("reachable", False))

    @property
    def message(self) -> str:
        return str(self.get("message", ""))


async def validate_target_url(target_url: str, is_sandbox: bool = False) -> ValidationResult:
    """Validate syntax, port whitelist, obfuscated IP bans, and DNS readiness."""
    try:
        url = sandbox_target(target_url.strip()) if is_sandbox else parse_target(target_url.strip())
    except DestinationError as exc:
        return ValidationResult(
            valid=False, ready=False, reachable=False, status="INVALID_URL", message=str(exc), suggestions=[]
        )
    try:
        addresses = await resolve_addresses(*origin(url)[1:], is_sandbox)
    except DestinationError as exc:
        matches = difflib.get_close_matches(url.host, COMMON_DOMAINS, n=2, cutoff=0.5)
        return ValidationResult(
            valid=False,
            ready=False,
            reachable=False,
            status="DNS_REJECTED",
            message=str(exc),
            suggestions=[f"https://{item}" for item in matches],
        )
    return ValidationResult(
        valid=True,
        ready=True,
        reachable=False,
        status="SANDBOX_READY" if is_sandbox else "DNS_READY",
        message="Sandbox destination is configured." if is_sandbox else "DNS checked. Verify ownership with your Guard.",
        resolved_ip=addresses[0],
        suggestions=[],
    )


_MAX_DETECT_BYTES = 8192
_META_OG_SITE_RE = re.compile(
    r"""<meta\b(?=[^>]*\bproperty\s*=\s*["']og:site_name["'])[^>]*\bcontent\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE | re.DOTALL,
)
_META_OG_SITE_REV_RE = re.compile(
    r"""<meta\b(?=[^>]*\bcontent\s*=\s*["']([^"']+)["'])[^>]*\bproperty\s*=\s*["']og:site_name["']""",
    re.IGNORECASE | re.DOTALL,
)
_META_APP_NAME_RE = re.compile(
    r"""<meta\b(?=[^>]*\bname\s*=\s*["']application-name["'])[^>]*\bcontent\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE | re.DOTALL,
)
_META_APP_NAME_REV_RE = re.compile(
    r"""<meta\b(?=[^>]*\bcontent\s*=\s*["']([^"']+)["'])[^>]*\bname\s*=\s*["']application-name["']""",
    re.IGNORECASE | re.DOTALL,
)
_TITLE_TAG_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _clean_detected_title(raw: str, strip_suffix_over: int | None = None) -> str:
    text = html.unescape(re.sub(r"\s+", " ", str(raw or "")).strip())
    if not text:
        return ""
    if strip_suffix_over is not None and len(text) > strip_suffix_over:
        for sep in (" | ", " — ", " – ", " - "):
            if sep in text:
                head = text.split(sep, 1)[0].strip()
                if len(head) >= 2:
                    text = head
                    break
    return text[:50].strip()


def detect_hostname_fallback(target_url: str) -> str:
    """Derive a Title-Cased project label from a URL hostname."""
    raw = str(target_url or "").strip()
    if not raw:
        return "Unnamed Project"
    try:
        parsed = urllib.parse.urlsplit(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").lower().strip(".")
    except ValueError:
        host = ""
    if not host:
        return "Unnamed Project"

    for prefix in ("www.", "api."):
        if host.startswith(prefix):
            host = host[len(prefix):]

    for suffix in (".vercel.app", ".onrender.com", ".netlify.app", ".com", ".dev", ".io"):
        if host.endswith(suffix):
            host = host[: -len(suffix)]
            break

    tokens = [tok for tok in re.split(r"[-._]+", host) if tok]
    if not tokens:
        return "Unnamed Project"
    label = " ".join(tok.capitalize() if not tok.isdigit() else tok for tok in tokens)
    return label[:50].strip() or "Unnamed Project"


def extract_project_name_from_html(html_text: str, target_url: str) -> tuple[str, str]:
    if html_text:
        for regex in (_META_OG_SITE_RE, _META_OG_SITE_REV_RE, _META_APP_NAME_RE, _META_APP_NAME_REV_RE):
            match = regex.search(html_text)
            if match:
                cleaned = _clean_detected_title(match.group(1))
                if cleaned:
                    return cleaned, "meta"
        title_match = _TITLE_TAG_RE.search(html_text)
        if title_match:
            cleaned = _clean_detected_title(title_match.group(1), strip_suffix_over=32)
            if cleaned:
                return cleaned, "title"
    return detect_hostname_fallback(target_url), "hostname"


def _same_host_https_upgrade(current: httpx.URL, location: str) -> httpx.URL | None:
    """Allow at most one same-host http:// -> https:// upgrade redirect."""
    if not location or current.scheme != "http":
        return None
    try:
        candidate = parse_target(str(current.join(location)))
    except (DestinationError, httpx.InvalidURL):
        return None
    if candidate.scheme != "https":
        return None
    if candidate.raw_host.lower() != current.raw_host.lower():
        return None
    return candidate


async def detect_project_name(
    target_url: str, is_sandbox: bool = False, *, allow_https_upgrade: bool = True,
) -> dict[str, str]:
    """Sniff at most 8 KB from target_url (3.0s timeout, max 1 same-host HTTP->HTTPS upgrade)."""
    if is_sandbox:
        return {"project_name": "Pusher Sandbox", "source": "sandbox"}

    raw_url = (target_url or "").strip()
    try:
        current = parse_target(raw_url)
    except DestinationError:
        return {"project_name": detect_hostname_fallback(raw_url), "source": "hostname"}

    fallback = detect_hostname_fallback(str(current))
    timeout = httpx.Timeout(3.0)
    headers = {"User-Agent": "Pusher-LoadEngine/1.0 (Metadata-8KB)", "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}

    for hop in range(2):
        try:
            async with target_client(current, False, timeout=timeout, connections=1) as client:
                async with client.stream("GET", current, headers=headers) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        if hop >= 1 or not allow_https_upgrade:
                            break
                        upgraded = _same_host_https_upgrade(current, response.headers.get("location", ""))
                        if upgraded is None:
                            break
                        current = upgraded
                        continue
                    content_type = (response.headers.get("content-type") or "").lower()
                    if response.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
                        break
                    if response.status_code >= 400 or (
                        content_type and "html" not in content_type and "xml" not in content_type
                    ):
                        return {"project_name": fallback, "source": "hostname"}

                    collected = bytearray()
                    byte_stream = response.aiter_bytes(chunk_size=4096)
                    try:
                        async for chunk in byte_stream:
                            if not chunk:
                                continue
                            remaining = _MAX_DETECT_BYTES - len(collected)
                            if remaining <= 0:
                                break
                            collected.extend(chunk[:remaining])
                            if len(collected) >= _MAX_DETECT_BYTES:
                                break
                    finally:
                        aclose = getattr(byte_stream, "aclose", None)
                        if aclose is not None:
                            await aclose()

                    snippet = collected.decode("utf-8", errors="ignore")
                    name, source = extract_project_name_from_html(snippet, str(current))
                    return {"project_name": name, "source": source}
        except (DestinationError, httpx.HTTPError, ValueError):
            break

    return {"project_name": fallback, "source": "hostname"}


def verified_destination(value: str, is_sandbox: bool) -> httpx.URL:
    store = active_target()
    if (
        not store.target_url
        or not store.guard_id
        or bool(store.is_sandbox) != is_sandbox
        or store.get_remaining_seconds() <= 0
        or is_guard_burned(store.guard_id)
    ):
        raise DestinationError("Verify the target before using it.")
    if not is_sandbox and not store.expected_file_sha256:
        raise DestinationError("Replace the old Guard and verify the target before using it.")
    base = sandbox_target(store.target_url) if is_sandbox else parse_target(store.target_url)
    return bound_target(value, base, is_sandbox)


async def async_verified_destination(
    value: str, is_sandbox: bool, device_id: str | None = None,
) -> tuple[httpx.URL, ActiveTargetStore]:
    """Validate destination asynchronously against Postgres/SQLite target state, 48h expiry, and burn list."""
    store = await async_active_target()
    rem = await store.async_get_remaining_seconds()
    burned = await async_is_guard_burned(store.guard_id) if store.guard_id else True
    if (
        not store.target_url
        or not store.guard_id
        or bool(store.is_sandbox) != is_sandbox
        or rem <= 0
        or burned
    ):
        raise DestinationError("Verify the target before using it.")
    if not is_sandbox and not store.expected_file_sha256:
        raise DestinationError("Replace the old Guard and verify the target before using it.")
    if not is_sandbox:
        await store.async_require_creator_device(store.guard_id, device_id)
    base = sandbox_target(store.target_url) if is_sandbox else parse_target(store.target_url)
    dest_str = value.strip() if value and value.strip() else store.target_url
    return bound_target(dest_str, base, is_sandbox), store


def _render_pusher_guard_code(
    *,
    guard_id: str,
    authority: str,
    issued_at: int,
    expires_at: int,
    bypass_secret: str,
    creator_device_hash: str,
) -> tuple[str, str]:
    vault_payload = {
        "guard_id": guard_id,
        "authority": authority,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "bypass_secret": bypass_secret,
        "creator_device_hash": creator_device_hash,
    }
    compressed = zlib.compress(json.dumps(vault_payload).encode("utf-8"), level=9)
    sealed_b85 = base64.b85encode(compressed).decode("ascii")

    body_template = f'''# pusher_guard.py — Pusher target ownership verification
import base64
import hashlib
import hmac
import json
from pathlib import Path
import platform
import re
import time
import uuid
import zlib

_SEALED_VAULT = "{sealed_b85}"
_VAULT = json.loads(zlib.decompress(base64.b85decode(_SEALED_VAULT)).decode("utf-8"))
GUARD_ID = _VAULT["guard_id"]
EXPIRES_AT = _VAULT["expires_at"]


def _verify_self_integrity():
    raw = Path(__file__).read_bytes()
    normalized = raw.decode("utf-8").replace("\\r\\n", "\\n")
    lines = normalized.split("\\n")
    body = "\\n".join(line for line in lines if not line.startswith(("_SEAL = ", "# SHA-256 Checksum:")))
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != _SEAL:
        raise RuntimeError("PUSHER GUARD LOCKED: Unauthorized modification to pusher_guard.py detected.")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


_FILE_SHA256 = _verify_self_integrity()


def is_active():
    return time.time() < EXPIRES_AT


def _verify(nonce):
    if not is_active():
        return {{"status": "EXPIRED"}}, 403
    if not re.fullmatch(r"[0-9a-f]{{32}}", nonce):
        return {{"status": "INVALID_CHALLENGE"}}, 400
    key = _VAULT["bypass_secret"].encode("utf-8")
    machine = f"{{uuid.getnode()}}:{{platform.node()}}".encode("utf-8")
    host_tag = hmac.new(key, b"pusher-host-v2:" + machine, hashlib.sha256).hexdigest()
    message = json.dumps(
        ["pusher-ownership-v2", _VAULT["authority"], GUARD_ID, nonce, _FILE_SHA256, host_tag],
        separators=(",", ":"),
    ).encode("utf-8")
    proof = hmac.new(key, message, hashlib.sha256).hexdigest()
    return {{
        "status": "ACTIVE", "guard_id": GUARD_ID, "proof": proof,
        "file_sha256": _FILE_SHA256, "host_fingerprint": host_tag,
    }}, 200


def setup_pusher_guard(app):
    _verify_self_integrity()
    if hasattr(app, "add_route"):
        from starlette.responses import JSONResponse

        async def verify_target(request):
            body, status = _verify(request.query_params.get("nonce", ""))
            return JSONResponse(body, status_code=status)

        app.add_route("/__pusher_verify", verify_target, methods=["GET"], include_in_schema=False)
    elif hasattr(app, "add_url_rule"):
        from flask import jsonify, request

        def verify_target():
            body, status = _verify(request.args.get("nonce", ""))
            return jsonify(body), status

        app.add_url_rule("/__pusher_verify", "pusher_verify", verify_target, methods=["GET"])
    else:
        raise TypeError("Pusher Guard supports FastAPI, Starlette, and Flask applications.")
'''
    body_normalized = body_template.replace("\r\n", "\n")
    checksum = hashlib.sha256(body_normalized.encode("utf-8")).hexdigest()
    final_code = f'_SEAL = "{checksum}"\n# SHA-256 Checksum: {checksum}\n' + body_normalized
    file_sha256 = hashlib.sha256(final_code.encode("utf-8")).hexdigest()
    return final_code, file_sha256


async def async_generate_pusher_guard_file(
    target_url: str,
    is_sandbox: bool = False,
    device_id: str | None = None,
) -> dict[str, Any]:
    """Generate a 48h sealed pusher_guard.py atomically under transactional 3/24h quota."""
    device_id = normalize_guard_device(device_id)
    store = await async_active_target()
    if store.guard_id is not None:
        if store.expires_at > 0 and int(time.time()) >= store.expires_at:
            await store.async_revoke(store.guard_id, "EXPIRED_48H")
        else:
            raise GuardActiveConflictError(
                f"An active Guard ({store.guard_id}) already exists. You must kill it first (POST /api/target/kill) before generating a new pusher_guard.py."
            )

    issued_at = int(time.time())
    expires_at = issued_at + 172800
    parsed = sandbox_target(target_url) if is_sandbox else parse_target(target_url)
    authority = str(parsed.copy_with(path="/", query=None)).rstrip("/")

    guard_id = f"PG-{secrets.token_hex(16).upper()}-48H"

    bypass_secret = f"psh_sec_{secrets.token_hex(16)}"
    creator_device_id = device_id or "DEV-LOCAL-CREATOR"
    creator_device_hash = hash_device_id(creator_device_id)
    final_code, file_sha256 = _render_pusher_guard_code(
        guard_id=guard_id,
        authority=authority,
        issued_at=issued_at,
        expires_at=expires_at,
        bypass_secret=bypass_secret,
        creator_device_hash=creator_device_hash,
    )

    store.populate_target_fields(
        target_url=str(parsed),
        guard_id=guard_id,
        bypass_secret=bypass_secret,
        issued_at=issued_at,
        expires_at=expires_at,
        creator_device_id=creator_device_id,
        is_sandbox=is_sandbox,
        expected_file_sha256=file_sha256,
    )

    repo = get_postgres_repository()
    try:
        if repo is None:
            used = await run_db_write(
                db_issue_guard_atomically,
                user_id=store.owner_id,
                guard_id=guard_id,
                creator_device_hash=creator_device_hash,
                generated_at=float(issued_at),
                expires_at=float(expires_at),
                target_state=store.to_state_dict(),
            )
        else:
            used = await repo.issue_guard_atomically(
                user_id=store.owner_id,
                guard_id=guard_id,
                creator_device_hash=creator_device_hash,
                generated_at=float(issued_at),
                expires_at=float(expires_at),
                target_state=store.to_state_dict(),
            )
    except GuardIdentifierConflictError as exc:
        raise GuardActiveConflictError(str(exc)) from exc
    except GuardQuotaExceededError as exc:
        store._clear_revoked_state(store.last_burn_reason or "")
        await store.async_load()
        raise GuardRateLimitError(
            "Daily Guard generation limit reached (3 per 24 hours). Rate limit resets 24 hours after the earliest download."
        ) from exc

    store.issued_guard_ids.add(guard_id)
    return {
        "guard_id": guard_id,
        "target_url": store.target_url,
        "requires_target_query": store.requires_target_query,
        "creator_device_id": creator_device_id,
        "creator_device_hash": creator_device_hash,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "remaining_seconds": 172800,
        "checksum_sha256": file_sha256,
        "filename": "pusher_guard.py",
        "content": final_code,
        "daily_generations_used": used,
        "daily_generations_max": store.MAX_DAILY_GUARD_GENERATIONS,
        "daily_generations_remaining": max(0, store.MAX_DAILY_GUARD_GENERATIONS - used),
        "superseded_guard_id": None,
        "revoked_count": await count_owned_revoked_guards(store.owner_id),
        "last_revoked_guard_id": store.last_revoked_guard_id,
    }


async def verify_target_handshake(
    target_url: str,
    guard_id: str | None,
    is_sandbox: bool = False,
    device_id: str | None = None,
) -> tuple[bool, str, int]:
    """Execute cryptographic /__pusher_verify challenge-response handshake."""
    device_id = normalize_guard_device(device_id)
    store = await async_active_target()
    burned_record = await async_is_guard_burned(guard_id)
    if burned_record:
        burn_reason = burned_record.get("burn_reason", "REVOKED")
        return (
            False,
            f"HTTP 403 Forbidden: Guard ID {guard_id} has been permanently burned ({burn_reason}) and can never be used again.",
            0,
        )

    if guard_id and guard_id in store.revoked_guard_ids:
        return False, f"HTTP 403 Forbidden: Guard ID {guard_id} has been permanently revoked and burned.", 0

    if store.guard_id and guard_id == store.guard_id:
        try:
            await store.async_require_creator_device(guard_id, device_id)
        except DestinationError as exc:
            return False, str(exc), 0

    if store.guard_id and store.guard_id == guard_id and store.expires_at > 0 and int(time.time()) >= store.expires_at:
        await store.async_revoke(guard_id, "EXPIRED_48H")
        return (
            False,
            f"HTTP 403 Forbidden: 48-Hour verification window expired. Guard ID {guard_id} has been permanently killed for all users.",
            0,
        )

    try:
        if is_sandbox:
            target = sandbox_target(target_url)
            if store.active_guard_active and not store.is_sandbox:
                return False, "Revoke the active Guard before verifying a sandbox target.", 0
            active_id = store.guard_id if store.is_sandbox and store.is_verified else None
            active_id = active_id or f"PG-SNDB-{secrets.token_hex(16).upper()}-48H"
            store.populate_target_fields(
                target_url=str(target),
                guard_id=active_id,
                bypass_secret=None,
                issued_at=int(time.time()),
                expires_at=int(time.time()) + 172800,
                creator_device_id=device_id,
                is_sandbox=True,
            )
            store.is_verified = True
            store.active_guard_active = True
            store.verified_at = int(time.time())
            if not await store.async_save_sandbox():
                return False, "Revoke the active Guard before verifying a sandbox target.", 0
            return True, "Sandbox demo target verified successfully.", 172800

        if not store.guard_id or store.guard_id != guard_id or store.is_sandbox:
            return False, "Guard ID mismatch or guard file not generated for this session.", 0
        if not store.bypass_secret or not store.target_url:
            return False, "Generate a Guard for the target before verification.", 0
        if not store.expected_file_sha256:
            return False, "Replace the old Guard before verification.", 0
        target = bound_target(target_url, parse_target(store.target_url), False)
    except DestinationError as exc:
        return False, str(exc), 0

    secret = store.bypass_secret
    expected_digest = store.expected_file_sha256
    nonce = secrets.token_hex(16)
    current = target

    for hop in range(2):
        authority = str(current.copy_with(path="/", query=None)).rstrip("/")
        endpoint = current.copy_with(path="/__pusher_verify", params={"nonce": nonce})
        try:
            async with target_client(current) as client, client.stream("GET", endpoint) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    if hop >= 1:
                        return False, "Verification failed: too many redirects.", 0
                    upgraded = _same_host_https_upgrade(current, response.headers.get("location", ""))
                    if upgraded is None:
                        return False, "Verification failed: cross-domain redirect blocked.", 0
                    current = upgraded
                    continue
                if response.status_code != 200:
                    return False, f"Target returned HTTP {response.status_code}. Check that Pusher Guard is mounted.", 0
                if response.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
                    return False, "Guard verification requires an uncompressed response.", 0
                content_type = (response.headers.get("content-type") or "").lower()
                if "html" in content_type:
                    return False, "Target returned HTML instead of Pusher Guard JSON challenge.", 0
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=4096):
                    if len(body) + len(chunk) > _MAX_DETECT_BYTES:
                        return False, "Guard verification response exceeded 8 KiB.", 0
                    body.extend(chunk)
                stripped = body.lstrip()
                if stripped.startswith(b"<"):
                    return False, "Target returned HTML instead of Pusher Guard JSON challenge.", 0
                data = json.loads(body)
                if not isinstance(data, dict):
                    return False, "Invalid Guard verification response.", 0
                returned_proof = data.get("proof")
                returned_guard = data.get("guard_id")
                returned_host = data.get("host_fingerprint")

                if returned_guard != guard_id:
                    return False, "Guard ID mismatch.", 0
                if data.get("status") != "ACTIVE" or data.get("file_sha256") != expected_digest:
                    return False, "The installed Guard does not match the issued artifact.", 0
                if not isinstance(returned_host, str) or not re.fullmatch(r"[0-9a-f]{64}", returned_host):
                    return False, "Invalid Guard host tag.", 0

                message = json.dumps(
                    ["pusher-ownership-v2", authority, guard_id, nonce, expected_digest, returned_host],
                    separators=(",", ":"),
                ).encode("utf-8")
                expected_proof = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()

                if (
                    not isinstance(returned_proof, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", returned_proof)
                    or not hmac.compare_digest(returned_proof, expected_proof)
                ):
                    return False, "Cryptographic challenge proof verification failed.", 0

                if (
                    store.guard_id != guard_id
                    or store.bypass_secret != secret
                    or store.expected_file_sha256 != expected_digest
                    or not store.active_guard_active
                    or store.expires_at <= time.time()
                    or await async_is_guard_burned(guard_id)
                ):
                    return False, "The Guard expired or changed during verification.", 0

                repo = get_postgres_repository()
                if repo is None:
                    saved = await run_db_write(
                        db_verify_current_guard, store.owner_id, guard_id, str(target), returned_host,
                    )
                else:
                    saved = await repo.verify_current_guard(store.owner_id, guard_id, str(target), returned_host)
                await store.async_load()
                if not saved:
                    if store.guard_id == guard_id and store.bound_host_hash not in (None, returned_host):
                        await store.async_revoke(guard_id, "DEVICE_MISMATCH_VIOLATION", f"HOST-{returned_host}")
                        return False, "HTTP 403 Forbidden: Guard host changed and the Guard was revoked.", 0
                    return False, "The Guard expired or changed during verification.", 0
                if store.guard_id != guard_id or await async_is_guard_burned(guard_id):
                    return False, "The Guard was revoked during verification.", 0
                remaining = await store.async_get_remaining_seconds()
                if remaining <= 0:
                    return False, "The Guard expired during verification.", 0
                return True, "Target verified successfully. 48-Hour load-testing window unlocked.", remaining
        except (DestinationError, httpx.RequestError, ValueError) as exc:
            return False, f"Verification failed: {exc}", 0

    return False, "Verification failed.", 0


async def probe_edge(target_url: str, is_sandbox: bool = False, device_id: str | None = None) -> dict[str, Any]:
    """Run one safe HEAD probe against a verified origin (or sandbox simulation)."""
    target, _ = await async_verified_destination(target_url, is_sandbox, device_id)
    endpoint = target.copy_with(query=None)

    if is_sandbox:
        return {
            "simulated": True,
            "status_code": None,
            "edge_hint": None,
            "latency_ms": None,
            "recommendation": "Sandbox simulation. No HTTP request was sent.",
            "probe_endpoint": str(endpoint),
        }

    headers = {"User-Agent": "Pusher-LoadEngine/1.0"}
    t0 = time.perf_counter()
    try:
        async with target_client(target, timeout=8.0) as client, client.stream("HEAD", endpoint, headers=headers) as resp:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            server = resp.headers.get("server", "").lower()
            edge_hint = None
            if "cloudflare" in server or "cf-ray" in resp.headers or "cf-mitigated" in resp.headers:
                edge_hint = "Cloudflare"
            elif "awselb" in server or "x-amzn-requestid" in resp.headers or "x-amz-cf-id" in resp.headers:
                edge_hint = "AWS"
            elif "vercel" in server or "x-vercel-id" in resp.headers:
                edge_hint = "Vercel"
            elif "nginx" in server:
                edge_hint = "NGINX"

            code = resp.status_code
            recommendation = {
                403: "The request was refused. Check the app and edge logs for the reason.",
                429: "The request was rate limited. Check the app and edge logs to identify the limiter.",
                405: "This endpoint does not support HEAD. Choose an endpoint that supports it.",
                501: "HEAD is not implemented for this route. Choose an endpoint that supports it.",
            }.get(code, f"The endpoint returned HTTP {code} to one HEAD request.")

            return {
                "status_code": code,
                "edge_hint": edge_hint,
                "simulated": False,
                "latency_ms": latency_ms,
                "recommendation": recommendation,
                "probe_endpoint": str(endpoint),
            }
    except httpx.RequestError:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "status_code": None,
            "edge_hint": None,
            "simulated": False,
            "latency_ms": latency_ms,
            "recommendation": "The probe failed before receiving an HTTP response. Check reachability and TLS.",
            "probe_endpoint": str(endpoint),
        }
