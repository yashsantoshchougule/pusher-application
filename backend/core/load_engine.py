"""Multi-process LoadEngine orchestrator, rolling metrics window, WS fanout, 15s disconnect guard, and DLQ persistence."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import math
import multiprocessing
import os
import queue as thread_queue
import time
from types import SimpleNamespace
from typing import Any
import uuid

from backend.core.config import settings
from backend.core.circuit_breakers import BreakerState, evaluate_circuit_breakers
from backend.core.crash_diagnosis import (
    LatencyBin,
    coarse_latency_distribution,
    compute_crash_diagnosis,
    histogram_percentile,
)
from backend.core.database import (
    db_record_dlq,
    db_save_run,
    get_postgres_repository,
    replay_pending_dlq,
)
from backend.core.db_async import run_db_write
from backend.core.db_shared import target_template
from backend.core.logging_utils import redact_sensitive_text
from backend.core.system_limits import (
    BASE_ENGINE_RAM_MB,
    BROWSER_RAM_PER_VU_MB,
    MAX_ERROR_PCT_CAP,
    MAX_P95_CEILING_MS,
    P95_SUSTAINED_BREACH_SEC,
    RAM_PER_VU_MB,
    ROLLING_BREAKER_WINDOW_SEC,
)
from backend.core.capacity import MILLISECOND_METRICS_SCOPE, detect_knee_of_curve
from backend.core.worker_process import (
    DELTA_FLUSH_INTERVAL_SEC,
    PAUSE_LOOP_LAG_MS,
    STARVATION_LOOP_LAG_MS,
    STARVATION_SUSTAINED_SEC,
    _ProcessWorkerRunner,
    calculate_active_vus,
    run_worker_process,
)

WS_QUEUE_MAXSIZE = 32
DEFAULT_DISCONNECT_GRACE_SEC = 15.0
EMERGENCY_STOP_TIMEOUT_SEC = 0.15
ROLLING_WINDOW_SEC = ROLLING_BREAKER_WINDOW_SEC

# Per-owner asyncio.Queue watchers for real-time WebSocket telemetry broadcast
_WS_WATCHERS: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)


def register_ws_watcher(owner_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
    """Register an active WebSocket telemetry queue for an authenticated operator."""
    _WS_WATCHERS[owner_id].add(q)


def unregister_ws_watcher(owner_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
    """Remove a disconnected WebSocket telemetry queue without leaving empty leaks."""
    watchers = _WS_WATCHERS.get(owner_id)
    if watchers is None:
        return
    watchers.discard(q)
    if not watchers:
        _WS_WATCHERS.pop(owner_id, None)


def ws_watcher_count(owner_id: str) -> int:
    """Return count of currently connected WebSocket dashboard viewers for owner_id."""
    return len(_WS_WATCHERS.get(owner_id, ()))


def broadcast_ws_telemetry(owner_id: str, payload: dict[str, Any]) -> None:
    """Non-blocking fanout dropping oldest queued telemetry frames on slow consumers."""
    for q in list(_WS_WATCHERS.get(owner_id, ())):
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


class RollingMetricsWindow:
    """Sliding window of outcomes and bounded latency buckets for breaker checks."""

    def __init__(self, window_sec: float = ROLLING_WINDOW_SEC) -> None:
        self.window_sec = max(0.5, float(window_sec))
        self._entries: deque[tuple[float, int, int, int, dict[LatencyBin, int]]] = deque()
        self.total = 0
        self.failed = 0
        self.timeouts = 0
        self.buckets: dict[LatencyBin, int] = {}

    def add_sample(
        self,
        *,
        ts: float,
        total: int,
        failed: int,
        timeouts: int,
        bucket_counts: dict[LatencyBin, int],
    ) -> None:
        if total <= 0:
            return
        self._entries.append((ts, total, failed, timeouts, bucket_counts))
        self.total += total
        self.failed += failed
        self.timeouts += timeouts
        for k, v in bucket_counts.items():
            self.buckets[k] = self.buckets.get(k, 0) + v
        self.evict(ts)

    def evict(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._entries and self._entries[0][0] < cutoff:
            _, t, f, to, bmap = self._entries.popleft()
            self.total = max(0, self.total - t)
            self.failed = max(0, self.failed - f)
            self.timeouts = max(0, self.timeouts - to)
            for k, v in bmap.items():
                remaining = self.buckets[k] - v
                if remaining:
                    self.buckets[k] = remaining
                else:
                    self.buckets.pop(k)

    def current_stats(self, now: float) -> dict[str, Any]:
        self.evict(now)
        p95 = histogram_percentile(self.buckets, 95.0) if self.total > 0 else 0.0
        return {
            "total": self.total,
            "failed": self.failed,
            "timeouts": self.timeouts,
            "p95_ms": p95,
        }


class LoadEngine:
    """Coordinates worker shards, live telemetry fanout, breakers, 15s disconnect guard, and DLQ writes."""

    def __init__(
        self,
        *,
        owner_id: str,
        target_url: str,
        project_name: str = "",
        guard_id: str = "PG-ACTIVE",
        guard_expires_at: float = math.inf,
        is_sandbox: bool = False,
        traffic_mode: str = "step_ramp",
        target_vus: int = 100,
        duration_sec: int = 30,
        ram_limit_mb: int = 500,
        max_error_pct: float = 5.0,
        p95_ceiling_ms: float = 1500.0,
        request_timeout_sec: float = 5.0,
        cache_bust: bool = True,
        browser_simulation: bool = False,
        p95_warn_only: bool = False,
        use_journey: bool = False,
        journey_steps: list[dict[str, Any]] | None = None,
        use_multiprocess: bool | None = None,
        worker_count: int | None = None,
        disconnect_grace_sec: float = DEFAULT_DISCONNECT_GRACE_SEC,
        enforce_disconnect_guard: bool = True,
        on_finish: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.run_id = f"run_{uuid.uuid4().hex[:12]}"
        self.owner_id = owner_id
        self.target_url = target_url
        self.project_name = project_name
        self.guard_id = guard_id
        self.guard_expires_at = guard_expires_at
        self.is_sandbox = is_sandbox
        self.traffic_mode = traffic_mode
        self.target_vus = max(1, int(target_vus))
        self.duration_sec = max(1, int(duration_sec))
        self.ram_limit_mb = max(51, int(ram_limit_mb))
        self.max_error_pct = float(max_error_pct)
        self.p95_ceiling_ms = float(p95_ceiling_ms)
        self.effective_max_error_pct = min(self.max_error_pct, MAX_ERROR_PCT_CAP)
        self.effective_p95_ceiling_ms = min(float(self.p95_ceiling_ms), float(MAX_P95_CEILING_MS))
        self.request_timeout_sec = max(1.0, float(request_timeout_sec))
        self.cache_bust = bool(cache_bust)
        self.browser_simulation = bool(browser_simulation)
        self.p95_warn_only = bool(p95_warn_only)
        self.use_journey = bool(use_journey)
        self.journey_steps = list(journey_steps or [])

        wants_mp = self.target_vus >= 128 if use_multiprocess is None else use_multiprocess
        disabled = os.getenv("PUSHER_DISABLE_MULTIPROCESS", "").lower() in {"1", "true", "yes"}
        ram_worker_cap = max(1, (self.ram_limit_mb - 120) // 85)
        desired_workers = worker_count if worker_count is not None else max(2, math.ceil(self.target_vus / 500))
        self.worker_count = max(1, min(desired_workers, os.cpu_count() or 1, ram_worker_cap, self.target_vus, 8))
        self.use_multiprocess = bool(wants_mp and not disabled and self.worker_count >= 2)
        if not self.use_multiprocess:
            self.worker_count = 1

        self.disconnect_grace_sec = max(0.05, float(disconnect_grace_sec))
        self.enforce_disconnect_guard = bool(enforce_disconnect_guard)
        self.on_finish = on_finish

        # Lifecycle state
        self.status = "IDLE"
        self.verdict = "RUNNING"
        self.trip_reason: str | None = None
        self.status_label = "RUNNING"
        self.scaling_paused = False
        self.start_time = 0.0
        self.end_time = 0.0
        self.last_rss_mb = 50.0
        self._worker_rss: dict[int, float] = {}
        self.loop_lag_ms = 0.0

        # Cumulative metrics
        self.total_requests = 0
        self.status_2xx = 0
        self.status_3xx = 0
        self.status_4xx = 0
        self.status_429 = 0
        self.status_5xx = 0
        self.status_other = 0
        self.timeout_count = 0
        self.network_error_count = 0
        self.failed_requests = 0
        self.successful_journeys = 0
        self.bytes_discarded = 0
        self.cache_hit_count = 0
        self.peak_vus = 0
        self.active_vus = 0
        self.peak_rps = 0
        self.max_latency_ms = 0.0
        self.latency_buckets: dict[LatencyBin, int] = defaultdict(int)
        self.overflow_latencies: list[float] = []
        self.step_agg: dict[int, list[float]] = {}
        self.part_agg: dict[str, dict[str, Any]] = {}
        self.timeline_points: list[dict[str, Any]] = []
        self._last_second_recorded = -1
        self._status_revision = 0
        self.report_saved = False
        self.report_save_failed = False
        self._second_requests = 0
        self._second_failed = 0
        self._second_buckets: dict[LatencyBin, int] = defaultdict(int)

        # Runtime primitives
        self._rolling = RollingMetricsWindow()
        self._breaker_state = BreakerState()
        self._p95_exceeded_observed = False
        self._stop_requested = False
        self._finish_task: asyncio.Task[None] | None = None
        self._traffic_stopped = asyncio.Event()
        self._monitor_task: asyncio.Task[None] | None = None
        self._watchdog_task: asyncio.Task[None] | None = None
        self._last_client_contact = 0.0
        self._embedded_tasks: list[asyncio.Task[None]] = []
        self._processes: list[Any] = []
        self._mp_stop_event: Any = None
        self._mp_start_event: Any = None
        self._delta_queue: Any = None
        self.lease_deadline: Any = None

    def attach_lease(self, deadline: float) -> None:
        if self.use_multiprocess:
            self.lease_deadline = multiprocessing.get_context("spawn").Value("d", deadline)
        else:
            self.lease_deadline = SimpleNamespace(value=deadline)

    def start(self) -> None:
        """Launch worker shards, monitor loop, and 15-second disconnect guard watchdog."""
        if self.status != "IDLE":
            raise RuntimeError("LoadEngine has already been started.")
        self.status = "RUNNING"
        self.verdict = "RUNNING"
        self.status_label = "RUNNING"
        self.start_time = time.time()
        self._last_second_recorded = 0
        self._stop_requested = False

        if self.use_multiprocess:
            ctx = multiprocessing.get_context("spawn")
            self._delta_queue = ctx.Queue(maxsize=1024)
            self._mp_stop_event = ctx.Event()
            self._mp_start_event = ctx.Event()
            per_worker_cap = max(1, math.ceil(self.target_vus / self.worker_count))
            for wid in range(self.worker_count):
                cfg = self._worker_config(wid, per_worker_cap)
                proc = ctx.Process(
                    target=run_worker_process,
                    args=(cfg, self._delta_queue, self._mp_stop_event, self._mp_start_event),
                    daemon=True,
                )
                proc.start()
                self._processes.append(proc)
            self._mp_start_event.set()
        else:
            self._delta_queue = thread_queue.Queue(maxsize=2048)
            self._mp_stop_event = asyncio.Event()
            self._mp_start_event = asyncio.Event()
            self._mp_start_event.set()
            per_worker_cap = max(1, math.ceil(self.target_vus / self.worker_count))
            for wid in range(self.worker_count):
                runner = _ProcessWorkerRunner(
                    self._worker_config(wid, per_worker_cap),
                    self._delta_queue,
                    self._mp_stop_event,
                    self._mp_start_event,
                )
                self._embedded_tasks.append(asyncio.create_task(runner.run()))

        self._monitor_task = asyncio.create_task(self._monitor_until_stopped())
        if ws_watcher_count(self.owner_id):
            self.note_client_attached()

    def _worker_config(self, worker_id: int, per_worker_cap: int) -> dict[str, Any]:
        return {
            "worker_id": worker_id,
            "worker_count": self.worker_count,
            "worker_vu_cap": per_worker_cap,
            "target_vus": self.target_vus,
            "duration_sec": self.duration_sec,
            "traffic_mode": self.traffic_mode,
            "target_url": self.target_url,
            "is_sandbox": self.is_sandbox,
            "guard_id": self.guard_id,
            "run_id": self.run_id,
            "guard_expires_at": self.guard_expires_at,
            "lease_deadline": self.lease_deadline,
            "request_timeout_sec": self.request_timeout_sec,
            "cache_bust": self.cache_bust,
            "browser_simulation": self.browser_simulation,
            "use_journey": self.use_journey,
            "journey_steps": self.journey_steps,
            "start_time": self.start_time,
        }

    async def emergency_stop(self, reason: str = "STOPPED (Emergency Stop)") -> dict[str, Any]:
        """Request shutdown and wait briefly for outbound traffic to stop."""
        t0 = time.perf_counter()
        if self.status == "RUNNING":
            self._stop_requested = True
            self.trip_reason = self.trip_reason or reason
            self.status_label = reason

        current_task = asyncio.current_task()
        if self._monitor_task is not None and not self._monitor_task.done() and self._monitor_task is not current_task:
            self._monitor_task.cancel()
        self._schedule_finish()
        try:
            await asyncio.wait_for(self._traffic_stopped.wait(), timeout=EMERGENCY_STOP_TIMEOUT_SEC)
        except TimeoutError:
            pass
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "stopped": self._traffic_stopped.is_set(),
            "status": self.status,
            "run_id": self.run_id,
            "verdict": self.verdict,
            "status_label": self.status_label,
            "elapsed_ms": elapsed_ms,
        }

    async def wait_until_done(self) -> None:
        if self._monitor_task is not None:
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
        if self._finish_task is not None:
            await asyncio.shield(self._finish_task)

    def workers_healthy(self) -> bool:
        if self.status != "RUNNING":
            return True
        if self._monitor_task is None or self._monitor_task.done():
            return False
        return not any(proc.exitcode not in (None, 0) for proc in self._processes) and not any(
            task.done() and (task.cancelled() or task.exception() is not None)
            for task in self._embedded_tasks
        )

    def _schedule_finish(self) -> asyncio.Task[None]:
        if self._finish_task is None:
            if self.status == "RUNNING":
                self.status = "STOPPING"
            self._finish_task = asyncio.create_task(self._finish_run())
        return self._finish_task

    def _reap_processes(self) -> bool:
        """Join child workers off the event loop. Return whether any was forced to stop."""
        deadline = time.monotonic() + (0.05 if self._stop_requested else 0.08)
        for proc in self._processes:
            proc.join(timeout=max(0.0, deadline - time.monotonic()))
        forced = [proc for proc in self._processes if proc.is_alive()]
        for proc in forced:
            proc.kill()
        for proc in self._processes:
            proc.join()
            proc.close()
        self._processes.clear()
        return bool(forced)

    async def _disconnect_grace_watchdog(self) -> None:
        """Automatically halt a live test if zero dashboard WebSocket viewers remain for 15s."""
        poll_interval = min(0.25, self.disconnect_grace_sec / 4.0)
        try:
            while self.status == "RUNNING" and not self._stop_requested:
                if ws_watcher_count(self.owner_id):
                    self.note_client_contact()
                elif time.monotonic() - self._last_client_contact >= self.disconnect_grace_sec:
                    await self.emergency_stop("STOPPED (CLIENT_DISCONNECTED)")
                    return
                await asyncio.sleep(poll_interval)
        except asyncio.CancelledError:
            return

    def note_client_attached(self) -> None:
        if self.enforce_disconnect_guard and self.status == "RUNNING" and self._watchdog_task is None:
            self._last_client_contact = time.monotonic()
            self._watchdog_task = asyncio.create_task(self._disconnect_grace_watchdog())

    def note_client_contact(self) -> None:
        if self._watchdog_task is not None:
            self._last_client_contact = time.monotonic()

    def _consume_delta(self, delta: dict[str, Any]) -> list[dict[str, Any]]:
        dtype = delta.get("type")
        if dtype != "delta":
            return []

        req_count = int(delta.get("total") or 0)
        failed = int(delta.get("failed") or 0)
        timeouts = int(delta.get("timeouts") or 0)

        self.total_requests += req_count
        self.status_2xx += int(delta.get("status_2xx") or 0)
        self.status_3xx += int(delta.get("status_3xx") or 0)
        self.status_4xx += int(delta.get("status_4xx") or 0)
        self.status_429 += int(delta.get("status_429") or 0)
        self.status_5xx += int(delta.get("status_5xx") or 0)
        self.status_other += int(delta.get("other") or 0)
        self.timeout_count += timeouts
        self.network_error_count += int(delta.get("network_errors") or 0)
        self.failed_requests += failed
        self.successful_journeys += int(delta.get("successful_journeys") or 0)
        self.bytes_discarded += int(delta.get("bytes_discarded") or 0)
        self.cache_hit_count += int(delta.get("cache_hit_count") or 0)
        self.max_latency_ms = max(self.max_latency_ms, float(delta.get("max_latency_ms") or 0.0))

        if self.use_multiprocess:
            self._worker_rss[int(delta["worker_id"])] = float(delta.get("rss_mb") or 0.0)
            self.last_rss_mb = max(50.0, sum(self._worker_rss.values()))
        else:
            per_vu_mb = BROWSER_RAM_PER_VU_MB if self.browser_simulation else RAM_PER_VU_MB
            self.last_rss_mb = round(BASE_ENGINE_RAM_MB + per_vu_mb * int(delta.get("active_vus") or 0), 2)
        self.loop_lag_ms = max(self.loop_lag_ms, float(delta.get("loop_lag_ms") or 0.0))

        delta_buckets: dict[LatencyBin, int] = {}
        for k, v in delta.get("latency_buckets") or ():
            val = int(v)
            self.latency_buckets[k] += val
            delta_buckets[k] = val

        overflow_remaining = 1000 - len(self.overflow_latencies)
        if overflow_remaining > 0:
            self.overflow_latencies.extend((delta.get("overflow_latencies") or [])[:overflow_remaining])

        now = time.time()
        self._rolling.add_sample(ts=now, total=req_count, failed=failed, timeouts=timeouts, bucket_counts=delta_buckets)
        self._second_requests += req_count
        self._second_failed += failed
        for k, v in delta_buckets.items():
            self._second_buckets[k] += v

        for idx_raw, vals in (delta.get("step_deltas") or {}).items():
            idx = int(idx_raw)
            cur = self.step_agg.get(idx)
            if cur is None:
                self.step_agg[idx] = list(vals)
            else:
                cur[0] += float(vals[0])
                cur[1] += float(vals[1])
                cur[2] += float(vals[2])
                cur[3] = min(cur[3], float(vals[3]))
                cur[4] = max(cur[4], float(vals[4]))
                if vals[6] > cur[6]:
                    cur[5:7] = vals[5:7]

        for pkey, pdelta in (delta.get("part_deltas") or {}).items():
            agg = self.part_agg.get(pkey)
            if agg is None:
                agg = {
                    "part_name": pdelta["part_name"],
                    "method": pdelta["method"],
                    "path": pdelta["path"],
                    "total": 0,
                    "failed": 0,
                    "lat_sum": 0.0,
                    "lat_count": 0,
                    "buckets": defaultdict(int),
                    "codes": defaultdict(int),
                    "first_err_sec": None,
                    "first_err_vus": None,
                }
                self.part_agg[pkey] = agg
            agg["total"] += int(pdelta["total"])
            agg["failed"] += int(pdelta["failed"])
            agg["lat_sum"] += float(pdelta["lat_sum"])
            agg["lat_count"] += int(pdelta["lat_count"])
            for bk, bv in pdelta.get("buckets") or ():
                agg["buckets"][bk] += int(bv)
            for ck, cv in (pdelta.get("codes") or {}).items():
                agg["codes"][ck] += int(cv)
            if pdelta.get("first_err_sec") is not None:
                sec = int(pdelta["first_err_sec"])
                if agg["first_err_sec"] is None or sec < agg["first_err_sec"]:
                    agg["first_err_sec"] = sec
                    agg["first_err_vus"] = pdelta.get("first_err_vus")

        if delta.get("trip_reason") and self.trip_reason is None:
            self.trip_reason = str(delta["trip_reason"])

        return list(delta.get("breaker_samples") or [])

    async def _monitor_until_stopped(self) -> None:
        done_workers = 0
        high_lag_since: float | None = None
        try:
            while self.status == "RUNNING" and not self._stop_requested:
                t_loop = time.perf_counter()
                await asyncio.sleep(DELTA_FLUSH_INTERVAL_SEC)
                lag_ms = max(0.0, ((time.perf_counter() - t_loop) - DELTA_FLUSH_INTERVAL_SEC) * 1000.0)
                self.loop_lag_ms = round(max(self.loop_lag_ms, lag_ms), 1)

                if lag_ms >= PAUSE_LOOP_LAG_MS:
                    self.scaling_paused = True
                elif self.scaling_paused and lag_ms < PAUSE_LOOP_LAG_MS:
                    self.scaling_paused = False

                if lag_ms > STARVATION_LOOP_LAG_MS:
                    if high_lag_since is None:
                        high_lag_since = time.perf_counter()
                    elif time.perf_counter() - high_lag_since >= STARVATION_SUSTAINED_SEC:
                        await self.emergency_stop("STOPPED (Host event-loop starvation)")
                        return
                else:
                    high_lag_since = None

                samples: list[dict[str, Any]] = []
                while True:
                    try:
                        msg = self._delta_queue.get_nowait()
                    except Exception:
                        break
                    if msg.get("type") == "done":
                        done_workers += 1
                        if msg.get("trip_reason") and self.trip_reason is None:
                            self.trip_reason = str(msg["trip_reason"])
                    else:
                        samples.extend(self._consume_delta(msg))

                now = time.time()
                if self.last_rss_mb > self.ram_limit_mb:
                    await self.emergency_stop("TRIPPED (Run RAM limit exceeded)")
                    return
                elapsed = max(0.0, now - self.start_time)
                self.active_vus = (
                    0
                    if self.status != "RUNNING"
                    else calculate_active_vus(self.traffic_mode, self.target_vus, self.duration_sec, elapsed)
                )
                self.peak_vus = max(self.peak_vus, self.active_vus)

                rolling = self._rolling.current_stats(now)
                if rolling["total"] > 0:
                    self._p95_sla_exceeded(rolling["p95_ms"])
                verdict, trip_reason = evaluate_circuit_breakers(
                    self._breaker_state,
                    sorted(samples, key=lambda sample: sample["ts"]),
                    now=now,
                    active_vus=self.active_vus,
                    rolling_total=rolling["total"],
                    rolling_failed=rolling["failed"],
                    rolling_timeouts=rolling["timeouts"],
                    rolling_p95_ms=rolling["p95_ms"],
                    max_error_pct=self.effective_max_error_pct,
                    p95_ceiling_ms=self.effective_p95_ceiling_ms,
                    warn_on_p95=self.p95_warn_only,
                )
                if verdict and trip_reason:
                    await self.emergency_stop(trip_reason)
                    return

                if self.trip_reason:
                    await self.emergency_stop(self.trip_reason)
                    return

                # Record 1-second timeline bucketing + peak RPS
                current_sec = int(elapsed)
                if current_sec > self._last_second_recorded:
                    self._flush_second_bucket(current_sec)

                broadcast_ws_telemetry(self.owner_id, self.snapshot())

                if done_workers >= self.worker_count or elapsed >= self.duration_sec + 0.5:
                    break

            await asyncio.shield(self._schedule_finish())
        except asyncio.CancelledError:
            await asyncio.shield(self._schedule_finish())
        except Exception as exc:
            self.trip_reason = self.trip_reason or f"STOPPED ({type(exc).__name__})"
            await asyncio.shield(self._schedule_finish())

    def _flush_second_bucket(self, sec: int) -> None:
        if self._last_second_recorded >= 0:
            rps = self._second_requests
            self.peak_rps = max(self.peak_rps, rps)
            err_pct = round((self._second_failed / rps) * 100.0, 1) if rps > 0 else 0.0
            sec_p95 = histogram_percentile(self._second_buckets, 95.0) if rps > 0 else 0.0
            if rps > 0 and self.effective_p95_ceiling_ms > 0 and sec_p95 > self.effective_p95_ceiling_ms:
                self._p95_exceeded_observed = True
            self.timeline_points.append({
                "sec": self._last_second_recorded,
                "active_vus": self.active_vus,
                "rps": rps,
                "p95_ms": sec_p95,
                "error_pct": err_pct,
            })
        self._last_second_recorded = sec
        self._second_requests = 0
        self._second_failed = 0
        self._second_buckets.clear()

    def _step_metrics(self) -> list[dict[str, Any]]:
        rows = []
        for idx, vals in sorted(self.step_agg.items()):
            total = int(vals[0])
            step = self.journey_steps[idx]
            rows.append({
                "step_order": idx + 1,
                "name": redact_sensitive_text(str(step.get("name") or f"Step {idx + 1}"))[:80],
                "method": step.get("method", "GET"),
                "path": target_template(step.get("path") or "/")[:256],
                "total": total,
                "failed": int(vals[1]),
                "avg_ms": round(vals[2] / total, 1) if total else 0.0,
                "min_ms": round(vals[3], 1),
                "max_ms": round(vals[4], 1),
                "last_status": int(vals[5]) or None,
            })
        return rows

    async def _finish_run(self) -> None:
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
        if self._mp_stop_event is not None:
            self._mp_stop_event.set()
        for task in self._embedded_tasks:
            task.cancel()
        if self._embedded_tasks:
            await asyncio.gather(*self._embedded_tasks, return_exceptions=True)
            self._embedded_tasks.clear()
        forced = await asyncio.to_thread(self._reap_processes) if self._processes else False
        self.end_time = time.time()

        # Terminating a writer may leave an incomplete multiprocessing queue frame.
        if self._delta_queue is not None and not forced:
            while True:
                try:
                    msg = self._delta_queue.get_nowait()
                    if msg.get("type") == "delta":
                        self._consume_delta(msg)
                except Exception:
                    break
        if self.use_multiprocess and self._delta_queue is not None:
            self._delta_queue.close()
        self._delta_queue = None

        if self._second_requests > 0:
            self._flush_second_bucket(self._last_second_recorded + 1)

        if self.status in ("RUNNING", "STOPPING"):
            if self.trip_reason:
                self.verdict = "TRIPPED" if "TRIPPED" in self.trip_reason else "STOPPED"
                self.status_label = self.trip_reason
            else:
                self.verdict = "PASSED"
                self.status_label = "PASSED (Completed)"
            self.status = "COMPLETED"

        self.active_vus = 0
        self._traffic_stopped.set()
        elapsed_sec = max(1, int(round(self.end_time - self.start_time))) if self.start_time else self.duration_sec
        avg_rps = int(round(self.total_requests / elapsed_sec)) if self.total_requests > 0 else 0
        self.peak_rps = max(self.peak_rps, avg_rps)
        p95_ms = histogram_percentile(self.latency_buckets, 95.0, self.overflow_latencies)
        err_pct = round((self.failed_requests / self.total_requests) * 100.0, 1) if self.total_requests > 0 else 0.0
        bytes_mb = round(self.bytes_discarded / (1024.0 * 1024.0), 3)
        cache_hit_pct = round((self.cache_hit_count / self.total_requests) * 100.0, 1) if self.total_requests > 0 else 0.0

        knee = detect_knee_of_curve(
            self.timeline_points,
            p95_ceiling_ms=self.effective_p95_ceiling_ms,
            max_error_pct=self.effective_max_error_pct,
        )

        part_breakdown: list[dict[str, Any]] = []
        for pdata in self.part_agg.values():
            ptotal = max(1, int(pdata["total"]))
            p95_part = histogram_percentile(pdata["buckets"], 95.0)
            part_breakdown.append({
                "part_name": pdata["part_name"],
                "method": pdata["method"],
                "path": pdata["path"],
                "total": int(pdata["total"]),
                "failed": int(pdata["failed"]),
                "error_pct": round((pdata["failed"] / ptotal) * 100.0, 1),
                "avg_ms": round(pdata["lat_sum"] / max(1, pdata["lat_count"]), 1),
                "p95_ms": p95_part,
                "first_err_sec": pdata["first_err_sec"],
                "first_err_vus": pdata["first_err_vus"],
                "codes": dict(pdata["codes"]),
            })

        diag_input = {
            "verdict": self.verdict,
            "trip_reason": self.trip_reason,
            "status_label": self.status_label,
            "total_requests": self.total_requests,
            "status_429": self.status_429,
            "status_5xx": self.status_5xx,
            "timeout_count": self.timeout_count,
            "network_error_count": self.network_error_count,
            "p95_ms": p95_ms,
            "error_pct": err_pct,
            "effective_max_error_pct": self.effective_max_error_pct,
            "effective_p95_ceiling_ms": self.effective_p95_ceiling_ms,
            "part_breakdown": part_breakdown,
        }
        crash_summary = compute_crash_diagnosis(diag_input)

        run_payload = {
            "run_id": self.run_id,
            "timestamp": datetime.now(tz=timezone.utc).strftime("%H:%M:%S"),
            "target_url": self.target_url,
            "project_name": self.project_name,
            "guard_id": self.guard_id or "PG-ACTIVE",
            "mode": self.traffic_mode,
            "target_vus": self.target_vus,
            "peak_vus": self.peak_vus,
            "duration_sec": self.duration_sec,
            "elapsed_sec": elapsed_sec,
            "peak_rps": self.peak_rps,
            "avg_rps": avg_rps,
            "p95_ms": p95_ms,
            "error_pct": err_pct,
            "total_requests": self.total_requests,
            "status_2xx": self.status_2xx,
            "status_3xx": self.status_3xx,
            "status_4xx": self.status_4xx,
            "status_429": self.status_429,
            "status_5xx": self.status_5xx,
            "status_other": self.status_other,
            "timeout_count": self.timeout_count,
            "network_error_count": self.network_error_count,
            "failed_requests": self.failed_requests,
            "p95_ceiling_ms": self.p95_ceiling_ms,
            "max_error_pct": self.max_error_pct,
            "effective_p95_ceiling_ms": self.effective_p95_ceiling_ms,
            "effective_max_error_pct": self.effective_max_error_pct,
            "ram_limit_mb": self.ram_limit_mb,
            "request_timeout_sec": self.request_timeout_sec,
            "cache_bust": self.cache_bust,
            "browser_simulation": self.browser_simulation,
            "p95_warn_only": self.p95_warn_only,
            "p95_sla_exceeded": self._p95_sla_exceeded(p95_ms),
            "use_journey": self.use_journey,
            "is_sandbox": self.is_sandbox,
            "bytes_discarded_mb": bytes_mb,
            "cache_hit_count": self.cache_hit_count,
            "cache_hit_pct": cache_hit_pct,
            "cdn_cache_warning": self.total_requests >= 20 and self.cache_hit_count * 2 > self.total_requests,
            "ram_mb": self.last_rss_mb,
            "verdict": self.verdict,
            "status_label": self.status_label,
            "knee_vus": knee["knee_vus"],
            "knee_rps": knee["knee_rps"],
            "knee_p95_ms": knee["knee_p95_ms"],
            "bottleneck_summary": crash_summary["headline"],
            "capacity_reason": knee["capacity_reason"],
            "linear_range": knee["linear_range"],
            "optimal_point": knee["optimal_point"],
            "cliff_point": knee["cliff_point"],
            "timeline_points": self.timeline_points,
            "started_at": datetime.fromtimestamp(self.start_time, tz=timezone.utc).isoformat() if self.start_time else None,
            "ended_at_iso": datetime.fromtimestamp(self.end_time, tz=timezone.utc).isoformat(),
            "metrics_scope": MILLISECOND_METRICS_SCOPE,
            "capacity_checked": knee["knee_vus"] > 0,
            "step_metrics": self._step_metrics(),
            "failure_breakdown": part_breakdown,
            "crash_summary": crash_summary,
            "latency_breakdown": {
                **{
                    f"p{percentile}_ms": histogram_percentile(self.latency_buckets, percentile, self.overflow_latencies)
                    for percentile in (50, 90, 95, 99)
                },
                "max_ms": self.max_latency_ms,
                "buckets": coarse_latency_distribution(self.latency_buckets),
            },
        }

        try:
            repo = get_postgres_repository()
            if repo is None:
                await run_db_write(db_save_run, run_payload, self.owner_id)
            elif self.lease_deadline is not None:
                await repo.save_run(run_payload, self.owner_id, require_lease=True)
            else:
                await repo.save_run(run_payload, self.owner_id)
            self.report_saved = True
        except Exception as exc:
            self.report_save_failed = True
            # Clause #25: enqueue sanitized persistence failures to DLQ without leaking target_query or blocking teardown
            dlq_payload = {
                **run_payload,
                "target_url": target_template(run_payload.get("target_url")),
            }
            try:
                repo = get_postgres_repository()
                if repo is None:
                    await run_db_write(
                        db_record_dlq,
                        "test_run",
                        self.run_id,
                        self.owner_id,
                        dlq_payload,
                        type(exc).__name__,
                    )
                else:
                    await repo.record_dlq(
                        "test_run",
                        self.run_id,
                        self.owner_id,
                        dlq_payload,
                        type(exc).__name__,
                        **({"require_lease": True} if self.lease_deadline is not None else {}),
                    )
            except Exception:
                pass
        finally:
            broadcast_ws_telemetry(self.owner_id, self.snapshot(include_timeline=True))
            if self.report_saved:
                try:
                    await replay_pending_dlq(limit=10)
                except Exception:
                    pass
            if self.on_finish is not None:
                try:
                    await self.on_finish()
                except Exception:
                    pass

    def _p95_sla_exceeded(self, p95_ms: float) -> bool:
        if self._breaker_state.p95_over_ceiling_ever or self._p95_exceeded_observed:
            return True
        if self.total_requests > 0 and self.effective_p95_ceiling_ms > 0 and p95_ms > self.effective_p95_ceiling_ms:
            self._p95_exceeded_observed = True
            return True
        return False

    def snapshot(self, *, include_timeline: bool = False) -> dict[str, Any]:
        """Return compact live telemetry state snapshot suitable for WebSocket/HTTP streaming."""
        now = time.time() if self.status == "RUNNING" else (self.end_time or time.time())
        elapsed = round(max(0.0, now - self.start_time), 2) if self.start_time else 0.0
        rolling = self._rolling.current_stats(time.time())
        p95 = rolling["p95_ms"] if rolling["total"] else histogram_percentile(self.latency_buckets, 95.0, self.overflow_latencies)
        rps = int(round(rolling["total"] / min(ROLLING_WINDOW_SEC, max(1.0, elapsed)))) if self.status == "RUNNING" else 0
        err_pct = (
            round((self.failed_requests / self.total_requests) * 100.0, 1)
            if self.total_requests > 0
            else 0.0
        )
        self._status_revision += 1
        first_failure = min(
            (part["first_err_sec"] for part in self.part_agg.values() if part["first_err_sec"] is not None),
            default=None,
        )
        return {
            "run_id": self.run_id,
            "status_revision": self._status_revision,
            "started_at": self.start_time,
            "report_saved": self.report_saved,
            "report_save_failed": self.report_save_failed,
            "status": self.status,
            "verdict": self.verdict,
            "status_label": self.status_label,
            "trip_reason": self.trip_reason,
            "traffic_mode": self.traffic_mode,
            "elapsed_sec": elapsed,
            "duration_sec": self.duration_sec,
            "project_name": self.project_name,
            "effective_p95_ceiling_ms": self.effective_p95_ceiling_ms,
            "effective_max_error_pct": self.effective_max_error_pct,
            "browser_simulation": self.browser_simulation,
            "p95_warn_only": self.p95_warn_only,
            "p95_sla_exceeded": self._p95_sla_exceeded(p95),
            "p95_breach_sec": (
                round(max(0.0, time.time() - self._breaker_state.p95_breach_since), 1)
                if self.status == "RUNNING" and self._breaker_state.p95_breach_since is not None
                else 0.0
            ),
            "p95_sustained_sec": P95_SUSTAINED_BREACH_SEC,
            "is_sandbox": self.is_sandbox,
            "active_vus": self.active_vus,
            "target_vus": self.target_vus,
            "peak_vus": self.peak_vus,
            "current_rps": rps,
            "peak_rps": max(self.peak_rps, rps),
            "p95_ms": p95,
            "error_pct": err_pct,
            "total_requests": self.total_requests,
            "status_2xx": self.status_2xx,
            "status_3xx": self.status_3xx,
            "status_4xx": self.status_4xx,
            "status_429": self.status_429,
            "status_5xx": self.status_5xx,
            "status_other": self.status_other,
            "timeout_count": self.timeout_count,
            "network_error_count": self.network_error_count,
            "first_failure_second": first_failure,
            "successful_journeys": self.successful_journeys,
            "step_metrics": self._step_metrics(),
            "bytes_discarded_mb": round(self.bytes_discarded / (1024.0 * 1024.0), 3),
            "cache_hit_pct": round((self.cache_hit_count / self.total_requests) * 100.0, 1) if self.total_requests else 0.0,
            "cdn_cache_warning": self.total_requests >= 20 and self.cache_hit_count * 2 > self.total_requests,
            "ram_mb": self.last_rss_mb,
            "ram_measurement": "worker_rss" if self.use_multiprocess and any(self._worker_rss.values()) else "estimated",
            "execution_location": settings.execution_location,
            **(
                {
                    "coordinator_pid": os.getpid(),
                    "worker_mode": "multiprocess" if self.use_multiprocess else "shared_process",
                    "worker_pids": (
                        [proc.pid for proc in self._processes if getattr(proc, "pid", None)]
                        if self.use_multiprocess
                        else [os.getpid()]
                    ),
                }
                if not settings.is_production
                else {}
            ),
            "loop_lag_ms": self.loop_lag_ms,
            "scaling_paused": self.scaling_paused,
            "timeline_point": self.timeline_points[-1] if self.timeline_points else None,
            **({"timeline_points": self.timeline_points[-120:]} if include_timeline else {}),
        }
