"""Render the same report timeline and metrics as a vector PDF."""

from __future__ import annotations

from functools import cache
from io import BytesIO
import math
import os
from pathlib import Path
import re
from threading import Lock
from typing import Any

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError, shapeStr
from reportlab.pdfgen import canvas

from backend.core.report_service import report_p95_exceeded

CANVAS = HexColor("#011425")
SURFACE = HexColor("#242424")
ACCENT = HexColor("#1F4959")
BORDER = HexColor("#5C7C89")
TEXT = HexColor("#FFFFFF")
MUTED = HexColor("#C4CFD4")
LATENCY = HexColor("#9DE5BF")
TRIP = HexColor("#FCA5A5")
WARNING = HexColor("#FCD090")
TRAFFIC = BORDER
DANGER_FILL = Color(0xFC / 255, 0xA5 / 255, 0xA5 / 255, alpha=0.14)
SMOOTH_FILL = Color(0x9D / 255, 0xE5 / 255, 0xBF / 255, alpha=0.055)
SLOWING_FILL = Color(0xFC / 255, 0xD0 / 255, 0x90 / 255, alpha=0.10)
OVERLOADED_FILL = Color(0x1F / 255, 0x49 / 255, 0x59 / 255, alpha=0.22)
VU_AREA_FILL = Color(0x5C / 255, 0x7C / 255, 0x89 / 255, alpha=0.20)
PAGE_W, PAGE_H = A4
_SCRIPT_RUN = re.compile(
    r"(?P<devanagari>[\u0900-\u097f\ua8e0-\ua8ff][\u0900-\u097f\ua8e0-\ua8ff\u200c\u200d]*)"
    r"|(?P<korean>[\u1100-\u11ff\u3130-\u318f\uac00-\ud7ff]+)"
    r"|(?P<cjk>[\u3000-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+)"
)
_FONT_LOCK = Lock()


@cache
def _script_font(script: str, bold: bool) -> str:
    name = f"pusher-{script}-{'bold' if bold else 'regular'}"
    index = 0
    if os.name == "nt":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        if script == "devanagari":
            path = fonts / "Nirmala.ttc"
            index = int(bold)
        elif script == "korean":
            path = fonts / ("malgunbd.ttf" if bold else "malgun.ttf")
        else:
            path = fonts / ("msyhbd.ttc" if bold else "msyh.ttc")
    elif script == "devanagari":
        weight = "Bold" if bold else "Regular"
        path = Path(f"/usr/share/fonts/truetype/noto/NotoSansDevanagari-{weight}.ttf")
    else:
        name = "pusher-cjk"
        path = Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc")
    with _FONT_LOCK:
        if name not in pdfmetrics.getRegisteredFontNames():
            try:
                pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=index))
            except (OSError, TTFError):
                return "Helvetica-Bold" if bold else "Helvetica"
    return name


def _text_layout(text: str, size: int, bold: bool) -> list[tuple[str, str, float]]:
    base = "Helvetica-Bold" if bold else "Helvetica"
    spans = []
    end = 0
    for match in _SCRIPT_RUN.finditer(text):
        if match.start() > end:
            latin = text[end:match.start()]
            spans.append((base, latin, pdfmetrics.stringWidth(latin, base, size)))
        script = match.lastgroup
        font = _script_font(script, bold)
        value = match.group()
        if script == "devanagari" and font != base:
            # ReportLab may add private mappings for shaped glyphs to the shared font face.
            with _FONT_LOCK:
                value = shapeStr(value, font, size)
        shaping = getattr(value, "__shapeData__", None)
        width = (sum(glyph.x_advance for glyph in shaping) * size / 1000 if shaping
                 else pdfmetrics.stringWidth(value, font, size))
        spans.append((font, value, width))
        end = match.end()
    if end < len(text):
        tail = text[end:]
        spans.append((base, tail, pdfmetrics.stringWidth(tail, base, size)))
    return spans


def _wrapped_lines(text: str, size: int, bold: bool, width: float) -> list[str]:
    lines = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if line and sum(span[2] for span in _text_layout(candidate, size, bold)) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    return lines + [line]


def safe_pdf_slug(value: str, fallback: str = "run") -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:80] or fallback


def _label(
    pdf: canvas.Canvas, x: float, y: float, text: Any, *, size: int = 10,
    bold: bool = False, color: Color = TEXT, max_width: float | None = None,
) -> None:
    pdf.setFillColor(color)
    label = str(text)
    width = max_width if max_width is not None else PAGE_W - x - 42
    spans = _text_layout(label, size, bold)
    if sum(span[2] for span in spans) > width:
        while label and sum(span[2] for span in spans) > width:
            label = label[:-1]
            spans = _text_layout(label + "...", size, bold)
    for font, value, advance in spans:
        pdf.setFont(font, size)
        pdf.drawString(x, y, value)
        x += advance


