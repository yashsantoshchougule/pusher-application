"""Verify reporting through authenticated HTTP paths and disposable SQLite data."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from backend.api import auth_deps
from backend.core import database
from backend.core.config import settings
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.capacity import MILLISECOND_METRICS_SCOPE, detect_knee_of_curve
from backend.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(settings, "offline_dev", False)
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "database_path", tmp_path / "reports.sqlite")
    monkeypatch.setattr(settings, "supabase_url", "https://auth.example.invalid")
    monkeypatch.setattr(settings, "supabase_publishable_key", "")
    auth_deps.clear_auth_lookup_cache()

    async def identity(token: str) -> AuthenticatedUser:
        return AuthenticatedUser(user_id=token, email_confirmed=True)

    monkeypatch.setattr("backend.api.auth_deps.jwks_verifier.verify_token", AsyncMock(side_effect=identity))
    with TestClient(app) as application:
        yield application


def _save(run_id: str, owner: str = "report-owner", **changes):
    database.db_save_run({
        "run_id": run_id,
        "target_url": "https://example.invalid/api" + "/step" * 80 + "?secret=fixture",
        "guard_id": "private-guard-fixture",
        "project_name": "Project % " + "測" * 68,
        "mode": "steady_crowd",
        "metrics_scope": "whole_run",
        "total_requests": 24,
        "peak_rps": 12,
        "p95_ms": 42.5,
        "capacity_checked": True,
        "knee_vus": 3,
        "capacity_reason": "Safe interval observed at 3 VUs. " + "測" * 150,
        "timeline_points": [{"t": 2, "vus": 3, "rps": 12, "p95_ms": 42.5, "error_pct": 0}],
        "failure_breakdown": [{"name": "Health", "path": "/health?secret=hidden-fixture", "total": 24, "failed": 1}],
        **changes,
    }, "supabase:" + owner)


def test_history_budget_filters_and_cursor(client):
    for index in range(55):
        _save(f"report-{index:02d}", created_at=100.0)
    _save("different-mode", mode="step_ramp")
    _save("another-owner", owner="outsider")
    headers = {"Authorization": "Bearer report-owner"}
    query = {"limit": 100, "mode": "steady_crowd", "q": "%", "verdict": "PASSED"}
    received = []
    while True:
        page = client.get("/api/history", params=query, headers=headers)
        assert page.status_code == 200
        assert len(page.content) < 25_000
        assert b"timeline_points" not in page.content
        rows = page.json()
        assert all(run["capacity_reason"].startswith("Safe interval observed at 3 VUs.") for run in rows["runs"])
        received.extend(run["run_id"] for run in rows["runs"])
        if not rows["next_cursor"]:
            break
        query["cursor"] = rows["next_cursor"]
    assert received == [f"report-{index:02d}" for index in reversed(range(55))]
    assert client.get("/api/history", params={"cursor": "invalid"}, headers=headers).status_code == 422


def test_dashboard_keeps_the_latest_passing_run_and_ignores_other_owners(client):
    _save("older-pass", created_at=100.0)
    _save("recent-pass", created_at=200.0)
    _save("recent-stop", created_at=300.0, verdict="STOPPED")
    _save("foreign-trip", owner="outsider", created_at=400.0, verdict="TRIPPED")
    headers = {"Authorization": "Bearer report-owner"}
    path = "/api/dashboard/scorecard"
    assert client.get(path).status_code == 401
    result = client.get(path, headers=headers).json()
    assert result["latest"]["run_id"] == "recent-stop"
    assert result["scorecard"]["run_id"] == "recent-pass"
    assert client.get(path, headers={"Authorization": "Bearer outsider"}).json()["scorecard"] is None
    client.delete("/api/history", headers=headers).raise_for_status()
    assert client.get(path, headers=headers).json() == {"latest": None, "scorecard": None}


def test_diagnosis_normalizes_historical_and_current_endpoint_data(client):
    _save("diagnosis", effective_p95_ceiling_ms=200, crash_summary={
        "headline": "Origin returned HTTP 5xx under load",
        "primary_cause": "Target worker pool saturation",
        "severity": "critical",
        "dominant_failure_mode": "server_5xx",
        "evidence": ["20 total requests | error rate 10.0%", "HTTP 5xx errors: 2 (secret=fixture)"],
        "recommendations": ["Inspect worker pool saturation around 2 VUs."],
    }, failure_breakdown=[
        {"name": "Health", "path": "/health", "total": 20, "failed": 0, "error_pct": 0, "p95_ms": 42},
        {"name": "Step 2", "path": "/report?token=fixture", "total": 20, "failed": 2, "error_pct": 10,
         "avg_ms": 25, "p95_ms": 50, "first_err_sec": 0, "first_err_vus": 2,
         "codes": {"http_503": 1, "http_5xx": 1, "unsafe-fixture-text": 9}},
        {"name": "Historical", "path": "/previous"},
    ])
    response = client.get("/api/reports/diagnosis/export", headers={"Authorization": "Bearer report-owner"})
    assert response.status_code == 200
    report = response.json()
    assert report["crash_summary"]["first_failure_part"] == "Step 2"
    assert report["crash_summary"]["first_failure_second"] == 0
    assert report["crash_summary"]["first_failure_vus"] == 2
    assert report["crash_summary"]["severity"] == "critical"
    assert report["crash_summary"]["dominant_failure_mode"] == "server_5xx"
    assert report["crash_summary"]["evidence"][0] == "20 total requests | error rate 10.0%"
    assert report["crash_summary"]["recommendations"] == ["Inspect worker pool saturation around 2 VUs."]
    healthy, failed, historical = report["failure_breakdown"]
    assert healthy["health"] == "Healthy"
    assert failed["health"] == "Failing" and failed["path"] == "/report"
    assert failed["error_codes"] == {"http_503": 1, "http_5xx": 1}
    assert failed["reason"] == "The endpoint returned HTTP 503."
    assert historical["health"] is None
    assert "fixture" not in response.text


def test_owned_report_export_compare_clone_and_archive(client):
    _save("baseline")
    _save("candidate", peak_rps=15, p95_ms=38.0, ram_limit_mb=100, request_timeout_sec=4,
          effective_max_error_pct=5, bytes_discarded_mb=2.5, use_journey=True,
          timeline_points=[{"t": 2, "vus": 3, "rps": 12, "p95_ms": 42.5, "error_pct": 0},
                           {"t": 3, "vus": 3, "rps": 10, "p95_ms": 49, "error_pct": 1},
                           {"t": 5, "vus": 4, "rps": 15, "p95_ms": 81, "error_pct": 2}])
    _save("third-party", owner="outsider")
    headers = {"Authorization": "Bearer report-owner"}
    assert client.get("/api/history").status_code == 401
    assert client.get("/api/reports/third-party/pdf", headers=headers).status_code == 404
    detail = client.get("/api/reports/candidate", headers=headers).json()
    assert detail["timeline_points"][0]["sec"] == 2
    assert detail["ram_limit_mb"] == 100 and detail["request_timeout_sec"] == 4
    assert detail["effective_max_error_pct"] == 5 and detail["bytes_discarded_mb"] == 2.5
    assert detail["use_journey"] is True
    assert detail["vu_progression"] == [
        {"active_vus": 3, "first_sec": 2, "last_sec": 3, "mean_sample_rps": 11,
         "max_sample_p95_ms": 49, "max_sample_error_pct": 1},
        {"active_vus": 4, "first_sec": 5, "last_sec": 5, "mean_sample_rps": 15,
         "max_sample_p95_ms": 81, "max_sample_error_pct": 2},
    ]
    assert detail["failure_breakdown"][0]["path"] == "/health"
    export = client.get("/api/reports/candidate/export", headers=headers)
    assert export.headers["Cache-Control"] == "no-store"
    assert "private-guard" not in export.text and "hidden-fixture" not in export.text
    assert "user_id" not in export.json()
    pdf = client.get("/api/reports/candidate/pdf", headers=headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-") and len(pdf.content) > 1000
    assert b"/Subtype /Image" not in pdf.content
    compare = client.post("/api/reports/compare", headers=headers, json={"base_run_id": "baseline", "candidate_run_id": "candidate"})
    assert compare.json()["delta"]["p95_ms"] == -4.5
    assert compare.json()["relative_change_pct"]["peak_rps"] == 25
    assert compare.json()["overall_verdict"] == "IMPROVED"
    denied = client.post("/api/reports/compare", headers=headers, json={"base_run_id": "baseline", "candidate_run_id": "third-party"})
    assert denied.status_code == 404
    clone = client.get("/api/reports/candidate/clone", headers=headers).json()
    assert clone["traffic"]["ram_limit_mb"] == 100
    assert "?" not in clone["target_url"]
    assert client.delete("/api/history", headers=headers).json()["archived"] == 2
    assert client.get("/api/reports/candidate", headers=headers).status_code == 404
    assert client.get("/api/reports/third-party", headers={"Authorization": "Bearer outsider"}).status_code == 200


def test_comparison_accounts_for_regression_and_incompatible_runs(client):
    headers = {"Authorization": "Bearer report-owner"}
    _save("baseline")
    _save("slower", peak_rps=24, p95_ms=80)
    _save("other-mode", mode="step_ramp")

    def compare(candidate):
        return client.post("/api/reports/compare", headers=headers, json={
            "base_run_id": "baseline", "candidate_run_id": candidate,
        }).json()

    assert compare("slower")["overall_verdict"] == "REGRESSED"
    other = compare("other-mode")
    assert other["overall_verdict"] == "UNAVAILABLE"
    assert other["comparability_warnings"] == ["Traffic modes differ between the two runs."]


def test_capacity_requires_three_healthy_tiers_and_uses_marginal_changes():
    points = [
        {"active_vus": 10, "rps": 8, "p95_ms": 30, "error_pct": 0},
        {"active_vus": 20, "rps": 15, "p95_ms": 50, "error_pct": 0},
        {"active_vus": 30, "rps": 16, "p95_ms": 80, "error_pct": 9},
    ]
    result = detect_knee_of_curve(points, p95_ceiling_ms=70, max_error_pct=5)
    assert result["knee_vus"] == 0
    assert result["cliff_point"] == "30 VUs"
    assert detect_knee_of_curve(points[:1] * 5, p95_ceiling_ms=70, max_error_pct=5)["knee_vus"] == 0
    healthy = points[:2] + [{"active_vus": 30, "rps": 22, "p95_ms": 51, "error_pct": 0}]
    assert detect_knee_of_curve(healthy, p95_ceiling_ms=70, max_error_pct=5)["knee_vus"] == 30
    assert detect_knee_of_curve(healthy[:-1] + [{**healthy[-1], "rps": 11}], p95_ceiling_ms=70, max_error_pct=5)["knee_vus"] == 20
    assert detect_knee_of_curve([], p95_ceiling_ms=70, max_error_pct=5)["knee_vus"] == 0


def test_report_marks_previous_estimator_and_compares_metrics_scope(client):
    headers = {"Authorization": "Bearer report-owner"}
    _save("old-method", capacity_reason="Highest observed throughput that met both safety thresholds.")
    _save("new-method", metrics_scope=MILLISECOND_METRICS_SCOPE, capacity_checked=False)
    old = client.get("/api/reports/old-method", headers=headers).json()
    assert old["best_observed_vus"] == 3 and old["knee_vus"] is None
    result = client.post("/api/reports/compare", headers=headers, json={
        "base_run_id": "old-method", "candidate_run_id": "new-method",
    }).json()
    assert not result["comparable"] and result["overall_verdict"] == "UNAVAILABLE"


def test_vector_pdf_matches_chart_zones_palette_and_wraps_long_summary() -> None:
    from backend.core.pdf_report_service import LATENCY, TRIP, render_run_pdf

    assert LATENCY.hexval() == "0x9de5bf"
    assert TRIP.hexval() == "0xfca5a5"
    long_headline = "Tail latency collapsed across checkout workers once downstream connection pools saturated cleanly under burst"
    long_reason = "Safe interval observed up to 40 VUs before checkout latency crossed the 150 ms SLA threshold and triggered graceful fallback protection."
    raw = render_run_pdf({
        "run_id": "pdf-zone-test",
        "project_name": "Checkout API",
        "target_url": "https://api.example.invalid/checkout",
        "mode": "step_ramp",
        "created_at": "2026-11-29T06:00:00Z",
        "elapsed_sec": 30,
        "duration_sec": 30,
        "knee_vus": 40,
        "peak_vus": 60,
        "target_vus": 80,
        "peak_rps": 120,
        "p95_ms": 180.0,
        "verdict": "TRIPPED",
        "status_label": "TRIPPED",
        "effective_p95_ceiling_ms": 150.0,
        "capacity_reason": long_reason,
        "timeline_points": [
            {"sec": 0, "active_vus": 20, "rps": 60, "p95_ms": 60.0, "error_pct": 0.0},
            {"sec": 5, "active_vus": 40, "rps": 120, "p95_ms": 120.0, "error_pct": 1.0},
            {"sec": 10, "active_vus": 60, "rps": 95, "p95_ms": 180.0, "error_pct": 12.0},
        ],
        "crash_summary": {
            "headline": long_headline,
            "first_failure_second": 10,
            "first_failure_vus": 60,
            "first_failure_part": "POST /checkout",
        },
        "failure_breakdown": [],
    }, compress=False)
    assert raw.startswith(b"%PDF-") and b"/Subtype /Image" not in raw
    assert b"(Smooth)" in raw and b"(Slowing)" in raw and b"(Overloaded)" in raw
    assert b"P95 ceiling: 150 ms" in raw
    assert b"(40 VUs)" in raw and b"(Capacity estimate)" in raw
    assert b"(Peak VUs: 60  |  Target VUs: 80)" in raw
    # Multi-line wrapped output emits continuation lines instead of clipping with "..."
    assert b"(under burst)" in raw and b"(protection.)" in raw


def test_vector_pdf_embeds_international_labels_and_shapes_devanagari() -> None:
    from reportlab.pdfbase.pdfmetrics import getFont

    from backend.core.pdf_report_service import _text_layout, render_run_pdf

    devanagari = "परीक्षण"
    chinese = "測試"
    korean = "테스트"
    name = f"Checkout {devanagari} {chinese} {korean}"
    expected = (devanagari, chinese, korean)
    spans = [span for span in _text_layout(name, 22, True) if span[0] != "Helvetica-Bold"]
    assert len(spans) == 3
    for (font, value, width), source in zip(spans, expected):
        assert width > 0 and all(getFont(font).face.charToGlyph.get(ord(char)) for char in source)
    assert getattr(spans[0][1], "__shapeData__", None)

    raw = render_run_pdf({
        "run_id": "unicode-test", "project_name": name, "timeline_points": [],
        "capacity_reason": "Fixture", "status_label": "PASSED",
        "crash_summary": {"first_failure_second": None, "headline": name},
        "failure_breakdown": [{
            "name": f"Endpoint {devanagari}", "method": "GET", "path": f"/{chinese}",
            "first_err_sec": None, "error_codes": {}, "reason": "", "health": "healthy",
        }],
    }, compress=False)
    assert raw.count(b"/FontFile2") >= 2
    assert b"/ToUnicode" in raw and b"/Subtype /Image" not in raw


def test_p95_noted_exceedance_persists_in_summaries_and_renders_red_in_pdf(client) -> None:
    import re
    from backend.core.pdf_report_service import render_run_pdf
    from backend.core.report_service import report_p95_exceeded

    _save(
        "p95-noted-run",
        effective_p95_ceiling_ms=150.0,
        p95_ms=92.0,
        p95_warn_only=True,
        p95_sla_exceeded=True,
        verdict="PASSED",
        status_label="PASSED (Completed)",
        failure_breakdown=[{
            "part_name": "Checkout",
            "method": "POST",
            "path": "/checkout",
            "total": 50,
            "failed": 0,
            "error_pct": 0.0,
            "avg_ms": 80.0,
            "p95_ms": 240.0,
        }],
    )
    _save(
        "p95-clean-run",
        effective_p95_ceiling_ms=150.0,
        p95_ms=80.0,
        p95_warn_only=True,
        p95_sla_exceeded=False,
        verdict="PASSED",
        status_label="PASSED (Completed)",
        failure_breakdown=[],
    )
    headers = {"Authorization": "Bearer report-owner"}

    scorecard = client.get("/api/dashboard/scorecard", headers=headers).json()
    assert scorecard["scorecard"]["run_id"] == "p95-clean-run"
    assert scorecard["scorecard"]["p95_sla_exceeded"] is False

    history = client.get("/api/history", headers=headers).json()["runs"]
    by_id = {row["run_id"]: row for row in history}
    assert by_id["p95-noted-run"]["effective_p95_ceiling_ms"] == 150.0
    assert by_id["p95-noted-run"]["p95_warn_only"] is True
    assert by_id["p95-noted-run"]["p95_sla_exceeded"] is True

    report = client.get("/api/reports/p95-noted-run", headers=headers).json()
    assert report_p95_exceeded(report) is True

    noted_pdf = render_run_pdf(report, compress=False)
    clean_pdf = render_run_pdf(client.get("/api/reports/p95-clean-run", headers=headers).json(), compress=False)

    assert b"Over 150 ms" in noted_pdf and b"Noted only)" in noted_pdf
    # TRIP (#FCA5A5 -> .988235 .647059 .647059) stroke/fill + top stripe (298 718 119 3 re) mark the exceeded P95 KPI card and endpoint row.
    assert b"298 718 119 3 re" in noted_pdf
    assert re.search(rb"\.9882\d* \.6470\d* \.6470\d* RG\r?\n[^\n]*\r?\nn 298 663 119 58 re B\*", noted_pdf)
    assert re.search(rb"\.9882\d* \.6470\d* \.6470\d* rg\s+BT[^\r\n]*\r?\nBT[^\r\n]*\(92(?:\.0)?\)", noted_pdf)
    assert re.search(rb"\.9882\d* \.6470\d* \.6470\d* rg\s+BT[^\r\n]*\r?\nBT[^\r\n]*\(Avg\. 80 ms\s+\|\s+P95 240 ms", noted_pdf)
    assert b"Over 150 ms" not in clean_pdf
    assert b"298 718 119 3 re" not in clean_pdf
    assert not re.search(rb"\.9882\d* \.6470\d* \.6470\d* RG\r?\n[^\n]*\r?\nn 298 663 119 58 re B\*", clean_pdf)
