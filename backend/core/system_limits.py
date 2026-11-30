"""Locked hardware, cgroup container RAM, FD ceiling, and traffic-schedule constants."""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
from typing import Any

import psutil

from backend.core.config import (
    MAX_RAM_BUDGET_MB,
    MIN_RAM_FLOOR_MB,
    effective_host_ram_mb,
    max_safe_ram_budget_mb,
    read_linux_cgroup_memory_mb,
    settings,
)

BASE_ENGINE_RAM_MB = 50
RAM_PER_VU_MB = 0.20
BROWSER_RAM_PER_VU_MB = 0.35
DEFAULT_RAM_CEILING_MB = 500
DEFAULT_MAX_ERROR_PCT = 5.0
MAX_REQUESTED_VUS = 100_000
WINDOWS_SOCKET_SOFT_LIMIT = 10_000
WINDOWS_SOCKET_HARD_LIMIT = 16_384

MAX_ERROR_PCT_CAP = 25.0
MAX_P95_CEILING_MS = 8000

STEP_RAMP_RATIOS = (0.20, 0.40, 0.60, 0.80, 1.00)
STEP_RAMP_MIN_SECONDS = 1.0
ROLLING_BREAKER_WINDOW_SEC = 5.0
P95_SUSTAINED_BREACH_SEC = 3.0
RUSH_WARMUP_SECONDS = 3.0
RUSH_WARMUP_RATIO = 0.10
RUSH_WARMUP_MIN_VUS = 10
SPIKE_BASE_RATIO = 0.25
SPIKE_START_PROGRESS = 0.30
SPIKE_END_PROGRESS = 0.70
STRESS_START_RATIO = 0.10
SOAK_RATIO = 0.80


BYTES_PER_MB = 1024 * 1024


def cgroup_memory_usage() -> tuple[int, int] | None:
    """Return the limit and current charge in bytes from the same cgroup."""
    for limit_path, used_path in (
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
        ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes"),
    ):
        try:
            limit = int(Path(limit_path).read_text(encoding="utf-8"))
            if 0 < limit < (1 << 60):
                used = int(Path(used_path).read_text(encoding="utf-8"))
                if used >= 0:
                    return limit, used
        except (ValueError, OSError):
            continue
    return None


