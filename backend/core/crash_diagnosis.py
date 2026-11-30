"""Latency histogram percentile computation, error code classification, and automated crash diagnosis."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping, Sequence
from typing import Any

LATENCY_HISTOGRAM_BUCKETS: list[tuple[str, float]] = [
    ("b50", 50.0),
    ("b100", 100.0),
    ("b250", 250.0),
    ("b500", 500.0),
    ("b1000", 1000.0),
    ("b2000", 2000.0),
    ("b5000", 5000.0),
    ("b8000", 8000.0),
    ("b10000", 10000.0),
    ("b_over", float("inf")),
]

BUCKET_KEYS: tuple[str, ...] = tuple(name for name, _ in LATENCY_HISTOGRAM_BUCKETS)
MAX_PRECISE_LATENCY_MS = 10_000
_COARSE_LIMITS = tuple(limit for _, limit in LATENCY_HISTOGRAM_BUCKETS)
LatencyBin = int | str
BUCKET_LOWER_MS: dict[str, float] = {
    "b50": 0.0,
    "b100": 50.0,
    "b250": 100.0,
    "b500": 250.0,
    "b1000": 500.0,
    "b2000": 1000.0,
    "b5000": 2000.0,
    "b8000": 5000.0,
    "b10000": 8000.0,
    "b_over": 10000.0,
}
BUCKET_UPPER_MS: dict[str, float] = {
    "b50": 50.0,
    "b100": 100.0,
    "b250": 250.0,
    "b500": 500.0,
    "b1000": 1000.0,
    "b2000": 2000.0,
    "b5000": 5000.0,
    "b8000": 8000.0,
    "b10000": 10000.0,
    "b_over": 15000.0,
}
BUCKET_LABELS: list[str] = [
    "<50ms",
    "50-100ms",
    "100-250ms",
    "250-500ms",
    "500ms-1s",
    "1-2s",
    "2-5s",
    "5-8s",
    "8-10s",
    ">10s",
]
BUCKET_WEIGHT_MS: dict[str, float] = {
    name: (BUCKET_LOWER_MS[name] + BUCKET_UPPER_MS[name]) / 2.0 for name in BUCKET_KEYS
}


def bucket_for_latency(latency_ms: float) -> LatencyBin:
    """Round within the request timeout range and retain a bounded overflow bucket."""
    return round(max(0.0, latency_ms)) if latency_ms <= MAX_PRECISE_LATENCY_MS else "b_over"


def coarse_latency_distribution(buckets: Mapping[LatencyBin, int]) -> dict[str, int]:
    """Keep the public report's existing histogram intervals."""
    result = dict.fromkeys(BUCKET_KEYS, 0)
    for key, count in buckets.items():
        name = BUCKET_KEYS[bisect_left(_COARSE_LIMITS, key)] if isinstance(key, int) else key
        result[name] += count
    return result


def _normalize_buckets(buckets: Mapping[str, int] | Sequence[tuple[str, int]] | Sequence[int]) -> dict[str, int]:
    out = {name: 0 for name in BUCKET_KEYS}
    if isinstance(buckets, Mapping):
        for k, v in buckets.items():
            if k in out:
                out[k] += max(0, int(v))
    elif buckets and isinstance(buckets[0], tuple):
        for k, v in buckets:  # type: ignore[misc]
            if k in out:
                out[k] += max(0, int(v))
    else:
        for idx, count in enumerate(buckets):
            if idx < len(BUCKET_KEYS):
                out[BUCKET_KEYS[idx]] += max(0, int(count))  # type: ignore[arg-type]
    return out


