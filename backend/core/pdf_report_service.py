"""Render the same report timeline and metrics as a vector PDF."""

from __future__ import annotations

from io import BytesIO
import re
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

CANVAS = HexColor("#011425")
SURFACE = HexColor("#242424")
ACCENT = HexColor("#1F4959")
BORDER = HexColor("#5C7C89")
TEXT = HexColor("#FFFFFF")
TRIP = HexColor("#F87171")
PAGE_W, PAGE_H = A4


def safe_pdf_slug(value: str, fallback: str = "run") -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:80] or fallback


def _label(
    pdf: canvas.Canvas, x: float, y: float, text: Any, *, size: int = 10,
    bold: bool = False, max_width: float | None = None,
) -> None:
    pdf.setFillColor(TEXT)
    font = "Helvetica-Bold" if bold else "Helvetica"
    pdf.setFont(font, size)
    label = str(text)
    width = max_width if max_width is not None else PAGE_W - x - 42
    if pdf.stringWidth(label, font, size) > width:
        while label and pdf.stringWidth(label + "...", font, size) > width:
            label = label[:-1]
        label += "..."
    pdf.drawString(x, y, label)


def _page(pdf: canvas.Canvas) -> None:
    pdf.setFillColor(CANVAS)
    pdf.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)


def _plot(pdf: canvas.Canvas, points: list[dict[str, Any]], field: str, label: str, x: float, y: float, failure: Any) -> None:
    width, height = 244, 102
    pdf.setFillColor(SURFACE)
    pdf.rect(x, y, width, height, fill=1, stroke=0)
    _label(pdf, x + 10, y + 83, label, bold=True)
    if not points:
        _label(pdf, x + 10, y + 44, "No timeline samples")
        return
    start, end = points[0]["sec"], points[-1]["sec"]
    high = max(1, *(p[field] for p in points))
    x_for = lambda sec: x + 12 + (width - 24) * (sec - start) / max(1, end - start)
    pdf.setStrokeColor(BORDER)
    pdf.line(x + 12, y + 18, x + width - 12, y + 18)
    pdf.setStrokeColor(BORDER)
    pdf.setLineWidth(1.3)
    path = pdf.beginPath()
    for index, point in enumerate(points):
        position = (x_for(point["sec"]), y + 18 + 51 * point[field] / high)
        (path.lineTo if index else path.moveTo)(*position)
    pdf.drawPath(path)
    if len(points) == 1:
        pdf.circle(*position, 2, stroke=1, fill=0)
    if failure is not None and start <= failure <= end:
        pdf.setStrokeColor(TRIP)
        pdf.line(x_for(failure), y + 18, x_for(failure), y + 70)
    _label(pdf, x + 12, y + 6, f"{start:g} s", size=8)
    _label(pdf, x + width - 52, y + 6, f"{end:g} s", size=8)


def render_run_pdf(report: dict[str, Any]) -> bytes:
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, pageCompression=1)
    pdf.setTitle("Pusher run report")
    _page(pdf)
    _label(pdf, 42, 784, str(report.get("project_name") or "Run report")[:54], size=22, bold=True)
    _label(pdf, 42, 758, report["run_id"], size=10)
    _label(pdf, 42, 742, str(report.get("target_url") or "Target unavailable")[:91], size=9)
    for index, (label, key) in enumerate((
        ("Recommended load", "knee_vus"), ("Peak RPS", "peak_rps"), ("p95 latency (ms)", "p95_ms"), ("Verdict", "verdict"),
    )):
        x = 42 + 128 * index
        pdf.setFillColor(ACCENT)
        pdf.rect(x, 663, 119, 58, fill=1, stroke=0)
        _label(pdf, x + 8, 702, label, size=9)
        value = report.get(key)
        _label(pdf, x + 8, 678, "Unavailable" if value is None else value, size=13, bold=True, max_width=103)
    points = report["timeline_points"]
    failure = report["crash_summary"]["first_failure_second"]
    for index, (field, label) in enumerate((
        ("active_vus", "Virtual users"), ("rps", "Requests per second"), ("p95_ms", "p95 latency (ms)"), ("error_pct", "Errors (%)"),
    )):
        _plot(pdf, points, field, label, 42 + 255 * (index % 2), 527 - 114 * (index // 2), failure)
    _label(pdf, 42, 384, (report["crash_summary"]["headline"] or report["status_label"])[:95], bold=True)
    _label(pdf, 42, 363, (report["capacity_reason"] or "Capacity estimate unavailable.")[:96], size=9)
    _label(pdf, 42, 330, "Endpoint breakdown", size=13, bold=True)
    failures = report["failure_breakdown"]
    if not failures:
        _label(pdf, 42, 306, "No endpoint breakdown was recorded.")
    for index, entry in enumerate(failures):
        y = 306 - 20 * index
        _label(pdf, 42, y, f"{entry['method']} {entry['name'] or entry['path']}"[:61], size=9)
        _label(pdf, 400, y, f"{entry['failed'] or 0} / {entry['total'] or 0} failed", size=9)
    pdf.showPage()
    pdf.save()
    return output.getvalue()
