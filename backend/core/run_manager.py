"""Multi-tenant RunManager enforcing dual host VU + cgroup RAM quotas and production per-tenant caps."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import time
from typing import Any

from backend.core.config import MAX_RAM_BUDGET_MB, MIN_RAM_FLOOR_MB, settings
from backend.core.load_engine import LoadEngine
from backend.core.system_limits import calculate_max_allowed_vus, host_ram_snapshot
from backend.core.target_service import register_guard_stop_hook


class HostCapacityExceededError(RuntimeError):
    """Raised when starting a run would exceed host VU or cgroup RAM ceilings (HTTP 409)."""


class TenantQuotaExceededError(ValueError):
    """Raised when requested parameters violate per-tenant or RAM-floor rules (HTTP 422)."""


class RunManager:
    """Thread/async-safe scheduler isolating concurrent LoadEngine runs per operator."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._runs: dict[str, LoadEngine] = {}
        self._reserved_vus: dict[str, int] = {}
        self._reserved_ram_mb: dict[str, int] = {}
        self._recent: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()

    async def capacity_snapshot(self) -> dict[str, Any]:
        """Return live host VU & RAM ceilings alongside current multi-tenant reservations."""
        host = host_ram_snapshot()
        async with self._lock:
            total_vus = sum(self._reserved_vus.values())
            total_ram = sum(self._reserved_ram_mb.values())
            active_runs = len(self._runs)
        return {
            **host,
            "active_run_count": active_runs,
            "reserved_vus": total_vus,
            "reserved_ram_mb": total_ram,
            "available_vus": max(0, host["max_worker_vus"] - total_vus),
            "available_ram_mb": max(0, host["max_safe_ram_mb"] - total_ram),
        }

    def get_owner_run(self, owner_id: str) -> LoadEngine | None:
        return self._runs.get(owner_id)

    def recent_telemetry(self, owner_id: str) -> dict[str, Any] | None:
        finished = self._recent.get(owner_id)
        if finished and finished[0] > time.monotonic():
            return finished[1]
        self._recent.pop(owner_id, None)
        return None

    def forget_telemetry(self, owner_id: str) -> None:
        self._recent.pop(owner_id, None)

    async def release_owner(self, owner_id: str, engine: LoadEngine) -> None:
        async with self._lock:
            if self._runs.get(owner_id) is engine:
                if engine.status == "COMPLETED":
                    self._recent[owner_id] = (time.monotonic() + 120.0, engine.snapshot())
                    self._recent.move_to_end(owner_id)
                    if len(self._recent) > 1024:
                        self._recent.popitem(last=False)
                self._runs.pop(owner_id, None)
                self._reserved_vus.pop(owner_id, None)
                self._reserved_ram_mb.pop(owner_id, None)

    async def reserve_and_start(
        self,
        owner_id: str,
        engine: LoadEngine,
        *,
        target_vus: int,
        ram_limit_mb: int,
    ) -> LoadEngine:
        """Atomically validate quotas and reserve BOTH VUs and RAM before launching LoadEngine."""
        if ram_limit_mb < MIN_RAM_FLOOR_MB or ram_limit_mb > MAX_RAM_BUDGET_MB:
            raise TenantQuotaExceededError(
                f"Engine RAM limit must be between {MIN_RAM_FLOOR_MB} MB and {MAX_RAM_BUDGET_MB} MB."
            )

        ram_vu_cap = calculate_max_allowed_vus(ram_limit_mb)
        if target_vus > ram_vu_cap:
            raise TenantQuotaExceededError(
                f"{target_vus} VUs exceed the {ram_limit_mb} MB RAM ceiling (max {ram_vu_cap} VUs)."
            )

        host = host_ram_snapshot()
        max_safe_ram = int(host["max_safe_ram_mb"])
        max_worker_vus = int(host["max_worker_vus"])

        if settings.is_production:
            tenant_ram_cap = min(max_safe_ram, settings.per_tenant_max_ram_mb)
            tenant_vu_cap = min(max_worker_vus, settings.per_tenant_max_vus)
            if ram_limit_mb > tenant_ram_cap:
                raise TenantQuotaExceededError(
                    f"Requested {ram_limit_mb} MB exceeds per-tenant production ceiling ({tenant_ram_cap} MB)."
                )
            if target_vus > tenant_vu_cap:
                raise TenantQuotaExceededError(
                    f"Requested {target_vus} VUs exceeds per-tenant production ceiling ({tenant_vu_cap} VUs)."
                )

        async with self._lock:
            existing = self._runs.get(owner_id)
            if existing is not None:
                raise HostCapacityExceededError("Your existing load test is running or finishing.")

            reserved_other_vus = sum(v for k, v in self._reserved_vus.items() if k != owner_id)
            reserved_other_ram = sum(v for k, v in self._reserved_ram_mb.items() if k != owner_id)

            if reserved_other_vus + target_vus > max_worker_vus:
                raise HostCapacityExceededError(
                    f"Host VU capacity saturated ({reserved_other_vus}/{max_worker_vus} reserved; cannot allocate {target_vus} more VUs)."
                )
            if reserved_other_ram + ram_limit_mb > max_safe_ram:
                raise HostCapacityExceededError(
                    f"Host RAM budget saturated ({reserved_other_ram}/{max_safe_ram} MB reserved; cannot allocate {ram_limit_mb} MB)."
                )

            self._runs[owner_id] = engine
            self._reserved_vus[owner_id] = target_vus
            self._reserved_ram_mb[owner_id] = ram_limit_mb
            engine.on_finish = lambda: self.release_owner(owner_id, engine)

        try:
            engine.start()
        except Exception:
            await engine.emergency_stop(reason="STOPPED (Worker startup failed)")
            raise
        return engine

    async def stop_owner_run(self, owner_id: str, reason: str = "STOPPED (Emergency Stop)") -> dict[str, Any]:
        engine = self._runs.get(owner_id)
        if engine is None:
            return {"stopped": False, "detail": "No active load test running for your account."}
        return await engine.emergency_stop(reason=reason)

    async def stop_owner_guard_runs(self, owner_id: str, guard_id: str) -> None:
        """Target-revocation hook terminating only active runs bound to the burned guard_id."""
        engine = self._runs.get(owner_id)
        if engine is not None and engine.guard_id == guard_id:
            await engine.emergency_stop(reason="TRIPPED (Guard ID revoked or killed mid-run)")

    async def stop_all(self) -> None:
        """Stop all active LoadEngines cleanly during FastAPI lifespan teardown."""
        async with self._lock:
            items = list(self._runs.items())
        await asyncio.gather(*(
            engine.emergency_stop(reason="STOPPED (Server shutdown)") for _, engine in items
        ))
        await asyncio.gather(*(engine.wait_until_done() for _, engine in items))


run_manager = RunManager()
register_guard_stop_hook(run_manager.stop_owner_guard_runs)
