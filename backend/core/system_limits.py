"""Locked hardware, cgroup container RAM, FD ceiling, and traffic-schedule constants."""

from __future__ import annotations

import math
import os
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
DEFAULT_RAM_CEILING_MB = 500
DEFAULT_MAX_ERROR_PCT = 5.0
MAX_REQUESTED_VUS = 100_000
WINDOWS_SOCKET_SOFT_LIMIT = 10_000
WINDOWS_SOCKET_HARD_LIMIT = 16_384

MAX_ERROR_PCT_CAP = 25.0
MAX_P95_CEILING_MS = 8000

STEP_RAMP_RATIOS = (0.20, 0.40, 0.60, 0.80, 1.00)
STEP_RAMP_MIN_SECONDS = 1.0
RUSH_WARMUP_SECONDS = 3.0
RUSH_WARMUP_RATIO = 0.10
RUSH_WARMUP_MIN_VUS = 10


def calculate_max_allowed_vus(ram_limit_mb: int) -> int:
    """Return floor((ram_limit_mb - 50) / 0.20), or 0 when at/below base overhead."""
    if ram_limit_mb <= BASE_ENGINE_RAM_MB:
        return 0
    return math.floor((ram_limit_mb - BASE_ENGINE_RAM_MB) / RAM_PER_VU_MB)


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
    """Compute host and container-clamped RAM metrics and VU ceilings."""
    ram_detected = True
    try:
        psutil_total_mb = max(1, int(psutil.virtual_memory().total / (1024 * 1024)))
    except Exception:
        psutil_total_mb = 1024
        ram_detected = False

    cgroup_limit_mb = read_linux_cgroup_memory_mb()
    effective_mb = effective_host_ram_mb(psutil_total_mb, cgroup_limit_mb)
    max_safe_ram_mb = max_safe_ram_budget_mb(psutil_total_mb, cgroup_limit_mb)
    fd_soft, fd_hard = get_os_fd_limits()
    max_vus_at_default = calculate_max_allowed_vus(DEFAULT_RAM_CEILING_MB)
    max_worker_vus = max(1, min(MAX_REQUESTED_VUS, get_os_fd_cap()))

    return {
        "total_system_ram_mb": effective_mb,
        "psutil_ram_mb": psutil_total_mb,
        "cgroup_ram_limit_mb": cgroup_limit_mb,
        "ram_detected": ram_detected,
        "max_safe_ram_mb": max_safe_ram_mb,
        "max_ram_budget_mb": MAX_RAM_BUDGET_MB,
        "min_ram_floor_mb": MIN_RAM_FLOOR_MB,
        "default_ram_limit_mb": DEFAULT_RAM_CEILING_MB,
        "base_engine_ram_mb": BASE_ENGINE_RAM_MB,
        "ram_per_vu_mb": RAM_PER_VU_MB,
        "max_vus_at_default": max_vus_at_default,
        "effective_max_vus_at_default": min(max_vus_at_default, max_worker_vus),
        "max_worker_vus": max_worker_vus,
        "per_tenant_max_ram_mb": min(max_safe_ram_mb, settings.per_tenant_max_ram_mb),
        "per_tenant_max_vus": min(max_worker_vus, settings.per_tenant_max_vus),
        "max_p95_ceiling_ms": MAX_P95_CEILING_MS,
        "max_error_pct_cap": MAX_ERROR_PCT_CAP,
        "request_timeout_bounds": {"min": 2.0, "max": 10.0, "default": 5.0},
        "cpu_count": os.cpu_count() or 1,
        "traffic_schedule": {
            "step_ratios": STEP_RAMP_RATIOS,
            "step_min_seconds": STEP_RAMP_MIN_SECONDS,
            "rush_warmup_seconds": RUSH_WARMUP_SECONDS,
            "rush_warmup_ratio": RUSH_WARMUP_RATIO,
            "rush_warmup_min_vus": RUSH_WARMUP_MIN_VUS,
        },
        "fd_cap_pct": 70,
        "open_files_soft": fd_soft,
        "open_files_hard": fd_hard,
    }
