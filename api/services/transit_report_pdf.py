"""Branded long-form PDF renderer for Western and Vedic transit reports."""

from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .monthly_horoscope_pdf import _NatalChartWheel, _VedicSouthIndianRashiChart
from .career_symbols import (
    FONT_FILES as SYMBOL_FONT_FILES,
    ZODIAC_CODEPOINTS,
    ZODIAC_NAMES,
    planet_glyph,
    symbol_font,
    verify_symbol_fonts,
)
from .reportlab_branding import (
    brand_logo_path,
    draw_report_footer,
    register_reportlab_fonts,
    report_palette,
)


REPORT_LABEL = "PLANETARY TRANSIT EFFECTS"
PAGE_WIDTH, PAGE_HEIGHT = A4
CONTENT_WIDTH = PAGE_WIDTH - 3.2 * cm


def _text(value: Any) -> str:
    text = str(value if value is not None else "")
    text = (text.replace("\u2013", "-").replace("\u2014", " - ")
            .replace("\u00b7", " / ").replace("\u00b0", " deg ")
            .replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"'))
    return html.escape(text).replace("\n", "<br/>")


def _safe_primary(value: Any) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else None


def _styles(palette: dict[str, str]) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    navy = colors.HexColor(palette["navy"])
    ink = colors.HexColor(palette["ink"])
    muted = colors.HexColor(palette["muted"])
    red = colors.HexColor(palette["primary"])
    return {
        "eyebrow": ParagraphStyle(
            "TransitEyebrow", parent=base["Normal"], fontName="Inter-Bold", fontSize=8,
            leading=10, textColor=red, spaceAfter=5, tracking=1.0,
        ),
        "cover_title": ParagraphStyle(
            "TransitCoverTitle", parent=base["Title"], fontName="LibreBaskerville-Bold",
            fontSize=30, leading=37, alignment=TA_LEFT, textColor=navy, spaceAfter=8,
        ),
        "title": ParagraphStyle(
            "TransitTitle", parent=base["Title"], fontName="LibreBaskerville-Bold",
            fontSize=22, leading=27, alignment=TA_LEFT, textColor=navy, spaceAfter=5,
        ),
        "deck": ParagraphStyle(
            "TransitDeck", parent=base["Normal"], fontName="Inter", fontSize=9.4,
            leading=13.5, textColor=muted, spaceAfter=9,
        ),
        "section": ParagraphStyle(
            "TransitSection", parent=base["Heading2"], fontName="LibreBaskerville-Bold",
            fontSize=13.2, leading=17, textColor=navy, spaceBefore=5, spaceAfter=6,
            keepWithNext=True,
        ),
        "subsection": ParagraphStyle(
            "TransitSubsection", parent=base["Heading3"], fontName="Inter-Bold",
            fontSize=9.7, leading=12.2, textColor=navy, spaceBefore=3, spaceAfter=3,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "TransitBody", parent=base["BodyText"], fontName="Inter", fontSize=8.7,
            leading=12.3, textColor=ink, spaceAfter=5,
        ),
        "body_tight": ParagraphStyle(
            "TransitBodyTight", parent=base["BodyText"], fontName="Inter", fontSize=8.1,
            leading=10.8, textColor=ink, spaceAfter=3,
        ),
        "small": ParagraphStyle(
            "TransitSmall", parent=base["BodyText"], fontName="Inter", fontSize=7.3,
            leading=9.5, textColor=muted, spaceAfter=3,
        ),
        "tiny": ParagraphStyle(
            "TransitTiny", parent=base["BodyText"], fontName="Inter", fontSize=6.8,
            leading=8.5, textColor=muted,
        ),
        "label": ParagraphStyle(
            "TransitLabel", parent=base["Normal"], fontName="Inter-Bold", fontSize=7.0,
            leading=9, textColor=red, spaceAfter=2,
        ),
        "card_title": ParagraphStyle(
            "TransitCardTitle", parent=base["Heading3"], fontName="Inter-Bold",
            fontSize=9, leading=11.5, textColor=navy, spaceAfter=2,
        ),
        "month": ParagraphStyle(
            "TransitMonth", parent=base["Normal"], fontName="Inter-Bold", fontSize=9.1,
            leading=11, textColor=navy,
        ),
        "cover_meta": ParagraphStyle(
            "TransitCoverMeta", parent=base["Normal"], fontName="Inter", fontSize=8.6,
            leading=12, textColor=ink,
        ),
        "center": ParagraphStyle(
            "TransitCenter", parent=base["Normal"], fontName="Inter", fontSize=8.5,
            leading=11, alignment=TA_CENTER, textColor=muted,
        ),
    }


class _ExposureChart(Flowable):
    """Small two-series monthly dashboard; indexes are explicitly non-probabilistic."""

    def __init__(self, rows: list[dict[str, Any]], width: float, styles: dict[str, ParagraphStyle]):
        super().__init__()
        self.rows = rows
        self.width = width
        self.height = 31 + max(1, len(rows)) * 18
        self.styles = styles

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = min(self.width, avail_width)
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        label_w = 64
        gap = 15
        right_pad = 10
        series_gap = 25
        bar_width = max(75, (self.width - label_w - gap - right_pad - series_gap) / 2)
        first_x = label_w
        second_x = first_x + bar_width + series_gap + 14
        canvas.saveState()
        canvas.setFont("Inter-Bold", 6.7)
        canvas.setFillColor(colors.HexColor("#2F806F"))
        canvas.drawString(first_x, self.height - 9, "SUPPORTIVE EMPHASIS")
        canvas.setFillColor(colors.HexColor("#C57535"))
        canvas.drawString(second_x, self.height - 9, "REVIEW EMPHASIS")
        top = self.height - 27
        for index, row in enumerate(self.rows):
            y = top - index * 18
            canvas.setFillColor(colors.HexColor("#34475A"))
            canvas.setFont("Inter-Bold", 7.0)
            label = str(row.get("label") or "")
            canvas.drawString(0, y + 3, label)
            for x, key, fill in (
                (first_x, "opportunity_index", colors.HexColor("#2F806F")),
                (second_x, "review_index", colors.HexColor("#C57535")),
            ):
                canvas.setFillColor(colors.HexColor("#EEF0F0"))
                canvas.roundRect(x, y, bar_width, 9, 3, fill=1, stroke=0)
                score = max(0, min(10, int(row.get(key) or 0)))
                if score:
                    canvas.setFillColor(fill)
                    canvas.roundRect(x, y, bar_width * score / 10, 9, 3, fill=1, stroke=0)
                canvas.setFillColor(colors.HexColor("#263443"))
                canvas.setFont("Inter-Bold", 6.7)
                canvas.drawString(x + bar_width + 3, y + 1, str(score))
        canvas.restoreState()


def _on_page(branding: dict[str, Any], palette: dict[str, str], prepared_date: str):
    def draw(canvas: Any, doc: Any) -> None:
        page = canvas.getPageNumber()
        if page > 1:
            canvas.saveState()
            canvas.setStrokeColor(colors.HexColor(palette["line"]))
            canvas.setLineWidth(0.45)
            canvas.line(1.6 * cm, PAGE_HEIGHT - 1.12 * cm, PAGE_WIDTH - 1.6 * cm, PAGE_HEIGHT - 1.12 * cm)
            canvas.restoreState()
        draw_report_footer(
            canvas, width=PAGE_WIDTH, height=PAGE_HEIGHT, prepared_date=prepared_date,
            page_number=page, report_label=REPORT_LABEL, primary_hex=palette["primary"],
            footer_font_size=7.5, label_font_size=7.5, page_number_font_size=7.5,
        )
    return draw


def _paragraph(value: Any, style: ParagraphStyle) -> Paragraph:
    return Paragraph(_text(value), style)


def _paragraph_with_glyph(value: Any, glyph: str, style: ParagraphStyle) -> Paragraph:
    if not glyph:
        return _paragraph(value, style)
    glyph_markup = f'<font name="{symbol_font(glyph)}">{html.escape(glyph)}</font>'
    return Paragraph(f"{glyph_markup} {_text(value)}", style)


def _section_heading(styles: dict[str, ParagraphStyle], kicker: str, title: str, deck: str | None = None) -> list[Any]:
    result: list[Any] = [_paragraph(kicker.upper(), styles["eyebrow"]), _paragraph(title, styles["title"])]
    if deck:
        result.append(_paragraph(deck, styles["deck"]))
    return result


def _table_style(palette: dict[str, str], *, compact: bool = False) -> TableStyle:
    pad = 3 if compact else 5
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(palette["pale_blue"])),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(palette["paper"])]),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(palette["line"])),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor(palette["line"])),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), pad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
    ])