def _page(pdf: canvas.Canvas) -> None:
    pdf.setFillColor(CANVAS)
    pdf.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)


def _draw_wrapped(
    pdf: canvas.Canvas, x: float, y: float, text: Any, *, size: int = 10,
    bold: bool = False, color: Color = TEXT, leading: int = 13,
    max_width: float | None = None, cont_heading: str = "Run summary (continued)",
) -> float:
    width = max_width if max_width is not None else PAGE_W - x - 42
    lines = _wrapped_lines(str(text), size, bold, width)
    for line in lines:
        if y < 44:
            pdf.showPage()
            _page(pdf)
            _label(pdf, 42, 784, cont_heading, size=13, bold=True)
            y = 758
        _label(pdf, x, y, line, size=size, bold=bold, color=color, max_width=width)
        y -= leading
    return y


def _plot(
    pdf: canvas.Canvas,
    points: list[dict[str, Any]],
    failure: Any,
    latency_ceiling: Any = None,
) -> None:
    x, y, width, height = 42, 426, PAGE_W - 84, 218
    pdf.setFillColor(SURFACE)
    pdf.rect(x, y, width, height, fill=1, stroke=0)
    _label(pdf, x + 12, y + 195, "Project performance health over time", size=12, bold=True)
    if not points:
        _label(pdf, x + 12, y + 110, "No timeline samples", color=MUTED)
        return

    start, end = float(points[0]["sec"]), float(points[-1]["sec"])
    left, right, bottom, top = x + 53, x + width - 43, y + 44, y + 151
    has_ceiling = (
        isinstance(latency_ceiling, (int, float))
        and not isinstance(latency_ceiling, bool)
        and math.isfinite(latency_ceiling)
        and latency_ceiling > 0
    )
    max_lat = max(float(point["p95_ms"]) for point in points)
    ceiling_in_range = has_ceiling and float(latency_ceiling) <= max_lat * 2.0
    p95_scale = max(max_lat, float(latency_ceiling) * 1.15 if ceiling_in_range else 200.0)
    max_err = max(float(point["error_pct"]) for point in points)
    err_scale = min(100, max(10, math.ceil(max_err / 10.0) * 10))
    scales = {
        "active_vus": max(1.0, max(float(point["active_vus"]) for point in points)),
        "rps": max(1.0, max(float(point["rps"]) for point in points)),
        "p95_ms": p95_scale,
        "error_pct": float(err_scale),
    }

    def x_for(second: float) -> float:
        return left + (right - left) * (second - start) / max(1.0, end - start)

    def y_for(ratio: float) -> float:
        return bottom + (top - bottom) * max(0.0, min(1.0, ratio))

    pdf.setFillColor(CANVAS)
    pdf.rect(left, bottom, right - left, top - bottom, fill=1, stroke=0)

    show_ceiling = has_ceiling and float(latency_ceiling) <= p95_scale
    ceiling_y = y_for(float(latency_ceiling) / p95_scale) if show_ceiling else top
    slowing_y = min(top, y_for((float(latency_ceiling) * 2.0 / 3.0) / p95_scale)) if has_ceiling else top
    if slowing_y > bottom:
        pdf.setFillColor(SMOOTH_FILL)
        pdf.rect(left, bottom, right - left, slowing_y - bottom, fill=1, stroke=0)
    if ceiling_y > slowing_y:
        pdf.setFillColor(SLOWING_FILL)
        pdf.rect(left, slowing_y, right - left, ceiling_y - slowing_y, fill=1, stroke=0)
    if show_ceiling and top > ceiling_y:
        pdf.setFillColor(OVERLOADED_FILL)
        pdf.rect(left, ceiling_y, right - left, top - ceiling_y, fill=1, stroke=0)

    for fraction in (0, .5, 1):
        level = bottom + fraction * (top - bottom)
        pdf.setStrokeColor(BORDER)
        pdf.setLineWidth(.45)
        pdf.line(left, level, right, level)
        _label(pdf, x + 9, level - 2, f"{round(scales['p95_ms'] * fraction):g} ms", size=8, color=MUTED, max_width=41)
        _label(pdf, right + 5, level - 2, f"{scales['error_pct'] * fraction:g}%", size=8, color=MUTED, max_width=35)

    series = (
        ("active_vus", "Active users", TRAFFIC, ()),
        ("p95_ms", "P95 latency", LATENCY, ()),
        ("error_pct", "Error rate", TRIP, ()),
        ("rps", "Throughput", MUTED, (4, 4)),
    )
    for offset, (key, label, color, dash) in enumerate(series):
        legend_x = x + 13 + offset * 125
        pdf.setStrokeColor(color)
        pdf.setLineWidth(1.5)
        pdf.setDash(list(dash))
        pdf.line(legend_x, y + 174, legend_x + 15, y + 174)
        _label(pdf, legend_x + 19, y + 171, label, size=8, max_width=101)

        if key == "active_vus" and points:
            area = pdf.beginPath()
            area.moveTo(x_for(float(points[0]["sec"])), bottom)
            for point in points:
                area.lineTo(x_for(float(point["sec"])), y_for(float(point[key]) / scales[key]))
            area.lineTo(x_for(float(points[-1]["sec"])), bottom)
            area.close()
            pdf.setFillColor(VU_AREA_FILL)
            pdf.drawPath(area, stroke=0, fill=1)

        path = pdf.beginPath()
        position = (left, bottom)
        for index, point in enumerate(points):
            position = x_for(float(point["sec"])), y_for(float(point[key]) / scales[key])
            (path.lineTo if index else path.moveTo)(*position)
        pdf.setStrokeColor(color)
        pdf.setLineWidth(1.5 if key != "rps" else 1.0)
        pdf.setDash(list(dash))
        pdf.drawPath(path)
        if len(points) == 1:
            pdf.setFillColor(color)
            pdf.circle(*position, 2.2, stroke=1, fill=1)
    pdf.setDash()

    if show_ceiling:
        pdf.setStrokeColor(ACCENT)
        pdf.setLineWidth(1.0)
        pdf.setDash(5, 4)
        pdf.line(left, ceiling_y, right, ceiling_y)
        pdf.setDash()
        if top - ceiling_y > 14:
            _label(pdf, left + 6, top - 11, "Overloaded", size=7.5, color=MUTED, max_width=72)
    if ceiling_y - slowing_y > 14:
        _label(pdf, left + 6, ceiling_y - 11, "Slowing", size=7.5, color=MUTED, max_width=72)
    if slowing_y - bottom > 14:
        _label(pdf, left + 6, slowing_y - 11, "Smooth", size=7.5, color=MUTED, max_width=72)

    if failure is not None and start <= float(failure) <= end:
        pdf.setStrokeColor(TRIP)
        pdf.setLineWidth(1.1)
        pdf.setDash(3, 2)
        pdf.line(x_for(float(failure)), bottom, x_for(float(failure)), top)
        pdf.setDash()
    _label(pdf, left, bottom - 14, f"{start:g} s", size=8, color=MUTED)
    if end != start:
        _label(pdf, right - 29, bottom - 14, f"{end:g} s", size=8, color=MUTED)
    footer = f"VUs scale: {scales['active_vus']:g}   |   RPS scale: {scales['rps']:g}"
    if has_ceiling:
        footer += f"   |   P95 ceiling: {float(latency_ceiling):g} ms"
    if failure is not None:
        footer += f"   |   First failure: {float(failure):g} s"
    _label(pdf, x + 12, y + 9, footer, size=8, color=MUTED)


