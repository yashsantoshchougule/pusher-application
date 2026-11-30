"""Bounded redacted error reports and health alert transitions."""

import asyncio
import logging

import httpx
import psutil

from backend.core.config import settings
from backend.core.db_pool import get_pg_pool, ping_pg_pool
from backend.core.system_limits import cgroup_memory_usage

logger = logging.getLogger("pusher.api")
SAMPLE_SECONDS = 30


def _memory_percent() -> float:
    cgroup = cgroup_memory_usage()
    if cgroup:
        limit, used = cgroup
        return 100 * used / limit
    return psutil.virtual_memory().percent


class OpsMonitor:
    def __init__(self):
        self.requests = 0
        self.failures = 0
        self.exceptions: set[str] = set()
        self.failed_views: set[str] = set()
        self.active: set[str] = set()
        self.high_windows: dict[str, int] = {}
        self.pending: dict[str, str] = {}

    def observe_response(self, code: int) -> None:
        self.requests += 1
        self.failures += code >= 500

    def observe_exception(self, error: Exception) -> None:
        if len(self.exceptions) < 20:
            self.exceptions.add(type(error).__name__)

    def observe_frontend_failure(self, view: str) -> None:
        self.failed_views.add(view)

    def transitions(self, conditions: dict[str, bool]) -> None:
        for name, raised in conditions.items():
            windows = self.high_windows[name] = min(2, self.high_windows.get(name, 0) + 1) if raised else 0
            if windows == 2 and name not in self.active:
                self.active.add(name)
                self.pending[name] = "triggered"
            elif not raised and name in self.active:
                self.active.remove(name)
                self.pending[name] = "recovered"

    async def sample(self, client: httpx.AsyncClient) -> None:
        failures, requests = self.failures, self.requests
        self.requests = self.failures = 0
        errors = sorted(self.exceptions)
        self.exceptions.clear()
        failed_views = self.failed_views
        self.failed_views = set()
        pool = get_pg_pool()
        db_unavailable = False
        pool_saturated = bool(pool and pool.get_size() >= pool.get_max_size() and pool.get_idle_size() == 0)
        if pool and not pool_saturated:
            try:
                async with asyncio.timeout(2):
                    db_unavailable = not await ping_pg_pool(pool)
            except Exception:
                db_unavailable = True
        self.transitions({
            "high_memory": _memory_percent() > 85,
            "elevated_http_5xx": requests >= 20 and failures / requests >= 0.05,
            "database_pool_exhausted": pool_saturated,
            "database_unavailable": db_unavailable,
        })
        events = [{"event": name, "status": state} for name, state in sorted(self.pending.items())]
        events.extend({"event": "unhandled_exception", "error_type": error} for error in errors)
        events.extend({"event": "frontend_render_failure", "view": view} for view in sorted(failed_views))
        if not events:
            return
        for event in events:
            logger.warning("operations_event", extra={"outcome": event.get("status"), "event": event["event"], "error_type": event.get("error_type"), "view": event.get("view")})
        if settings.ops_alert_webhook:
            try:
                response = await client.post(settings.ops_alert_webhook, json={"service": "pusher", "events": events})
                response.raise_for_status()
            except httpx.HTTPError:
                self.failed_views.update(failed_views)
                raise
        self.pending.clear()

    async def run(self) -> None:
        async with httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
            while True:
                await asyncio.sleep(SAMPLE_SECONDS)
                try:
                    await self.sample(client)
                except Exception as exc:
                    logger.warning("operations_monitor_failed", extra={"error_type": type(exc).__name__})


ops_monitor = OpsMonitor()
