"""Exercise Pusher against its bundled synthetic loopback-only target."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

fixture_path = Path(__file__).resolve()
for parent in fixture_path.parents:
    if (parent / "backend" / "core" / "load_engine.py").is_file():
        sys.path.insert(0, str(parent))
        break
sys.path.insert(0, str(fixture_path.parents[1] / "mocks"))

from mock_target_server import synthetic_target


async def measure(vus: int, seconds: int, workdir: str) -> dict:
    settings_env = {
        "PUSHER_MODE": "local_dev",
        "DATABASE_URL": "",
        "PUSHER_REQUIRE_POSTGRES": "false",
        "PUSHER_DB_PATH": str(Path(workdir) / "benchmark.sqlite"),
    }
    os.environ.update(settings_env)
    async with synthetic_target() as (origin, observed):
        os.environ["PUSHER_SANDBOX_ORIGINS"] = json.dumps([origin])
        from backend.core.database import db_get_run, init_local_sqlite_tables
        from backend.core.load_engine import LoadEngine
        from backend.core.run_manager import RunManager
        from backend.core.system_limits import get_os_fd_limits, host_ram_snapshot

        init_local_sqlite_tables()
        limits = host_ram_snapshot()
        fd_soft, fd_hard = get_os_fd_limits()
        ram_limit = min(1024, limits["max_safe_ram_mb"])
        manager = RunManager()
        owner = "loopback-benchmark"
        engine = LoadEngine(
            owner_id=owner, target_url=origin + "/fixture", is_sandbox=True,
            traffic_mode="steady_crowd", target_vus=vus, duration_sec=seconds + 20,
            ram_limit_mb=ram_limit, worker_count=4, use_multiprocess=True,
        )
        start = time.monotonic()
        await manager.reserve_and_start(owner, engine, target_vus=vus, ram_limit_mb=ram_limit)
        peak_ram = peak_loop_lag = sustained_seconds = 0
        started_measuring = None
        stop = None
        try:
            async with asyncio.timeout(seconds + 18):
                while engine.status == "RUNNING" and sustained_seconds < seconds:
                    peak_ram = max(peak_ram, engine.last_rss_mb)
                    peak_loop_lag = max(peak_loop_lag, engine.loop_lag_ms)
                    if engine.active_vus == vus and engine.total_requests > 0:
                        started_measuring = started_measuring or time.monotonic()
                        sustained_seconds = round(time.monotonic() - started_measuring, 2)
                    else:
                        started_measuring = None
                        if time.monotonic() - start >= 12:
                            break
                    await asyncio.sleep(0.25)
        finally:
            if engine.status == "RUNNING":
                stop = await engine.emergency_stop()
            await asyncio.wait_for(engine.wait_until_done(), timeout=15)
        report = db_get_run(engine.run_id, owner) or {}
        return {
            "requested_vus": vus, "peak_engine_vus": engine.peak_vus, "sustained_seconds": sustained_seconds,
            "peak_inflight_at_target": observed["peak"], "observed_requests": observed["requests"],
            "engine_requests": engine.total_requests, "p95_ms": report.get("p95_ms"),
            "error_pct": report.get("error_pct"), "worker_processes": engine.worker_count,
            "peak_worker_ram_mb": peak_ram, "peak_loop_lag_ms": peak_loop_lag,
            "fd_soft": fd_soft, "fd_hard": fd_hard,
            "status": engine.status_label, "stop_ms": stop.get("elapsed_ms") if stop else None,
            "passed": bool(stop and stop.get("stopped") and stop["elapsed_ms"] < 200
                           and sustained_seconds >= seconds * 0.75 and observed["requests"] > vus
                           and report.get("error_pct") is not None and report["error_pct"] <= 2),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vus", type=int, choices=(10, 200, 2000), default=10)
    parser.add_argument("--seconds", type=int, choices=(10, 30, 60), default=10)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pusher-loopback-") as directory:
        result = asyncio.run(measure(args.vus, args.seconds, directory))
    print(json.dumps(result, sort_keys=True))
    sys.exit(0 if result["passed"] else 1)