def histogram_percentile(
    buckets: Mapping[LatencyBin, int] | Sequence[tuple[str, int]] | Sequence[int],
    percentile: float,
    overflow_latencies: Sequence[float] | None = None,
) -> float:
    """Calculate from compact millisecond counts, with support for legacy interval counts."""
    if isinstance(buckets, Mapping) and any(isinstance(key, int) for key in buckets):
        rank = max(1.0, min(100.0, max(0.0, percentile)) * sum(buckets.values()) / 100.0)
        for bucket in sorted(key for key in buckets if isinstance(key, int)):
            rank -= buckets[bucket]
            if rank <= 0:
                return float(bucket)
        if overflow_latencies:
            samples = sorted(float(x) for x in overflow_latencies)
            overflow = max(1, buckets.get("b_over", 0))
            pos = max(0, min(len(samples) - 1, int((rank - 1) * len(samples) / overflow)))
            return round(samples[pos], 1)
        return float(MAX_PRECISE_LATENCY_MS)
    counts = _normalize_buckets(buckets)
    total = sum(counts.values())
    if total <= 0:
        return 0.0

    pct = max(0.0, min(100.0, float(percentile)))
    target_rank = (pct / 100.0) * total
    cumulative = 0
    for name in BUCKET_KEYS:
        bucket_count = counts[name]
        if bucket_count <= 0:
            continue
        prev_cum = cumulative
        cumulative += bucket_count
        if cumulative >= target_rank:
            if name == "b_over" and overflow_latencies:
                sorted_over = sorted(float(x) for x in overflow_latencies if x > 10000.0)
                if sorted_over:
                    pos = int(
                        max(
                            0,
                            min(
                                len(sorted_over) - 1,
                                ((target_rank - prev_cum) / max(1, bucket_count)) * len(sorted_over),
                            ),
                        )
                    )
                    return round(sorted_over[pos], 1)
            lo = BUCKET_LOWER_MS[name]
            hi = BUCKET_UPPER_MS[name]
            fraction = max(0.0, min(1.0, (target_rank - prev_cum) / bucket_count))
            return round(lo + (hi - lo) * fraction, 1)

    return round(BUCKET_UPPER_MS["b_over"], 1)


def classify_error_code(error_code: str, status_code: int = 0) -> str:
    """Normalize HTTP status codes and socket exceptions into canonical failure codes."""
    normalized = (error_code or "").strip().lower()
    if normalized in {"extraction_failed", "invalid_request", "unsupported_content_encoding"}:
        return normalized
    if status_code == 429:
        return "http_429"
    if status_code == 403:
        return "http_403"
    if 400 <= status_code < 500:
        return "http_4xx"
    if 500 <= status_code < 600:
        return "http_5xx"

    canonical = {
        "timeout": "timeout",
        "conn_reset": "conn_reset",
        "conn_refused": "conn_refused",
        "dns_error": "dns_error",
        "ssl_error": "ssl_error",
        "response_too_large": "response_too_large",
        "ssrf_blocked": "ssrf_blocked",
        "http_403_waf": "http_403",
        "http_429": "http_429",
        "http_5xx": "http_5xx",
        "http_4xx": "http_4xx",
        "unexpected_status": "unexpected_status",
    }
    return canonical.get(normalized, "network_error" if normalized else "unknown_error")


def is_connection_drop_code(error_code: str) -> bool:
    """Return True when the normalized code indicates a server-side socket/connection failure."""
    return classify_error_code(error_code) in {"conn_reset", "conn_refused", "network_error"}


