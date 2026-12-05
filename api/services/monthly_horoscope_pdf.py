"""ReportLab renderer for the interpreted monthly horoscope Sections 00-07."""

from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.platypus import (
    BaseDocTemplate, Flowable, Frame, HRFlowable, LongTable, NextPageTemplate,
    PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle,
)
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .monthly_forecast_pdf import (
    PAGE_MARGIN, REPORT_LABEL, _MonthlyCover, _cover_profile,
    _safe_primary_hex, _styles,
)
from .career_symbols import (
    FONT_FILES as SYMBOL_FONT_FILES,
    ZODIAC_CODEPOINTS,
    ZODIAC_NAMES,
    planet_glyph,
    symbol_font,
    verify_symbol_fonts,
)
from .reportlab_branding import (
    draw_report_footer, register_reportlab_fonts, report_palette,
)


# Shared type and spacing tokens keep the same visual hierarchy throughout
# monthly Western and Vedic reports. Diagram labels and cover typography remain
# purpose-sized because they serve different jobs from report prose.
MONTHLY_PDF_TYPE = {
    "page_title": (23.0, 28.0),
    "section_heading": (12.0, 15.0),
    "card_heading": (12.5, 16.0),
    "body": (9.5, 13.0),
    "table": (9.0, 11.5),
    "support": (8.5, 11.0),
    "label": (8.0, 10.0),
}
MONTHLY_PDF_SPACING = {
    "page_intro_top": 4.0,
    "eyebrow_after": 4.0,
    "title_after": 6.0,
    "deck_after": 12.0,
    "section_before": 6.0,
    "section_after": 8.0,
    "section_gap": 12.0,
    "label_gap": 4.0,
    "heading_gap": 6.0,
    "body_gap": 6.0,
    "card_gap": 8.0,
    "inline_gap": 4.0,
    "card_padding": 10.0,
    "card_top_padding": 10.0,
    "card_bottom_padding": 10.0,
    "table_hpad": 6.0,
    "table_vpad": 4.0,
    "review_row_padding": 8.0,
    "planner_card_min_height": 64.0,
    "grid_gap": 10.0,
    "reference_gap": 16.0,
    "rule_before": 6.0,
    "rule_after": 4.0,
}


def _p(value: Any, style: ParagraphStyle, fallback: str = "") -> Paragraph:
    text = str(value if value is not None else fallback).strip()
    return Paragraph(html.escape(text).replace("\n", "<br/>") or " ", style)


def _planet_label(value: Any, *, system: str | None = None) -> str:
    label = str(value or "")
    normalized = label.replace("_", "").replace(" ", "").casefold()
    if normalized in {"truenode", "meannode", "northnode"}:
        return "North Node" if str(system or "").casefold() == "western" else "True Node"
    return label


def _section_header(number: str, title: str, deck: str, styles: dict[str, ParagraphStyle]) -> list[Any]:
    return [
        Paragraph(f"{number} / MONTHLY HOROSCOPE", styles["eyebrow"]),
        Paragraph(html.escape(title), styles["title"]),
        Paragraph(html.escape(deck), styles["deck"]),
    ]


def _continued_header(number: str, title: str, deck: str, styles: dict[str, ParagraphStyle]) -> list[Any]:
    """Give a continued section a clear restart after an intentional page break."""
    return [
        Paragraph(f"{number} / CONTINUED", styles["eyebrow"]),
        Paragraph(html.escape(title), styles["title"]),
        Paragraph(html.escape(deck), styles["deck"]),
    ]


