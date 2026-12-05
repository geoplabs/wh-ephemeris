"""ReportLab renderer for the queued monthly forecast report."""

from __future__ import annotations

import html
import calendar
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    LongTable,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import simpleSplit

from .reportlab_branding import (
    draw_brand_logo,
    draw_report_footer,
    register_reportlab_fonts,
    report_palette,
)


PAGE_MARGIN = 1.6 * cm
REPORT_LABEL = "MONTHLY HOROSCOPE  /  PERSONALIZED REPORT"


def _safe_primary_hex(branding: dict[str, Any] | None) -> str:
    value = (branding or {}).get("primary_hex")
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip().upper()
    return "#C53030"


def _birth_time(chart_input: dict[str, Any]) -> str:
    if chart_input.get("time_known") is False:
        return "Birth time unknown"
    raw_time = str(chart_input.get("time") or "").strip()
    if not raw_time:
        return "Birth time not provided"
    try:
        birth_date = datetime.strptime(str(chart_input.get("date")), "%Y-%m-%d").date()
        parsed = datetime.fromisoformat(f"{birth_date.isoformat()}T{raw_time}")
        zone_name = str((chart_input.get("place") or {}).get("tz") or "").strip()
        if zone_name:
            parsed = parsed.replace(tzinfo=ZoneInfo(zone_name))
            return parsed.strftime("%H:%M:%S %Z")
        return parsed.strftime("%H:%M:%S")
    except (ValueError, TypeError, KeyError):
        return raw_time


def _cover_profile(
    chart_input: dict[str, Any],
    options: dict[str, Any],
    data: dict[str, Any],
    name: str | None,
    place_label: str | None,
) -> dict[str, Any]:
    chart_options = chart_input.get("options") or {}
    system = str(chart_input.get("system") or "western").strip().lower()
    zodiac = (
        chart_input.get("zodiac")
        or chart_options.get("zodiac")
        or ("sidereal" if system == "vedic" else "tropical")
    )
    house_system = chart_input.get("house_system") or chart_options.get("house_system")
    if not house_system:
        house_system = "whole_sign"
    ayanamsha = chart_options.get("ayanamsha") or chart_options.get("ayanamsa")
    convention = [f"{system.title()} Astrology", f"{str(zodiac).replace('_', ' ').title()} Zodiac"]
    if ayanamsha:
        convention.append(f"{str(ayanamsha).replace('_', ' ').title()} Ayanamsha")
    if house_system:
        convention.append(f"{str(house_system).replace('_', ' ').replace('-', ' ').title()} Houses")

    place = chart_input.get("place") or {}
    birthplace = (
        place_label
        or options.get("place_label")
        or place.get("query")
        or "Birthplace not provided"
    )
    if birthplace == "Birthplace not provided" and place.get("lat") is not None and place.get("lon") is not None:
        birthplace = f"{place['lat']}, {place['lon']}"

    birth_date = "Birth date not provided"
    if chart_input.get("date"):
        try:
            birth_date = datetime.strptime(str(chart_input["date"]), "%Y-%m-%d").strftime("%d %B %Y")
        except ValueError:
            birth_date = str(chart_input["date"])

    raw_name = name or options.get("profile_name") or options.get("name")
    customer_name = " ".join(str(raw_name or "").split())
    if customer_name.casefold() in {"qa", "test", "testing", "sample", "demo", "personalized report", "your name"}:
        customer_name = ""
    raw_month = data.get("month_label") or options.get("month")
    if isinstance(raw_month, int) or str(raw_month or "").isdigit():
        try:
            month_label = calendar.month_name[int(raw_month)] or "Monthly"
        except (IndexError, ValueError):
            month_label = "Monthly"
    else:
        month_label = str(raw_month or "Monthly").strip().title()

    return {
        "name": customer_name,
        "birth_date": birth_date,
        "birth_time": _birth_time(chart_input),
        "birthplace": str(birthplace),
        "timezone": str(place.get("tz") or ""),
        "place": {
            "lat": place.get("lat"),
            "lon": place.get("lon"),
        },
        "coordinates": (
            f"{place['lat']}, {place['lon']}"
            if place.get("lat") is not None and place.get("lon") is not None
            else ""
        ),
        "convention": " · ".join(convention),
        "month_label": month_label,
        "year": data.get("year") or options.get("year"),
        "prepared_date": str(data.get("generated_at") or ""),
    }


