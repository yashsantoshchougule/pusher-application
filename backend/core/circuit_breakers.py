"""Three non-negotiable safety circuit breakers protecting targets from overload or WAF bans."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from backend.core.crash_diagnosis import classify_error_code, is_connection_drop_code
from backend.core.system_limits import MAX_ERROR_PCT_CAP, MAX_P95_CEILING_MS, P95_SUSTAINED_BREACH_SEC

CONSECUTIVE_5XX_LIMIT = 5
CONSECUTIVE_429_LIMIT = 3
RATE_429_WINDOW_SEC = 3.0
CONN_DROP_WINDOW_SEC = 5.0
MIN_ROLLING_SAMPLES = 20
TIMEOUT_PCT_LIMIT = 30.0

WAF_MARKERS: tuple[str, ...] = (
    "cloudflare",
    "cf-ray",
    "attention required",
    "access denied",
    "perimeterx",
    "datadome",
    "akamai",
    "mod_security",
    "incapsula",
    "aws waf",
    "sucuri",
    "blocked by",
    "bot protection",
    "captcha",
)


def compute_min_conn_drops(active_vus: int) -> int:
    """Calculate adaptive socket drop trip threshold tolerating transient jitter at high VUs."""
    vus = max(1, int(active_vus))
    return 5 if vus < 64 else min(40, max(10, vus // 40))


def is_waf_block_preview(preview: str | None) -> bool:
    """Detect WAF/CDN block pages inside a <= 512-byte HTTP 403 snippet."""
    if not preview:
        return False
    lower = preview.lower()
    return any(marker in lower for marker in WAF_MARKERS)


@dataclass
class BreakerState:
    consecutive_5xx: int = 0
    rate_429_timestamps: deque[float] = field(default_factory=deque)
    conn_drop_timestamps: deque[float] = field(default_factory=deque)
    p95_breach_since: float | None = None
    p95_over_ceiling_ever: bool = False


def evaluate_circuit_breakers(
    state: BreakerState,
    samples: Sequence[dict[str, Any]],
    *,
    now: float,
    active_vus: int,
    rolling_total: int,
    rolling_failed: int,
    rolling_timeouts: int,
    rolling_p95_ms: float,
    max_error_pct: float,
    p95_ceiling_ms: float,
    warn_on_p95: bool = False,
) -> tuple[str | None, str | None]:
    """Evaluate fast per-sample and rolling-window circuit breakers.

    Returns ``(verdict, trip_reason)`` if tripped, else ``(None, None)``.
    """
    cutoff_429 = now - RATE_429_WINDOW_SEC
    cutoff_drop = now - CONN_DROP_WINDOW_SEC

    while state.rate_429_timestamps and state.rate_429_timestamps[0] < cutoff_429:
        state.rate_429_timestamps.popleft()
    while state.conn_drop_timestamps and state.conn_drop_timestamps[0] < cutoff_drop:
        state.conn_drop_timestamps.popleft()

    for sample in samples:
        status_code = int(sample.get("status_code") or 0)
        error_code = str(sample.get("error_code") or "")
        preview = str(sample.get("preview") or "")
        sample_ts = float(sample.get("ts") or now)

        # Breaker 2: Edge Security / WAF / Rate Limit (403 WAF or 3x 429 in 3s)
        if status_code == 403 and (error_code == "http_403_waf" or is_waf_block_preview(preview)):
            return "TRIPPED", "TRIPPED (Edge Security / WAF Blocking 403)"

        if status_code == 429:
            state.rate_429_timestamps.append(sample_ts)
            while state.rate_429_timestamps and state.rate_429_timestamps[0] < sample_ts - RATE_429_WINDOW_SEC:
                state.rate_429_timestamps.popleft()
            if len(state.rate_429_timestamps) >= CONSECUTIVE_429_LIMIT:
                return "TRIPPED", "TRIPPED (Rate Limit / Edge 429 Surge)"

        # Breaker 1a: 5 consecutive HTTP 5xx
        if 500 <= status_code < 600:
            state.consecutive_5xx += 1
            if state.consecutive_5xx >= CONSECUTIVE_5XX_LIMIT:
                return "TRIPPED", "TRIPPED (Server Overload: 5 Consecutive 5xx Responses)"
        elif 0 < status_code < 500:
            state.consecutive_5xx = 0

        # Breaker 1b: Scaled connection drop tolerance
        canonical = classify_error_code(error_code, status_code)
        if status_code == 0 and is_connection_drop_code(canonical):
            state.conn_drop_timestamps.append(sample_ts)

    while state.conn_drop_timestamps and state.conn_drop_timestamps[0] < cutoff_drop:
        state.conn_drop_timestamps.popleft()

    min_drops = compute_min_conn_drops(active_vus)
    if len(state.conn_drop_timestamps) >= min_drops:
        return "TRIPPED", f"TRIPPED (Server Connection Drops: {len(state.conn_drop_timestamps)} >= {min_drops})"

    # Rolling window checks require >= 20 samples to prevent noisy premature trips
    if rolling_total >= MIN_ROLLING_SAMPLES:
        # Breaker 3: Network Saturation (>30% timeouts or p95 > min(p95_ceiling_ms, 8000ms))
        timeout_pct = (rolling_timeouts / rolling_total) * 100.0
        if timeout_pct > TIMEOUT_PCT_LIMIT:
            return "TRIPPED", f"TRIPPED (Network Saturation: {timeout_pct:.1f}% Timeouts > 30%)"

        effective_err_ceil = min(float(max_error_pct), MAX_ERROR_PCT_CAP)
        err_pct = (rolling_failed / rolling_total) * 100.0
        if err_pct > effective_err_ceil:
            return "TRIPPED", f"TRIPPED (Error Rate {err_pct:.1f}% > {effective_err_ceil:.1f}%)"

        effective_p95_ceil = min(float(p95_ceiling_ms), float(MAX_P95_CEILING_MS))
        if rolling_p95_ms > effective_p95_ceil:
            state.p95_over_ceiling_ever = True
            if state.p95_breach_since is None:
                state.p95_breach_since = now
            elif not warn_on_p95:
                breach_sec = max(0.0, now - state.p95_breach_since)
                if breach_sec >= P95_SUSTAINED_BREACH_SEC:
                    return "TRIPPED", (
                        f"TRIPPED (Latency p95 {rolling_p95_ms:.0f}ms > "
                        f"{effective_p95_ceil:.0f}ms for {breach_sec:.1f}s)"
                    )
        else:
            state.p95_breach_since = None
    else:
        state.p95_breach_since = None

    return None, None
