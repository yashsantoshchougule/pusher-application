"""Cryptographic PyJWT + JWKS verifier for Supabase Auth tokens (ES256, RS256, optional HS256)."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any

import httpx
import jwt
from jwt import ExpiredSignatureError, InvalidTokenError, PyJWK
from pydantic import BaseModel, Field

from backend.core.config import settings

_ALLOWED_ALGORITHMS = frozenset({"ES256", "RS256", "HS256"})
_REFRESH_COOLDOWN_SECONDS = 10.0


class AuthenticatedUser(BaseModel):
    user_id: str
    email: str | None = None
    role: str = "authenticated"
    email_confirmed: bool = False
    aal: str = "aal1"
    mfa_verified: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    app_metadata: dict[str, Any] = Field(default_factory=dict)
    claims: dict[str, Any] = Field(default_factory=dict)


class AuthError(Exception):
    def __init__(self, detail: str, status_code: int = 401, error_code: str = "invalid_token") -> None:
        self.detail = detail
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(detail)


class JWKSVerifier:
    """Caches Supabase JWKS public keys with exponential backoff and validates JWT claims."""

    def __init__(self) -> None:
        self._keys_by_kid: dict[str, Any] = {}
        self._last_fetch_time: float | None = None
        self._retry_at = 0.0
        self._forced_refresh_at = 0.0
        self._refresh_lock = asyncio.Lock()
        self._ttl_seconds: int = settings.jwks_cache_ttl_seconds
        self._jwks_url: str = settings.supabase_jwks_url
        self._expected_issuer: str = f"{settings.supabase_url.rstrip('/')}/auth/v1"

    def _effective_jwks_url(self) -> str:
        return self._jwks_url or settings.supabase_jwks_url

    def _effective_issuer(self) -> str:
        if self._expected_issuer and self._expected_issuer != "/auth/v1":
            return self._expected_issuer
        return f"{settings.supabase_url.rstrip('/')}/auth/v1" if settings.supabase_url else ""

    async def fetch_jwks(self, force_refresh: bool = False) -> dict[str, Any]:
        """Share refresh work and stop trusting keys after their cache window."""
        now = time.monotonic()
        if not force_refresh and self._cache_is_fresh(now):
            return self._keys_by_kid
        async with self._refresh_lock:
            now = time.monotonic()
            fresh = self._cache_is_fresh(now)
            if fresh and (not force_refresh or now < self._forced_refresh_at or now < self._retry_at):
                return self._keys_by_kid
            jwks_url = self._effective_jwks_url()
            if jwks_url and now >= self._retry_at:
                if force_refresh:
                    self._forced_refresh_at = now + _REFRESH_COOLDOWN_SECONDS
                try:
                    keys = await self._download_keys(jwks_url)
                except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                    self._retry_at = time.monotonic() + _REFRESH_COOLDOWN_SECONDS
                    if not self._cache_is_fresh(time.monotonic()):
                        raise self._unavailable() from exc
                else:
                    self._keys_by_kid = keys
                    self._last_fetch_time = time.monotonic()
                    self._retry_at = 0.0
                    if force_refresh:
                        self._forced_refresh_at = self._last_fetch_time + _REFRESH_COOLDOWN_SECONDS
            if self._cache_is_fresh(time.monotonic()):
                return self._keys_by_kid
            raise self._unavailable()

    def _cache_is_fresh(self, now: float) -> bool:
        return self._last_fetch_time is not None and now - self._last_fetch_time < self._ttl_seconds

    @staticmethod
    def _unavailable() -> AuthError:
        return AuthError("Supabase signing keys are temporarily unavailable.", 503, "jwks_unavailable")

    async def _download_keys(self, jwks_url: str) -> dict[str, Any]:
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(jwks_url)
                    resp.raise_for_status()
                    data = resp.json()

                if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
                    raise ValueError("Invalid JWKS document")
                new_keys = {}
                for key_dict in data["keys"]:
                    if not isinstance(key_dict, dict):
                        continue
                    kid = key_dict.get("kid")
                    if not isinstance(kid, str) or not kid:
                        continue
                    try:
                        key = PyJWK.from_dict(key_dict)
                    except (jwt.PyJWTError, ValueError, TypeError):
                        continue
                    if key.algorithm_name in {"ES256", "RS256"}:
                        new_keys[kid] = key
                return new_keys
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                if attempt == 2:
                    raise
                await asyncio.sleep((0.15 * (2**attempt)) + random.uniform(0.01, 0.08))
        raise AssertionError("Unreachable JWKS retry state")

    async def verify_token(self, token: str) -> AuthenticatedUser:
        """Verify cryptographic signature, expiration, audience, issuer, and MFA claims."""
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise AuthError(detail="Missing or malformed authorization token", status_code=401)

        token = token.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()

        try:
            unverified_header = jwt.get_unverified_header(token)
        except InvalidTokenError as exc:
            raise AuthError(detail="Malformed JWT token header", status_code=401) from exc

        alg = unverified_header.get("alg")
        if not isinstance(alg, str) or alg not in _ALLOWED_ALGORITHMS:
            raise AuthError(detail="Insecure or missing JWT algorithm", status_code=401)

        kid = unverified_header.get("kid")
        symmetric = alg == "HS256" and not kid and bool(settings.supabase_jwt_secret)
        if not symmetric and (alg == "HS256" or not isinstance(kid, str) or not 1 <= len(kid) <= 256):
            raise AuthError("No trusted signing key for this token.")
        cache_was_fresh = self._cache_is_fresh(time.monotonic())
        keys = {} if symmetric else await self.fetch_jwks()

        if not symmetric and cache_was_fresh and kid not in keys:
            keys = await self.fetch_jwks(force_refresh=True)

        selected_key = keys.get(kid) if kid else None

        try:
            if selected_key is not None and alg == selected_key.algorithm_name:
                claims = jwt.decode(
                    token,
                    selected_key.key,
                    algorithms=[alg],
                    options={"verify_aud": False, "verify_iss": False, "require": ["exp"]},
                )
            elif symmetric:
                claims = jwt.decode(
                    token,
                    settings.supabase_jwt_secret,
                    algorithms=["HS256"],
                    options={"verify_aud": False, "verify_iss": False, "require": ["exp"]},
                )
            else:
                raise AuthError(detail="No trusted signing key for this token.", status_code=401)
        except ExpiredSignatureError as exc:
            raise AuthError(
                detail="Authentication token has expired. Please log in again.",
                status_code=401,
                error_code="token_expired",
            ) from exc
        except InvalidTokenError as exc:
            raise AuthError(
                detail=f"Invalid token signature: {exc}",
                status_code=401,
                error_code="invalid_signature",
            ) from exc

        aud = claims.get("aud")
        if aud != "authenticated":
            raise AuthError(
                detail=f"Invalid token audience: expected 'authenticated', got '{aud}'",
                status_code=401,
            )

        expected_iss = self._effective_issuer()
        iss = claims.get("iss")
        if not expected_iss or iss != expected_iss:
            raise AuthError(detail="Invalid token issuer", status_code=401)

        sub = claims.get("sub")
        if not sub:
            raise AuthError(detail="Token missing user identity subject (sub)", status_code=401)

        user_metadata = claims.get("user_metadata") or {}
        app_metadata = claims.get("app_metadata") or {}
        email = claims.get("email") or user_metadata.get("email")
        confirmed_at = claims.get("email_confirmed_at") or claims.get("confirmed_at")
        aal = str(claims.get("aal") or "aal1")
        amr = claims.get("amr") or []
        mfa_verified = aal == "aal2" or any(
            isinstance(entry, dict) and entry.get("method") in {"totp", "webauthn"}
            for entry in amr
        )

        return AuthenticatedUser(
            user_id=sub,
            email=email,
            role=claims.get("role", "authenticated"),
            email_confirmed=confirmed_at is not None,
            aal=aal,
            mfa_verified=mfa_verified,
            metadata=user_metadata,
            app_metadata=app_metadata,
            claims=claims,
        )


jwks_verifier = JWKSVerifier()