def server_memory_snapshot() -> dict[str, Any]:
    """Sample actual memory without mixing server availability with a container limit."""
    host_scope = "pc" if settings.is_local_app else "server"
    try:
        vm = psutil.virtual_memory()
    except (OSError, RuntimeError):
        vm = None
    cgroup = cgroup_memory_usage()
    if cgroup and (vm is None or cgroup[0] <= vm.total):
        total, used = cgroup
        scope = "container"
    else:
        limit_mb = read_linux_cgroup_memory_mb()
        if limit_mb is not None and (vm is None or limit_mb < vm.total // BYTES_PER_MB):
            return {"scope": "container", "total_mb": limit_mb, "used_mb": None, "available_mb": None}
        if vm is None:
            return {"scope": host_scope, "total_mb": None, "used_mb": None, "available_mb": None}
        total, used = vm.total, vm.total - vm.available
        scope = host_scope
    total_mb = total // BYTES_PER_MB
    used_mb = min(total_mb, max(0, used // BYTES_PER_MB))
    return {"scope": scope, "total_mb": total_mb, "used_mb": used_mb, "available_mb": total_mb - used_mb}


def calculate_max_allowed_vus(ram_limit_mb: int, *, browser_simulation: bool = False) -> int:
    """Return floor((ram_limit_mb - 50) / per_vu_mb), or 0 when at/below base overhead."""
    if ram_limit_mb <= BASE_ENGINE_RAM_MB:
        return 0
    per_vu = BROWSER_RAM_PER_VU_MB if browser_simulation else RAM_PER_VU_MB
    return math.floor((ram_limit_mb - BASE_ENGINE_RAM_MB) / per_vu)


def get_os_fd_limits() -> tuple[int, int]:
    """Return (soft, hard) file-descriptor or Windows socket limits."""
    if sys.platform != "win32":
        import resource

        return resource.getrlimit(resource.RLIMIT_NOFILE)
    return WINDOWS_SOCKET_SOFT_LIMIT, WINDOWS_SOCKET_HARD_LIMIT


def get_os_fd_cap() -> int:
    """Return 70% of OS file-descriptor / socket capacity."""
    try:
        if sys.platform != "win32":
            import resource

            soft_limit, hard_limit = resource.getrlimit(resource.RLIMIT_NOFILE)
            rlim_inf = getattr(resource, "RLIM_INFINITY", -1)
            if soft_limit <= 0 or soft_limit == rlim_inf:
                if hard_limit > 0 and hard_limit != rlim_inf:
                    soft_limit = hard_limit
                else:
                    return MAX_REQUESTED_VUS
            return max(1, int(soft_limit * 0.70))
        return max(1, int(WINDOWS_SOCKET_SOFT_LIMIT * 0.70))
    except Exception:
        return 700


def host_ram_snapshot() -> dict[str, Any]:
    """Compute host total, live available, container-clamped RAM metrics and VU ceilings."""
    ram_detected = True
    psutil_avail_mb: int | None = None
    try:
        vm = psutil.virtual_memory()
        psutil_total_mb = max(1, int(vm.total / (1024 * 1024)))
        avail_raw = getattr(vm, "available", None)
        if isinstance(avail_raw, (int, float)):
            psutil_avail_mb = max(1, int(avail_raw / (1024 * 1024)))
    except Exception:
        psutil_total_mb = 1024
        ram_detected = False

    cgroup_limit_mb = read_linux_cgroup_memory_mb()
    effective_mb = effective_host_ram_mb(psutil_total_mb, cgroup_limit_mb)
    hardware_safe_ram_mb = max_safe_ram_budget_mb(psutil_total_mb, cgroup_limit_mb)
    available_system_ram_mb = min(effective_mb, psutil_avail_mb) if psutil_avail_mb is not None else None
    max_safe_ram_mb = (
        min(hardware_safe_ram_mb, max(MIN_RAM_FLOOR_MB, available_system_ram_mb))
        if available_system_ram_mb is not None
        else hardware_safe_ram_mb
    )
    fd_soft, fd_hard = get_os_fd_limits()
    max_vus_at_default = calculate_max_allowed_vus(DEFAULT_RAM_CEILING_MB)
    max_worker_vus = max(1, min(MAX_REQUESTED_VUS, get_os_fd_cap()))
    ram_cap_configured = "per_tenant_max_ram_mb" in settings.model_fields_set
    vu_cap_configured = "per_tenant_max_vus" in settings.model_fields_set
    per_tenant_max_ram_mb = (
        min(max_safe_ram_mb, settings.per_tenant_max_ram_mb)
        if (settings.is_production or ram_cap_configured)
        else max_safe_ram_mb
    )
    per_tenant_max_vus = (
        min(max_worker_vus, settings.per_tenant_max_vus)
        if (settings.is_production or vu_cap_configured)
        else max_worker_vus
    )

    return {
        "execution_location": settings.execution_location,
        "source_label": "Container" if (settings.is_production and cgroup_limit_mb) else ("This PC" if not settings.is_production else "Server"),
        "total_system_ram_mb": effective_mb,
        "psutil_ram_mb": psutil_total_mb,
        "psutil_available_ram_mb": available_system_ram_mb if available_system_ram_mb is not None else effective_mb,
        "pc_used_ram_mb": max(0, effective_mb - available_system_ram_mb) if available_system_ram_mb is not None else None,
        "cgroup_ram_limit_mb": cgroup_limit_mb,
        "ram_detected": ram_detected,
        "hardware_safe_ram_mb": hardware_safe_ram_mb,
        "max_safe_ram_mb": max_safe_ram_mb,
        "max_ram_budget_mb": MAX_RAM_BUDGET_MB,
        "min_ram_floor_mb": MIN_RAM_FLOOR_MB,
        "default_ram_limit_mb": DEFAULT_RAM_CEILING_MB,
        "base_engine_ram_mb": BASE_ENGINE_RAM_MB,
        "ram_per_vu_mb": RAM_PER_VU_MB,
        "browser_ram_per_vu_mb": BROWSER_RAM_PER_VU_MB,
        "max_vus_at_default": max_vus_at_default,
        "effective_max_vus_at_default": min(max_vus_at_default, max_worker_vus),
        "max_worker_vus": max_worker_vus,
        "per_tenant_max_ram_mb": per_tenant_max_ram_mb,
        "per_tenant_max_vus": per_tenant_max_vus,
        "max_p95_ceiling_ms": MAX_P95_CEILING_MS,
        "max_error_pct_cap": MAX_ERROR_PCT_CAP,
        "request_timeout_bounds": {"min": 2.0, "max": 10.0, "default": 5.0},
        "cpu_count": os.cpu_count() or 1,
        "traffic_schedule": {
            "step_ratios": STEP_RAMP_RATIOS,
            "step_min_seconds": STEP_RAMP_MIN_SECONDS,
            "breaker_window_sec": ROLLING_BREAKER_WINDOW_SEC,
            "p95_sustained_sec": P95_SUSTAINED_BREACH_SEC,
            "rush_warmup_seconds": RUSH_WARMUP_SECONDS,
            "rush_warmup_ratio": RUSH_WARMUP_RATIO,
            "rush_warmup_min_vus": RUSH_WARMUP_MIN_VUS,
            "spike_base_ratio": SPIKE_BASE_RATIO,
            "spike_start_progress": SPIKE_START_PROGRESS,
            "spike_end_progress": SPIKE_END_PROGRESS,
            "stress_start_ratio": STRESS_START_RATIO,
            "soak_ratio": SOAK_RATIO,
        },
        "fd_cap_pct": 70,
        "open_files_soft": fd_soft,
        "open_files_hard": fd_hard,
    }
