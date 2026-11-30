"""Spawned worker-process VU coroutine runner and six traffic-shaping schedules."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, defaultdict, deque
from collections.abc import Awaitable, Callable
import math
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import psutil

from backend.core.circuit_breakers import CONSECUTIVE_429_LIMIT, CONSECUTIVE_5XX_LIMIT, RATE_429_WINDOW_SEC
from backend.core.crash_diagnosis import LatencyBin, bucket_for_latency, classify_error_code
from backend.core.http_runner import AiohttpLoadClient, get_fast_loop_factory
from backend.core.journey_service import (
    CompiledJourneyStep,
    compile_journey_step,
    evaluate_journey_response,
    render_journey_value,
)
from backend.core.system_limits import (
    RUSH_WARMUP_MIN_VUS,
    RUSH_WARMUP_RATIO,
    RUSH_WARMUP_SECONDS,
    SOAK_RATIO,
    SPIKE_BASE_RATIO,
    SPIKE_END_PROGRESS,
    SPIKE_START_PROGRESS,
    STEP_RAMP_MIN_SECONDS,
    STEP_RAMP_RATIOS,
    STRESS_START_RATIO,
    get_os_fd_cap,
)

DELTA_FLUSH_INTERVAL_SEC = 0.25
PAUSE_LOOP_LAG_MS = 150.0
STARVATION_LOOP_LAG_MS = 500.0
STARVATION_SUSTAINED_SEC = 5.0
MAX_OVERFLOW_SAMPLES_PER_FLUSH = 250
MAX_BREAKER_SAMPLES_PER_FLUSH = 200
BROWSER_MAX_PARALLEL_ASSETS = 6
BROWSER_ASSET_CACHE_TTL_SEC = 60.0
BROWSER_ASSET_CACHE_MAX_ROUTES = 64
BROWSER_COOKIE_LIMIT = 16
BROWSER_COOKIE_MAX_BYTES = 2048


def _update_vu_cookies(cookies: dict[str, str], updates: Sequence[tuple[str, str]] | None) -> str:
    """Update a VU's bounded cookie jar and format a single HTTP Cookie header."""
    if updates:
        for name, val in updates:
            if name in cookies:
                del cookies[name]
            elif len(cookies) >= BROWSER_COOKIE_LIMIT:
                cookies.pop(next(iter(cookies)))
            cookies[name] = val
    if not cookies:
        return ""
    header = "; ".join(f"{k}={v}" for k, v in cookies.items())
    return header if len(header) <= BROWSER_COOKIE_MAX_BYTES else ""


def _append_breaker_sample(samples: list[dict[str, Any]], sample: dict[str, Any]) -> None:
    """Append a coordinator breaker sample without letting healthy bursts starve failures."""
    if len(samples) < MAX_BREAKER_SAMPLES_PER_FLUSH:
        samples.append(sample)
        return
    needs_keep = (not sample["ok"]) or int(samples[-1].get("status_code") or 0) >= 500
    if not needs_keep:
        return
    evict_idx = next(
        (
            i for i, item in enumerate(samples)
            if item.get("ok") and (i == 0 or int(samples[i - 1].get("status_code") or 0) < 500)
        ),
        None,
    )
    if evict_idx is None:
        evict_idx = next((i for i, item in enumerate(samples) if item.get("ok")), None)
    if evict_idx is not None:
        samples.pop(evict_idx)
        samples.append(sample)


def normalize_traffic_mode(mode: str | None) -> str:
    """Normalize display labels or snake_case strings to canonical internal traffic mode keys."""
    raw = (mode or "step_ramp").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "steady": "steady_crowd",
        "steady_crowd": "steady_crowd",
        "step": "step_ramp",
        "step_ramp": "step_ramp",
        "spike": "spike_test",
        "spike_test": "spike_test",
        "stress": "stress_ladder",
        "stress_ladder": "stress_ladder",
        "soak": "soak_run",
        "soak_run": "soak_run",
        "rush": "capacity_rush",
        "capacity_rush": "capacity_rush",
    }
    return aliases.get(raw, "step_ramp")