def render_run_pdf(report: dict[str, Any], *, compress: bool = True) -> bytes:
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, pageCompression=1 if compress else 0)
    pdf.setTitle("Pusher run report")
    _page(pdf)
    _label(pdf, 42, 784, str(report.get("project_name") or "Run report")[:54], size=22, bold=True)
    _label(pdf, 42, 758, report["run_id"], size=10, max_width=255)
    peak_vus = report.get("peak_vus")
    target_vus = report.get("target_vus")
    _label(
        pdf, 310, 758,
        f"Peak VUs: {peak_vus if peak_vus is not None else '-'}  |  Target VUs: {target_vus if target_vus is not None else '-'}",
        size=9, color=MUTED,
    )
    _label(pdf, 42, 742, str(report.get("target_url") or "Target unavailable")[:91], size=9, color=MUTED)
    mode = (report.get("mode") or "Unavailable").replace("_", " ")
    stamp = report.get("created_at") or "Time unavailable"
    elapsed = report.get("elapsed_sec")
    duration = report.get("duration_sec")
    _label(pdf, 42, 728, f"{mode}  |  {stamp}  |  {elapsed if elapsed is not None else '-'}s / {duration if duration is not None else '-'}s", size=9, color=MUTED)
    raw_ceiling = report.get("effective_p95_ceiling_ms")
    ceiling_ms = float(raw_ceiling) if isinstance(raw_ceiling, (int, float)) and not isinstance(raw_ceiling, bool) and math.isfinite(raw_ceiling) and raw_ceiling > 0 else None
    p95_exceeded = report_p95_exceeded(report)
    p95_note = None
    if p95_exceeded:
        if ceiling_ms is not None:
            p95_note = f"Over {ceiling_ms:g} ms · Noted only" if report.get("p95_warn_only") else f"Over {ceiling_ms:g} ms SLA"
        else:
            p95_note = "Over P95 SLA"
    for index, (label, key) in enumerate((
        ("Recommended load", "knee_vus"), ("Peak RPS", "peak_rps"), ("p95 latency (ms)", "p95_ms"), ("Verdict", "verdict"),
    )):
        x = 42 + 128 * index
        card_danger = key == "p95_ms" and p95_exceeded
        if card_danger:
            pdf.setFillColor(SURFACE)
            pdf.rect(x, 663, 119, 58, fill=1, stroke=0)
            pdf.setFillColor(DANGER_FILL)
            pdf.setStrokeColor(TRIP)
            pdf.setLineWidth(0.9)
            pdf.rect(x, 663, 119, 58, fill=1, stroke=1)
            pdf.setFillColor(TRIP)
            pdf.rect(x, 718, 119, 3, fill=1, stroke=0)
        else:
            pdf.setFillColor(ACCENT)
            pdf.rect(x, 663, 119, 58, fill=1, stroke=0)
        _label(pdf, x + 8, 702, label, size=9)
        value = report.get(key)
        display_value = "Unavailable" if value is None else f"{value} VUs" if key == "knee_vus" else value
        _label(pdf, x + 8, 678, display_value, size=13, bold=True, color=TRIP if card_danger else TEXT, max_width=103)
        if key == "knee_vus":
            _label(pdf, x + 8, 666, "Capacity estimate", size=8, color=MUTED)
        elif card_danger and p95_note:
            _label(pdf, x + 8, 666, p95_note, size=7.5, color=TRIP, max_width=103)
    points = report["timeline_points"]
    diagnosis = report["crash_summary"]
    failure = diagnosis["first_failure_second"]
    _plot(pdf, points, failure, report.get("effective_p95_ceiling_ms"))
    y = _draw_wrapped(
        pdf, 42, 406, diagnosis["headline"] or report["status_label"],
        size=10, bold=True, leading=13,
    )
    y = _draw_wrapped(
        pdf, 42, y - 3, report["capacity_reason"] or "Capacity estimate unavailable.",
        size=9, color=MUTED, leading=12,
    )
    failures = report["failure_breakdown"]
    if failure is not None:
        part = diagnosis.get("first_failure_part") or "Endpoint unavailable"
        users = diagnosis.get("first_failure_vus")
        y = _draw_wrapped(
            pdf, 42, y - 3,
            f"First failure at {failure}s / {users if users is not None else '-'} VUs: {part}",
            size=9, color=WARNING, leading=12,
        )
    y -= 10
    if y < 70:
        pdf.showPage()
        _page(pdf)
        y = 784
    _label(pdf, 42, y, "Endpoint failure breakdown", size=13, bold=True)
    y -= 22
    if not failures:
        _label(pdf, 42, y, "No endpoint breakdown was recorded.")
    for entry in failures:
        def measured(field: str, suffix: str = "") -> str:
            value = entry.get(field)
            return f"{value:g}{suffix}" if value is not None else "-"

        codes = ", ".join(f"{code.replace('http_', 'HTTP ')}: {count}" for code, count in entry["error_codes"].items())
        entry_p95 = entry.get("p95_ms")
        entry_p95_danger = bool(
            ceiling_ms is not None
            and isinstance(entry_p95, (int, float))
            and not isinstance(entry_p95, bool)
            and math.isfinite(entry_p95)
            and float(entry_p95) > ceiling_ms
        )
        details = [
            (f"{measured('failed')} failed / {measured('total')} requests  |  Error rate {measured('error_pct', '%')}", TEXT),
            (f"Avg. {measured('avg_ms', ' ms')}  |  P95 {measured('p95_ms', ' ms')}  |  {entry['health'] or 'Health unavailable'}", TRIP if entry_p95_danger else TEXT),
        ]
        if entry["first_err_sec"] is not None:
            details.append((f"First failure at {measured('first_err_sec', 's')} / {measured('first_err_vus', ' VUs')}", TEXT))
        if codes:
            details.extend((line, TEXT) for line in _wrapped_lines("Error codes: " + codes, 9, False, PAGE_W - 84))
        if entry["reason"]:
            details.extend((line, TEXT) for line in _wrapped_lines(entry["reason"], 9, False, PAGE_W - 84))
        height = 22 + 12 * len(details)
        if y - height < 36:
            pdf.showPage()
            _page(pdf)
            _label(pdf, 42, 784, "Endpoint failure breakdown (continued)", size=13, bold=True)
            y = 758
        y_title = _draw_wrapped(
            pdf, 42, y, f"{entry['name'] or 'Endpoint'}  |  {entry['method']} {entry['path']}",
            size=10, bold=True, leading=12, cont_heading="Endpoint failure breakdown (continued)",
        )
        y_cur = y_title - 2
        for detail, detail_color in details:
            _label(pdf, 42, y_cur, detail, size=9, color=detail_color)
            y_cur -= 12
        y = y_cur - 8
    pdf.showPage()
    pdf.save()
    return output.getvalue()