def compute_crash_diagnosis(state_snapshot: dict[str, Any]) -> dict[str, Any]:
    """Derive human-readable root-cause diagnosis and failing part isolation from run metrics."""
    verdict = str(state_snapshot.get("verdict") or "PASSED")
    trip_reason = str(state_snapshot.get("trip_reason") or "")
    status_label = str(state_snapshot.get("status_label") or "")
    total = int(state_snapshot.get("total_requests") or 0)
    s429 = int(state_snapshot.get("status_429") or 0)
    s5xx = int(state_snapshot.get("status_5xx") or 0)
    timeouts = int(state_snapshot.get("timeout_count") or 0)
    net_errs = int(state_snapshot.get("network_error_count") or 0)
    p95_ms = float(state_snapshot.get("p95_ms") or 0.0)
    err_pct = float(state_snapshot.get("error_pct") or 0.0)
    eff_err_ceil = float(state_snapshot.get("effective_max_error_pct") or 5.0)
    eff_p95_ceil = float(state_snapshot.get("effective_p95_ceiling_ms") or 1500.0)
    part_stats = list(state_snapshot.get("part_breakdown") or [])

    failed_parts = [
        p
        for p in part_stats
        if int(p.get("failed") or 0) > 0 or float(p.get("error_pct") or 0.0) > 0.0
    ]
    failed_parts.sort(key=lambda p: (int(p.get("failed") or 0), float(p.get("p95_ms") or 0.0)), reverse=True)

    first_sec: int | None = None
    first_vus: int | None = None
    for part in failed_parts:
        sec = part.get("first_err_sec")
        if isinstance(sec, (int, float)) and (first_sec is None or sec < first_sec):
            first_sec = int(sec)
            first_vus = int(part.get("first_err_vus") or 0)

    evidence: list[str] = []
    if total > 0:
        evidence.append(f"{total:,} total requests | error rate {err_pct:.1f}% | p95 {p95_ms:.0f} ms")
    if s5xx:
        evidence.append(f"HTTP 5xx errors: {s5xx}")
    if s429:
        evidence.append(f"HTTP 429 rate-limit responses: {s429}")
    if timeouts:
        evidence.append(f"Request timeouts: {timeouts}")
    if net_errs:
        evidence.append(f"Socket/connection drops: {net_errs}")

    reason_lower = f"{trip_reason} {status_label}".lower()

    if "event-loop starvation" in reason_lower:
        headline = "Load generator host CPU/event loop became saturated"
        cause = "Host event-loop starvation (>500ms lag sustained >=5s)"
        mode = "host_starvation"
        recs = [
            "Lower Virtual Users or increase process workers on a larger host instance.",
            "Avoid co-locating CPU-heavy workloads alongside the Pusher worker engine.",
        ]
    elif "guard" in reason_lower and ("expired" in reason_lower or "revoked" in reason_lower):
        headline = "Run halted because target Guard verification expired or was revoked"
        cause = "Guard ID verification invalidated mid-run"
        mode = "guard_revoked"
        recs = ["Re-verify target ownership with a fresh 48h pusher_guard.py deployment before retrying."]
    elif "emergency stop" in reason_lower or "manual" in reason_lower or "disconnected" in reason_lower:
        headline = "Load test stopped safely before completion"
        cause = trip_reason or "Operator stop or WebSocket client disconnect guard"
        mode = "operator_stop"
        recs = ["Keep the dashboard tab open during runs or trigger an explicit stop once done."]
    elif "waf" in reason_lower or "403" in reason_lower or "429" in reason_lower or s429 >= 3:
        headline = "Edge WAF or upstream rate limiter blocked incoming traffic"
        cause = "HTTP 429 surge or HTTP 403 WAF signature detected"
        mode = "edge_rate_limit"
        recs = [
            "Confirm pusher_guard.py verification headers or allowlist test origin if authorized.",
            "Test at a lower arrival rate or validate API gateway rate-limit thresholds.",
        ]
    elif "5xx" in reason_lower or s5xx >= 5:
        headline = "Origin application returned HTTP 5xx server errors under load"
        cause = "Target application worker/database saturation (HTTP 5xx)"
        mode = "server_5xx"
        recs = [
            "Inspect application worker pool exhaustion, database locks, and upstream timeouts.",
            "Use the failed part table and knee-of-curve VUs as your safe concurrency baseline.",
        ]
    elif "connection drop" in reason_lower or "socket" in reason_lower or (net_errs > timeouts and net_errs >= 10):
        headline = "Target server dropped TCP connections or exhausted accept backlog"
        cause = "Socket resets / connection refusals from target host"
        mode = "connection_drop"
        recs = [
            "Check nginx/uvicorn/envoy keepalive and max connection backlog limits.",
            "Increase ephemeral ports and reverse-proxy worker connections on the target.",
        ]
    elif "timeout" in reason_lower or (total >= 20 and (timeouts / total) * 100.0 > 30.0):
        headline = "Network or application thread pool saturated causing >30% timeouts"
        cause = "Sustained request timeouts beyond safe threshold"
        mode = "network_timeout"
        recs = [
            "Profile slow database queries, synchronous blocking calls, and downstream RPCs.",
            "Scale replicas or optimize slow endpoints flagged in failing parts.",
        ]
    elif "p95" in reason_lower or (p95_ms > eff_p95_ceil and verdict != "PASSED"):
        headline = f"Tail latency breached ceiling ({p95_ms:.0f}ms > {eff_p95_ceil:.0f}ms)"
        cause = "Latency SLO breach under load"
        mode = "latency_ceiling"
        recs = [
            "Add database indexing, response caching, or async pooling on slow endpoints.",
        ]
    elif err_pct > eff_err_ceil and verdict != "PASSED":
        headline = f"Error rate exceeded safety ceiling ({err_pct:.1f}% > {eff_err_ceil:.1f}%)"
        cause = "Rolling error rate threshold exceeded"
        mode = "error_rate"
        recs = ["Review status codes and server error logs starting around first failure VUs."]
    else:
        headline = "Target sustained load within configured latency and error SLOs"
        cause = "No saturation crash observed"
        mode = "healthy"
        recs = ["Run a higher VU step_ramp or capacity_rush if exploring the breaking knee."]

    return {
        "headline": headline,
        "primary_cause": cause,
        "severity": "ok" if mode == "healthy" else ("warning" if mode == "operator_stop" else "critical"),
        "dominant_failure_mode": mode,
        "evidence": evidence,
        "first_failure_second": first_sec,
        "first_failure_vus": first_vus,
        "failed_parts": failed_parts[:10],
        "recommendations": recs,
    }
