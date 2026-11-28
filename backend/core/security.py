"""Bounded sliding-window rate limiter and Bearer/cookie token extractor."""

from __future__ import annotations

from collections import OrderedDict
import time
from fastapi import Request

from backend.core.jwks_verifier import AuthError


class SlidingWindowRateLimiter:
    """Memory-bounded (< 5 MB) in-memory sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = 60,
        window_seconds: int = 60,
        max_tracked_keys: int = 20_000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_tracked_keys = max_tracked_keys
        self._history: OrderedDict[str, list[float]] = OrderedDict()
        self._last_cleanup = time.monotonic()

    def is_allowed(self, identifier: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds

        if now - self._last_cleanup > 120.0:
            self._cleanup_all(cutoff)
            self._last_cleanup = now

        timestamps = self._history.get(identifier, [])
        valid = [t for t in timestamps if t > cutoff]
        if valid:
            self._history[identifier] = valid
            self._history.move_to_end(identifier)
        else:
            self._history.pop(identifier, None)

        if len(valid) >= self.max_requests:
            return False

        if identifier not in self._history and len(self._history) >= self.max_tracked_keys:
            self._cleanup_all(cutoff)
            while len(self._history) >= self.max_tracked_keys:
                self._history.popitem(last=False)

        valid.append(now)
        self._history[identifier] = valid
        return True

    def _cleanup_all(self, cutoff: float) -> None:
        stale_keys = []
        for key, timestamps in self._history.items():
            valid = [t for t in timestamps if t > cutoff]
            if not valid:
                stale_keys.append(key)
            else:
                self._history[key] = valid
        for key in stale_keys:
            self._history.pop(key, None)


auth_rate_limiter = SlidingWindowRateLimiter(max_requests=60, window_seconds=60)
api_rate_limiter = SlidingWindowRateLimiter(max_requests=300, window_seconds=60)


def extract_bearer_token(request: Request) -> str:
    """Extract JWT strictly from Authorization Bearer header or Supabase auth cookie."""
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1]:
            return parts[1]
        raise AuthError(
            detail="Malformed Authorization header. Format must be 'Bearer <token>'.",
            status_code=401,
            error_code="invalid_header",
        )

    cookie_token = request.cookies.get("sb-access-token") or request.cookies.get("supabase-auth-token")
    if cookie_token:
        return cookie_token

    raise AuthError(
        detail="Missing Authorization Bearer token or auth cookie.",
        status_code=401,
        error_code="missing_token",
    )