def _card(
    title: str,
    body: str,
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    *,
    kicker: str = "",
    fill: str = "#F8F7F4",
) -> Table:
    rows: list[list[Any]] = []
    if kicker:
        rows.append([_p(kicker.upper(), styles["small_bold"])])
    rows.append([_p(title, styles["card_title"])])
    rows.append([_p(body, styles["body"])])
    table = Table(rows, colWidths=[width], hAlign="LEFT", splitByRow=0)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(fill)),
        ("BOX", (0, 0), (-1, -1), 0.55, colors.HexColor("#D8DDE0")),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(primary)),
        ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("TOPPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["card_top_padding"]),
        ("BOTTOMPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["label_gap"]),
        ("TOPPADDING", (0, 1), (-1, -1), MONTHLY_PDF_SPACING["label_gap"]),
        ("BOTTOMPADDING", (0, -1), (-1, -1), MONTHLY_PDF_SPACING["card_bottom_padding"]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def _life_area_card(
    item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str,
    *, opportunity_label: str, challenge_label: str,
) -> Flowable:
    area_key = " ".join(str(item.get("area") or "").casefold().split())
    display_titles = {
        "career": "Career and responsibilities",
        "finance": "Money and resources",
        "relationships": "Love and close relationships",
        "family": "Home and family",
        "health and routines": "Health, energy and habits",
        "personal growth": "Learning and inner growth",
    }
    padding = MONTHLY_PDF_SPACING["card_padding"]
    content_width = max(1, width - padding * 2 - 3.2)

    def labeled_block(label: str, value: Any, block_width: float) -> Table:
        cells = [
            [_p(label.upper(), styles["area_label"])],
            [_p(value, styles["area_body"])],
        ]
        block = Table(cells, colWidths=[block_width], hAlign="LEFT")
        block.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return block

    half_gap = MONTHLY_PDF_SPACING["grid_gap"]
    half_width = max(1, (content_width - half_gap) / 2)
    reflection_pair = Table(
        [[
            labeled_block(opportunity_label, item.get("opportunity"), half_width),
            "",
            labeled_block(challenge_label, item.get("challenge"), half_width),
        ]],
        colWidths=[half_width, half_gap, half_width],
        hAlign="LEFT",
    )
    reflection_pair.setStyle(TableStyle([
        ("SPAN", (1, 0), (1, 0)),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    rows: list[tuple[Flowable, float]] = [
        (Paragraph("MONTHLY LIFE AREA", styles["area_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(display_titles.get(area_key, str(item.get("area") or "Life area"))), styles["area_title"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (labeled_block("Chart basis", item.get("chart_basis"), content_width), MONTHLY_PDF_SPACING["body_gap"]),
        (labeled_block("Monthly reading", item.get("monthly_outlook") or item.get("interpretation"), content_width), MONTHLY_PDF_SPACING["body_gap"]),
        (reflection_pair, MONTHLY_PDF_SPACING["body_gap"]),
        (labeled_block("Practical response", item.get("practical_action"), content_width), 0),
    ]
    card = _AtGlanceCard(rows, fill="#F2F3F4", accent=primary, padding=padding, radius=8)
    card.width = width
    return card


def _turning_point_title(item: dict[str, Any]) -> str:
    """Present calculated contacts as readable event headings."""
    contact = str(item.get("contact") or "").strip()
    if item.get("sign_based") or "casts its" in contact.casefold():
        return contact or "Selected sign-based period"
    transit = str(item.get("transit_body") or "Transit")
    target = _planet_label(item.get("natal_body"), system="western")
    verbs = {
        "conjunction": "conjuncts", "conjunct": "conjuncts",
        "opposition": "opposes", "square": "squares", "trine": "trines",
        "sextile": "sextiles", "quincunx": "forms a quincunx to",
    }
    aspect = str(item.get("aspect") or "").casefold()
    verb = verbs.get(aspect)
    if target and verb:
        return f"{transit} {verb} natal {target}"
    return contact or "Selected transit contact"


def _life_area_page_group(items: list[dict[str, Any]], page_index: int) -> tuple[str, str]:
    """Return the reference sample's broad page heading from the included areas."""
    short_names = {
        "career": "Career",
        "finance": "Money",
        "relationships": "Relationships",
        "family": "Home",
        "health and routines": "Wellbeing",
        "personal growth": "Growth",
    }
    labels = [
        " ".join(str(item.get("area") or "Life area").casefold().split())
        for item in items
    ]
    pair_headings = {
        frozenset(("career", "finance")): "Work & Money",
        frozenset(("relationships", "family")): "Relationships & Home",
        frozenset(("health and routines", "personal growth")): "Wellbeing & Growth",
    }
    heading = pair_headings.get(frozenset(labels))
    if heading is None and labels:
        heading = " & ".join(short_names.get(label, label.title()) for label in labels)
    elif heading is None:
        heading = "Your life this month"
    count = len(items)
    count_words = {1: "One", 2: "Two", 3: "Three"}
    deck = (
        f"{count_words.get(count, str(count))} areas where monthly timing may help you review real choices."
        if page_index == 0 else
        "Read these areas as practical context, not as promises of events."
    )
    return heading, deck


def _table(
    headers: list[str], rows: list[list[Any]], widths: list[float], styles: dict[str, ParagraphStyle]
) -> LongTable:
    cells = [[_p(value, styles["table_header"]) for value in headers]]
    for row in rows:
        cells.append([
            cell if isinstance(cell, Paragraph) else _p(cell, styles["table_cell"])
            for cell in row
        ])
    table = LongTable(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172A43")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8DDE0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8F7F4")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_hpad"]),
        ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_hpad"]),
        ("TOPPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
    ]))
    return table


def _event_card(item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str) -> Flowable:
    date_detail = ""
    if item.get("active_window"):
        active_window = str(item["active_window"]).strip()
        if active_window.casefold().startswith("observed "):
            active_window = active_window[9:].strip()
        date_quality = str(item.get("date_note") or "").casefold()
        if "exact" in date_quality:
            date_kind = "Exact contact"
        elif "sign-based" in date_quality:
            date_detail = (
                f"Sign-based window (not a degree-exact contact): {active_window}."
            )
            date_kind = ""
        elif "sampled" in date_quality:
            date_kind = "Closest sampled day"
        else:
            date_kind = "Timing"
        if date_kind:
            date_detail = f"{date_kind}. Observed sample dates: {active_window}."
    date_text = str(item.get("date") or "Selected date")
    if date_text.casefold().startswith("around "):
        date_text = f"AROUND {date_text[7:]}".upper()
    elif date_text.casefold().startswith("observed "):
        date_text = date_text.upper()
    else:
        date_text = f"{date_text.upper()}"
    tone = str(item.get("tone") or "Selected contact").upper()
    rank = str(item.get("rank_label") or "Selected contact").upper()
    rows: list[tuple[Flowable, float]] = [
        (Paragraph(html.escape(f"{date_text} / {rank} / {tone}"), styles["event_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(_turning_point_title(item)), styles["event_title_serif"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (Table([
            [_p("CHART EVIDENCE", styles["area_label"])],
            [_p(item.get("natal_context") or "House context is not available for this birth time", styles["area_body"])],
        ], colWidths=[width - 2 * 11.5 - 3.2], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), MONTHLY_PDF_SPACING["body_gap"]),
    ]
    if date_detail:
        rows.append((Paragraph(html.escape(date_detail), styles["event_date_detail"]), MONTHLY_PDF_SPACING["body_gap"]))
    rows.extend([
        (Table([
            [_p("WHAT IT MAY MEAN", styles["area_label"])],
            [_p(item.get("interpretation"), styles["area_body"])],
        ], colWidths=[width - 2 * 11.5 - 3.2], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), MONTHLY_PDF_SPACING["body_gap"]),
        (Table([
            [_p("USE THE WINDOW", styles["area_label"])],
            [_p(item.get("practical_action"), styles["area_body"])],
        ], colWidths=[width - 2 * 11.5 - 3.2], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), 0),
    ])
    is_demanding = str(item.get("tone") or "").casefold() == "demanding"
    accent = primary if is_demanding else "#172A43"
    fill = "#F8F0EE" if is_demanding else "#F2F3F4"
    card = _AtGlanceCard(rows, fill=fill, accent=accent, padding=MONTHLY_PDF_SPACING["card_padding"], radius=8)
    card.width = width
    return card


def _vedic_gochar_event_card(
    item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str
) -> Flowable:
    """Render a sign change separately from personal Graha Drishti contacts."""
    inner_width = width - 2 * MONTHLY_PDF_SPACING["card_padding"] - 3.2
    date_text = str(item.get("date") or "Selected date")
    rows: list[tuple[Flowable, float]] = [
        (Paragraph("GOCHAR SIGN CHANGE / DAILY SCAN DATE", styles["event_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(str(item.get("contact") or "Sidereal sign change")), styles["event_title_serif"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (Paragraph(html.escape(f"Daily scan first records the change on {date_text}; the ingress time is not specified."), styles["event_date_detail"]), MONTHLY_PDF_SPACING["body_gap"]),
        (Table([
            [_p("HOUSE CONTEXT", styles["area_label"])],
            [_p(item.get("natal_context") or "No natal house shift is assigned.", styles["area_body"])],
        ], colWidths=[inner_width], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), MONTHLY_PDF_SPACING["body_gap"]),
        (Table([
            [_p("WHAT CHANGES", styles["area_label"])],
            [_p(item.get("interpretation"), styles["area_body"])],
        ], colWidths=[inner_width], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), MONTHLY_PDF_SPACING["body_gap"]),
        (Table([
            [_p("PRACTICAL NOTE", styles["area_label"])],
            [_p(item.get("practical_action"), styles["area_body"])],
        ], colWidths=[inner_width], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), 0),
    ]
    card = _AtGlanceCard(
        rows, fill="#F2F3F4", accent=primary,
        padding=MONTHLY_PDF_SPACING["card_padding"], radius=8,
    )
    card.width = width
    return card


def _context_event_card(item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str) -> Flowable:
    """Render a sky-calendar marker without implying a personal chart contact."""
    inner_width = width - 2 * MONTHLY_PDF_SPACING["card_padding"] - 3.2
    rows: list[tuple[Flowable, float]] = [
        (Paragraph("CALENDAR CONTEXT / NOT A PERSONAL CONTACT", styles["event_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(" / ".join(str(x) for x in (item.get("date"), item.get("contact")) if x)), styles["event_title_serif"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (Table([
            [_p("GENERAL CONTEXT", styles["area_label"])],
            [_p(item.get("interpretation"), styles["area_body"])],
        ], colWidths=[inner_width], style=TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ])), 0),
    ]
    card = _AtGlanceCard(rows, fill="#F2F3F4", accent=primary, padding=MONTHLY_PDF_SPACING["card_padding"], radius=8)
    card.width = width
    return card


class _NatalChartWheel(Flowable):
    """A compact, calculated zodiac wheel for the Western natal reference page."""

    _SIGNS = ("Ari", "Tau", "Gem", "Can", "Leo", "Vir", "Lib", "Sco", "Sag", "Cap", "Aqu", "Pis")
    _PLANETS = {
        "Sun": "Su", "Moon": "Mo", "Mercury": "Me", "Venus": "Ve", "Mars": "Ma",
        "Jupiter": "Ju", "Saturn": "Sa", "Uranus": "Ur", "Neptune": "Ne", "Pluto": "Pl",
        "TrueNode": "NN", "MeanNode": "NN", "SouthNode": "SN", "Ketu": "Ke", "Chiron": "Ch",
    }

    def __init__(
        self,
        natal: dict[str, Any],
        size: float = 7.3 * cm,
        *,
        planet_labels: bool = False,
        planet_glyphs: bool = False,
        whole_sign_asc_at_left: bool = False,
        planet_label_color: str = "#315A70",
        outer_ring_color: str | None = None,
    ):
        super().__init__()
        self.natal = natal
        self.size = size
        self.planet_labels = planet_labels
        self.planet_glyphs = planet_glyphs
        self.whole_sign_asc_at_left = whole_sign_asc_at_left
        self.planet_label_color = planet_label_color
        self.outer_ring_color = outer_ring_color

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = min(avail_width, self.size)
        self.height = self.size
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        natal = self.natal
        angles = natal.get("angles") or {}
        asc = angles.get("ascendant")
        timed = bool(natal.get("time_known") and asc is not None and natal.get("houses"))
        house_system = str(natal.get("house_system") or "").casefold().replace("-", "_").replace(" ", "_")
        whole_sign = house_system == "whole_sign"
        if whole_sign and timed and natal.get("lagna_sign_index") is not None:
            # Optional natal-report orientation puts the Ascendant sign at left.
            rotation = int(natal["lagna_sign_index"]) * 30.0 + 15.0
            if self.whole_sign_asc_at_left:
                rotation += 90.0
            clockwise = True
        elif timed:
            rotation = float(asc)
            clockwise = False
        else:
            rotation = 15.0
            clockwise = True
        cx, cy = self.width / 2, self.height / 2
        radius = min(self.width, self.height) * 0.455
        symbol_scale = radius / (8.1 * cm * 0.455)
        sign_inner = radius * 0.76
        house_outer = sign_inner
        house_inner = radius * 0.50
        center_radius = radius * 0.20

        def point(longitude: float, radial: float) -> tuple[float, float]:
            offset = (float(longitude) - rotation) % 360.0
            theta = math.pi / 2 - math.radians(offset) if clockwise else math.pi + math.radians(offset)
            return cx + math.cos(theta) * radial, cy + math.sin(theta) * radial

        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor(self.outer_ring_color or "#C5D2DE"))
        canvas.setLineWidth(0.65)
        canvas.circle(cx, cy, radius, stroke=1, fill=0)
        canvas.setStrokeColor(colors.HexColor("#C5D2DE"))
        canvas.circle(cx, cy, sign_inner, stroke=1, fill=0)
        canvas.circle(cx, cy, house_inner, stroke=1, fill=0)
        for index in range(12):
            boundary = index * 30.0
            x1, y1 = point(boundary, sign_inner)
            x2, y2 = point(boundary, radius)
            canvas.setStrokeColor(colors.HexColor("#C5D2DE"))
            canvas.setLineWidth(0.55)
            canvas.line(x1, y1, x2, y2)
            sign_longitude = (boundary + 15.0) % 360.0
            gx, gy = point(sign_longitude, radius * 0.79)
            sx, sy = point(sign_longitude, radius * 0.94)
            canvas.setFillColor(colors.HexColor("#172A43"))
            sign_glyph = chr(ZODIAC_CODEPOINTS[ZODIAC_NAMES[index]])
            canvas.setFont(symbol_font(sign_glyph), min(13.0, 12.0 * symbol_scale))
            canvas.drawCentredString(gx, gy - 2.0, sign_glyph)
            canvas.setFillColor(colors.HexColor("#536577"))
            canvas.setFont("Inter-Bold", 5.5)
            canvas.drawCentredString(sx, sy - 1.8, self._SIGNS[index])

        if timed:
            houses = sorted(natal.get("houses") or [], key=lambda item: int(item.get("house") or 0))
            cusp_values = [item for item in houses if item.get("cusp_longitude") is not None]
            for item in cusp_values:
                x1, y1 = point(float(item["cusp_longitude"]), house_inner)
                x2, y2 = point(float(item["cusp_longitude"]), house_outer)
                canvas.setStrokeColor(colors.HexColor("#C5D2DE"))
                canvas.setLineWidth(0.6)
                canvas.line(x1, y1, x2, y2)
            for index, item in enumerate(cusp_values):
                next_item = cusp_values[(index + 1) % len(cusp_values)]
                start = float(item["cusp_longitude"])
                end = float(next_item["cusp_longitude"])
                midpoint = (start + ((end - start) % 360.0) / 2.0) % 360.0
                hx, hy = point(midpoint, (house_inner + house_outer) / 2)
                canvas.setFillColor(colors.HexColor("#172A43"))
                canvas.setFont("Inter-Bold", 8.0 * symbol_scale)
                canvas.drawCentredString(hx, hy - 2.2 * symbol_scale, f"{int(item.get('house') or 0):02d}")

        # Place each body at its calculated longitude. Close glyphs can use a
        # different radial lane, while their angular position remains tied to
        # the chart calculation.
        bodies = [
            item for item in natal.get("bodies") or []
            if item.get("longitude") is not None and (
                self._PLANETS.get(str(item.get("name") or ""))
                or (self.planet_glyphs and planet_glyph(item.get("name")))
            )
        ]
        # A chart should show the North Node once even when the calculation
        # payload includes both true and mean node rows.
        node_rows = [item for item in bodies if str(item.get("name") or "").casefold() in {"truenode", "meannode"}]
        if len(node_rows) > 1:
            bodies = [item for item in bodies if str(item.get("name") or "").casefold() != "meannode"]

        # For the natal reference page, fan crowded abbreviations around their
        # exact calculated positions and connect displaced labels to a marker.
        # The monthly wheel keeps its original glyph-only placement behavior.
        lanes = (0.28, 0.35, 0.42, 0.46) if self.planet_labels else (0.30, 0.405)
        label_offsets = (0, -8, 8, -16, 16, -24, 24, -32, 32, -40, 40, -48, 48) if self.planet_labels else (0,)
        placed_boxes: list[tuple[float, float, float, float]] = []
        placed_glyphs: list[dict[str, Any]] = []
        bodies.sort(key=lambda item: (float(item["longitude"]) % 360.0, str(item.get("name") or "")))
        canvas.setFillColor(colors.HexColor("#315A70"))
        for item in bodies:
            raw_name = str(item.get("name") or "")
            key = raw_name.replace("_", "").replace("-", "").replace(" ", "").casefold()
            if self.planet_labels and not self.planet_glyphs:
                labels = {name.casefold(): value.upper() for name, value in self._PLANETS.items()}
                label = labels.get(key)
                if key in {"truenode", "meannode", "northnode"}:
                    label = "RA" if str(natal.get("system") or "").casefold() == "vedic" else "NN"
                elif key in {"southnode", "ketu"}:
                    label = "KE" if str(natal.get("system") or "").casefold() == "vedic" else "SN"
                if not label:
                    continue
                glyph = label
                size = min(7.4, 6.2 * symbol_scale)
                font_name = "Inter-Bold"
            else:
                glyph = planet_glyph(item.get("name"))
                if not glyph:
                    continue
                size = min(6.4, 5.4 * symbol_scale) if self.planet_glyphs else min(10.0, 8.0 * symbol_scale)
                font_name = symbol_font(glyph)
            text_width = pdfmetrics.stringWidth(glyph, font_name, size)
            pad = 0.25
            ascent, descent = pdfmetrics.getAscentDescent(font_name, size)
            box_width = max(text_width, size * 0.9) + 2 * pad
            box_height = ascent - descent + 2 * pad
            angle = float(item["longitude"]) % 360.0
            candidates: list[dict[str, Any]] = []
            for lane in lanes:
                for label_offset in label_offsets:
                    x, y = point(angle + label_offset, radius * lane)
                    baseline = y - size * 0.36
                    center_y = baseline + (ascent + descent) / 2
                    left, right = x - box_width / 2, x + box_width / 2
                    bottom, top = center_y - box_height / 2, center_y + box_height / 2
                    nearest_x = max(cx - right, 0.0, left - cx)
                    nearest_y = max(cy - top, 0.0, bottom - cy)
                    farthest_x = max(abs(left - cx), abs(right - cx))
                    farthest_y = max(abs(bottom - cy), abs(top - cy))
                    clears_center = math.hypot(nearest_x, nearest_y) >= center_radius + 1.5
                    clears_outer_ring = math.hypot(farthest_x, farthest_y) <= house_inner - 1.5
                    overlaps = sum(
                        left < old_right and right > old_left and bottom < old_top and top > old_bottom
                        for old_left, old_bottom, old_right, old_top in placed_boxes
                    )
                    candidates.append({
                        "overlaps": overlaps, "lane": lane, "x": x, "y": y,
                        "label_offset": label_offset,
                        "left": left, "bottom": bottom, "right": right, "top": top,
                        "valid": clears_center and clears_outer_ring,
                        "score": abs(lane - (0.36 if self.planet_labels else 0.355))
                        + (abs(label_offset) * 0.002 if self.planet_labels else 0.0),
                    })
            valid = [candidate for candidate in candidates if candidate["valid"]]
            chosen = min(valid or candidates, key=lambda candidate: (candidate["overlaps"], candidate["score"]))
            placed_boxes.append((chosen["left"], chosen["bottom"], chosen["right"], chosen["top"]))
            anchor_x, anchor_y = point(angle, radius * 0.48)
            placed_glyphs.append({
                **chosen, "glyph": glyph, "font": font_name, "size": size,
                "anchor_x": anchor_x, "anchor_y": anchor_y,
            })
        canvas.setFillColor(colors.HexColor(self.planet_label_color if self.planet_labels else "#315A70"))
        if self.planet_labels and not self.planet_glyphs:
            canvas.setStrokeColor(colors.HexColor("#9AA9B8"))
            canvas.setFillColor(colors.HexColor(self.planet_label_color))
            canvas.setLineWidth(0.4)
            for item in placed_glyphs:
                if not item.get("label_offset"):
                    continue
                canvas.line(item["anchor_x"], item["anchor_y"], item["x"], item["y"])
                canvas.circle(item["anchor_x"], item["anchor_y"], 1.0, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor(self.planet_label_color if self.planet_labels else "#315A70"))
        for item in placed_glyphs:
            canvas.setFont(item["font"], item["size"])
            canvas.drawCentredString(item["x"], item["y"] - item["size"] * 0.36, item["glyph"])

        canvas.setFillColor(colors.HexColor("#172A43"))
        canvas.circle(cx, cy, center_radius, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Inter-Bold", 7.6 * symbol_scale)
        if not timed:
            center_lines = ("ZODIAC", "POSITIONS")
        elif whole_sign:
            center_lines = ("WHOLE", "SIGN", "HOUSES")
        else:
            center_lines = (house_system.replace("_", " ").upper(), "HOUSES")
        line_height = 8.6 * symbol_scale
        y_start = cy + (len(center_lines) - 1) * line_height / 2 - 2
        for index, label in enumerate(center_lines):
            canvas.drawCentredString(cx, y_start - index * line_height, label)
        canvas.restoreState()


def _reader_card(
    title: str,
    body: str,
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    *,
    kicker: str = "",
    note: str = "",
    fill: str = "#F8F7F4",
    compact: bool = False,
) -> Table:
    title_style = styles["card_title"]
    body_style = styles["body"]
    rows: list[list[Any]] = []
    if kicker:
        rows.append([_p(kicker, styles["small_bold"])])
    rows.append([_p(title, title_style)])
    if note:
        rows.append([_p(note, styles["small"])])
    rows.append([_p(body, body_style)])
    table = Table(rows, colWidths=[width], hAlign="LEFT", splitByRow=0)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(fill)),
        ("BOX", (0, 0), (-1, -1), 0.55, colors.HexColor("#D8DDE0")),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(primary)),
        ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("TOPPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["card_top_padding"]),
        ("BOTTOMPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["label_gap"]),
        ("TOPPADDING", (0, 1), (-1, -1), MONTHLY_PDF_SPACING["label_gap"]),
        ("BOTTOMPADDING", (0, -1), (-1, -1), MONTHLY_PDF_SPACING["card_bottom_padding"]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def _western_climate_page(
    section: dict[str, Any],
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
) -> list[Any]:
    """Render dated personal activations and sustained chart context."""
    from .monthly_horoscope import _ordinal

    climate = section.get("planetary_climate") or {}
    story: list[Any] = [
        Paragraph("02 / CHART ACTIVATIONS", styles["eyebrow"]),
        Paragraph("The planetary climate", styles["title"]),
        Paragraph(
            "The strongest calculated influences for this birth chart during the selected month.",
            styles["deck"],
        ),
    ]

    anchors = list(climate.get("anchors") or [])[:3]
    gap = MONTHLY_PDF_SPACING["grid_gap"]
    tile_width = (width - gap * 2) / 3
    tile_title = ParagraphStyle(
        "section02ClimateTileTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    tile_detail = ParagraphStyle(
        "section02ClimateTileDetail", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
        textColor=colors.HexColor("#536577"),
    )
    tile_tables = []
    for item in anchors:
        tile = Table([
            [Paragraph(html.escape(str(item.get("title") or "Chart theme")), tile_title)],
            [Paragraph(html.escape(str(item.get("detail") or "")), tile_detail)],
        ], colWidths=[tile_width - 2 * MONTHLY_PDF_SPACING["card_padding"]], hAlign="LEFT")
        tile.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
            ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
            ("TOPPADDING", (0, 0), (0, 0), 0),
            ("BOTTOMPADDING", (0, 0), (0, 0), MONTHLY_PDF_SPACING["label_gap"]),
            ("TOPPADDING", (0, 1), (0, 1), MONTHLY_PDF_SPACING["inline_gap"]),
            ("BOTTOMPADDING", (0, 1), (0, 1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        tile_tables.append(tile)
    while len(tile_tables) < 3:
        tile_tables.append(Paragraph(" ", tile_detail))
    tiles = Table(
        [[tile_tables[0], "", tile_tables[1], "", tile_tables[2]]],
        colWidths=[tile_width, gap / 2, tile_width, gap / 2, tile_width],
        hAlign="LEFT",
    )
    tiles.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F1F3F4")),
        ("BACKGROUND", (2, 0), (2, 0), colors.HexColor("#F1F3F4")),
        ("BACKGROUND", (4, 0), (4, 0), colors.HexColor("#F1F3F4")),
        ("LINEBEFORE", (0, 0), (0, 0), 2.2, colors.HexColor(primary)),
        ("LINEBEFORE", (2, 0), (2, 0), 2.2, colors.HexColor("#927454")),
        ("LINEBEFORE", (4, 0), (4, 0), 2.2, colors.HexColor("#B76B62")),
        ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
        ("TOPPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_top_padding"]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_bottom_padding"]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.extend([tiles, Spacer(1, MONTHLY_PDF_SPACING["card_gap"])])

    section_label_style = ParagraphStyle(
        "section02ActivationSection", parent=styles["section"],
        spaceBefore=MONTHLY_PDF_SPACING["section_before"],
        spaceAfter=MONTHLY_PDF_SPACING["section_after"],
    )
    contact_title_style = ParagraphStyle(
        "section02ActivationTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    contact_meta_style = ParagraphStyle(
        "section02ActivationMeta", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
        textColor=colors.HexColor("#536577"),
    )
    contact_body_style = ParagraphStyle(
        "section02ActivationBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    contact_kicker_style = ParagraphStyle(
        "section02ActivationKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )

    def bordered_card(rows: list[list[Paragraph]], card_width: float, accent: str, fill: str) -> Table:
        result = Table(rows, colWidths=[card_width - 16], hAlign="LEFT", splitByRow=0)
        result.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(fill)),
            ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor("#D9DEE2")),
            ("LINEBEFORE", (0, 0), (0, -1), 2.0, colors.HexColor(accent)),
            ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
            ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_padding"]),
            ("TOPPADDING", (0, 0), (0, 0), MONTHLY_PDF_SPACING["card_top_padding"]),
            ("BOTTOMPADDING", (0, 0), (0, 0), MONTHLY_PDF_SPACING["label_gap"]),
            ("TOPPADDING", (0, 1), (0, -1), MONTHLY_PDF_SPACING["inline_gap"]),
            ("BOTTOMPADDING", (0, -1), (0, -1), MONTHLY_PDF_SPACING["card_bottom_padding"]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return result

    personal_contacts = list(section.get("personal_transit_contacts") or [])[:4]
    story.append(Paragraph("PERSONAL TRANSIT CONTACTS", section_label_style))
    if personal_contacts:
        card_gap = MONTHLY_PDF_SPACING["grid_gap"]
        contact_width = (width - card_gap) / 2
        contact_cards = []
        for item in personal_contacts:
            context = str(item.get("natal_context") or "Natal placement; house context is not assigned.")
            contact_cards.append(bordered_card([
                [Paragraph("PERSONAL NATAL ACTIVATION", contact_kicker_style)],
                [Paragraph(html.escape(str(item.get("contact") or "Natal contact")), contact_title_style)],
                [Paragraph(html.escape(" | ".join(str(value) for value in (item.get("date"), context) if value)), contact_meta_style)],
                [Paragraph(html.escape(str(item.get("interpretation") or "")), contact_body_style)],
            ], contact_width, primary, "#F3F4F4"))
        contact_rows = []
        for index in range(0, len(contact_cards), 2):
            contact_rows.append([
                contact_cards[index], "", contact_cards[index + 1] if index + 1 < len(contact_cards) else "",
            ])
        contact_grid = Table(
            contact_rows, colWidths=[contact_width, card_gap, contact_width],
            hAlign="LEFT", splitByRow=1,
        )
        contact_grid.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_gap"]),
        ]))
        story.append(contact_grid)
    else:
        story.append(Paragraph(
            "No close transit-to-natal contact stands out for this month. The sustained placements below provide broader context.",
            styles["small"],
        ))

    # Keep the contact cards on their own page. Natal patterns and slower
    # background influences continue on a second page so this reference stays
    # readable when the chart has several selected contacts.
    story.extend([
        PageBreak(),
        Paragraph("02 / CHART ACTIVATIONS / CONTINUED", styles["eyebrow"]),
        Paragraph("Natal patterns and monthly context", styles["title"]),
        Paragraph(
            "Natal aspects and sustained placements add context to this month's dated contacts.",
            styles["deck"],
        ),
    ])

    aspect_items = list(section.get("natal_aspects") or [])[:3]
    if aspect_items:
        story.extend([
            Paragraph("NATAL ASPECTS IN CONTEXT", section_label_style),
        ])
        aspect_label_style = ParagraphStyle(
            "section02NatalAspectLabel", fontName="Inter-Bold",
            fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
            textColor=colors.HexColor("#172A43"),
        )
        aspect_body_style = ParagraphStyle(
            "section02NatalAspectBody", fontName="Inter",
            fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
            textColor=colors.HexColor("#344354"),
        )
        aspect_rows = []
        for item in aspect_items:
            label = str(item.get("title") or "Natal aspect")
            if item.get("orb_label"):
                label += f"\n{item['orb_label']}"
            aspect_rows.append([
                Paragraph(html.escape(label).replace("\n", "<br/>"), aspect_label_style),
                Paragraph(html.escape(str(item.get("interpretation") or "")), aspect_body_style),
            ])
        aspect_table = Table(aspect_rows, colWidths=[3.7 * cm, width - 3.7 * cm], hAlign="LEFT", splitByRow=1)
        aspect_table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#D5DDE4")),
            ("LEFTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_hpad"]),
            ("RIGHTPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_hpad"]),
            ("TOPPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
            ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(aspect_table)

    story.extend([
        Spacer(1, MONTHLY_PDF_SPACING["section_gap"]),
        Paragraph("MONTH-LONG INFLUENCES", section_label_style),
    ])
    climate_title_style = ParagraphStyle(
        "section02ClimateTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    climate_body_style = ParagraphStyle(
        "section02ClimateBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    climate_meta_style = ParagraphStyle(
        "section02ClimateMeta", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )

    def concise_climate_reading(item: dict[str, Any]) -> str:
        generated = str(item.get("interpretation") or "").strip()
        if climate.get("llm_personalized") and generated and len(generated) <= 260:
            return generated
        body = str(item.get("body") or "The transit")
        house = item.get("house")
        sign = str(item.get("sign") or "")
        date_label = str(item.get("date_label") or "this month").lower()
        house_themes = {
            1: "identity and self-direction", 2: "resources and personal values",
            3: "communication, learning and local commitments", 4: "home and family foundations",
            5: "creative plans and personal interests", 6: "daily work and routines",
            7: "partnerships and agreements", 8: "shared resources and responsibilities",
            9: "learning, travel and wider plans", 10: "career and public responsibilities",
            11: "networks and longer-term aims", 12: "reflection and behind-the-scenes work",
        }
        if house is not None:
            house = int(house)
            reading = f"{body} remains in {sign} in your {house}{_ordinal(house)} house of {house_themes.get(house, 'this chart area')} {date_label}."
        else:
            reading = f"{body} remains in {sign or 'the same sign'} through {date_label}, providing background context without a timed house assignment."
        if item.get("contacts"):
            contact = item["contacts"][0]
            target = str(contact.get("natal_body") or "a natal planet")
            aspect = str(contact.get("aspect") or "contact").casefold()
            verbs = {
                "conjunction": "meets", "conjunct": "meets", "square": "squares",
                "opposition": "opposes", "trine": "trines", "sextile": "forms a sextile to",
                "quincunx": "forms a quincunx to",
            }
            peak = str(contact.get("peak_date") or "")
            date_text = ""
            if peak:
                try:
                    from datetime import date as date_type
                    peak_day = date_type.fromisoformat(peak[:10])
                    date_text = f"Around {peak_day.day} {peak_day.strftime('%B')}, "
                except ValueError:
                    pass
            contact_house = contact.get("natal_house")
            target_context = f" in the {int(contact_house)}{_ordinal(int(contact_house))} house" if contact_house else ""
            reading += f" {date_text}{body} {verbs.get(aspect, 'contacts')} your natal {target}{target_context}."
        elif item.get("retrograde"):
            reading += " Retrograde motion makes review and revision relevant."
        else:
            reading += " No close natal contact is selected, so read this as background house context."
        return reading

    def wide_card(kicker: str, title: str, body: str, accent: str, fill: str) -> Table:
        return bordered_card([
            [Paragraph(html.escape(kicker.upper()), climate_meta_style)],
            [Paragraph(html.escape(title), climate_title_style)],
            [Paragraph(html.escape(body), climate_body_style)],
        ], width, accent, fill)

    accents = [primary, "#927454", "#B76B62"]
    focus = section.get("transit_house_focus") or {}
    focus_bodies = {str(body) for body in focus.get("transit_bodies") or []}
    slow_items = [
        item for item in climate.get("slow_transits") or []
        if not focus_bodies or str(item.get("body") or "") not in focus_bodies
    ]
    visible_slow_items = [] if focus else slow_items[:1]
    for index, item in enumerate(visible_slow_items):
        story.extend([
            wide_card(
                "TRANSIT" + (f" | {item.get('date_label')}" if item.get("date_label") else ""),
                str(item.get("title") or item.get("body") or "Planetary influence"),
                concise_climate_reading(item),
                accents[index % len(accents)],
                "#F3F4F4" if index % 2 == 0 else "#F8F7F4",
            ),
            Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
        ])
    if focus:
        focus_house = focus.get("house")
        focus_bodies_label = ", ".join(str(body) for body in focus.get("transit_bodies") or [])
        focus_title = (
            f"{focus_bodies_label} in {focus.get('sign')}, {int(focus_house)}{_ordinal(int(focus_house))} house"
            if focus_house is not None else str(focus.get("contact") or "Sustained transit")
        )
        focus_kicker = (
            f"SUSTAINED TRANSIT | {focus.get('date')}" if focus.get("date") else "SUSTAINED TRANSIT"
        )
        story.extend([
            wide_card(
                focus_kicker,
                focus_title,
                str(focus.get("interpretation") or ""),
                accents[1], "#F8F7F4",
            ),
            Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
        ])
    timing = climate.get("timing_context")
    if timing:
        story.extend([
            Paragraph("TIMING CONTEXT", section_label_style),
            wide_card(
                "TRANSIT" + (f" | {timing.get('date_label')}" if timing.get("date_label") else ""),
                str(timing.get("title") or "Venus changes emphasis"),
                str(timing.get("interpretation") or ""),
                "#927454", "#F8F7F4",
            ),
            Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
        ])

    thread = str(climate.get("interpretive_thread") or (
        "The month-long placements describe a background emphasis, while dated contacts show more specific links to this birth chart. "
        "Read both as symbolic planning context and keep decisions grounded in current circumstances."
    ))
    story.extend([
        Paragraph("THE INTERPRETIVE THREAD", section_label_style),
        _SectionNote(
            Paragraph("READ THE MONTH AS A WHOLE", styles["small_bold"]),
            Paragraph(html.escape(thread), styles["small"]),
            width,
            fill="#F1F3F4",
            padding=MONTHLY_PDF_SPACING["card_padding"],
        ),
    ])
    return story


class _SectionNote(Flowable):
    """Rounded, compact note panel for the natal chart reference page."""

    def __init__(
        self,
        label: Paragraph,
        body: Paragraph,
        width: float,
        *,
        fill: str = "#EAF0F4",
        padding: float = MONTHLY_PDF_SPACING["card_padding"],
    ):
        super().__init__()
        self.label = label
        self.body = body
        self.width = width
        self.fill = colors.HexColor(fill)
        self.padding = padding

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = min(self.width, avail_width)
        content_width = self.width - self.padding * 2
        self.label_height = self.label.wrap(content_width, avail_height)[1]
        self.body_height = self.body.wrap(content_width, avail_height)[1]
        self.height = self.padding * 2 + self.label_height + 4 + self.body_height
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(self.fill)
        canvas.roundRect(0, 0, self.width, self.height, 7, fill=1, stroke=0)
        y = self.height - self.padding - self.label_height
        self.label.drawOn(canvas, self.padding, y)
        y -= 4 + self.body_height
        self.body.drawOn(canvas, self.padding, y)
        canvas.restoreState()


class _SectionNoteSpacer(Flowable):
    """Use a little remaining page space to keep the page note near the footer."""

    def __init__(self, note_height: float, max_height: float = 3.2 * cm):
        super().__init__()
        self.note_height = note_height
        self.max_height = max_height

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = avail_width
        remaining_before_note = max(0.0, avail_height - self.note_height - 8.0)
        self.height = min(self.max_height, remaining_before_note)
        return self.width, self.height

    def draw(self) -> None:
        pass


def _western_section02(
    section: dict[str, Any],
    natal: dict[str, Any],
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    month_name: str,
) -> list[Any]:
    story: list[Any] = []
    system_value = str(natal.get("house_system") or "house system").replace("_", " ").replace("-", " ").title()
    zodiac = str(natal.get("zodiac") or "tropical").replace("_", " ").title()
    reference_system = f"{zodiac} / {system_value.upper()}" if natal.get("time_known") else f"{zodiac} / ZODIAC POSITIONS"
    story.extend([
        Paragraph("02 / YOUR BIRTH CHART", styles["eyebrow"]),
        Paragraph("Your natal foundation", styles["title"]),
        Paragraph("How your birth chart makes the month personally relevant.", styles["deck"]),
    ])

    angles = natal.get("angles") or {}
    from .monthly_horoscope import _display_sign
    wheel_size = min(9.7 * cm, width * 0.55)
    gap = max(0.35 * cm, MONTHLY_PDF_SPACING["reference_gap"] * 0.7)
    left_width = wheel_size
    right_width = width - left_width - gap
    wheel = _NatalChartWheel(natal, size=wheel_size)
    label_style = ParagraphStyle(
        "section02ReferenceLabel", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["table"][0], leading=MONTHLY_PDF_TYPE["table"][1],
        textColor=colors.HexColor("#344354"),
    )
    value_style = ParagraphStyle(
        "section02ReferenceValue", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["table"][0], leading=MONTHLY_PDF_TYPE["table"][1],
        alignment=2, textColor=colors.HexColor("#172A43"),
    )
    subheading_style = ParagraphStyle(
        "section02ReferenceSubheading", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor("#172A43"),
    )
    reference_rows: list[list[Any]] = []
    body_by_name = natal.get("body_by_name") or {}
    point_order = [
        ("Ascendant", "ascendant"),
        ("Sun", "Sun"), ("Moon", "Moon"), ("Mercury", "Mercury"), ("Venus", "Venus"),
        ("Mars", "Mars"), ("Jupiter", "Jupiter"), ("Saturn", "Saturn"),
    ]
    additional_point_order = [
        ("Uranus", "Uranus"), ("Neptune", "Neptune"), ("Pluto", "Pluto"),
        ("North Node", "TrueNode"), ("Chiron", "Chiron"), ("Midheaven", "mc"),
    ]
    def position_cell(label: str, key: str) -> tuple[list[Any], str] | None:
        if key in {"ascendant", "mc"}:
            longitude = angles.get(key)
        else:
            body = body_by_name.get(key) or {}
            longitude = body.get("longitude")
        if longitude is None:
            return None
        numeric_longitude = float(longitude) % 360.0
        sign = _display_sign(numeric_longitude)
        degree = numeric_longitude % 30.0
        glyph = planet_glyph(key) if key not in {"ascendant", "mc"} else ""
        label_markup = html.escape(label)
        if glyph:
            label_markup = (
                f'<font name="{symbol_font(glyph)}" color="#315A70">{glyph}</font>'
                f'&nbsp;&nbsp;{html.escape(label)}'
            )
        degree_text = f"{degree:.1f}{chr(176)}"
        return ([
            Paragraph(label_markup, label_style),
            Paragraph(f"{html.escape(sign)} {degree_text}", value_style),
        ], f"{label_markup} {html.escape(sign)} {degree_text}")

    for label, key in point_order:
        cell = position_cell(label, key)
        if cell:
            reference_rows.append(cell[0])
    additional_entries = []
    for label, key in additional_point_order:
        cell = position_cell(label, key)
        if cell:
            additional_entries.append(cell[1])

    reference_table = Table(reference_rows, colWidths=[right_width * 0.49, right_width * 0.51], hAlign="LEFT")
    reference_table.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#D5DDE4")),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1),
        ("TOPPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["table_vpad"]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    red_heading = ParagraphStyle(
        "section02RedSmallHeading", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    reference_column_rows: list[list[Any]] = [
        [Paragraph("CHART REFERENCE", red_heading)],
        [Paragraph(html.escape(reference_system.upper()), subheading_style)],
        [reference_table],
    ]
    if additional_entries:
        additional_label_style = ParagraphStyle(
            "section02AdditionalPointsLabel", fontName="Inter-Bold",
            fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
            textColor=colors.HexColor(primary),
        )
        additional_points_style = ParagraphStyle(
            "section02AdditionalPoints", fontName="Inter",
            fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
            textColor=colors.HexColor("#536577"),
        )
        reference_column_rows.extend([
            [Paragraph("OTHER CALCULATED POINTS", additional_label_style)],
            [Paragraph(" | ".join(additional_entries), additional_points_style)],
        ])
    reference_column = Table(reference_column_rows, colWidths=[right_width], hAlign="LEFT")
    reference_column.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["label_gap"]),
        ("BOTTOMPADDING", (0, 1), (-1, 1), MONTHLY_PDF_SPACING["label_gap"]),
        ("BOTTOMPADDING", (0, 2), (-1, 2), MONTHLY_PDF_SPACING["inline_gap"]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    if additional_entries:
        reference_column.setStyle(TableStyle([
            ("TOPPADDING", (0, 3), (-1, -1), MONTHLY_PDF_SPACING["inline_gap"]),
            ("BOTTOMPADDING", (0, 3), (-1, -1), 0),
        ]))
    ring_label = ParagraphStyle(
        "section02RingHeading", parent=red_heading, alignment=1,
    )
    ring_column = Table([
        [Paragraph("CHART RING", ring_label)],
        [wheel],
    ], colWidths=[left_width], hAlign="LEFT")
    ring_column.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, 0), MONTHLY_PDF_SPACING["label_gap"]),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    reference = Table([[ring_column, "", reference_column]], colWidths=[left_width, gap, right_width], hAlign="LEFT")
    reference.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(reference)
    signatures = section.get("natal_signatures") or []
    sig_label = ParagraphStyle(
        "section02SignatureLabel", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    sig_title = ParagraphStyle(
        "section02SignatureTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    sig_body = ParagraphStyle(
        "section02SignatureBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    story.extend([Spacer(1, MONTHLY_PDF_SPACING["label_gap"])])
    signature_count = len(signatures)
    story.append(Paragraph(
        ("THREE NATAL SIGNATURES" if signature_count == 3 else f"{signature_count} NATAL SIGNATURES"),
        styles["section"],
    ))
    signature_rows: list[list[Any]] = []
    for item in signatures[:3]:
        signature_rows.extend([
            [Paragraph(html.escape(str(item.get("label") or "").upper()), sig_label)],
            [Paragraph(html.escape(str(item.get("title") or "")), sig_title)],
            [Paragraph(html.escape(str(item.get("body") or "")), sig_body)],
        ])
    signature_table = Table(signature_rows, colWidths=[width], hAlign="LEFT", splitByRow=0)
    signature_style: list[tuple[Any, ...]] = [
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    for row_index in range(2, len(signature_rows), 3):
        signature_style.append(("LINEBELOW", (0, row_index), (-1, row_index), 0.45, colors.HexColor("#D5DDE4")))
        signature_style.append(("BOTTOMPADDING", (0, row_index), (-1, row_index), 3.5))
    signature_table.setStyle(TableStyle(signature_style))
    if signature_rows:
        story.append(signature_table)

    note_style = ParagraphStyle(
        "section02HowToLabel", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor("#38556F"),
    )
    note_body_style = ParagraphStyle(
        "section02HowToBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    if not natal.get("time_known"):
        how_to = "Birth time is unknown, so the wheel shows zodiac positions only; houses and angles are omitted."
    else:
        how_to = (
            f"The wheel is a schematic {system_value} house diagram, not a substitute for exact degree-based calculations. "
            "The placement values at right come directly from the calculated natal positions."
        )
        if natal.get("time_precision") == "approximate":
            how_to += " The supplied birth time is approximate, so time-dependent houses and angles may shift."
    section_note = _SectionNote(
        Paragraph("HOW TO USE THIS PAGE", note_style),
        Paragraph(html.escape(how_to), note_body_style),
        width,
        padding=MONTHLY_PDF_SPACING["card_padding"],
    )
    story.extend([
        Spacer(1, MONTHLY_PDF_SPACING["inline_gap"]),
        section_note,
    ])

    story.append(PageBreak())
    story.extend(_western_climate_page(section, width, styles, primary))
    return story


class _VedicSouthIndianRashiChart(Flowable):
    """Calculated South Indian D1 sign chart; no Lagna is inferred for unknown times."""

    _SIGNS = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces")
    _CELLS = {
        0: (0, 3), 1: (1, 3), 2: (2, 3), 3: (3, 3),
        4: (3, 2), 5: (3, 1), 6: (3, 0), 7: (2, 0),
        8: (1, 0), 9: (0, 0), 10: (0, 1), 11: (0, 2),
    }
    _GRAHAS = {
        "sun": "Su", "moon": "Mo", "mars": "Ma", "mercury": "Me",
        "jupiter": "Ju", "venus": "Ve", "saturn": "Sa",
        "rahu": "Ra", "northnode": "Ra", "ketu": "Ke", "southnode": "Ke",
        "truenode": "Ra", "meannode": "Ra",
    }

    def __init__(self, natal: dict[str, Any], size: float = 9.5 * cm):
        super().__init__()
        self.natal = natal
        self.size = size
        self.hAlign = "CENTER"

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = min(self.size, avail_width)
        self.height = self.width
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        side = min(self.width, self.height)
        cell = side / 4.0
        natal = self.natal
        lagna = natal.get("lagna_sign_index") if natal.get("time_known") else None
        house_system = re.sub(
            r"[\s-]+", "_", str(natal.get("house_system") or "").casefold()
        )
        show_whole_sign_houses = lagna is not None and house_system == "whole_sign"
        sign_grahas: dict[int, list[str]] = {index: [] for index in range(12)}
        bodies = natal.get("body_by_name") or {}
        rahu_sign = None
        for name, body in bodies.items():
            normalized = re.sub(r"[^a-z]", "", str(name).casefold())
            sign = body.get("sign_index")
            if sign is None:
                continue
            sign = int(sign) % 12
            label = self._GRAHAS.get(normalized)
            if not label:
                continue
            if label == "Ra":
                rahu_sign = sign
                if "Ra" not in sign_grahas[sign]:
                    sign_grahas[sign].append("Ra")
            elif label not in sign_grahas[sign]:
                sign_grahas[sign].append(label)
        if rahu_sign is not None and "Ke" not in sign_grahas[(rahu_sign + 6) % 12]:
            sign_grahas[(rahu_sign + 6) % 12].append("Ke")

        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#C5D2DE"))
        canvas.setLineWidth(0.8)
        canvas.rect(0, 0, side, side, stroke=1, fill=0)
        for index in (1, 3):
            canvas.line(index * cell, 0, index * cell, side)
            canvas.line(0, index * cell, side, index * cell)
        canvas.line(2 * cell, 0, 2 * cell, cell)
        canvas.line(2 * cell, 3 * cell, 2 * cell, side)
        canvas.line(0, 2 * cell, cell, 2 * cell)
        canvas.line(3 * cell, 2 * cell, side, 2 * cell)
        canvas.setFillColor(colors.HexColor("#F2F3F4"))
        canvas.rect(cell, cell, 2 * cell, 2 * cell, stroke=0, fill=1)
        canvas.setStrokeColor(colors.HexColor("#C5D2DE"))
        canvas.rect(cell, cell, 2 * cell, 2 * cell, stroke=1, fill=0)
        canvas.setFillColor(colors.HexColor("#172A43"))
        canvas.setFont("Inter-Bold", 8.5)
        canvas.drawCentredString(side / 2, side / 2 + 5, "D1 RASHI")
        canvas.setFont("Inter", 6.8)
        center_note = (
            f"Lagna: {self._SIGNS[int(lagna)]}" if lagna is not None
            else "Lagna not assigned"
        )
        canvas.drawCentredString(side / 2, side / 2 - 7, center_note)

        for sign_index, (column, row) in self._CELLS.items():
            x, y = column * cell, row * cell
            canvas.setFillColor(colors.HexColor("#536577"))
            canvas.setFont("Inter-Bold", 8.0)
            canvas.drawString(x + 4, y + cell - 11, self._SIGNS[sign_index][:3].upper())
            if show_whole_sign_houses:
                house_number = (sign_index - int(lagna)) % 12 + 1
                canvas.setFont("Inter", 8.0)
                canvas.drawRightString(x + cell - 4, y + cell - 11, f"H{house_number}")
            labels = sign_grahas[sign_index]
            if labels:
                canvas.setFillColor(colors.HexColor("#315A70"))
                canvas.setFont("Inter-Bold", 8.0 if len(labels) <= 3 else 7.0)
                canvas.drawCentredString(x + cell / 2, y + cell / 2 - 3, " ".join(labels))
            if lagna is not None and sign_index == int(lagna):
                canvas.setFillColor(colors.HexColor("#C93A3A"))
                canvas.setFont("Inter-Bold", 6.2)
                canvas.drawCentredString(x + cell / 2, y + 6, "LAGNA")
        canvas.restoreState()


def _vedic_section02(
    section: dict[str, Any],
    natal: dict[str, Any],
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    month_name: str,
) -> list[Any]:
    """Render the Vedic D1 Rashi chart, positions and calculated Gochar reference."""
    story = _section_header(
        "02", f"Birth chart and {month_name}",
        "Natal chart context and the calculated transits that activate it.", styles,
    )
    all_placements = list(section.get("placements") or [])
    classical_names = {
        "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
        "rahu", "ketu", "truenode", "meannode", "northnode", "southnode",
    }
    modern_names = {"uranus", "neptune", "pluto", "chiron"}

    def normalized_planet(item: dict[str, Any]) -> str:
        return re.sub(r"[^a-z]", "", str(item.get("planet") or "").casefold())

    classical_placements = [item for item in all_placements if normalized_planet(item) in classical_names]
    # Avoid showing both node calculation conventions as two Rahus in the D1 chart/table.
    if any(normalized_planet(item) == "truenode" for item in classical_placements):
        classical_placements = [item for item in classical_placements if normalized_planet(item) != "meannode"]
    modern_placements = [item for item in all_placements if normalized_planet(item) in modern_names]

    story.extend([
        Paragraph("D1 RASHI CHART", styles["section"]),
        Spacer(1, MONTHLY_PDF_SPACING["inline_gap"]),
        _VedicSouthIndianRashiChart(natal),
        Spacer(1, MONTHLY_PDF_SPACING["section_gap"]),
        Paragraph("CLASSICAL VEDIC PLANETARY POSITIONS", styles["section"]),
    ])
    placements = []
    for item in classical_placements:
        house = f"House {item['house']}" if item.get("house") is not None else "Not assigned"
        nakshatra = item.get("nakshatra")
        if isinstance(nakshatra, dict):
            nakshatra = nakshatra.get("name") or nakshatra.get("nakshatra") or ""
        planet_name = normalized_planet(item)
        if planet_name == "truenode":
            display_planet = "Rahu (True Node)"
        elif planet_name == "meannode":
            display_planet = "Rahu (Mean Node)"
        else:
            display_planet = _planet_label(item.get("planet"))
        placements.append([
            display_planet,
            item.get("sign"),
            item.get("degree"),
            house,
            "Retrograde" if item.get("retrograde") else "Direct",
            nakshatra or "",
        ])
    if not any(normalized_planet(item) == "ketu" for item in classical_placements):
        node = next((
            (natal.get("body_by_name") or {}).get(name)
            for name in ("TrueNode", "MeanNode")
            if (natal.get("body_by_name") or {}).get(name)
        ), None)
        if node and node.get("longitude") is not None:
            from .monthly_horoscope import _degree_text
            ketu_longitude = (float(node["longitude"]) + 180.0) % 360.0
            ketu_sign_index = int(ketu_longitude // 30) % 12
            from .monthly_horoscope import _display_sign
            house_value = None
            house_system = re.sub(r"[\s-]+", "_", str(natal.get("house_system") or "").casefold())
            if natal.get("time_known") and house_system == "whole_sign" and natal.get("lagna_sign_index") is not None:
                house_value = (ketu_sign_index - int(natal["lagna_sign_index"])) % 12 + 1
            ketu_row = [
                "Ketu", _display_sign(ketu_longitude), _degree_text(ketu_longitude),
                f"House {house_value}" if house_value is not None else "Not assigned",
                "Retrograde" if node.get("retro") else "Direct", "",
            ]
            rahu_row = next((
                index for index, row in enumerate(placements)
                if str(row[0]).startswith("Rahu (")
            ), len(placements) - 1)
            placements.insert(rahu_row + 1, ketu_row)
    if placements:
        story.append(_table(
            ["Planet", "Sign", "Degree", "House", "Motion", "Nakshatra"],
            placements,
            [2.2 * cm, 2.1 * cm, 1.8 * cm, 2.1 * cm, 2.5 * cm, width - 10.7 * cm],
            styles,
        ))
    angles = natal.get("angles") or {}
    if angles:
        asc = natal.get("lagna_sign") or ""
        house_system = str(natal.get("house_system") or "").replace("_", " ").replace("-", " ").title()
        ayanamsha = str(natal.get("ayanamsha") or "Lahiri").title()
        story.extend([
            Spacer(1, MONTHLY_PDF_SPACING["inline_gap"]),
            _p(f"Lagna: {asc} | {ayanamsha} ayanamsha | {house_system} houses", styles["small"]),
        ])
    else:
        story.extend([
            Spacer(1, MONTHLY_PDF_SPACING["inline_gap"]),
            _p(section.get("birth_time_note") or "Birth time is unknown; angles and houses are not assigned.", styles["small"]),
        ])

    relations = []
    for item in (section.get("natal_relationships") or [])[:8]:
        label = f"{_planet_label(item.get('planet_1'))} {item.get('aspect')} {_planet_label(item.get('planet_2'))}"
        if item.get("orb") is not None:
            label += f" | orb {item['orb']} degrees"
        if item.get("applying") is not None:
            label += " | " + ("applying" if item.get("applying") else "separating")
        relations.append([label, item.get("method", "")])
    active = section.get("house_activations") or []
    gochar = section.get("gochar") or []
    if active or gochar or section.get("dasha_periods") or relations or modern_placements:
        story.extend([
            PageBreak(),
            Paragraph("02 / CHART ACTIVATIONS / CONTINUED", styles["eyebrow"]),
            Paragraph("Natal relationships and monthly Gochar", styles["title"]),
            Paragraph(
                "Calculated house activations, Gochar placements and period context for this month.",
                styles["deck"],
            ),
        ])
    story.append(Paragraph("NATAL PLANETARY RELATIONSHIPS", styles["section"]))
    if relations:
        story.append(_table(["Relationship", "Convention"], relations, [width * 0.64, width * 0.36], styles))
    else:
        story.append(_p("No classical natal graha relationship is listed for this reference.", styles["small"]))
    if modern_placements:
        story.append(Paragraph("SUPPLEMENTAL MODERN POINTS (NOT CLASSICAL VEDIC GRAHAS)", styles["section"]))
        modern_rows = []
        for item in modern_placements:
            modern_rows.append([
                _planet_label(item.get("planet")), item.get("sign"), item.get("degree"),
                f"House {item['house']}" if item.get("house") is not None else "House not assigned",
            ])
        story.append(_table(
            ["Supplemental point", "Sign", "Degree", "House"], modern_rows,
            [2.6 * cm, 2.2 * cm, 2.0 * cm, width - 6.8 * cm], styles,
        ))
        story.append(_p(
            "These modern points are shown for reference only; the Vedic interpretation is based on classical grahas and the nodes.",
            styles["small"],
        ))
    if active:
        story.append(Paragraph("HOUSES CONNECTED TO THIS MONTH'S CONTACTS", styles["section"]))
        story.append(_table(
            ["House", "Natal theme", "Windows"],
            [[f"House {item['house']}", item.get("theme"), item.get("selected_contacts")] for item in active[:8]],
            [2.1 * cm, width - 5.1 * cm, 3.0 * cm], styles,
        ))
    if gochar:
        story.append(Paragraph("VEDIC GOCHAR CONTEXT", styles["section"]))
        by_date: dict[str, list[dict[str, Any]]] = {}
        for item in gochar:
            by_date.setdefault(str(item.get("date") or ""), []).append(item)
        date_keys = list(by_date)
        selected_dates = list(dict.fromkeys([date_keys[0], date_keys[-1]])) if date_keys else []
        rows = []
        for date_key in selected_dates:
            facts = []
            for item in by_date[date_key]:
                from_houses = []
                if item.get("house_from_lagna"):
                    from_houses.append(f"{item['house_from_lagna']} from Lagna")
                if item.get("house_from_moon"):
                    from_houses.append(f"{item['house_from_moon']} from Moon")
                facts.append(
                    f"{item.get('planet')} in {item.get('sign')}"
                    + (f" ({', '.join(from_houses)})" if from_houses else "")
                )
            rows.append([date_key, "; ".join(facts)])
        story.append(_table(["Reference date", "Sidereal transits"], rows, [3.0 * cm, width - 3.0 * cm], styles))
        ingresses = section.get("gochar_ingresses") or []
        if ingresses:
            story.append(_table(
                ["Date (daily scan)", "Transit", "House from Lagna / Moon"],
                [[item.get("date"), f"{item.get('planet')} enters {item.get('to_sign')}",
                  f"{item.get('house_from_lagna') or 'Not assigned'} / {item.get('house_from_moon') or 'Not assigned'}"]
                 for item in ingresses[:5]],
                [3.0 * cm, width - 7.2 * cm, 4.2 * cm], styles,
            ))
        if section.get("dasha_periods"):
            story.append(_card(
                "Vimshottari Dasha", "; ".join(section["dasha_periods"][:4]),
                width, styles, primary, kicker="Traditional period context",
            ))
    return story


class _AtGlanceCard(Flowable):
    """Rounded card used only by the monthly at-a-glance page."""

    def __init__(
        self,
        rows: list[tuple[Paragraph, float]],
        *,
        fill: str,
        accent: str,
        padding: float = 10,
        radius: float = 7,
    ) -> None:
        super().__init__()
        self.rows = rows
        self.fill = colors.HexColor(fill)
        self.accent = colors.HexColor(accent)
        self.padding = padding
        self.radius = radius
        self.row_heights: list[float] = []

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = avail_width
        content_width = max(1, avail_width - self.padding * 2 - 3)
        self.row_heights = [paragraph.wrap(content_width, avail_height)[1] for paragraph, _gap in self.rows]
        self.height = self.padding * 2 + sum(self.row_heights) + sum(gap for _paragraph, gap in self.rows)
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(self.fill)
        canvas.roundRect(0, 0, self.width, self.height, self.radius, fill=1, stroke=0)
        canvas.setFillColor(self.accent)
        canvas.roundRect(0, 0, 3.2, self.height, 1.6, fill=1, stroke=0)
        cursor = self.height - self.padding
        for (paragraph, gap), height in zip(self.rows, self.row_heights):
            cursor -= height
            paragraph.drawOn(canvas, self.padding + 3.2, cursor)
            cursor -= gap
        canvas.restoreState()


class _PlannerActionCard(Flowable):
    """Compact date-pill action card for the monthly planner page."""

    def __init__(
        self, date_label: str, title: str, action: str,
        styles: dict[str, ParagraphStyle], primary: str, *, min_height: float = 63,
    ) -> None:
        super().__init__()
        self.date = Paragraph(html.escape(date_label), styles["planner_date"])
        self.title = Paragraph(html.escape(title), styles["planner_title"])
        self.action = Paragraph(html.escape(action), styles["planner_action"])
        self.primary = colors.HexColor(primary)
        self.fill = colors.HexColor("#F1F3F4")
        self.badge_fill = colors.HexColor("#F7F0E5")
        self.padding = MONTHLY_PDF_SPACING["card_padding"]
        self.badge_width = 66
        self.badge_height = 19
        self.column_gap = MONTHLY_PDF_SPACING["grid_gap"]
        self.min_height = min_height

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = avail_width
        text_x = self.padding + self.badge_width + self.column_gap
        text_width = max(1, avail_width - text_x - self.padding)
        self.title_height = self.title.wrap(text_width, avail_height)[1]
        self.action_height = self.action.wrap(text_width, avail_height)[1]
        self.date.wrap(self.badge_width - 8, avail_height)
        content_height = self.title_height + MONTHLY_PDF_SPACING["heading_gap"] + self.action_height
        self.height = max(self.min_height, content_height + self.padding * 2)
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(self.fill)
        canvas.roundRect(0, 0, self.width, self.height, 8, fill=1, stroke=0)
        badge_x = self.padding
        badge_y = self.height - self.padding - self.badge_height
        canvas.setFillColor(self.badge_fill)
        canvas.roundRect(badge_x, badge_y, self.badge_width, self.badge_height, 6, fill=1, stroke=0)
        date_height = self.date.height
        self.date.drawOn(
            canvas, badge_x + 4,
            badge_y + max(0, (self.badge_height - date_height) / 2),
        )
        text_x = self.padding + self.badge_width + self.column_gap
        cursor = self.height - self.padding - self.title_height
        self.title.drawOn(canvas, text_x, cursor)
        cursor -= MONTHLY_PDF_SPACING["heading_gap"] + self.action_height
        self.action.drawOn(canvas, text_x, cursor)
        canvas.restoreState()


def _glance_theme_card(item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str) -> Flowable:
    rows = []
    if item.get("when"):
        rows.append((Paragraph(html.escape(str(item["when"])), styles["glance_kicker"]), MONTHLY_PDF_SPACING["label_gap"]))
    rows.append((Paragraph(html.escape(str(item.get("title") or "Monthly theme")), styles["glance_theme_title"]), MONTHLY_PDF_SPACING["heading_gap"]))
    body_parts = [item.get("evidence_sentence"), item.get("interpretation")]
    body = " ".join(str(part).strip() for part in body_parts if part)
    rows.append((Paragraph(html.escape(body) or " ", styles["body"]), 0))
    card = _AtGlanceCard(rows, fill="#F2F3F4", accent=primary, padding=MONTHLY_PDF_SPACING["card_padding"], radius=8)
    card.width = width
    return card


def _glance_window_card(item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary: str) -> Flowable:
    tone = item.get("tone")
    accent = "#172A43" if tone == "constructive" else primary
    fill = "#F1F3F4" if tone == "constructive" else "#F8F0EE" if tone == "adjustment" else "#F2F3F4"
    rows = [
        (Paragraph(html.escape(str(item.get("date") or "")), styles["glance_date"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(str(item.get("contact") or "")), styles["event_contact"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (Paragraph(html.escape(str(item.get("focus") or "")), styles["event_note"]), 0),
    ]
    card = _AtGlanceCard(rows, fill=fill, accent=accent, padding=MONTHLY_PDF_SPACING["card_padding"], radius=8)
    card.width = width
    return card


def _weekly_forecast_card(
    item: dict[str, Any], number: int, width: float,
    styles: dict[str, ParagraphStyle], primary: str, *, vedic_compact: bool = False,
) -> Flowable:
    period = str(item.get("period") or f"Period {number}")
    stage = str(item.get("planning_stage") or "Consider")
    period_label = re.sub(r"\s+to\s+", "\u2013", period, flags=re.I).upper()
    if vedic_compact:
        rows: list[tuple[Paragraph, float]] = [
            (Paragraph(html.escape(f"{period_label} / {stage.upper()}"), styles["weekly_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
            (Paragraph(html.escape(str(item.get("focus") or "Weekly focus")), styles["weekly_title"]), MONTHLY_PDF_SPACING["heading_gap"]),
            (Paragraph(html.escape(str(item.get("interpretation") or "")), styles["weekly_body"]), MONTHLY_PDF_SPACING["body_gap"]),
        ]
        factors = (item.get("chart_factors") or [])[:2]
        if factors:
            evidence = "<br/>".join(
                html.escape(_weekly_factor_line(factor, include_house_context=False, vedic=True))
                for factor in factors
            )
            rows.append((Paragraph(evidence, styles["weekly_evidence"]), MONTHLY_PDF_SPACING["body_gap"]))
        action = str(item.get("practical_action") or "Choose one manageable step based on current circumstances.")
        rows.append((Paragraph("<b>Practical step:</b> " + html.escape(action), styles["weekly_action"]), 0))
        card = _AtGlanceCard(
            rows, fill="#F2F3F4", accent=primary,
            padding=MONTHLY_PDF_SPACING["card_padding"], radius=8,
        )
        card.width = width
        return card

    rows: list[tuple[Paragraph, float]] = [
        (Paragraph(html.escape(f"{period_label} / {stage.upper()}"), styles["weekly_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(str(item.get("focus") or "Weekly focus")), styles["weekly_title"]), MONTHLY_PDF_SPACING["heading_gap"]),
        (Paragraph("THE WEEK IN CONTEXT", styles["weekly_label"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(str(item.get("interpretation") or "")), styles["weekly_body"]), MONTHLY_PDF_SPACING["body_gap"]),
    ]
    factors = (item.get("chart_factors") or [])[:3]
    if factors:
        rows.append((Paragraph("CHART EVIDENCE", styles["weekly_label"]), MONTHLY_PDF_SPACING["label_gap"]))
        evidence = "<br/>".join(html.escape(_weekly_factor_line(factor)) for factor in factors)
        rows.append((Paragraph(evidence, styles["weekly_evidence"]), MONTHLY_PDF_SPACING["body_gap"]))
    else:
        rows.append((Paragraph(
            "No distinct chart contact was selected for this window.", styles["weekly_evidence"]
        ), MONTHLY_PDF_SPACING["body_gap"]))
    action = str(item.get("practical_action") or "Choose one manageable step based on current circumstances.")
    rows.extend([
        (Paragraph("ONE PRACTICAL STEP", styles["weekly_label"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(action), styles["weekly_action"]), 0),
    ])
    card = _AtGlanceCard(
        rows,
        fill="#F2F3F4",
        accent=primary,
        padding=MONTHLY_PDF_SPACING["card_padding"],
        radius=8,
    )
    card.width = width
    return card


def _weekly_factor_line(
    factor: dict[str, Any], *, include_house_context: bool = True, vedic: bool = False
) -> str:
    """Create a compact evidence line while preserving exact/sample date labels."""
    date_label = str(factor.get("date") or "Observed during this period")
    if factor.get("gochar_shift"):
        contact = str(factor.get("contact") or "A graha changes sign")
        context = str(factor.get("natal_context") or "")
        if include_house_context and context and context != "No natal house shift assigned":
            return f"{date_label}: {contact} ({context})"
        return f"{date_label}: {contact}"
    prefixes = (
        ("Exact contact:", "Exact contact"),
        ("Calculated contact:", "Calculated contact"),
        ("Closest sampled day:", "Closest sampled day"),
        ("Observed overlap:", "Observed overlap"),
        ("Sign-based period:", "Sign-based"),
        ("Observed window:", "Observed"),
    )
    for prefix, display in prefixes:
        if date_label.casefold().startswith(prefix.casefold()):
            date_label = f"{display} {date_label[len(prefix):].strip()}"
            break
    if date_label.casefold().startswith("ongoing context:"):
        active_window = date_label.split(":", 1)[-1].strip()
        if active_window.casefold().startswith("throughout "):
            if vedic:
                period = active_window[len("throughout "):].strip()
                period = period[:1].upper() + period[1:]
                date_label = f"Continuing throughout {period}"
            else:
                date_label = f"Continuing {active_window.casefold()}"
        else:
            date_label = f"Active {active_window}"
    contact = str(factor.get("contact") or "Calculated chart contact")
    contact = re.sub(r"to the sign containing your natal\s+", "to your natal ", contact, flags=re.I)
    contact = re.sub(
        r"(?P<body>[A-Za-z]+) casts its (?P<ordinal>\d+(?:st|nd|rd|th)) aspect to natal (?P<target>[A-Za-z ]+)'s sign",
        lambda match: (
            f"{match.group('body')}'s {match.group('ordinal')} sign aspect reaches "
            f"your natal {match.group('target').strip()}"
        ),
        contact,
        flags=re.I,
    )
    context = str(factor.get("natal_context") or "")
    house_match = re.search(r"(\d+(?:st|nd|rd|th) house):\s*([^;]+)", context, flags=re.I)
    if include_house_context and house_match:
        return f"{date_label}: {contact} ({house_match.group(1)}, {house_match.group(2).strip()})"
    return f"{date_label}: {contact}"


def _short_planner_period(value: Any) -> str:
    period = re.sub(r"\s+to\s+", "\u2013", str(value or "This month"), flags=re.I)
    for full, short in (
        ("January", "Jan"), ("February", "Feb"), ("March", "Mar"),
        ("April", "Apr"), ("May", "May"), ("June", "Jun"),
        ("July", "Jul"), ("August", "Aug"), ("September", "Sep"),
        ("October", "Oct"), ("November", "Nov"), ("December", "Dec"),
    ):
        period = re.sub(full, short, period, flags=re.I)
    return period


def _planner_date_badge(value: Any) -> str:
    period = _short_planner_period(value)
    match = re.fullmatch(r"\s*(\d{1,2})\s*[–-]\s*(\d{1,2})\s+([A-Za-z]{3})\s*", period)
    if match:
        return f"{int(match.group(1)):02d}–{int(match.group(2)):02d} {match.group(3).upper()}"
    return period.upper()


def _month_movement_card(
    item: dict[str, Any], width: float,
    styles: dict[str, ParagraphStyle], primary: str,
) -> Flowable:
    rows = [
        (Paragraph(html.escape(f"{item.get('stage') or 'Month'}  ·  {item.get('period') or ''}"), styles["area_label"]), MONTHLY_PDF_SPACING["label_gap"]),
        (Paragraph(html.escape(str(item.get("focus") or "Monthly theme")), styles["event_contact"]), MONTHLY_PDF_SPACING["heading_gap"]),
    ]
    card = _AtGlanceCard(rows, fill="#F8F7F4", accent=primary, padding=MONTHLY_PDF_SPACING["card_padding"], radius=8)
    card.width = width
    return card


def _story_sections(
    sections: dict[str, Any], natal: dict[str, Any], width: float,
    styles: dict[str, ParagraphStyle], primary: str,
    month_name: str,
) -> list[Any]:
    story: list[Any] = []

    # 01 / Three distinct themes followed by a short, chronological date guide.
    s = sections.get("01_month_at_a_glance") or {}
    story.append(Spacer(1, MONTHLY_PDF_SPACING["page_intro_top"]))
    story.extend([
        Paragraph("01 / THE MONTH AT A GLANCE", styles["eyebrow"]),
        Paragraph(html.escape(f"Your {month_name} at a glance"), styles["title"]),
        Paragraph(html.escape(s.get("overview") or "The chart themes and selected dates below offer practical prompts for the month."), styles["deck"]),
    ])
    themes = s.get("defining_themes") or []
    date_items = s.get("important_dates") or []
    if themes:
        theme_counts = {1: "ONE DEFINING THEME", 2: "TWO DEFINING THEMES", 3: "THREE DEFINING THEMES"}
        story.append(Paragraph(theme_counts.get(len(themes), f"{len(themes)} DEFINING THEMES"), styles["section"]))
        for item in themes[:3]:
            story.extend([_glance_theme_card(item, width, styles, primary), Spacer(1, MONTHLY_PDF_SPACING["card_gap"])])
    if date_items:
        count_words = {1: "ONE DATE", 2: "TWO DATES", 3: "THREE DATES", 4: "FOUR DATES", 5: "FIVE DATES"}
        heading = count_words.get(len(date_items), f"{len(date_items)} DATES") + " TO KEEP IN VIEW"
        story.append(Paragraph(heading, styles["section"]))
        card_gap = MONTHLY_PDF_SPACING["grid_gap"]
        card_width = (width - card_gap) / 2
        cards = [_glance_window_card(item, card_width, styles, primary) for item in date_items[:5]]
        rows = []
        for index in range(0, len(cards), 2):
            right = cards[index + 1] if index + 1 < len(cards) else ""
            rows.append([cards[index], "", right])
        window_grid = Table(rows, colWidths=[card_width, card_gap, card_width], hAlign="LEFT", splitByRow=1)
        window_grid.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["card_gap"]),
        ]))
        story.append(window_grid)
    story.extend([
        Spacer(1, MONTHLY_PDF_SPACING["inline_gap"]),
        _p(s.get("glance_note") or "Calculated periods are planning context, not guarantees.", styles["small"]),
    ])

    # 02 / Western charts use the chart-led two-page reference; Vedic layout is preserved.
    story.append(PageBreak())
    s = sections.get("02_birth_chart_and_this_month") or {}
    if str(natal.get("system") or "").casefold() == "western":
        story.extend(_western_section02(s, natal, width, styles, primary, month_name))
    else:
        story.extend(_vedic_section02(s, natal, width, styles, primary, month_name))
    # 03 / Keep life areas in consistent two-card spreads so a final card is
    # not stranded on an otherwise sparse page.
    story.append(PageBreak())
    s = sections.get("03_life_this_month") or {}
    areas = s.get("areas") or []
    system = str(natal.get("system") or "western").casefold()
    areas_per_page = 2
    area_pages = [
        areas[index:index + areas_per_page]
        for index in range(0, len(areas), areas_per_page)
    ]
    for page_index, page_areas in enumerate(area_pages):
        if page_index:
            story.append(PageBreak())
        page_heading, page_deck = _life_area_page_group(page_areas, page_index)
        if system == "vedic" and page_index == 0 and s.get("period_context"):
            page_deck = f"{page_deck} {s['period_context']}"
        story.extend([
            Paragraph(
                "03 / YOUR LIFE THIS MONTH" if page_index == 0 else "03 / CONTINUED",
                styles["eyebrow"],
            ),
            Paragraph(html.escape(page_heading), styles["title"]),
            Paragraph(html.escape(page_deck), styles["deck"]),
        ])
        for area_index, item in enumerate(page_areas):
            story.append(_life_area_card(
                    item, width, styles, primary,
                    opportunity_label=str(s.get("opportunity_label") or "Potential opportunity"),
                    challenge_label=str(s.get("challenge_label") or "What may need attention"),
                ))
            if area_index + 1 < len(page_areas):
                story.append(Spacer(1, MONTHLY_PDF_SPACING["card_gap"]))

    # 04 / Selected turning points; no proprietary scores or internal IDs.
    story.append(PageBreak())
    turning = sections.get("04_major_turning_points") or []
    gochar_turning = [item for item in turning if item.get("gochar_shift")]
    personal_turning = [item for item in turning if not item.get("contextual") and not item.get("gochar_shift")]
    contextual_turning = [item for item in turning if item.get("contextual")]
    system = str(natal.get("system") or "western").casefold()
    turning_deck = (
        "A curated timeline of sign-based Graha Drishti periods and dated Gochar sign changes. Eclipse markers are shown separately as calendar context."
        if system == "vedic" else
        "A curated timeline of personal contacts, including supportive and demanding windows. These are symbolic prompts, not guaranteed events."
    )
    story.extend([
        Paragraph("04 / MAJOR TURNING POINTS", styles["eyebrow"]),
        Paragraph("Meaningful dates and windows", styles["title"]),
        Paragraph(html.escape(turning_deck), styles["deck"]),
    ])
    event_total = len(personal_turning) + len(gochar_turning) + len(contextual_turning)
    if system == "vedic":
        if not personal_turning:
            story.append(Paragraph(
                "No personal Graha Drishti period met the selected criteria this month.",
                styles["small"],
            ))
        groups = [
            ("PERSONAL GRAHA DRISHTI WINDOWS", personal_turning, _event_card),
            ("DATED GOCHAR SIGN CHANGES", gochar_turning, _vedic_gochar_event_card),
            ("CALENDAR CONTEXT - NOT A PERSONAL NATAL CONTACT", contextual_turning, _context_event_card),
        ]
        cards_on_page = 0
        for group_label, items, render_card in groups:
            group_had_card = False
            for item in items:
                continuing_same_group = False
                if cards_on_page >= 3:
                    story.append(PageBreak())
                    story.extend([
                        Paragraph("04 / TURNING POINTS / CONTINUED", styles["eyebrow"]),
                        Paragraph("The month's deeper pattern", styles["title"]),
                        Paragraph("Personal sign-based periods, dated Gochar changes and calendar context.", styles["deck"]),
                    ])
                    cards_on_page = 0
                    continuing_same_group = group_had_card
                if not group_had_card or continuing_same_group:
                    story.append(Paragraph(
                        f"{group_label}{' / CONTINUED' if continuing_same_group else ''}",
                        styles["section"],
                    ))
                story.extend([
                    render_card(item, width, styles, primary),
                    Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
                ])
                cards_on_page += 1
                group_had_card = True
        if not event_total:
            story.append(_card(
                "No selected contact period stands out",
                "No transit-to-natal sign relationship or dated Gochar change met the selected criteria this month.",
                width, styles, primary,
            ))
    else:
        event_break_at = 3 if event_total > 3 else None
        event_index = 0
        if personal_turning:
            for item in personal_turning:
                story.extend([_event_card(item, width, styles, primary), Spacer(1, MONTHLY_PDF_SPACING["card_gap"])])
                event_index += 1
                if event_break_at is not None and event_index == event_break_at:
                    story.append(PageBreak())
                    story.extend([
                        Paragraph("04 / TURNING POINTS / CONTINUED", styles["eyebrow"]),
                        Paragraph("The month's deeper pattern", styles["title"]),
                        Paragraph("Further ranked contacts and any calendar-context markers.", styles["deck"]),
                    ])
        elif contextual_turning:
            story.append(_card(
                "No personal contact period stands out",
                "No transit-to-natal window meets the selected criteria this month. The calendar markers below are shown separately and do not imply a personal effect.",
                width, styles, primary,
            ))
        else:
            story.append(_card("No major contact period stands out", "No transit-to-natal window meets the selected criteria this month. That does not mean nothing will happen.", width, styles, primary))
        if contextual_turning:
            story.append(Paragraph("CALENDAR CONTEXT - NOT A PERSONAL NATAL CONTACT", styles["section"]))
            for item in contextual_turning:
                story.extend([_context_event_card(item, width, styles, primary), Spacer(1, MONTHLY_PDF_SPACING["card_gap"])])
                event_index += 1
                if event_break_at is not None and event_index == event_break_at:
                    story.append(PageBreak())
                    story.extend([
                        Paragraph("04 / TURNING POINTS / CONTINUED", styles["eyebrow"]),
                        Paragraph("The month's deeper pattern", styles["title"]),
                        Paragraph("Further ranked contacts and any calendar-context markers.", styles["deck"]),
                    ])

    if event_total:
        synthesis_rows = [
            (Paragraph("READ THE WINDOWS TOGETHER", styles["event_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
            (Paragraph("The month's connecting thread", styles["event_title_serif"]), MONTHLY_PDF_SPACING["heading_gap"]),
            (Paragraph(html.escape(str(sections.get("04_turning_point_synthesis") or "Read the selected windows with the practical circumstances around them.")), styles["area_body"]), 0),
        ]
        synthesis_card = _AtGlanceCard(
            synthesis_rows, fill="#F2F3F4", accent=primary,
            padding=MONTHLY_PDF_SPACING["card_padding"], radius=8,
        )
        synthesis_card.width = width
        story.extend([
            Spacer(1, MONTHLY_PDF_SPACING["card_gap"]), synthesis_card,
        ])

    # 05 / Keep the usual two periods together. A five-window month places its
    # final three periods on the closing page so Week 5 is not left orphaned.
    weeks = sections.get("05_week_by_week") or []
    week_groups = (
        [weeks[:2], weeks[2:]]
        if len(weeks) == 5 else
        [weeks[offset:offset + 2] for offset in range(0, len(weeks), 2)]
    )
    system = str(natal.get("system") or "western").casefold()
    for group_index, group in enumerate(week_groups):
        story.append(PageBreak())
        first_number = group_index * 2 + 1
        last_number = first_number + len(group) - 1
        if len(group) == 1:
            title = f"Week {first_number}"
        elif len(group) == 2:
            title = f"Weeks {first_number} and {last_number}"
        else:
            title = f"Weeks {first_number} to {last_number}"
        eyebrow = "05 / WEEK-BY-WEEK" if group_index == 0 else "05 / WEEK-BY-WEEK / CONTINUED"
        decks = (
            "Progress through the month without turning every day into a separate prediction.",
            "The core of the month: prioritize the few periods that genuinely stand out.",
            "Use the closing period to review what needs follow-through.",
        )
        story.extend([
            Paragraph(eyebrow, styles["eyebrow"]),
            Paragraph(html.escape(title), styles["title"]),
            Paragraph(html.escape(decks[min(group_index, len(decks) - 1)]), styles["deck"]),
        ])
        for offset, week in enumerate(group):
            week_number = first_number + offset
            story.append(_weekly_forecast_card(
                week, week_number, width, styles, primary,
                vedic_compact=(system == "vedic"),
            ))
            if offset + 1 < len(group):
                story.append(Spacer(1, MONTHLY_PDF_SPACING["card_gap"]))
        has_ongoing_context = any(
            factor.get("ongoing_context")
            for week in group for factor in (week.get("chart_factors") or [])
        )
        if has_ongoing_context and system == "vedic":
            note = (
                "Vedic sign-based links can remain active across several weeks. Each selected contact is assigned "
                "to one weekly discussion; a later card highlights a calculated Gochar change or summarizes the "
                "month's closing context rather than presenting the same link as a new event."
            )
        elif has_ongoing_context:
            note = (
                "Ongoing sign-based links are background context, not new exact contacts each week. "
                "A link may also appear beside another contact where their observed windows overlap."
            )
        elif system == "western":
            note = (
                "Exact dates are shown where calculated; otherwise the closest sampled day is labeled. "
                "When observed windows overlap, their shared interval is shown together as context."
            )
        else:
            note = "The date ranges organize the reading; they do not predict that an event will occur."
        note_card = _AtGlanceCard(
            [
                (Paragraph("HOW TO USE THIS PAGE", styles["weekly_label"]), MONTHLY_PDF_SPACING["label_gap"]),
                (Paragraph(html.escape(note), styles["weekly_body"]), 0),
            ],
            fill="#F2F3F4", accent=primary,
            padding=MONTHLY_PDF_SPACING["card_padding"], radius=8,
        )
        note_card.width = width
        # The opening page explains how to read the week windows. Repeating it
        # after a three-week closing page can orphan the note onto an extra page.
        if group_index == 0:
            story.extend([Spacer(1, MONTHLY_PDF_SPACING["card_gap"]), note_card])
    if not week_groups:
        story.append(PageBreak())
        story.extend([
            Paragraph("05 / WEEK-BY-WEEK", styles["eyebrow"]),
            Paragraph("No weekly periods available", styles["title"]),
            _card(
                "No weekly periods are available",
                "The monthly calculation did not provide date-bounded weekly windows for this chart.",
                width, styles, primary,
            ),
        ])

    # 06 / A concise action plan paired with a short month-end review.
    story.append(PageBreak())
    planner = sections.get("06_monthly_personal_planner") or {}
    weekly_plan = planner.get("weekly_actions") or planner.get("key_dates") or []
    count_words = {
        1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five",
        6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten",
    }
    planner_deck = (
        f"{count_words.get(len(weekly_plan), str(len(weekly_plan)))} windows, one manageable action for each."
        if weekly_plan else "Use the month-end review to choose a manageable next step."
    )
    planner_card_min_height = MONTHLY_PDF_SPACING["planner_card_min_height"]
    story.extend([
        Paragraph("06 / PERSONAL PLANNER", styles["eyebrow"]),
        Paragraph(html.escape(f"Your {month_name} action plan"), styles["title"]),
        Paragraph(html.escape(planner_deck), styles["deck"]),
    ])
    if weekly_plan:
        for item in weekly_plan:
            card = _PlannerActionCard(
                _planner_date_badge(item.get("date") or item.get("period")),
                str(item.get("priority") or item.get("contact") or "Review this window"),
                str(item.get("action") or "Choose one manageable next step."),
                styles,
                primary,
                min_height=planner_card_min_height,
            )
            story.extend([card, Spacer(1, MONTHLY_PDF_SPACING["card_gap"])])
    story.extend([
        Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
        Paragraph("A 10-MINUTE MONTH-END REVIEW", styles["planner_review_heading"]),
        Spacer(1, MONTHLY_PDF_SPACING["card_gap"]),
    ])
    review_prompts = planner.get("review_prompts") or [
        "What did I complete, and what changed as a result?",
        "Which commitment needs clearer terms, more support or a later date?",
        "What will I continue, adjust or leave for next month?",
    ]
    review_rows = []
    for index, prompt in enumerate(review_prompts[:3], start=1):
        review_rows.append([
            Paragraph(f"{index:02d}", styles["planner_review_number"]),
            Paragraph(html.escape(str(prompt)), styles["planner_review_text"]),
        ])
    if review_rows:
        review_table = Table(
            review_rows,
            colWidths=[0.82 * cm, width - 0.82 * cm],
            hAlign="LEFT",
        )
        review_table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["review_row_padding"]),
            ("BOTTOMPADDING", (0, 0), (-1, -1), MONTHLY_PDF_SPACING["review_row_padding"]),
        ]))
        story.append(review_table)

    # 07 / Plain-language method and relevant limitations.
    story.append(PageBreak())
    s = sections.get("07_understanding_the_forecast") or {}
    story.extend([
        Paragraph("07 / UNDERSTANDING THE FORECAST", styles["eyebrow"]),
        Paragraph("Methods, meanings & limits", styles["title"]),
        Paragraph(
            "A transparent reference for the calculations behind the interpretive text.",
            styles["deck"],
        ),
    ])
    methods = s.get("methodology") or {}
    method_sections = (
        ("astronomical_basis", "CALCULATION BASIS", "Astronomical Basis"),
        ("interpretive_rules", "HOW TO READ THE CHART", "Interpretive Rules"),
        ("timing_and_orbs", "DATE CONVENTIONS", "Timing and Orbs"),
        ("what_this_is_not", "REPORT SCOPE", "What This Is Not"),
        ("monthly_window_selection", "SELECTION PROCESS", "How Monthly Windows Are Selected"),
    )
    for index, (key, kicker, title) in enumerate(method_sections):
        value = methods.get(key)
        if not value:
            continue
        story.extend([
            Spacer(1, MONTHLY_PDF_SPACING["section_gap"]),
            Paragraph(kicker, styles["method_kicker"]),
            Paragraph(title, styles["method_title"]),
            Paragraph(html.escape(str(value)), styles["method_body"]),
        ])
        if index < len(method_sections) - 1:
            story.append(HRFlowable(
                width="100%", thickness=0.5, color=colors.HexColor("#D5DDE1"),
                spaceBefore=MONTHLY_PDF_SPACING["rule_before"],
                spaceAfter=MONTHLY_PDF_SPACING["rule_after"],
            ))
    birth_note = str(s.get("birth_time_note") or "").strip()
    if not birth_note:
        settings = s.get("calculation_settings") or {}
        birth_note = (
            "House and angle references use the birth time supplied for this report."
            if settings.get("time_known")
            else "The birth time was not supplied; time-sensitive houses, angles and Moon-based details are omitted."
        )
    lowered_birth_note = birth_note.casefold()
    if "accuracy was not specified" in lowered_birth_note:
        birth_note += " House and angle interpretations may shift if the time is revised."
    elif "birth time was not supplied" in lowered_birth_note:
        birth_note += " Date-based planetary positions remain available."
    birth_note_card = _AtGlanceCard(
        [
            (Paragraph("BIRTH-TIME SENSITIVITY", styles["method_kicker"]), MONTHLY_PDF_SPACING["label_gap"]),
            (Paragraph(html.escape(birth_note), styles["method_body"]), 0),
        ],
        fill="#F7F1E6", accent=primary,
        padding=MONTHLY_PDF_SPACING["card_padding"], radius=8,
    )
    birth_note_card.width = width
    story.extend([Spacer(1, MONTHLY_PDF_SPACING["section_gap"]), birth_note_card])
    return story


class _MonthlyReportDocTemplate(BaseDocTemplate):
    """Add PDF outline bookmarks for the cover and reader-facing sections."""

    _SECTION_TITLES = {
        "01": "01 - Your Month at a Glance",
        "02": "02 - Your Birth Chart",
        "03": "03 - Your Life This Month",
        "04": "04 - Major Turning Points",
        "05": "05 - Week-by-Week Forecast",
        "06": "06 - Your Personal Planner",
        "07": "07 - Understanding the Forecast",
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._monthly_outline_entries: set[str] = set()
        super().__init__(*args, **kwargs)

    def afterFlowable(self, flowable: Any) -> None:
        super().afterFlowable(flowable)
        if isinstance(flowable, _MonthlyCover):
            section_key = "00"
            title = "00 - Cover"
        elif (
            isinstance(flowable, Paragraph)
            and getattr(getattr(flowable, "style", None), "name", "") == "monthlyReaderEyebrow"
        ):
            match = re.match(r"^(0[1-7])\s*/\s*(.+)$", flowable.getPlainText().strip())
            if not match or "CONTINUED" in match.group(2).upper():
                return
            section_key = match.group(1)
            title = self._SECTION_TITLES[section_key]
        else:
            return

        if section_key in self._monthly_outline_entries:
            return
        destination = f"monthly_section_{section_key}"
        self.canv.bookmarkPage(destination)
        self.canv.addOutlineEntry(title, destination, level=0, closed=False)
        self._monthly_outline_entries.add(section_key)


def render_monthly_horoscope_pdf(
    data: dict[str, Any],
    out_path: str | Path,
    *,
    chart_input: dict[str, Any],
    options: dict[str, Any],
    name: str | None = None,
    place_label: str | None = None,
    branding: dict[str, Any] | None = None,
) -> str:
    """Render the new shared monthly Sections 00-07 report model."""
    register_reportlab_fonts()
    verify_symbol_fonts()
    for symbol_name, symbol_path in SYMBOL_FONT_FILES.items():
        if symbol_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(symbol_name, str(symbol_path)))
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    branding_data = dict(branding or {})
    primary = _safe_primary_hex(branding_data)
    branding_data["primary_hex"] = primary
    palette = report_palette(primary)
    profile = _cover_profile(chart_input, options, data, name, place_label)
    page_width, page_height = A4
    x, y = PAGE_MARGIN, 1.72 * cm
    frame_width = page_width - 2 * PAGE_MARGIN
    frame_height = page_height - y - 1.72 * cm
    chart_options = chart_input.get("options") or {}
    selected_system = str(chart_input.get("system") or "western").strip().title()
    selected_house = chart_input.get("house_system") or chart_options.get("house_system") or "whole_sign"
    house_label = str(selected_house).replace("_", " ").replace("-", " ").title()
    if selected_system.casefold() == "vedic":
        ayanamsha = chart_options.get("ayanamsha") or chart_options.get("ayanamsa")
        system_label = f"Vedic {str(ayanamsha).title()} {house_label}" if ayanamsha else f"Vedic {house_label}"
    else:
        system_label = f"Western {house_label}"
    month_system_label = f"{profile['month_label']} {profile['year']} / {system_label}".upper()

    def page_chrome(pdf: Any, doc: Any) -> None:
        draw_report_footer(
            pdf, width=page_width, height=page_height,
            prepared_date=profile["prepared_date"], page_number=doc.page,
            report_label="", primary_hex=primary,
            footer_font_size=8.5, label_font_size=8.5, page_number_font_size=8.5,
            footer_text_hex="#555555" if doc.page == 1 else None,
        )
        if doc.page > 1:
            pdf.saveState()
            pdf.setFillColor(colors.HexColor("#172A43"))
            pdf.setFont("Inter-Bold", 8.2)
            pdf.drawString(1.65 * cm, page_height - 1.0 * cm, "WHAT HOROSCOPE")
            pdf.setFillColor(colors.HexColor("#5D6B79"))
            pdf.setFont("Inter-Bold", 8.2)
            pdf.drawRightString(page_width - 1.65 * cm, page_height - 1.0 * cm, month_system_label)
            pdf.setStrokeColor(colors.HexColor("#D8DDE0"))
            pdf.setLineWidth(0.55)
            pdf.line(1.65 * cm, page_height - 1.48 * cm, page_width - 1.65 * cm, page_height - 1.48 * cm)
            pdf.restoreState()

    cover_frame = Frame(x, y, frame_width, frame_height, id="month-cover", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    body_frame = Frame(
        x, y, frame_width, frame_height, id="month-body",
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )
    doc = _MonthlyReportDocTemplate(
        str(output), pagesize=A4,
        title=f"{profile['month_label']} {profile['year']} Personalized Monthly Horoscope",
        author="WhatHoroscope.com", subject=f"Monthly horoscope for {profile['name']}",
        leftMargin=PAGE_MARGIN, rightMargin=PAGE_MARGIN,
        topMargin=1.72 * cm, bottomMargin=1.72 * cm,
    )
    doc.addPageTemplates([
        PageTemplate(id="monthly-cover", frames=[cover_frame], onPage=page_chrome),
        PageTemplate(id="monthly-body", frames=[body_frame], onPage=page_chrome),
    ])
    styles = _styles(primary)
    styles["eyebrow"] = ParagraphStyle(
        "monthlyReaderEyebrow", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary), spaceAfter=MONTHLY_PDF_SPACING["eyebrow_after"],
    )
    styles["title"] = ParagraphStyle(
        "monthlyReaderTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["page_title"][0], leading=MONTHLY_PDF_TYPE["page_title"][1],
        textColor=colors.HexColor("#172A43"), spaceAfter=MONTHLY_PDF_SPACING["title_after"],
    )
    styles["deck"] = ParagraphStyle(
        "monthlyReaderDeck", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#5D6B79"), spaceAfter=MONTHLY_PDF_SPACING["deck_after"],
    )
    styles["section"] = ParagraphStyle(
        "monthlyReaderSection", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["section_heading"][0], leading=MONTHLY_PDF_TYPE["section_heading"][1],
        textColor=colors.HexColor(primary), spaceBefore=MONTHLY_PDF_SPACING["section_before"],
        spaceAfter=MONTHLY_PDF_SPACING["section_after"],
    )
    styles["card_title"] = ParagraphStyle(
        "monthlyReaderCardTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"), spaceAfter=MONTHLY_PDF_SPACING["heading_gap"],
    )
    styles["body"] = ParagraphStyle(
        "monthlyReaderBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["small"] = ParagraphStyle(
        "monthlyReaderSmall", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
        textColor=colors.HexColor("#5D6B79"),
    )
    styles["table_header"] = ParagraphStyle(
        "monthlyReaderTableHeader", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["table"][0], leading=MONTHLY_PDF_TYPE["table"][1],
        textColor=colors.white,
    )
    styles["small_bold"] = ParagraphStyle(
        "monthlyReaderSmallBold", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary), spaceAfter=MONTHLY_PDF_SPACING["label_gap"],
    )
    styles["area_label"] = ParagraphStyle(
        "monthlyReaderAreaLabel", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary), spaceBefore=0,
        spaceAfter=MONTHLY_PDF_SPACING["label_gap"],
    )
    styles["area_kicker"] = ParagraphStyle(
        "monthlyReaderAreaKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["area_title"] = ParagraphStyle(
        "monthlyReaderAreaTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["area_body"] = ParagraphStyle(
        "monthlyReaderAreaBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["event_kicker"] = ParagraphStyle(
        "monthlyReaderEventKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["event_title_serif"] = ParagraphStyle(
        "monthlyReaderEventTitleSerif", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["event_date_detail"] = ParagraphStyle(
        "monthlyReaderEventDateDetail", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
        textColor=colors.HexColor("#5D6B79"),
    )
    styles["table_cell"] = ParagraphStyle(
        "monthlyReaderTableCell", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["table"][0], leading=MONTHLY_PDF_TYPE["table"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["event_contact"] = ParagraphStyle(
        "monthlyReaderEventContact", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["event_note"] = ParagraphStyle(
        "monthlyReaderEventNote", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["glance_kicker"] = ParagraphStyle(
        "monthlyGlanceKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["glance_theme_title"] = ParagraphStyle(
        "monthlyGlanceThemeTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["glance_date"] = ParagraphStyle(
        "monthlyGlanceDate", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["table"][0], leading=MONTHLY_PDF_TYPE["table"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["weekly_kicker"] = ParagraphStyle(
        "monthlyWeeklyKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["weekly_title"] = ParagraphStyle(
        "monthlyWeeklyTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["weekly_body"] = ParagraphStyle(
        "monthlyWeeklyBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["weekly_label"] = ParagraphStyle(
        "monthlyWeeklyLabel", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["weekly_evidence"] = ParagraphStyle(
        "monthlyWeeklyEvidence", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["support"][0], leading=MONTHLY_PDF_TYPE["support"][1],
        textColor=colors.HexColor("#5D6B79"),
    )
    styles["weekly_action"] = ParagraphStyle(
        "monthlyWeeklyAction", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["planner_date"] = ParagraphStyle(
        "monthlyPlannerDate", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        alignment=1, textColor=colors.HexColor(primary),
    )
    styles["planner_title"] = ParagraphStyle(
        "monthlyPlannerTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["planner_action"] = ParagraphStyle(
        "monthlyPlannerAction", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["planner_review_heading"] = ParagraphStyle(
        "monthlyPlannerReviewHeading", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["planner_review_number"] = ParagraphStyle(
        "monthlyPlannerReviewNumber", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor(primary),
    )
    styles["planner_review_text"] = ParagraphStyle(
        "monthlyPlannerReviewText", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    styles["method_kicker"] = ParagraphStyle(
        "monthlyMethodKicker", fontName="Inter-Bold",
        fontSize=MONTHLY_PDF_TYPE["label"][0], leading=MONTHLY_PDF_TYPE["label"][1],
        textColor=colors.HexColor(primary),
    )
    styles["method_title"] = ParagraphStyle(
        "monthlyMethodTitle", fontName="LibreBaskerville-Bold",
        fontSize=MONTHLY_PDF_TYPE["card_heading"][0], leading=MONTHLY_PDF_TYPE["card_heading"][1],
        textColor=colors.HexColor("#172A43"),
    )
    styles["method_body"] = ParagraphStyle(
        "monthlyMethodBody", fontName="Inter",
        fontSize=MONTHLY_PDF_TYPE["body"][0], leading=MONTHLY_PDF_TYPE["body"][1],
        textColor=colors.HexColor("#263443"),
    )
    story: list[Any] = [
        _MonthlyCover(profile, branding_data, palette),
        NextPageTemplate("monthly-body"),
        PageBreak(),
    ]
    sections = data.get("sections") or {}
    if not sections:
        raise ValueError("Monthly horoscope sections 01-07 are missing from the render model")
    story.extend(_story_sections(
        sections, data.get("natal") or {}, frame_width, styles,
        primary, profile["month_label"],
    ))
    doc.build(story)
    return str(output)

