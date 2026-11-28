"""Verify reporting through authenticated HTTP paths and disposable SQLite data."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from backend.core import database
from backend.core.config import settings
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.load_engine import detect_knee_of_curve
from backend.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(settings, "offline_dev", False)
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "database_path", tmp_path / "reports.sqlite")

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


def test_capacity_uses_observed_safe_intervals():
    points = [
        {"active_vus": 10, "rps": 8, "p95_ms": 30, "error_pct": 0},
        {"active_vus": 20, "rps": 15, "p95_ms": 50, "error_pct": 0},
        {"active_vus": 30, "rps": 16, "p95_ms": 80, "error_pct": 9},
    ]
    result = detect_knee_of_curve(points, p95_ceiling_ms=70, max_error_pct=5)
    assert result["knee_vus"] == 20
    assert result["cliff_point"] == "30 VUs"
    assert detect_knee_of_curve([], p95_ceiling_ms=70, max_error_pct=5)["knee_vus"] == 0