def _wrapped(
    pdf: Any,
    value: str,
    x: float,
    y: float,
    width: float,
    font: str,
    size: float,
    leading: float,
    color: colors.Color,
) -> float:
    pdf.setFont(font, size)
    pdf.setFillColor(color)
    for line in simpleSplit(value, font, size, width):
        pdf.drawString(x, y, line)
        y -= leading
    return y


class _MonthlyCover(Flowable):
    def __init__(self, profile: dict[str, Any], branding: dict[str, Any], palette: dict[str, str]):
        super().__init__()
        self.profile = profile
        self.branding = branding
        self.palette = palette

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = avail_width
        self.height = avail_height
        return self.width, self.height

    def draw(self) -> None:
        pdf = self.canv
        width, height = self.width, self.height
        primary = colors.HexColor(self.palette["primary"])
        charcoal = colors.HexColor("#292929")
        body_ink = colors.HexColor("#303030")
        neutral_line = colors.HexColor("#D7D7D7")
        pdf.saveState()

        hero_bottom = height * 0.50
        # Keep the cover field white and free of decorative chart artwork.
        pdf.setFillColor(colors.white)
        pdf.rect(-PAGE_MARGIN, hero_bottom, width + 2 * PAGE_MARGIN,
                 height - hero_bottom + 1.72 * cm, fill=1, stroke=0)

        draw_brand_logo(pdf, 0.2 * cm, height - 1.7 * cm, 3.7 * cm, 1.35 * cm, self.branding)
        pdf.setFillColor(charcoal)
        pdf.setFont("Inter-Bold", 8.5)
        pdf.drawString(0.22 * cm, height - 2.25 * cm, "PERSONALIZED ASTROLOGY REPORT")

        left_x = 0.22 * cm
        month = str(self.profile.get("month_label") or "MONTHLY").strip().upper()
        year = str(self.profile.get("year") or "")
        pdf.setFillColor(charcoal)
        month_size = 37
        while month_size > 30 and stringWidth(month, "LibreBaskerville-Bold", month_size) > width * 0.48:
            month_size -= 1
        pdf.setFont("LibreBaskerville-Bold", month_size)
        pdf.drawString(left_x, height - 5.15 * cm, month)
        pdf.setFont("LibreBaskerville-Bold", 45)
        pdf.drawString(left_x, height - 7.05 * cm, year)
        pdf.setFont("Inter-Bold", 17)
        pdf.drawString(left_x, height - 8.85 * cm, "MONTHLY")
        pdf.drawString(left_x, height - 9.65 * cm, "HOROSCOPE")

        convention_parts = [part.strip() for part in str(self.profile.get("convention") or "").split("·")]
        method = " | ".join(part for part in convention_parts if part) or "ASTROLOGY METHOD NOT PROVIDED"
        method = method.upper()
        pill_y = hero_bottom - 0.48 * cm
        pill_height = 1.1 * cm
        pill_width = min(width * 0.78, max(9.1 * cm, stringWidth(method, "Inter-Bold", 8.2) + 1.0 * cm))
        pdf.setFillColor(colors.white)
        pdf.setStrokeColor(primary)
        pdf.setLineWidth(0.8)
        pdf.roundRect(0.2 * cm, pill_y, pill_width, pill_height, 7, fill=1, stroke=1)
        pdf.setFillColor(primary)
        pdf.roundRect(0.2 * cm, pill_y, 0.12 * cm, pill_height, 3, fill=1, stroke=0)
        pdf.setFillColor(primary)
        method_size = 8.2
        while method_size > 7 and stringWidth(method, "Inter-Bold", method_size) > pill_width - 0.8 * cm:
            method_size -= 0.2
        pdf.setFont("Inter-Bold", method_size)
        pdf.drawString(0.5 * cm, pill_y + 0.4 * cm, method)

        pdf.setFillColor(primary)
        pdf.setFont("Inter-Bold", 8.5)
        if self.profile.get("name"):
            pdf.drawString(0.22 * cm, hero_bottom - 1.55 * cm, "PREPARED EXCLUSIVELY FOR")
            name = self.profile["name"]
            name_size = 25
            while name_size > 15 and stringWidth(name, "LibreBaskerville-Bold", name_size) > width - 0.5 * cm:
                name_size -= 1
            pdf.setFillColor(charcoal)
            pdf.setFont("LibreBaskerville-Bold", name_size)
            pdf.drawString(0.22 * cm, hero_bottom - 3.05 * cm, name)
        else:
            pdf.drawString(0.22 * cm, hero_bottom - 1.55 * cm, "YOUR MONTHLY GUIDE")
            pdf.setFillColor(charcoal)
            pdf.setFont("LibreBaskerville-Bold", 23)
            pdf.drawString(0.22 * cm, hero_bottom - 3.05 * cm, "A personal reading for the month")

        pdf.setFillColor(body_ink)
        pdf.setFont("LibreBaskerville", 12.5)
        _wrapped(
            pdf,
            "The month through your natal chart, major transits and practical choices.",
            0.22 * cm, hero_bottom - 4.0 * cm, width - 0.5 * cm,
            "LibreBaskerville", 12.5, 16, body_ink,
        )

        divider_y = hero_bottom - 5.15 * cm
        pdf.setStrokeColor(neutral_line)
        pdf.setLineWidth(0.65)
        pdf.line(0.22 * cm, divider_y, width - 0.22 * cm, divider_y)
        pdf.setFillColor(primary)
        pdf.setFont("Inter-Bold", 8.2)
        pdf.drawString(0.22 * cm, hero_bottom - 5.72 * cm, "BIRTH REFERENCE")

        birth_parts = []
        if self.profile.get("birth_date") and "not provided" not in self.profile["birth_date"].casefold():
            birth_parts.append(self.profile["birth_date"])
        birth_time = str(self.profile.get("birth_time") or "").strip()
        if birth_time and "not provided" not in birth_time.casefold():
            birth_parts.append(birth_time)
        if self.profile.get("birthplace") and "not provided" not in self.profile["birthplace"].casefold():
            birth_parts.append(self.profile["birthplace"])
        reference_y = hero_bottom - 6.38 * cm
        if birth_parts:
            reference_y = _wrapped(
                pdf, " | ".join(birth_parts), 0.22 * cm, reference_y,
                width - 0.5 * cm, "Inter", 9.5, 13, body_ink,
            )
        location_parts = []
        try:
            place = self.profile.get("place") or {}
            latitude = float(place.get("lat"))
            longitude = float(place.get("lon"))
            location_parts.append(
                f"{abs(latitude):.6f}° {'N' if latitude >= 0 else 'S'}, "
                f"{abs(longitude):.6f}° {'E' if longitude >= 0 else 'W'}"
            )
        except (TypeError, ValueError):
            pass
        if self.profile.get("timezone"):
            location_parts.append(self.profile["timezone"])
        if location_parts:
            _wrapped(
                pdf, " | ".join(location_parts), 0.22 * cm, reference_y - 0.12 * cm,
                width - 0.5 * cm, "Inter", 9.5, 13, body_ink,
            )

        guide_y = 3.4 * cm
        pdf.setFillColor(primary)
        pdf.setFont("Inter-Bold", 8.2)
        pdf.drawString(0.22 * cm, guide_y + 1.05 * cm, "YOUR MONTHLY GUIDE")
        guide = (
            "A personalized reading of your natal chart and this month's selected transits. "
            "Astrological timing is symbolic and is not a guarantee of events."
        )
        _wrapped(pdf, guide, 0.22 * cm, guide_y + 0.45 * cm, width - 0.5 * cm, "Inter", 9.5, 13, body_ink)
        pdf.restoreState()