def calculate_active_vus(
    traffic_mode: str,
    target_vus: int,
    duration_sec: float,
    elapsed_sec: float,
) -> int:
    """Compute global target active VUs at elapsed_sec across all six traffic profiles."""
    target = max(1, int(target_vus))
    duration = max(1.0, float(duration_sec))
    elapsed = max(0.0, float(elapsed_sec))
    mode = normalize_traffic_mode(traffic_mode)

    if mode == "steady_crowd":
        return target

    if mode == "step_ramp":
        step_dur = max(STEP_RAMP_MIN_SECONDS, duration / len(STEP_RAMP_RATIOS))
        step_idx = min(len(STEP_RAMP_RATIOS) - 1, max(0, int(elapsed // step_dur)))
        return max(1, min(target, int(math.ceil(target * STEP_RAMP_RATIOS[step_idx]))))

    if mode == "spike_test":
        progress = min(1.0, elapsed / duration)
        if SPIKE_START_PROGRESS <= progress < SPIKE_END_PROGRESS:
            return target
        return max(1, int(math.ceil(target * SPIKE_BASE_RATIO)))

    if mode == "stress_ladder":
        progress = min(1.0, elapsed / duration)
        ratio = STRESS_START_RATIO + (1.0 - STRESS_START_RATIO) * progress
        return max(1, min(target, int(math.ceil(target * ratio))))

    if mode == "soak_run":
        return max(1, int(math.ceil(target * SOAK_RATIO)))

    # capacity_rush: short warm-up phase followed by immediate 100% surge
    warmup_vus = min(
        target,
        max(min(target, RUSH_WARMUP_MIN_VUS), int(math.ceil(target * RUSH_WARMUP_RATIO))),
    )
    if duration > RUSH_WARMUP_SECONDS and elapsed < RUSH_WARMUP_SECONDS:
        return max(1, warmup_vus)
    return target


def worker_active_target(
    traffic_mode: str,
    global_target_vus: int,
    duration_sec: float,
    elapsed_sec: float,
    worker_id: int,
    worker_count: int,
    worker_vu_cap: int,
) -> int:
    """Distribute global active VUs evenly across N worker shards within each worker's cap."""
    global_active = calculate_active_vus(traffic_mode, global_target_vus, duration_sec, elapsed_sec)
    shards = max(1, int(worker_count))
    base = global_active // shards
    rem = global_active % shards
    allocated = base + (1 if worker_id < rem else 0)
    return max(0, min(worker_vu_cap, allocated))


def _append_cache_buster(url: str, cb_value: str) -> str:
    parts = urlsplit(url)
    query_items = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "_cb"]
    query_items.append(("_cb", cb_value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(query_items), ""))


class _ProcessWorkerRunner:
    """Async VU task scheduler running inside either a spawned process or embedded loop."""

    def __init__(
        self,
        config: dict[str, Any],
        delta_queue: Any,
        mp_stop_event: Any,
        mp_start_event: Any = None,
    ) -> None:
        self.worker_id = int(config.get("worker_id", 0))
        self.worker_count = max(1, int(config.get("worker_count", 1)))
        self.worker_vu_cap = max(1, int(config.get("worker_vu_cap", config.get("target_vus", 1))))
        self.global_target_vus = max(1, int(config.get("target_vus", 1)))
        self.duration_sec = max(1.0, float(config.get("duration_sec", 30.0)))
        self.traffic_mode = str(config.get("traffic_mode", "step_ramp"))
        self.target_url = str(config.get("target_url", ""))
        self.is_sandbox = bool(config.get("is_sandbox", False))
        self.guard_id = str(config.get("guard_id") or "")
        self.run_id = str(config.get("run_id") or "")
        self.guard_expires_at = float(config.get("guard_expires_at") or math.inf)
        self.lease_deadline = config.get("lease_deadline")
        self.request_timeout_sec = max(1.0, float(config.get("request_timeout_sec", 5.0)))
        self.cache_bust = bool(config.get("cache_bust", True))
        self.browser_simulation = bool(config.get("browser_simulation", False))
        self.use_journey = bool(config.get("use_journey", False))
        self._asset_cache: OrderedDict[str, tuple[float, list[str]]] = OrderedDict()
        self.start_time = float(config.get("start_time") or time.time())
        self.run_epoch = int(self.start_time * 1000)

        raw_steps = list(config.get("journey_steps") or [])
        self.journey_steps: list[CompiledJourneyStep] = [
            compile_journey_step(s, index=idx) for idx, s in enumerate(raw_steps, start=1)
        ]

        self.delta_queue = delta_queue
        self.mp_stop_event = mp_stop_event
        self.mp_start_event = mp_start_event

        self.local_stop = asyncio.Event()
        self._vu_wake_event = asyncio.Event()
        self._active_vu_limit: int = self.worker_vu_cap
        self.scaling_paused = False
        self.loop_lag_ms = 0.0
        self.trip_reason: str | None = None
        self._worker_tasks: list[asyncio.Task[None]] = []
        self._proc = psutil.Process()

        # Delta counters reset every 250 ms flush
        self._inflight = 0
        self._inflight_peak = 0
        self._d_total = 0
        self._d_2xx = 0
        self._d_3xx = 0
        self._d_4xx = 0
        self._d_429 = 0
        self._d_5xx = 0
        self._d_timeouts = 0
        self._d_network_errors = 0
        self._d_other = 0
        self._d_failed = 0
        self._d_successful_journeys = 0
        self._d_bytes = 0
        self._d_cache_hits = 0
        self._d_max_latency = 0.0
        self._d_buckets: dict[LatencyBin, int] = defaultdict(int)
        self._d_overflow: list[float] = []
        self._d_breaker_samples: list[dict[str, Any]] = []
        self._local_429s: deque[float] = deque(maxlen=CONSECUTIVE_429_LIMIT)
        self._local_5xx = 0
        self._d_step_stats: dict[int, list[float]] = {}
        self._d_part_stats: dict[str, dict[str, Any]] = {}

        base_split = urlsplit(self.target_url)
        self._base_origin = f"{base_split.scheme}://{base_split.netloc}/"
        self._base_path = base_split.path or "/"
        self._global_vu_offset = self.worker_id * self.worker_vu_cap

    def _wake_workers(self) -> None:
        ev = self._vu_wake_event
        ev.set()
        self._vu_wake_event = asyncio.Event()

    def _stagger_delay(self, vu_index: int) -> float:
        if self.global_target_vus < 64:
            return 0.0
        stagger_slots = 250 if self.global_target_vus >= 500 else 64
        return ((self.worker_id * 17 + vu_index) % stagger_slots) * 0.004

    async def _micro_stagger(self, vu_index: int) -> None:
        delay = self._stagger_delay(vu_index)
        if delay > 0:
            await asyncio.sleep(delay)

    def _guard_remaining(self, now_wall: float) -> float:
        if not math.isfinite(self.guard_expires_at):
            return math.inf
        return self.guard_expires_at - now_wall

    def _authorization_failure(self) -> str | None:
        if self.lease_deadline is not None and time.monotonic() >= self.lease_deadline.value:
            return "TRIPPED (Run coordination lease expired)"
        if self._guard_remaining(time.time()) <= 0:
            return "TRIPPED (Guard verification expired)"
        return None

    def _trigger_trip(self, reason: str) -> None:
        if self.trip_reason is None:
            self.trip_reason = reason
        self.local_stop.set()
        self._wake_workers()

    def _record_result(
        self,
        res: dict[str, Any],
        *,
        method: str,
        path: str,
        part_name: str,
        step_index: int | None = None,
    ) -> None:
        now = time.time()
        status_code = int(res.get("status_code") or 0)
        latency_ms = float(res.get("latency_ms") or 0.0)
        err_code = str(res.get("error_code") or "")
        ok = bool(res.get("ok"))

        self._d_total += 1
        self._d_bytes += int(res.get("bytes_discarded") or 0)
        if res.get("cache_hit"):
            self._d_cache_hits += 1
        if latency_ms > self._d_max_latency:
            self._d_max_latency = latency_ms

        bkey = bucket_for_latency(latency_ms)
        self._d_buckets[bkey] += 1
        if bkey == "b_over" and len(self._d_overflow) < MAX_OVERFLOW_SAMPLES_PER_FLUSH:
            self._d_overflow.append(latency_ms)

        if 200 <= status_code < 300:
            self._d_2xx += 1
        elif 300 <= status_code < 400:
            self._d_3xx += 1
        elif status_code == 429:
            self._d_429 += 1
            self._d_4xx += 1
        elif 400 <= status_code < 500:
            self._d_4xx += 1
        elif 500 <= status_code < 600:
            self._d_5xx += 1
        elif err_code == "timeout":
            self._d_timeouts += 1
        elif err_code:
            self._d_network_errors += 1
        else:
            self._d_other += 1

        if not ok:
            self._d_failed += 1

        if err_code == "http_403_waf" and status_code == 403:
            self._trigger_trip("TRIPPED (Edge Security / WAF Blocking 403)")
        if status_code == 429:
            self._local_429s.append(now)
            if len(self._local_429s) == CONSECUTIVE_429_LIMIT and now - self._local_429s[0] <= RATE_429_WINDOW_SEC:
                self._trigger_trip("TRIPPED (Rate Limit / Edge 429 Surge)")
        if 500 <= status_code < 600:
            self._local_5xx += 1
            if self._local_5xx >= CONSECUTIVE_5XX_LIMIT:
                self._trigger_trip("TRIPPED (Server Overload: 5 Consecutive 5xx Responses)")
        elif 0 < status_code < 500:
            self._local_5xx = 0

        # Prioritize failures and 5xx-resetting OK samples when coordinator batch capacity fills.
        _append_breaker_sample(self._d_breaker_samples, {
            "ts": now,
            "status_code": status_code,
            "error_code": err_code,
            "latency_ms": latency_ms,
            "ok": ok,
        })

        part_key = f"{method} {part_name or path}"
        pstat = self._d_part_stats.get(part_key)
        if pstat is None:
            pstat = {
                "part_name": part_name or path,
                "method": method,
                "path": path,
                "total": 0,
                "failed": 0,
                "lat_sum": 0.0,
                "lat_count": 0,
                "buckets": defaultdict(int),
                "codes": defaultdict(int),
                "first_err_sec": None,
                "first_err_vus": None,
            }
            self._d_part_stats[part_key] = pstat

        pstat["total"] += 1
        pstat["lat_sum"] += latency_ms
        pstat["lat_count"] += 1
        pstat["buckets"][bkey] += 1
        if not ok:
            pstat["failed"] += 1
            canon = classify_error_code(err_code, status_code)
            if canon in ("http_4xx", "http_5xx") and 400 <= status_code < 600:
                canon = f"http_{status_code}"
            pstat["codes"][canon] += 1
            if pstat["first_err_sec"] is None:
                active_local = min(len(self._worker_tasks), self._active_vu_limit) if self._worker_tasks else 1
                pstat["first_err_sec"] = max(0, int(now - self.start_time))
                pstat["first_err_vus"] = max(1, active_local * self.worker_count)

        if step_index is not None:
            s_entry = self._d_step_stats.get(step_index)
            if s_entry is None:
                # [total, failed, lat_sum, min_ms, max_ms, last_http_status, observed_at]
                s_entry = [0.0, 0.0, 0.0, latency_ms, latency_ms, 0, 0.0]
                self._d_step_stats[step_index] = s_entry
            s_entry[0] += 1
            if not ok:
                s_entry[1] += 1
            s_entry[2] += latency_ms
            if latency_ms < s_entry[3]:
                s_entry[3] = latency_ms
            if latency_ms > s_entry[4]:
                s_entry[4] = latency_ms
            if 100 <= status_code < 600:
                s_entry[5] = status_code
                s_entry[6] = now

    def _cached_route_assets(self, route_key: str) -> list[str] | None:
        entry = self._asset_cache.get(route_key)
        if entry is None:
            return None
        expires_at, assets = entry
        if time.monotonic() >= expires_at:
            self._asset_cache.pop(route_key, None)
            return None
        self._asset_cache.move_to_end(route_key)
        return assets

    def _store_route_assets(self, route_key: str, assets: list[str]) -> None:
        self._asset_cache[route_key] = (time.monotonic() + BROWSER_ASSET_CACHE_TTL_SEC, list(assets))
        self._asset_cache.move_to_end(route_key)
        while len(self._asset_cache) > BROWSER_ASSET_CACHE_MAX_ROUTES:
            self._asset_cache.popitem(last=False)

    async def _fetch_page_assets(
        self,
        client: AiohttpLoadClient,
        page_url: str,
        assets: list[str],
        base_headers: dict[str, str],
        cookie_header: str,
    ) -> None:
        """Fetch page sub-resources in 6-wide parallel streams matching browser HTTP concurrency."""
        if not assets:
            return
        sem = asyncio.Semaphore(BROWSER_MAX_PARALLEL_ASSETS)

        async def _fetch_one(asset_url: str) -> None:
            if self.local_stop.is_set() or self.mp_stop_event.is_set():
                return
            async with sem:
                if self.local_stop.is_set() or self.mp_stop_event.is_set():
                    return
                if reason := self._authorization_failure():
                    self._trigger_trip(reason)
                    return
                headers = dict(base_headers)
                headers["Referer"] = page_url
                headers["Accept"] = "*/*"
                if cookie_header:
                    headers["Cookie"] = cookie_header
                if self.cache_bust:
                    headers["Cache-Control"] = "no-cache"
                self._inflight += 1
                if self._inflight > self._inflight_peak:
                    self._inflight_peak = self._inflight
                try:
                    asset_res = await client.execute_request(
                        "GET",
                        asset_url,
                        headers=headers,
                        capture=False,
                        browser_headers=True,
                    )
                finally:
                    self._inflight = max(0, self._inflight - 1)
                asset_path = urlsplit(asset_url).path or "/"
                self._record_result(
                    asset_res,
                    method="GET",
                    path=asset_path,
                    part_name="Page Assets (CSS/JS/Media)",
                )

        await asyncio.gather(*(_fetch_one(u) for u in assets), return_exceptions=True)

    async def _vu_worker(self, client: AiohttpLoadClient, vu_index: int) -> None:
        seq = 0
        base_headers: dict[str, str] = {}
        if self.guard_id:
            base_headers["X-Pusher-Guard-ID"] = self.guard_id
        if self.run_id:
            base_headers["X-Pusher-Run-ID"] = self.run_id
        cookies: dict[str, str] = {}
        cookie_header = ""

        await self._micro_stagger(vu_index)
        while not self.local_stop.is_set() and not self.mp_stop_event.is_set():
            if vu_index >= self._active_vu_limit:
                await self._vu_wake_event.wait()
                continue
            if reason := self._authorization_failure():
                self._trigger_trip(reason)
                break
            seq += 1
            url = render_journey_value(self.target_url, {}, vu_index=self._global_vu_offset + vu_index)
            if self.cache_bust:
                url = _append_cache_buster(url, f"{self.run_epoch}_{vu_index}_{seq}")

            req_headers = dict(base_headers)
            route_assets: list[str] | None = None
            need_discovery = False
            if self.browser_simulation:
                if cookie_header:
                    req_headers["Cookie"] = cookie_header
                route_assets = self._cached_route_assets(self._base_path)
                need_discovery = route_assets is None

            self._inflight += 1
            if self._inflight > self._inflight_peak:
                self._inflight_peak = self._inflight
            try:
                res = await client.execute_request(
                    "GET",
                    url,
                    headers=req_headers,
                    capture=False,
                    extract_assets=need_discovery,
                    browser_headers=self.browser_simulation,
                    capture_cookies=self.browser_simulation,
                )
            finally:
                self._inflight = max(0, self._inflight - 1)

            self._record_result(res, method="GET", path=self._base_path, part_name="Primary Endpoint")
            if self.browser_simulation:
                if res.get("set_cookies"):
                    cookie_header = _update_vu_cookies(cookies, res["set_cookies"])
                if need_discovery and res.get("ok"):
                    route_assets = list(res.get("assets") or [])
                    self._store_route_assets(self._base_path, route_assets)
                if res.get("ok") and route_assets:
                    await self._fetch_page_assets(client, url, route_assets, base_headers, cookie_header)
            await asyncio.sleep(0)

    async def _vu_journey_worker(self, client: AiohttpLoadClient, vu_index: int) -> None:
        seq = 0
        global_vu = self._global_vu_offset + vu_index
        base_headers: dict[str, str] = {}
        if self.guard_id:
            base_headers["X-Pusher-Guard-ID"] = self.guard_id
        if self.run_id:
            base_headers["X-Pusher-Run-ID"] = self.run_id
        cookies: dict[str, str] = {}

        await self._micro_stagger(vu_index)
        while not self.local_stop.is_set() and not self.mp_stop_event.is_set():
            if vu_index >= self._active_vu_limit:
                await self._vu_wake_event.wait()
                continue
            seq += 1
            extracted_vars: dict[str, str] = {}
            completed_steps = 0
            cookies.clear()
            cookie_header = ""

            for idx, step in enumerate(self.journey_steps):
                if self.local_stop.is_set() or self.mp_stop_event.is_set():
                    break
                if reason := self._authorization_failure():
                    self._trigger_trip(reason)
                    break
                rel_path = render_journey_value(step.path, extracted_vars, vu_index=global_vu)
                req_url = urljoin(self._base_origin, rel_path.lstrip("/"))
                if self.cache_bust and step.method in {"GET", "HEAD"}:
                    req_url = _append_cache_buster(req_url, f"{self.run_epoch}_{vu_index}_{seq}_{idx}")

                req_headers = dict(base_headers)
                for hk, hv in step.headers.items():
                    req_headers[hk] = render_journey_value(hv, extracted_vars, vu_index=global_vu)
                req_body = (
                    render_journey_value(step.body, extracted_vars, vu_index=global_vu)
                    if step.body is not None
                    else None
                )
                route_key = step.path.split("?", 1)[0]
                route_assets: list[str] | None = None
                need_discovery = False
                if self.browser_simulation:
                    if cookie_header and "Cookie" not in req_headers and "cookie" not in req_headers:
                        req_headers["Cookie"] = cookie_header
                    if step.method == "GET":
                        route_assets = self._cached_route_assets(route_key)
                        need_discovery = route_assets is None

                self._inflight += 1
                if self._inflight > self._inflight_peak:
                    self._inflight_peak = self._inflight
                try:
                    res = await client.execute_request(
                        step.method,
                        req_url,
                        headers=req_headers,
                        body=req_body,
                        capture=bool(step.extract_json_key),
                        extract_assets=need_discovery,
                        browser_headers=self.browser_simulation,
                        capture_cookies=self.browser_simulation,
                    )
                finally:
                    self._inflight = max(0, self._inflight - 1)

                error = evaluate_journey_response(step, res, extracted_vars)
                step_res = dict(res)
                step_res["ok"] = not error
                if error and step_res.get("error_code") != "http_403_waf":
                    step_res["error_code"] = error

                self._record_result(
                    step_res,
                    method=step.method,
                    path=route_key,
                    part_name=step.name,
                    step_index=idx,
                )

                if error:
                    break
                if self.browser_simulation:
                    if res.get("set_cookies"):
                        cookie_header = _update_vu_cookies(cookies, res["set_cookies"])
                    if need_discovery:
                        route_assets = list(res.get("assets") or [])
                        self._store_route_assets(route_key, route_assets)
                    if step.method == "GET" and route_assets:
                        await self._fetch_page_assets(client, req_url, route_assets, base_headers, cookie_header)
                completed_steps += 1

            if completed_steps == len(self.journey_steps):
                self._d_successful_journeys += 1
            await asyncio.sleep(0)

    def _ensure_workers(
        self,
        client: AiohttpLoadClient,
        worker_fn: Callable[[AiohttpLoadClient, int], Awaitable[None]],
        desired_count: int,
    ) -> None:
        target = max(0, min(self.worker_vu_cap, int(desired_count)))
        prev_active = self._active_vu_limit
        self._active_vu_limit = target
        current = len(self._worker_tasks)
        if target > current:
            for vu_idx in range(current, target):
                task = asyncio.create_task(worker_fn(client, vu_idx))
                self._worker_tasks.append(task)
        if target > prev_active:
            self._wake_workers()

    def _flush_delta(self, *, force: bool = False) -> None:
        if not force and self._d_total == 0 and self._inflight == 0 and self.trip_reason is None:
            return
        try:
            rss_mb = round(self._proc.memory_info().rss / (1024.0 * 1024.0), 1)
        except Exception:
            rss_mb = 0.0

        payload = {
            "type": "delta",
            "worker_id": self.worker_id,
            "active_vus": min(len(self._worker_tasks), self._active_vu_limit),
            "total": self._d_total,
            "status_2xx": self._d_2xx,
            "status_3xx": self._d_3xx,
            "status_4xx": self._d_4xx,
            "status_429": self._d_429,
            "status_5xx": self._d_5xx,
            "timeouts": self._d_timeouts,
            "network_errors": self._d_network_errors,
            "other": self._d_other,
            "failed": self._d_failed,
            "successful_journeys": self._d_successful_journeys,
            "bytes_discarded": self._d_bytes,
            "cache_hit_count": self._d_cache_hits,
            "inflight": self._inflight,
            "inflight_peak": self._inflight_peak,
            "max_latency_ms": self._d_max_latency,
            "latency_buckets": list(self._d_buckets.items()),
            "overflow_latencies": self._d_overflow,
            "breaker_samples": self._d_breaker_samples,
            "step_deltas": {idx: list(vals) for idx, vals in self._d_step_stats.items()},
            "part_deltas": {
                k: {
                    "part_name": v["part_name"],
                    "method": v["method"],
                    "path": v["path"],
                    "total": v["total"],
                    "failed": v["failed"],
                    "lat_sum": v["lat_sum"],
                    "lat_count": v["lat_count"],
                    "buckets": list(v["buckets"].items()),
                    "codes": dict(v["codes"]),
                    "first_err_sec": v["first_err_sec"],
                    "first_err_vus": v["first_err_vus"],
                }
                for k, v in self._d_part_stats.items()
            },
            "rss_mb": rss_mb,
            "loop_lag_ms": self.loop_lag_ms,
            "trip_reason": self.trip_reason,
        }
        self._d_total = 0
        self._d_2xx = 0
        self._d_3xx = 0
        self._d_4xx = 0
        self._d_429 = 0
        self._d_5xx = 0
        self._d_timeouts = 0
        self._d_network_errors = 0
        self._d_other = 0
        self._d_failed = 0
        self._d_successful_journeys = 0
        self._d_bytes = 0
        self._d_cache_hits = 0
        self._d_max_latency = 0.0
        self._inflight_peak = self._inflight
        self._d_buckets.clear()
        self._d_overflow = []
        self._d_breaker_samples = []
        self._d_step_stats.clear()
        self._d_part_stats.clear()
        try:
            self.delta_queue.put_nowait(payload)
        except Exception:
            pass

    async def run(self) -> None:
        try:
            conn_cap = self.worker_vu_cap
            if self.browser_simulation:
                fd_share = max(self.worker_vu_cap, get_os_fd_cap() // max(1, self.worker_count))
                conn_cap = min(fd_share, max(self.worker_vu_cap, self.worker_vu_cap * 4))
            async with AiohttpLoadClient(
                self.target_url,
                self.is_sandbox,
                timeout=self.request_timeout_sec,
                connections=conn_cap,
            ) as client:
                try:
                    self.delta_queue.put_nowait({"type": "ready", "worker_id": self.worker_id})
                except Exception:
                    pass
                if self.mp_start_event is not None:
                    while not self.mp_start_event.is_set() and not self.mp_stop_event.is_set():
                        await asyncio.sleep(0.01)
                    self.start_time = time.time()
                if self.mp_stop_event.is_set():
                    return

                worker_fn = self._vu_journey_worker if self.use_journey and self.journey_steps else self._vu_worker
                self._active_vu_limit = 0
                initial = worker_active_target(
                    self.traffic_mode,
                    self.global_target_vus,
                    self.duration_sec,
                    max(0.0, time.time() - self.start_time),
                    self.worker_id,
                    self.worker_count,
                    self.worker_vu_cap,
                )
                self._ensure_workers(client, worker_fn, initial)

                last_flush = time.monotonic()
                high_lag_since: float | None = None
                while not self.local_stop.is_set() and not self.mp_stop_event.is_set():
                    wall = time.time()
                    elapsed = wall - self.start_time
                    remaining = self.duration_sec - elapsed
                    reason = self._authorization_failure()
                    if remaining <= 0 or reason:
                        if reason:
                            self._trigger_trip(reason)
                        break

                    if not self.scaling_paused:
                        desired = worker_active_target(
                            self.traffic_mode,
                            self.global_target_vus,
                            self.duration_sec,
                            elapsed,
                            self.worker_id,
                            self.worker_count,
                            self.worker_vu_cap,
                        )
                        self._ensure_workers(client, worker_fn, desired)

                    mono = time.monotonic()
                    if mono - last_flush >= DELTA_FLUSH_INTERVAL_SEC:
                        last_flush = mono
                        self._flush_delta()

                    lease_remaining = math.inf if self.lease_deadline is None else self.lease_deadline.value - mono
                    sleep_for = max(0.01, min(remaining, self._guard_remaining(wall), lease_remaining, DELTA_FLUSH_INTERVAL_SEC))
                    t0 = time.perf_counter()
                    try:
                        await asyncio.wait_for(self.local_stop.wait(), timeout=sleep_for)
                    except TimeoutError:
                        perf_now = time.perf_counter()
                        lag_ms = max(0.0, ((perf_now - t0) - sleep_for) * 1000.0)
                        self.loop_lag_ms = round(lag_ms, 1)
                        # Safety rule 3A: pause VU scaling at >=150ms, abort if >500ms sustained >=5s
                        self.scaling_paused = lag_ms >= PAUSE_LOOP_LAG_MS
                        if lag_ms > STARVATION_LOOP_LAG_MS:
                            if high_lag_since is None:
                                high_lag_since = perf_now
                            elif perf_now - high_lag_since >= STARVATION_SUSTAINED_SEC:
                                self._trigger_trip("STOPPED (Host event-loop starvation)")
                                break
                        else:
                            high_lag_since = None
        except Exception as exc:
            self._trigger_trip(f"STOPPED (WORKER_ERROR: {type(exc).__name__})")
        finally:
            self.local_stop.set()
            self._wake_workers()
            for task in self._worker_tasks:
                task.cancel()
            if self._worker_tasks:
                await asyncio.gather(*self._worker_tasks, return_exceptions=True)
            self._worker_tasks = []
            self._flush_delta(force=True)
            try:
                self.delta_queue.put_nowait({
                    "type": "done",
                    "worker_id": self.worker_id,
                    "trip_reason": self.trip_reason,
                })
            except Exception:
                pass


def run_worker_process(
    config: dict[str, Any],
    delta_queue: Any,
    mp_stop_event: Any,
    mp_start_event: Any = None,
) -> None:
    """Spawned child-process entrypoint for a multi-process LoadEngine worker shard."""
    runner = _ProcessWorkerRunner(config, delta_queue, mp_stop_event, mp_start_event)
    loop_factory = get_fast_loop_factory()
    try:
        if loop_factory is not None:
            asyncio.run(runner.run(), loop_factory=loop_factory)
        else:
            asyncio.run(runner.run())
    except KeyboardInterrupt:
        pass