def _event_card(event: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> Table:
    evidence = event.get("evidence") or {}
    when = str(event.get("start_date") or "")
    if event.get("end_date") and event.get("end_date") != when:
        when += " to " + str(event["end_date"])
    exact_details = evidence.get("exact_contact_details") or []
    exact_labels = []
    for detail in exact_details:
        if not isinstance(detail, dict) or not detail.get("local"):
            continue
        local = str(detail["local"])
        motion = str(detail.get("motion") or "").strip()
        try:
            local_dt = datetime.fromisoformat(local)
            local_label = local_dt.strftime("%d %b %Y, %H:%M")
            offset = local_dt.strftime("%z")
            if len(offset) == 5:
                local_label += f" UTC{offset[:3]}:{offset[3:]}"
        except ValueError:
            local_label = local
        exact_labels.append(local_label + (f" ({motion})" if motion else ""))
    exact = evidence.get("exact_contact_local")
    if exact_labels:
        when += "  |  verified exact pass" + ("es " if len(exact_labels) != 1 else " ") + "; ".join(exact_labels)
    elif exact:
        when += "  |  verified exact contact " + str(exact)
    else:
        when += "  |  sampled contact window"
    rows = [
        [_paragraph(f"{event.get('contact', 'Transit contact')}", styles["card_title"])],
        [_paragraph(when, styles["label"])],
        [_paragraph(event.get("interpretation") or "Use this calculated window as a reflection prompt.", styles["body_tight"])],
    ]
    card = Table(rows, colWidths=[CONTENT_WIDTH], hAlign="LEFT")
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["paper"])),
        ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor(palette["line"])),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(palette["primary"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return card


def _format_month_range(months: list[dict[str, Any]]) -> str:
    if not months:
        return "Selected forecast period"
    try:
        first = datetime.strptime(str(months[0]["label"]), "%B %Y")
        last = datetime.strptime(str(months[-1]["label"]), "%B %Y")
    except (KeyError, TypeError, ValueError):
        return f"{months[0].get('label', '')} to {months[-1].get('label', '')}"
    if first.year == last.year:
        return f"{first.strftime('%B')} to {last.strftime('%B')} {last.year}"
    return f"{first.strftime('%b %Y')} to {last.strftime('%b %Y')}"


def _aggregate_calendar_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in entries:
        date_value = str(item.get("date") or "")
        day = date_value[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        grouped.setdefault(day, []).append(item)
    result: list[dict[str, Any]] = []
    for day, items in sorted(grouped.items()):
        contact_lines = []
        statuses: dict[str, int] = {}
        for item in sorted(items, key=lambda value: str(value.get("date") or "")):
            date_value = str(item.get("date") or "")
            if " to " in date_value:
                prefix = date_value
            elif "T" in date_value:
                prefix = date_value[11:16]
            else:
                prefix = ""
            contact = str(item.get("contact") or "")
            contact_lines.append(f"{prefix} - {contact}" if prefix else contact)
            status = str(item.get("status") or "timing basis not supplied")
            statuses[status] = statuses.get(status, 0) + 1
        status_summary = "; ".join(f"{count} {label}" for label, count in sorted(statuses.items()))
        result.append({
            "date": day,
            "contact": "\n".join(contact_lines),
            "status": status_summary,
            "exact": all(bool(item.get("exact")) for item in items),
            "event_count": len(items),
        })
    return result


def _quarter_calendar_groups(
    months: list[dict[str, Any]], entries: list[dict[str, Any]],
) -> list[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
    if not months:
        return [(list(), _aggregate_calendar_entries(entries))]
    aggregated = _aggregate_calendar_entries(entries)
    groups: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    for offset in range(0, len(months), 3):
        block = months[offset:offset + 3]
        month_keys = {str(month.get("key") or "") for month in block}
        dated = [item for item in aggregated if str(item.get("date") or "")[:7] in month_keys]
        chunks = [dated[index:index + 40] for index in range(0, len(dated), 40)] or [[]]
        groups.extend((block, chunk) for chunk in chunks)
    return groups


def _expected_pages(months: list[dict[str, Any]], calendar_entries: list[dict[str, Any]]) -> tuple[int, int, int]:
    first_calendar_page = 13 + len(months)
    calendar_pages = len(_quarter_calendar_groups(months, calendar_entries))
    remedies_page = first_calendar_page + calendar_pages
    methodology_page = remedies_page + 1
    return first_calendar_page, remedies_page, methodology_page


def _contents_rows(months: list[dict[str, Any]], calendar_entries: list[dict[str, Any]]) -> list[tuple[str, str]]:
    month_count = len(months)
    first_calendar, remedies_page, methodology_page = _expected_pages(months, calendar_entries)
    last_month = 12 + month_count
    calendar_pages = remedies_page - first_calendar
    last_calendar = remedies_page - 1
    contents = [
        ("Branded cover and contents", "1-2"),
        ("Personalized natal chart", "3"),
        ("Opportunity vs. review dashboard", "4"),
        ("Major planetary transit analysis", "5-6"),
        ("Career and business", "7"),
        ("Money and finances", "8"),
        ("Love and relationships", "9"),
        ("Health and well-being", "10"),
        ("Retrograde calendar and precautions", "11"),
        ("Eclipse alerts and natal chart impact", "12"),
        ("Detailed month-by-month forecasts", f"13-{last_month}" if month_count > 1 else "13"),
        ("Peak-date transit calendar", f"{first_calendar}-{last_calendar}" if calendar_pages > 1 else str(first_calendar)),
        ("Remedies and micro-actions", str(remedies_page)),
        ("Calculation methodology", str(methodology_page)),
    ]
    return contents


def _build_cover(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str], branding: dict[str, Any]) -> None:
    meta, profile = report.get("meta") or {}, report.get("profile") or {}
    months = report.get("monthly_timeline") or []
    system = str(meta.get("system") or "western").title()
    zodiac = str(meta.get("zodiac") or ("sidereal" if system.casefold() == "vedic" else "tropical")).title()
    logo_path = brand_logo_path(branding)
    if logo_path:
        from reportlab.platypus import Image
        logo = Image(str(logo_path), width=4.4 * cm, height=1.15 * cm, kind="proportional")
        logo.hAlign = "LEFT"
        story.extend([Spacer(1, 0.55 * cm), logo, Spacer(1, 1.3 * cm)])
    else:
        story.extend([Spacer(1, 1.7 * cm), _paragraph("WHATHOROSCOPE", styles["eyebrow"]), Spacer(1, 0.8 * cm)])
    story.extend([
        _paragraph(f"PERSONAL TRANSIT REPORT  /  {system.upper()} {zodiac.upper()}", styles["eyebrow"]),
        Spacer(1, 0.18 * cm),
        _paragraph("Planetary Transit Effects", styles["cover_title"]),
        _paragraph(f"A personalized {system} reading for {profile.get('name') or 'you'}", styles["deck"]),
        Spacer(1, 0.45 * cm),
    ])
    details = [
        [_paragraph("FORECAST PERIOD", styles["label"]), _paragraph("BIRTH DATE", styles["label"]), _paragraph("BIRTH LOCATION", styles["label"])],
        [_paragraph(_format_month_range(months), styles["cover_meta"]),
         _paragraph(profile.get("birth_date") or "Not supplied", styles["cover_meta"]),
         _paragraph(profile.get("place_label") or "Not supplied", styles["cover_meta"])],
    ]
    card = Table(details, colWidths=[5.2 * cm, 3.5 * cm, 6.8 * cm])
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["paper"])),
        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor(palette["line"])),
        ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(palette["primary"])),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.extend([card, Spacer(1, 0.65 * cm)])
    chart = report.get("natal_chart") or {}
    placements = []
    for label, key in (("Sun", "Sun"), ("Moon", "Moon")):
        value = (chart.get("body_by_name") or {}).get(key)
        if value:
            placements.append(f"{label}: {value.get('sign')}")
    if profile.get("lagna_sign"):
        placements.append(f"Rising: {profile['lagna_sign']}")
    if placements:
        placement_table = Table([[_paragraph("  |  ".join(placements), styles["body"])]], colWidths=[CONTENT_WIDTH])
        placement_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F6EDEE")),
            ("LINEBEFORE", (0, 0), (0, -1), 2, colors.HexColor(palette["primary"])),
            ("LEFTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(placement_table)
    story.extend([Spacer(1, 1.0 * cm), _paragraph("INSIDE THIS REPORT", styles["eyebrow"])])
    story.append(_paragraph(
        "A chart-based timeline, the strongest periods to review, monthly forecasts, verified peak dates where available, and practical actions for planning.",
        styles["body"],
    ))
    story.extend([Spacer(1, 1.1 * cm)])
    story.append(_paragraph(
        "Astrology is presented as a reflective tradition. This report does not promise outcomes or replace professional advice.",
        styles["small"],
    ))


def _build_contents(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    months = report.get("monthly_timeline") or []
    calendar = report.get("exact_peak_calendar") or []
    story.extend(_section_heading(styles, "Your report", "Contents", f"{_format_month_range(months)}  |  Use these page numbers to move through the forecast."))
    rows: list[list[Any]] = [[_paragraph("SECTION", styles["label"]), _paragraph("PAGES", styles["label"])]]
    for title, pages in _contents_rows(months, calendar):
        rows.append([_paragraph(title, styles["body_tight"]), _paragraph(pages, styles["body_tight"])])
    table = Table(rows, colWidths=[13.2 * cm, 2.2 * cm], hAlign="LEFT")
    table.setStyle(_table_style(palette, compact=True))
    table.setStyle(TableStyle([("ALIGN", (1, 0), (1, -1), "RIGHT")]))
    story.append(table)
    story.extend([Spacer(1, 0.35 * cm), _paragraph("How to use the report", styles["section"])])
    story.append(_paragraph(
        "Begin with the natal chart and dashboard, then read the month pages in order. The transit calendar separates ephemeris-verified exact contacts from sampled or sign-based windows. Scores summarize the prominence of calculated themes; they are not probabilities.",
        styles["body"],
    ))
    story.append(_paragraph(
        "Western timing uses tropical degree contacts. Vedic timing uses sidereal Gochar and sign-based Graha Drishti. These systems use different calculations, so read each report on its stated method.",
        styles["body"],
    ))


def _house_for_natal_longitude(natal: dict[str, Any], longitude: float) -> int | None:
    if natal.get("time_known") is False:
        return None
    house_system = re.sub(r"[\s-]+", "_", str(natal.get("house_system") or "").casefold())
    lagna_sign = natal.get("lagna_sign_index")
    if house_system == "whole_sign" and lagna_sign is not None:
        return (int(float(longitude) // 30.0) - int(lagna_sign)) % 12 + 1

    houses = sorted(
        (item for item in natal.get("houses") or [] if item.get("cusp_longitude") is not None),
        key=lambda item: int(item.get("house") or 0),
    )
    if len(houses) < 2:
        return None
    for index, house in enumerate(houses):
        start = float(house["cusp_longitude"]) % 360.0
        end = float(houses[(index + 1) % len(houses)]["cusp_longitude"]) % 360.0
        if (float(longitude) - start) % 360.0 < (end - start) % 360.0:
            return int(house["house"])
    return None


def _transit_chart_display_bodies(natal: dict[str, Any], system: str) -> list[dict[str, Any]]:
    """Display the selected Vedic node as Rahu and add its opposite point as Ketu."""
    bodies = [dict(item) for item in natal.get("bodies") or []]
    if system.casefold() != "vedic":
        return bodies

    def normalized_name(item: dict[str, Any]) -> str:
        return re.sub(r"[^a-z]", "", str(item.get("name") or "").casefold())

    node = next((item for item in bodies if normalized_name(item) == "truenode"), None)
    if node is None:
        node = next((item for item in bodies if normalized_name(item) == "meannode"), None)
    if node is None:
        return bodies

    replacements = [{**node, "name": "Rahu"}]
    longitude = node.get("longitude")
    has_ketu = any(normalized_name(item) == "ketu" for item in bodies)
    if longitude is not None and not has_ketu:
        ketu_longitude = (float(longitude) + 180.0) % 360.0
        ketu_sign_index = int(ketu_longitude // 30.0) % 12
        replacements.append({
            **node,
            "name": "Ketu",
            "longitude": ketu_longitude,
            "sign_index": ketu_sign_index,
            "sign": ZODIAC_NAMES[ketu_sign_index],
            "house": _house_for_natal_longitude(natal, ketu_longitude),
        })

    result = []
    inserted = False
    for item in bodies:
        if normalized_name(item) in {"truenode", "meannode"}:
            if not inserted:
                result.extend(replacements)
                inserted = True
            continue
        result.append(item)
    return result


def _natal_chart_visual(natal: dict[str, Any], system: str) -> Flowable:
    if system.casefold() == "vedic":
        return _VedicSouthIndianRashiChart(natal, size=7.7 * cm)
    return _NatalChartWheel(
        natal, size=7.7 * cm, planet_labels=True, planet_glyphs=True,
        planet_glyph_size=7.4, planet_glyph_leaders=True,
        planet_label_color="#315A70", outer_ring_color="#315A70",
    )


def _build_natal_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    profile = report.get("profile") or {}
    natal = report.get("natal_chart") or {}
    meta = report.get("meta") or {}
    system = str(meta.get("system") or "western").title()
    display_bodies = _transit_chart_display_bodies(natal, system)
    story.extend(_section_heading(styles, "Section 01", "Personalized natal chart", f"Birth chart reference used to relate the transit dates to your natal placements ({system} {str(meta.get('zodiac') or '').title()})."))
    body_rows = [[_paragraph("BODY", styles["label"]), _paragraph("SIGN AND DEGREE", styles["label"]), _paragraph("HOUSE", styles["label"]), _paragraph("MOTION", styles["label"])]]
    for body in display_bodies:
        name = str(body.get("name") or "")
        sign = str(body.get("sign") or "")
        degree = str(body.get("degree_text") or "")
        house = body.get("house")
        retrograde = body.get("retrograde")
        if retrograde is None:
            retrograde = body.get("retro")
        if retrograde is None:
            try:
                retrograde = float(body.get("speed_lon", body.get("speed")) or 0.0) < 0.0
            except (TypeError, ValueError, OverflowError):
                retrograde = False
        body_rows.append([
            _paragraph_with_glyph(name, planet_glyph(name), styles["body_tight"]),
            _paragraph_with_glyph(
                f"{degree} {sign}".strip(),
                chr(ZODIAC_CODEPOINTS[sign.title()]) if sign.title() in ZODIAC_CODEPOINTS else "",
                styles["body_tight"],
            ),
            _paragraph(str(house) if house is not None else "Not used", styles["body_tight"]),
            _paragraph("Retrograde" if retrograde else "Direct", styles["body_tight"]),
        ])
    planet_table = Table(body_rows, colWidths=[1.9 * cm, 3.0 * cm, 1.5 * cm, 2.0 * cm], repeatRows=1)
    planet_table.setStyle(_table_style(palette, compact=True))
    chart_visual = _natal_chart_visual(natal, system)
    if system.casefold() != "vedic":
        chart_visual.planet_label_color = palette["primary"]
        chart_visual.outer_ring_color = palette["primary"]
    chart_layout = Table([[chart_visual, planet_table]], colWidths=[8.3 * cm, 9.4 * cm], hAlign="LEFT")
    chart_layout.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(chart_layout)
    if profile.get("place_label"):
        story.append(_paragraph(f"Birth location: {profile['place_label']}  |  Time zone: {meta.get('timezone')}", styles["small"]))
    if profile.get("birth_time_known") is False:
        caveat = "Birth time was not supplied. Angles and houses are omitted, and the Moon may be omitted if its position is time-sensitive."
    else:
        caveat = profile.get("birth_time_note") or "Natal positions are calculated for the birth details supplied."
    story.extend([Spacer(1, 0.2 * cm), _paragraph(caveat, styles["small"])])
    houses = natal.get("houses") or []
    if houses:
        story.extend([Spacer(1, 0.15 * cm), _paragraph("House themes and natal occupants", styles["subsection"])])
        house_data = [[_paragraph("HOUSE", styles["label"]), _paragraph("SIGN", styles["label"]), _paragraph("THEME", styles["label"]), _paragraph("NATAL PLANETS", styles["label"])]]
        for house in houses[:12]:
            natal_planets = list(house.get("natal_planets") or [])
            if system.casefold() == "vedic":
                natal_planets = [
                    "Rahu" if str(name).casefold() in {"truenode", "meannode", "northnode"}
                    else "Ketu" if str(name).casefold() == "southnode"
                    else str(name)
                    for name in natal_planets
                ]
                house_number = int(house.get("house") or 0)
                ketu = next((item for item in display_bodies if item.get("name") == "Ketu"), None)
                if ketu and ketu.get("house") == house_number and "Ketu" not in natal_planets:
                    natal_planets.append("Ketu")
            house_data.append([
                _paragraph(str(house.get("house")), styles["tiny"]),
                _paragraph_with_glyph(
                    house.get("sign"),
                    chr(ZODIAC_CODEPOINTS[str(house.get("sign") or "").title()])
                    if str(house.get("sign") or "").title() in ZODIAC_CODEPOINTS else "",
                    styles["tiny"],
                ),
                _paragraph(house.get("theme"), styles["tiny"]),
                _paragraph(", ".join(natal_planets) or "-", styles["tiny"]),
            ])
        house_table = Table(house_data, colWidths=[1.3 * cm, 2.8 * cm, 6.6 * cm, 6.0 * cm], repeatRows=1)
        house_table.setStyle(_table_style(palette, compact=True))
        story.append(house_table)


def _build_dashboard_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    dashboard = report.get("annual_dashboard") or {}
    months = report.get("monthly_timeline") or []
    story.extend(_section_heading(styles, "Section 02", "Opportunity vs. review dashboard", f"Monthly event prominence across {_format_month_range(months)}. The chart compares supportive emphasis with periods that may call for review."))
    story.append(_ExposureChart(dashboard.get("rows") or [], CONTENT_WIDTH, styles))
    story.extend([Spacer(1, 0.15 * cm), _paragraph(dashboard.get("scale") or "Editorial index, not a probability.", styles["small"])])
    partial_months = [item for item in months if item.get("partial_period")]
    if partial_months:
        coverage = "; ".join(
            f"{item.get('label')}: {item.get('coverage_from')} to {item.get('coverage_to')}"
            for item in partial_months
        )
        story.append(_paragraph(
            "Partial-month coverage: " + coverage + ". Dashboard scores include only the dates inside the selected forecast window.",
            styles["small"],
        ))
    story.extend([_paragraph("Period overview", styles["section"]), _paragraph(report.get("overview") or "", styles["body_tight"])])
    ranked_opportunity = sorted(months, key=lambda item: (-int(item.get("opportunity_index") or 0), item["key"]))[:3]
    ranked_review = sorted(months, key=lambda item: (-int(item.get("review_index") or 0), item["key"]))[:3]
    highlights = [
        [_paragraph("HIGHER SUPPORTIVE EMPHASIS", styles["label"]), _paragraph("HIGHER REVIEW EMPHASIS", styles["label"])],
        [_paragraph("; ".join(f"{item['label']} ({item['opportunity_index']}/10)" for item in ranked_opportunity) or "No standout months under this method.", styles["body_tight"]),
         _paragraph("; ".join(f"{item['label']} ({item['review_index']}/10)" for item in ranked_review) or "No standout months under this method.", styles["body_tight"])],
    ]
    table = Table(highlights, colWidths=[CONTENT_WIDTH / 2, CONTENT_WIDTH / 2])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EFF7F4")),
        ("BACKGROUND", (1, 0), (1, -1), colors.HexColor("#FBF3EA")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(palette["line"])),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor(palette["line"])),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([table, Spacer(1, 0.2 * cm), _paragraph("How to read the indexes", styles["section"])])
    story.append(_paragraph(
        "A higher supportive score means more qualifying supportive contacts were counted in that month. A higher review score means more qualifying adjustment-oriented contacts were counted. The two scores can rise together. They describe the report's event mix, not how likely success, conflict, illness, or loss may be.",
        styles["body"],
    ))


def _build_major_pages(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    meta = report.get("meta") or {}
    system = str(meta.get("system") or "western")
    title = "Major planetary transit analysis"
    deck = "The most prominent longer-cycle contacts in the calculated timeline, ordered by event strength."
    if system == "vedic":
        deck += " Vedic contacts use sign-based Gochar and Graha Drishti, not degree-exact aspects."
    else:
        deck += " Contact times are shown as exact only when numerically verified."
    items = report.get("major_transits") or []
    for page_index in range(2):
        if page_index:
            story.append(PageBreak())
        story.extend(_section_heading(styles, "Section 03" if page_index == 0 else "Section 03 / continued", title if page_index == 0 else "Major transit analysis: continued", deck if page_index == 0 else "Additional high-salience windows from the selected planetary set."))
        subset = items[page_index * 5:(page_index + 1) * 5]
        if not subset:
            story.append(_paragraph("No major-planet contacts met the selected scan settings for this part of the timeline.", styles["body"]))
        for event in subset:
            story.extend([_event_card(event, styles, palette), Spacer(1, 0.12 * cm)])
        if page_index == 0:
            story.extend([Spacer(1, 0.1 * cm), _paragraph("Interpretation key", styles["subsection"])])
            story.append(_paragraph(
                "Longer-cycle contacts can remain active for multiple days or months. Read the date span alongside the peak-time evidence. A period describes an astrological window; it does not say that a specific external event must occur.",
                styles["small"],
            ))


def _build_area_page(story: list[Any], key: str, number: int, report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    area = (report.get("life_areas") or {}).get(key) or {}
    title = str(area.get("title") or key.replace("_", " ").title())
    story.extend(_section_heading(styles, f"Section {number:02d}", title, "A practical reading of the selected transit evidence for this area of life."))
    story.append(_paragraph(area.get("narrative") or "No area-specific interpretation was generated for this period.", styles["body"]))
    contacts = area.get("evidence_contacts") or []
    story.extend([Spacer(1, 0.15 * cm), _paragraph("Calculated windows informing this section", styles["section"])])
    if contacts:
        evidence_rows = [[_paragraph("CONTACT", styles["label"]), _paragraph("DATES", styles["label"])]]
        selected_ids = set(area.get("selected_event_ids") or [])
        selected = [event for event in report.get("events") or [] if event.get("id") in selected_ids]
        for event in selected[:4]:
            dates = str(event.get("start_date") or "")
            if event.get("end_date") and event["end_date"] != dates:
                dates += " to " + str(event["end_date"])
            evidence_rows.append([_paragraph(event.get("contact"), styles["body_tight"]), _paragraph(dates, styles["body_tight"])])
        evidence_table = Table(evidence_rows, colWidths=[11.4 * cm, 5.0 * cm], repeatRows=1)
        evidence_table.setStyle(_table_style(palette, compact=True))
        story.append(evidence_table)
    else:
        story.append(_paragraph("No close window matched the area filters for the selected calculation settings.", styles["small"]))
    story.extend([Spacer(1, 0.25 * cm), _paragraph("Try this", styles["section"])])
    action = area.get("micro_action") or "Choose one small step that fits your current priorities and review it later."
    action_table = Table([[_paragraph(action, styles["body"])]], colWidths=[CONTENT_WIDTH])
    action_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F7EEEE")),
        ("LINEBEFORE", (0, 0), (0, -1), 2.4, colors.HexColor(palette["primary"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(action_table)
    if key == "health_wellbeing":
        story.extend([Spacer(1, 0.25 * cm), _paragraph("Well-being note", styles["label"]), _paragraph("This section is reflective only. It does not diagnose, forecast, or recommend treatment for a health condition.", styles["small"])])
    if key == "money_finances":
        story.extend([Spacer(1, 0.25 * cm), _paragraph("Financial note", styles["label"]), _paragraph("Use qualified financial, tax, and legal guidance for decisions that require it. This report does not provide investment advice.", styles["small"])])


def _build_retrograde_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    cycles = report.get("retrograde_calendar") or []
    story.extend(_section_heading(styles, "Section 08", "Retrograde calendar and precautions", "Station dates are calculated from planetary speed changes. The calendar shows full cycles that overlap the forecast period."))
    rows = [[_paragraph("PLANET", styles["label"]), _paragraph("STATIONS RETROGRADE", styles["label"]), _paragraph("STATIONS DIRECT", styles["label"]), _paragraph("CYCLE", styles["label"])]]
    for item in cycles:
        rows.append([
            _paragraph(item.get("planet"), styles["body_tight"]),
            _paragraph(f"{item.get('start')}\n{item.get('start_sign')}", styles["tiny"]),
            _paragraph(f"{item.get('end')}\n{item.get('end_sign')}", styles["tiny"]),
            _paragraph("Complete" if item.get("status") == "complete_cycle" else "Overlapping", styles["tiny"]),
        ])
    if len(rows) == 1:
        rows.append([_paragraph("No planetary station cycles overlapped this period.", styles["body_tight"]), "", "", ""])
    table = Table(rows, colWidths=[2.0 * cm, 5.0 * cm, 5.0 * cm, 3.2 * cm], repeatRows=1)
    table.setStyle(_table_style(palette, compact=True))
    story.append(table)
    story.extend([Spacer(1, 0.25 * cm), _paragraph("Precautions", styles["section"])])
    for text in (
        "Use station periods as prompts to check details, confirm schedules, and revisit unfinished work.",
        "A retrograde station does not by itself mean a plan will fail. The chart context and practical circumstances matter.",
        "Keep routine backups, written agreements, and sensible review steps throughout the year; these are useful regardless of astrology.",
    ):
        story.append(_paragraph("- " + text, styles["body_tight"]))
    story.append(_paragraph("Retrograde status is based on apparent geocentric longitude speed. The sign shown uses the selected zodiac system.", styles["small"]))


def _build_eclipse_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    alerts = report.get("eclipse_alerts") or []
    story.extend(_section_heading(styles, "Section 09", "Eclipse alerts and natal chart impact", "Global maximum times are converted to the birth-location time zone. Natal contacts are listed only when the calculated major aspect falls within 3 degrees."))
    if not alerts:
        story.append(_paragraph("No eclipse maxima were calculated inside the selected report window.", styles["body"]))
    for item in alerts:
        contacts = item.get("natal_contacts_within_3_degrees") or []
        contact_text = "; ".join(
            f"{contact['aspect']} natal {contact['natal_point']} ({contact['orb_deg']} deg orb)"
            for contact in contacts
        ) or "No major natal contact within 3 degrees"
        rows = [
            [_paragraph(item.get("title"), styles["card_title"])],
            [_paragraph(f"Global maximum: {item.get('global_max_local')}  |  {item.get('sign')} {item.get('degree_in_sign')} deg", styles["label"])],
            [_paragraph("Natal chart check: " + contact_text, styles["body_tight"])],
            [_paragraph(item.get("interpretation"), styles["small"])],
        ]
        card = Table(rows, colWidths=[CONTENT_WIDTH])
        card.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["paper"])),
            ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor(palette["line"])),
            ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(palette["primary"])),
            ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.extend([card, Spacer(1, 0.16 * cm)])
    note = Table([[_paragraph("Eclipse dates are global astronomical markers. This report does not calculate local visibility, predict disaster, or treat an eclipse as a medical or personal-risk alert.", styles["small"])]], colWidths=[CONTENT_WIDTH])
    note.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FBF3EA")),
        ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor(palette["line"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([Spacer(1, 0.15 * cm), note])


def _build_month_page(story: list[Any], month: dict[str, Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str], index: int) -> None:
    count = int(month.get("event_count") or 0)
    story.extend(_section_heading(styles, f"Month {index:02d} / {len(report.get('monthly_timeline') or [])}", month.get("label") or "Monthly forecast", "A focused view of the chart contacts and sign-based windows active during this month."))
    scoreline = f"Supportive emphasis: {month.get('opportunity_index', 0)}/10  |  Review emphasis: {month.get('review_index', 0)}/10  |  Calculated windows: {count}"
    if month.get("partial_period"):
        try:
            coverage_start = datetime.strptime(str(month.get("coverage_from")), "%Y-%m-%d").strftime("%d %b")
            coverage_end = datetime.strptime(str(month.get("coverage_to")), "%Y-%m-%d").strftime("%d %b")
            scoreline += f"  |  Partial-period coverage: {coverage_start} to {coverage_end}"
        except (TypeError, ValueError):
            pass
    summary_table = Table([[_paragraph(scoreline, styles["body_tight"])]], colWidths=[CONTENT_WIDTH])
    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["pale_blue"])),
        ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor(palette["line"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.extend([summary_table, Spacer(1, 0.15 * cm), _paragraph(month.get("narrative") or "", styles["body"])])
    chosen = set(month.get("selected_event_ids") or [])
    month_start = str(month.get("key") or "") + "-01"
    month_end = str(month.get("key") or "") + "-31"
    if chosen:
        event_list = [event for event in report.get("events") or [] if event.get("id") in chosen]
    else:
        event_list = [event for event in report.get("events") or []
                      if event.get("start_date", "") <= month_end and event.get("end_date", "") >= month_start]
    event_list.sort(key=lambda item: (-abs(float(item.get("score") or 0.0)), item.get("start_date", "")))
    story.extend([_paragraph("Peak windows to keep in view", styles["section"])])
    if not event_list:
        story.append(_paragraph("No reportable contact matched the selected bodies, targets, and orb for this month.", styles["body_tight"]))
    else:
        for event in event_list[:3]:
            story.extend([_event_card(event, styles, palette), Spacer(1, 0.1 * cm)])
    story.extend([Spacer(1, 0.1 * cm), _paragraph("Practical focus", styles["section"])])
    action = report.get("remedies") or []
    action_text = action[(index - 1) % len(action)]["action"] if action else "Choose one small, reviewable action that fits your current priorities."
    story.append(_paragraph(action_text, styles["body_tight"]))
    story.append(_paragraph("Treat this forecast as a prompt for reflection. Keep decisions grounded in current facts and circumstances.", styles["small"]))


def _build_calendar_pages(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    entries = report.get("exact_peak_calendar") or []
    months = report.get("monthly_timeline") or []
    page_groups = _quarter_calendar_groups(months, entries)
    for page_index, (quarter_months, chunk) in enumerate(page_groups):
        story.append(PageBreak())
        heading_title = "Exact peak-date transit calendar" if str((report.get("meta") or {}).get("system")) == "western" else "Peak-date and sign-window calendar"
        deck = "Only verified crossings are marked exact. Sampled orb windows remain clearly qualified."
        if str((report.get("meta") or {}).get("system")) == "vedic":
            deck = "Ingress clock times are shown only after numerical refinement. Gochar and Graha Drishti windows remain sign-based."
        if quarter_months:
            deck = " / ".join(str(item.get("label") or "") for item in quarter_months) + "  |  " + deck
        story.extend(_section_heading(styles, f"Section 10 / Calendar page {page_index + 1}", heading_title, deck))
        if quarter_months:
            quarter_rows: list[list[Any]] = [[_paragraph("MONTH", styles["label"]), _paragraph("FOCUS", styles["label"]), _paragraph("INDEX", styles["label"])]]
            for month in quarter_months:
                focus = "; ".join((month.get("highlights") or [])[:2]) or "No standout major contact under this method."
                quarter_rows.append([
                    _paragraph(month.get("label"), styles["tiny"]),
                    _paragraph(focus, styles["tiny"]),
                    _paragraph(f"{month.get('opportunity_index', 0)} / {month.get('review_index', 0)}", styles["tiny"]),
                ])
            quarter_table = Table(quarter_rows, colWidths=[3.1 * cm, 11.1 * cm, 2.2 * cm], repeatRows=1)
            quarter_table.setStyle(_table_style(palette, compact=True))
            story.extend([quarter_table, Spacer(1, 0.14 * cm)])
        rows: list[list[Any]] = [[_paragraph("DATE / TIME", styles["label"]), _paragraph("TRANSIT CONTACT", styles["label"]), _paragraph("TIMING BASIS", styles["label"])]]
        for item in chunk:
            rows.append([
                _paragraph(item.get("date"), styles["tiny"]),
                _paragraph(item.get("contact"), styles["tiny"]),
                _paragraph(item.get("status"), styles["tiny"]),
            ])
        if len(rows) == 1:
            rows.append([_paragraph("No exact or sign-change date is listed for this slice.", styles["body_tight"]), "", ""])
        table = Table(rows, colWidths=[3.6 * cm, 7.5 * cm, 5.3 * cm], repeatRows=1)
        table.setStyle(_table_style(palette, compact=True))
        story.append(table)


def _build_remedies_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    actions = report.get("remedies") or []
    story.extend(_section_heading(styles, "Section 11", "Remedies and micro-actions", "Low-cost practices to turn a symbolic forecast into clear, reversible next steps."))
    story.append(_paragraph(
        "These suggestions are practical prompts, not rituals that guarantee results. Choose what fits your situation and leave out anything that does not.",
        styles["body"],
    ))
    rows: list[list[Any]] = [[_paragraph("AREA", styles["label"]), _paragraph("MICRO-ACTION", styles["label"])]]
    for item in actions:
        rows.append([_paragraph(item.get("area"), styles["body_tight"]), _paragraph(item.get("action"), styles["body_tight"])])
    table = Table(rows, colWidths=[4.0 * cm, 12.4 * cm], repeatRows=1)
    table.setStyle(_table_style(palette, compact=False))
    story.append(table)
    story.extend([Spacer(1, 0.25 * cm), _paragraph("Weekly reset", styles["section"])])
    story.append(_paragraph("At the end of each week, note what changed, what is still uncertain, and one next step you can control. Review the note before making a larger commitment.", styles["body"]))


def _build_methodology_page(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    method = report.get("methodology") or {}
    settings = report.get("settings") or {}
    if str(method.get("system") or "").casefold() == "vedic":
        aspect_settings = "Full sign-based Graha Drishti; no orb"
        default_targets = "Seven classical natal grahas"
    else:
        aspect_settings = (
            f"{', '.join(settings.get('aspect_types') or []) or 'Selected aspects'} / {settings.get('orb_deg')} deg"
            if settings.get("orb_deg") is not None else "Sign-based method"
        )
        default_targets = "Configured chart planets and available angles"
    story.extend(_section_heading(styles, "Section 12", "Calculation methodology", "Calculation settings and interpretation limits for this report."))
    rows = [
        (_paragraph("Zodiac and system", styles["body_tight"]), _paragraph(f"{method.get('system')} / {method.get('zodiac')}", styles["body_tight"])),
        (_paragraph("Ephemeris backend", styles["body_tight"]), _paragraph(method.get("ephemeris_backend"), styles["body_tight"])),
        (_paragraph("House system", styles["body_tight"]), _paragraph(method.get("house_system") or "Not supplied", styles["body_tight"])),
        (_paragraph("Ayanamsha", styles["body_tight"]), _paragraph(method.get("ayanamsha") or "Not applicable", styles["body_tight"])),
        (_paragraph("Time zone", styles["body_tight"]), _paragraph(method.get("timezone"), styles["body_tight"])),
        (_paragraph("Sampling cadence", styles["body_tight"]), _paragraph(settings.get("sampling"), styles["body_tight"])),
        (_paragraph("Transiting bodies", styles["body_tight"]), _paragraph(", ".join(settings.get("transit_bodies") or []), styles["body_tight"])),
        (_paragraph("Natal targets", styles["body_tight"]), _paragraph(", ".join(settings.get("natal_targets") or []) or default_targets, styles["body_tight"])),
        (_paragraph("Aspect and orb settings", styles["body_tight"]), _paragraph(aspect_settings, styles["body_tight"])),
    ]
    table = Table([[left, right] for left, right in rows], colWidths=[4.2 * cm, 12.2 * cm])
    table.setStyle(TableStyle([
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor(palette["paper"]), colors.white]),
        ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor(palette["line"])),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor(palette["line"])),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
    story.extend([Spacer(1, 0.15 * cm), _paragraph("Method", styles["section"]), _paragraph(method.get("calculation") or "", styles["body_tight"])])
    story.extend([_paragraph("Dashboard scoring", styles["subsection"]), _paragraph(method.get("dashboard_method") or "", styles["small"])])
    story.extend([Spacer(1, 0.1 * cm), _paragraph("Interpretation limits", styles["section"])])
    for limit in method.get("limitations") or []:
        story.append(_paragraph("- " + limit, styles["small"]))
    if report.get("warnings"):
        story.extend([Spacer(1, 0.1 * cm), _paragraph("Calculation notes", styles["label"])])
        for warning in report["warnings"]:
            story.append(_paragraph(warning, styles["small"]))


def render_transit_report_pdf(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    branding: dict[str, Any] | None = None,
) -> None:
    """Render the full report structure from calculated, system-specific report data."""
    register_reportlab_fonts()
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    verify_symbol_fonts()
    for symbol_name, symbol_path in SYMBOL_FONT_FILES.items():
        if symbol_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(symbol_name, str(symbol_path)))
    branding = branding or {}
    palette = report_palette(_safe_primary(branding.get("primary_hex")))
    styles = _styles(palette)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    prepared_date = datetime.now().strftime("%d %B %Y")
    meta = report.get("meta") or {}
    system = str(meta.get("system") or "western").title()
    window = report.get("window") or {}
    doc = SimpleDocTemplate(
        str(output), pagesize=A4, rightMargin=1.6 * cm, leftMargin=1.6 * cm,
        topMargin=1.55 * cm, bottomMargin=1.55 * cm,
        title=f"{system} Planetary Transit Effects Report",
        author="WhatHoroscope", subject="Personalized planetary transit forecast",
    )
    story: list[Any] = []
    months = report.get("monthly_timeline") or []
    _build_cover(story, report, styles, palette, branding)
    story.append(PageBreak())
    _build_contents(story, report, styles, palette)
    story.append(PageBreak())
    _build_natal_page(story, report, styles, palette)
    story.append(PageBreak())
    _build_dashboard_page(story, report, styles, palette)
    story.append(PageBreak())
    _build_major_pages(story, report, styles, palette)
    story.append(PageBreak())
    for key, section_number in (
        ("career_business", 4), ("money_finances", 5),
        ("love_relationships", 6), ("health_wellbeing", 7),
    ):
        _build_area_page(story, key, section_number, report, styles, palette)
        story.append(PageBreak())
    _build_retrograde_page(story, report, styles, palette)
    story.append(PageBreak())
    _build_eclipse_page(story, report, styles, palette)
    for index, month in enumerate(months, start=1):
        story.append(PageBreak())
        _build_month_page(story, month, report, styles, palette, index)
    _build_calendar_pages(story, report, styles, palette)
    story.append(PageBreak())
    _build_remedies_page(story, report, styles, palette)
    story.append(PageBreak())
    _build_methodology_page(story, report, styles, palette)
    callback = _on_page(branding, palette, prepared_date)
    doc.build(story, onFirstPage=callback, onLaterPages=callback)