def _styles(primary_hex: str) -> dict[str, ParagraphStyle]:
    primary = colors.HexColor(primary_hex)
    navy = colors.HexColor("#172A43")
    muted = colors.HexColor("#5D6B79")
    ink = colors.HexColor("#263443")
    return {
        "eyebrow": ParagraphStyle("monthlyEyebrow", fontName="Inter-Bold", fontSize=7.5, leading=9, textColor=primary, spaceAfter=3),
        "title": ParagraphStyle("monthlyTitle", fontName="LibreBaskerville-Bold", fontSize=23, leading=27, textColor=navy, spaceAfter=5),
        "deck": ParagraphStyle("monthlyDeck", fontName="Inter", fontSize=9, leading=12, textColor=muted, spaceAfter=12),
        "section": ParagraphStyle("monthlySection", fontName="Inter-Bold", fontSize=12, leading=15, textColor=primary, spaceBefore=3, spaceAfter=8),
        "card_title": ParagraphStyle("monthlyCardTitle", fontName="Inter-Bold", fontSize=9, leading=12, textColor=navy, spaceAfter=3),
        "body": ParagraphStyle("monthlyBody", fontName="Inter", fontSize=8.4, leading=11, textColor=ink),
        "small": ParagraphStyle("monthlySmall", fontName="Inter", fontSize=7.4, leading=9.2, textColor=muted),
        "table_header": ParagraphStyle("monthlyTableHeader", fontName="Inter-Bold", fontSize=7.2, leading=8.5, textColor=colors.white),
        "event_contact": ParagraphStyle("monthlyEventContact", fontName="Inter-Bold", fontSize=7.2, leading=9, textColor=navy),
        "event_note": ParagraphStyle("monthlyEventNote", fontName="Inter", fontSize=7.1, leading=8.8, textColor=ink),
    }


