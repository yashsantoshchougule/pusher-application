"""Server-side Supabase Admin client using SUPABASE_SECRET_KEY exclusively on the backend."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any

import httpx

from backend.core.config import settings


class SupabaseAdminClient:
    """Admin operations against Supabase GoTrue (active checks, health, account deletion)."""

    def __init__(self) -> None:
        self._health_status: dict[str, Any] = {"status": "checking"}
        self._health_fresh_until = 0.0
        self._health_refreshing = False

    def _base_url(self) -> str:
        return settings.supabase_url.rstrip("/")

    def _admin_headers(self) -> dict[str, str]:
        return {
            "apikey": settings.supabase_secret_key,
            "Authorization": f"Bearer {settings.supabase_secret_key}",
            "Content-Type": "application/json",
        }

    async def get_user(self, user_id: str) -> dict[str, Any] | None:
        base_url = self._base_url()
        if not base_url or not settings.supabase_secret_key:
            return None
        url = f"{base_url}/auth/v1/admin/users/{user_id}"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, headers=self._admin_headers())
                return resp.json() if resp.status_code == 200 else None
        except Exception:
            return None

    async def is_user_active(self, user_id: str) -> bool:
        user_data = await self.get_user(user_id)
        if not user_data:
            return False
        return not bool(user_data.get("banned_until"))

    async def delete_user(self, user_id: str) -> bool | None:
        """Delete an operator user from Supabase Auth during account deletion (Clause #84)."""
        base_url = self._base_url()
        if not base_url or not settings.supabase_secret_key:
            return False
        raw_id = user_id.removeprefix("supabase:")
        url = f"{base_url}/auth/v1/admin/users/{raw_id}"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.delete(url, headers=self._admin_headers())
                if resp.status_code >= 500:
                    return None
                return resp.status_code in (200, 204, 404)
        except httpx.RequestError:
            return None

    async def check_health(self) -> dict[str, Any]:
        """Share bounded GoTrue health checks across public health requests."""
        if not self._base_url():
            return {"status": "unconfigured"}
        if self._health_refreshing or time.monotonic() < self._health_fresh_until:
            return self._health_status
        self._health_refreshing = True
        try:
            self._health_status = await self._fetch_health()
            self._health_fresh_until = time.monotonic() + 30.0
            return self._health_status
        finally:
            self._health_refreshing = False

    async def _fetch_health(self) -> dict[str, Any]:
        base_url = self._base_url()
        url = f"{base_url}/auth/v1/health"
        for attempt in range(2):
            try:
                async with asyncio.timeout(4.0), httpx.AsyncClient(timeout=4.0) as client, client.stream(
                    "GET", url, headers={"apikey": settings.supabase_publishable_key},
                ) as resp:
                    if resp.status_code == 200:
                        return {"status": "healthy"}
                    return {"status": "degraded", "code": resp.status_code}
            except (httpx.RequestError, TimeoutError):
                if attempt == 0:
                    await asyncio.sleep(0.1 + random.uniform(0.01, 0.05))
        return {"status": "unreachable"}


supabase_admin = SupabaseAdminClient()
