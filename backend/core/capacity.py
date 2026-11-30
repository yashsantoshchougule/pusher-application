"""Estimate capacity from measured concurrency tiers using the Pusher reference rules."""

from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any

MILLISECOND_METRICS_SCOPE = "whole_run_ms"


def detect_knee_of_curve(
    points: list[dict[str, Any]], *, p95_ceiling_ms: float, max_error_pct: float
) -> dict[str, Any]:
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for point in points:
        if point["active_vus"] > 0 and point["rps"] > 0:
            groups[point["active_vus"]].append(point)

    healthy = []
    first_breach = None
    for vus, samples in sorted(groups.items()):
        rps = round(median(sample["rps"] for sample in samples))
        p95 = round(median(sample["p95_ms"] for sample in samples), 1)
        error_pct = max(sample["error_pct"] for sample in samples)
        if p95 <= 0.8 * p95_ceiling_ms and error_pct <= min(2.0, max_error_pct):
            healthy.append((vus, rps, p95))
        elif first_breach is None:
            first_breach = vus

    cliff = f"{first_breach} VUs" if first_breach is not None else ""
    if len(healthy) < 3:
        return {
            "knee_vus": 0,
            "knee_rps": 0,
            "knee_p95_ms": 0.0,
            "linear_range": "",
            "optimal_point": "",
            "cliff_point": cliff,
            "capacity_reason": (
                f"Only {len(healthy)} distinct healthy VU tiers observed. At least 3 are required to estimate capacity."
                if groups else "No samples with active concurrency and positive throughput were recorded."
            ),
        }

    initial, second = healthy[:2]
    baseline_width = second[0] - initial[0]
    baseline_slope = (second[2] - initial[2]) / baseline_width
    baseline_gain = (second[1] - initial[1]) / baseline_width
    if baseline_gain <= 0:
        baseline_gain = initial[1] / initial[0]

    best = healthy[-1]
    reason = ""
    for previous, current in zip(healthy[1:], healthy[2:]):
        width = current[0] - previous[0]
        latency_change = current[2] - previous[2]
        gain = (current[1] - previous[1]) / width
        if baseline_slope > 0:
            ratio = latency_change / width / baseline_slope
            spiked = ratio > 2.0 and latency_change >= max(1.0, 0.10 * previous[2])
            severe = ratio > 2.5 and latency_change >= max(2.0, 0.20 * previous[2])
        else:
            spiked = latency_change >= max(5.0, 0.25 * previous[2])
            severe = latency_change >= max(10.0, 0.50 * previous[2])

        if gain < 0:
            reason = f"Throughput declined from {previous[1]} to {current[1]} RPS."
        elif severe or (spiked and gain < 0.70 * baseline_gain):
            reason = f"Latency rose by {latency_change:g} ms while throughput gained {gain:.2f} RPS per extra VU."
        if reason:
            best = previous
            cliff = f"{current[0]} VUs"
            break

    vus, rps, p95 = best
    return {
        "knee_vus": vus,
        "knee_rps": rps,
        "knee_p95_ms": p95,
        "linear_range": f"{healthy[0][0]}–{vus} VUs",
        "optimal_point": f"{vus} VUs @ {rps} RPS ({p95:g} ms p95)",
        "cliff_point": cliff,
        "capacity_reason": reason or f"Highest healthy load observed at {vus} VUs. No saturation knee was detected among healthy tiers.",
    }
