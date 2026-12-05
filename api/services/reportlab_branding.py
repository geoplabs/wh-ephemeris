"""Shared ReportLab typography, palette, logo, and page-chrome helpers."""

from __future__ import annotations

import re
from contextvars import ContextVar, Token
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


DEFAULT_REPORT_PALETTE = {
    "primary": "#C53030",
    "navy": "#172A43",
    "muted": "#5D6B79",
    "ink": "#263443",
    "line": "#D8DDE0",
    "paper": "#F8F7F4",
    "pale_blue": "#EAF0F4",
}

_report_primary_hex: ContextVar[str | None] = ContextVar("report_primary_hex", default=None)


def active_report_primary_color() -> str | None:
    """Return the accent color scoped to the current PDF render, if set."""
    return _report_primary_hex.get()


def set_report_primary_color(primary_hex: str | None) -> Token[str | None]:
    """Set a render-local accent without leaking it into concurrent reports."""
    value = primary_hex if isinstance(primary_hex, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", primary_hex) else None
    return _report_primary_hex.set(value.upper() if value else None)


def reset_report_primary_color(token: Token[str | None]) -> None:
    _report_primary_hex.reset(token)


def report_palette(primary_hex: str | None = None) -> dict[str, str]:
    """Return the shared palette, accepting a safe optional brand accent."""
    palette = dict(DEFAULT_REPORT_PALETTE)
    primary_hex = primary_hex or active_report_primary_color()
    if isinstance(primary_hex, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", primary_hex):
        palette["primary"] = primary_hex.upper()
    return palette


def report_palette_rgb(primary_hex: str | None = None) -> dict[str, tuple[float, float, float]]:
    """Return the shared palette as ReportLab-compatible RGB tuples."""
    return {
        name: tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5))
        for name, value in report_palette(primary_hex).items()
    }


def register_reportlab_fonts() -> None:
    """Register the fonts shared by career, yearly, and future PDF reports."""
    from reportlab.pdfbase.pdfmetrics import registerFontFamily

    font_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    for name, filename in (
        ("Inter", "Inter-Regular.ttf"),
        ("Inter-Bold", "Inter-Bold.ttf"),
        ("LibreBaskerville", "LibreBaskerville-Regular.ttf"),
        ("LibreBaskerville-Bold", "LibreBaskerville-Bold.ttf"),
    ):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(font_dir / filename)))
    registerFontFamily(
        "Inter", normal="Inter", bold="Inter-Bold", italic="Inter", boldItalic="Inter-Bold"
    )
    registerFontFamily(
        "LibreBaskerville", normal="LibreBaskerville", bold="LibreBaskerville-Bold",
        italic="LibreBaskerville", boldItalic="LibreBaskerville-Bold",
    )


def brand_logo_path(branding: dict[str, Any] | None = None) -> Path | None:
    """Resolve the shared local logo or a caller-provided local logo path."""
    requested = (branding or {}).get("logo_path") or (branding or {}).get("logo_url")
    if requested and not str(requested).lower().startswith(("http://", "https://")):
        candidate = Path(str(requested))
        if candidate.is_file():
            return candidate
    default = Path(__file__).resolve().parent.parent / "assets" / "whathoroscope-logo.png"
    return default if default.is_file() else None


def draw_brand_logo(
    pdf: Any,
    x: float,
    y: float,
    width: float,
    height: float,
    branding: dict[str, Any] | None = None,
) -> bool:
    """Draw the shared logo at the supplied box and report whether it was drawn."""
    logo_path = brand_logo_path(branding)
    if logo_path is None:
        return False
    from reportlab.lib.utils import ImageReader

    try:
        pdf.drawImage(ImageReader(str(logo_path)), x, y, width, height, mask="auto", preserveAspectRatio=True, anchor="sw")
        return True
    except Exception:
        return False


def draw_report_footer(
    pdf: Any,
    *,
    width: float,
    height: float,
    prepared_date: str | None,
    page_number: int,
    report_label: str,
    primary_hex: str | None = None,
    include_page_number: bool = True,
    footer_font_size: float = 9.0,
    label_font_size: float = 8.8,
    page_number_font_size: float = 9.0,
    footer_text_hex: str | None = None,
) -> None:
    """Draw the common report footer and non-cover page label."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import cm

    palette = report_palette(primary_hex)
    date_text = str(prepared_date or "").strip()
    parsed_date = re.search(r"\b(\d{1,2} [A-Za-z]+ \d{4})\b", date_text)
    if parsed_date:
        date_text = parsed_date.group(1)
    year_match = re.search(r"\b(20\d{2})\b", date_text)
    year = year_match.group(1) if year_match else str(datetime.now().year)

    pdf.saveState()
    pdf.setStrokeColor(HexColor(palette["primary"]))
    pdf.setLineWidth(0.65)
    pdf.line(1.6 * cm, 1.25 * cm, width - 1.6 * cm, 1.25 * cm)
    pdf.setFillColor(HexColor(footer_text_hex or palette["muted"]))
    pdf.setFont("Inter", footer_font_size)
    pdf.drawString(1.6 * cm, 0.88 * cm, f"\u00a9 {year} WhatHoroscope  \u00b7  Personal & Confidential")
    if date_text:
        pdf.drawRightString(width - 1.6 * cm, 0.88 * cm, f"Prepared {date_text}")
    if page_number > 1:
        pdf.setFillColor(HexColor(palette["navy"]))
        pdf.setFont("Inter-Bold", label_font_size)
        pdf.drawRightString(width - 1.6 * cm, height - 0.95 * cm, report_label)
        if include_page_number:
            pdf.setFillColor(HexColor(palette["muted"]))
            pdf.setFont("Inter", page_number_font_size)
            pdf.drawCentredString(width / 2, 0.88 * cm, str(page_number))
    pdf.restoreState()