def _highlight_card(item: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], primary_hex: str) -> Table:
    title = f"{item.get('date', '')}  ·  {item.get('headline', '')}".strip(" ·")
    card = Table(
        [[Paragraph(html.escape(title), styles["card_title"])],
         [Paragraph(html.escape(str(item.get("summary") or "")), styles["body"])]],
        colWidths=[width],
        hAlign="LEFT",
    )
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8F7F4")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#D8DDE0")),
        ("LINEBEFORE", (0, 0), (0, -1), 2, colors.HexColor(primary_hex)),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, 0), 7),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
        ("TOPPADDING", (0, 1), (-1, 1), 1),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
    ]))
    return card


def _event_table(
    events: list[dict[str, Any]],
    width: float,
    styles: dict[str, ParagraphStyle],
) -> LongTable:
    """Render every calculated event returned by the monthly forecast API."""
    date_width = 1.85 * cm
    contact_width = 4.25 * cm
    orb_width = 1.45 * cm
    score_width = 1.35 * cm
    note_width = width - date_width - contact_width - orb_width - score_width
    rows: list[list[Any]] = [[
        Paragraph("Date", styles["table_header"]),
        Paragraph("Calculated contact", styles["table_header"]),
        Paragraph("Orb", styles["table_header"]),
        Paragraph("Score", styles["table_header"]),
        Paragraph("Forecast note", styles["table_header"]),
    ]]

    for event in sorted(
        events,
        key=lambda item: (
            str(item.get("date") or ""),
            -float(item.get("score") or 0),
            str(item.get("transit_body") or ""),
        ),
    ):
        date_text = html.escape(str(event.get("date") or "Date not supplied"))
        transit = html.escape(str(event.get("transit_body") or "Transit"))
        aspect = html.escape(str(event.get("aspect") or "contact"))
        natal = html.escape(str(event.get("natal_body") or "natal point"))
        signs = ""
        if event.get("transit_sign") or event.get("natal_sign"):
            signs = (
                "<br/><font name='Inter' size='6.5' color='#5D6B79'>"
                f"{html.escape(str(event.get('transit_sign') or ''))} to "
                f"{html.escape(str(event.get('natal_sign') or ''))}</font>"
            )
        contact = f"{transit} {aspect} natal {natal}{signs}"
        orb_value = event.get("orb")
        try:
            orb_text = f"{float(orb_value):.2f}°" if orb_value is not None else "Not supplied"
        except (TypeError, ValueError):
            orb_text = html.escape(str(orb_value))
        score_value = event.get("score")
        try:
            score_text = f"{float(score_value):.2f}" if score_value is not None else "Not supplied"
        except (TypeError, ValueError):
            score_text = html.escape(str(score_value))
        note = html.escape(str(event.get("note") or "No forecast note was supplied."))
        rows.append([
            Paragraph(date_text, styles["small"]),
            Paragraph(contact, styles["event_contact"]),
            Paragraph(html.escape(orb_text), styles["small"]),
            Paragraph(html.escape(score_text), styles["small"]),
            Paragraph(note, styles["event_note"]),
        ])

    table = LongTable(
        rows,
        colWidths=[date_width, contact_width, orb_width, score_width, note_width],
        repeatRows=1,
        splitByRow=1,
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172A43")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8DDE0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8F7F4")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def render_monthly_forecast_pdf(
    data: dict[str, Any],
    out_path: str | Path,
    *,
    chart_input: dict[str, Any],
    options: dict[str, Any],
    name: str | None = None,
    place_label: str | None = None,
    branding: dict[str, Any] | None = None,
) -> str:
    """Render the existing monthly highlights and dates in the yearly report style."""

    register_reportlab_fonts()
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    branding_data = dict(branding or {})
    primary_hex = _safe_primary_hex(branding_data)
    branding_data["primary_hex"] = primary_hex
    palette = report_palette(primary_hex)
    profile = _cover_profile(chart_input, options, data, name, place_label)

    page_width, page_height = A4
    frame_x = PAGE_MARGIN
    frame_y = 1.72 * cm
    frame_width = page_width - 2 * PAGE_MARGIN
    frame_height = page_height - frame_y - 1.72 * cm

    def page_chrome(pdf: Any, doc: Any) -> None:
        draw_report_footer(
            pdf,
            width=page_width,
            height=page_height,
            prepared_date=profile["prepared_date"],
            page_number=doc.page,
            report_label=REPORT_LABEL,
            primary_hex=primary_hex,
        )

    cover_frame = Frame(
        frame_x, frame_y, frame_width, frame_height,
        id="monthly-cover-frame", leftPadding=0, rightPadding=0,
        topPadding=0, bottomPadding=0,
    )
    body_frame = Frame(
        frame_x, frame_y, frame_width, frame_height,
        id="monthly-body-frame", leftPadding=0, rightPadding=0,
        topPadding=0, bottomPadding=0,
    )
    doc = BaseDocTemplate(
        str(output),
        pagesize=A4,
        title=f"{profile['month_label']} {profile['year']} Personalized Monthly Horoscope",
        author="WhatHoroscope.com",
        subject=f"Monthly forecast for {profile['name']}",
        leftMargin=PAGE_MARGIN,
        rightMargin=PAGE_MARGIN,
        topMargin=1.72 * cm,
        bottomMargin=1.72 * cm,
    )
    doc.addPageTemplates([
        PageTemplate(id="monthly-cover", frames=[cover_frame], onPage=page_chrome),
        PageTemplate(id="monthly-body", frames=[body_frame], onPage=page_chrome),
    ])

    styles = _styles(primary_hex)
    story: list[Any] = [
        _MonthlyCover(profile, branding_data, palette),
        NextPageTemplate("monthly-body"),
        PageBreak(),
        Paragraph(
            f"MONTHLY FORECAST  ·  {html.escape(profile['month_label'].upper())} {profile['year']}",
            styles["eyebrow"],
        ),
        Paragraph("Your month at a glance", styles["title"]),
        Paragraph(
            "Calculated highlights and notable dates for the selected month.",
            styles["deck"],
        ),
        Paragraph("Key Highlights", styles["section"]),
    ]

    highlights = list(data.get("highlights") or [])
    card_width = frame_width
    if highlights:
        for item in highlights:
            story.extend([_highlight_card(item, card_width, styles, primary_hex), Spacer(1, 0.18 * cm)])
    else:
        story.append(Paragraph("No highlighted contacts were selected for this month.", styles["body"]))

    story.extend([
        PageBreak(),
        Paragraph(
            f"MONTHLY FORECAST  ·  {html.escape(profile['month_label'].upper())} {profile['year']}",
            styles["eyebrow"],
        ),
        Paragraph("Complete Monthly Event List", styles["title"]),
        Paragraph(
            "All calculated events returned for the selected month, with their chart contact, orb, score and forecast note.",
            styles["deck"],
        ),
    ])
    forecast_events = list(data.get("forecast_events") or [])
    if forecast_events:
        story.append(Paragraph(
            "This list includes the full event data returned by the monthly forecast. "
            "A transit may appear on multiple sampled dates while it remains active.",
            styles["small"],
        ))
        story.append(Spacer(1, 0.16 * cm))
        story.append(_event_table(forecast_events, frame_width, styles))
    else:
        story.append(Paragraph("No monthly forecast events were calculated.", styles["body"]))

    doc.build(story)
    return str(output)
