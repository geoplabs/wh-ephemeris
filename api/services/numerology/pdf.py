"""Render the fixed 36-page numerology report with the shared report styling."""

from __future__ import annotations

import calendar
import html
from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Flowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ..reportlab_branding import (
    draw_brand_logo,
    draw_report_footer,
    register_reportlab_fonts,
    report_palette,
)
from .content import LIFE_AREA_ACTIONS, profile_for


PAGE_WIDTH, PAGE_HEIGHT = A4
EXPECTED_PAGE_COUNT = 36
REPORT_LABEL = "NUMEROLOGY / PYTHAGOREAN-STYLE METHOD"
CONTENT_WIDTH = PAGE_WIDTH - 3.2 * cm
MONTHDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _safe_text(value: Any) -> str:
    text = str(value if value is not None else "")
    return html.escape(text, quote=False).replace("\n", "<br/>")


def _styles(palette: dict[str, str]) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "eyebrow": ParagraphStyle(
            "NumerologyEyebrow", parent=base["Normal"], fontName="Inter-Bold",
            fontSize=7.8, leading=9.4, textColor=colors.HexColor(palette["primary"]),
            spaceAfter=5, tracking=0.5,
        ),
        "title": ParagraphStyle(
            "NumerologyTitle", parent=base["Title"], fontName="LibreBaskerville-Bold",
            fontSize=22, leading=27, textColor=colors.HexColor(palette["navy"]),
            alignment=TA_LEFT, spaceAfter=5,
        ),
        "cover_title": ParagraphStyle(
            "NumerologyCoverTitle", parent=base["Title"], fontName="LibreBaskerville-Bold",
            fontSize=31, leading=37, textColor=colors.HexColor(palette["navy"]),
            alignment=TA_LEFT, spaceAfter=8,
        ),
        "deck": ParagraphStyle(
            "NumerologyDeck", parent=base["Normal"], fontName="Inter",
            fontSize=9.5, leading=13.2, textColor=colors.HexColor(palette["muted"]),
            spaceAfter=8,
        ),
        "body": ParagraphStyle(
            "NumerologyBody", parent=base["BodyText"], fontName="Inter",
            fontSize=8.45, leading=11.6, textColor=colors.HexColor(palette["ink"]),
            spaceAfter=5,
        ),
        "body_tight": ParagraphStyle(
            "NumerologyBodyTight", parent=base["BodyText"], fontName="Inter",
            fontSize=8.2, leading=10.9, textColor=colors.HexColor(palette["ink"]),
            spaceAfter=3.5,
        ),
        "small": ParagraphStyle(
            "NumerologySmall", parent=base["BodyText"], fontName="Inter",
            fontSize=7.2, leading=9.0, textColor=colors.HexColor(palette["muted"]),
            spaceAfter=3,
        ),
        "tiny": ParagraphStyle(
            "NumerologyTiny", parent=base["BodyText"], fontName="Inter",
            fontSize=6.3, leading=7.8, textColor=colors.HexColor(palette["muted"]),
        ),
        "section": ParagraphStyle(
            "NumerologySection", parent=base["Heading2"], fontName="Inter-Bold",
            fontSize=9.2, leading=11.3, textColor=colors.HexColor(palette["primary"]),
            spaceBefore=4, spaceAfter=4, keepWithNext=True,
        ),
        "card_title": ParagraphStyle(
            "NumerologyCardTitle", parent=base["Heading3"], fontName="Inter-Bold",
            fontSize=8.9, leading=11.0, textColor=colors.HexColor(palette["navy"]),
            spaceAfter=3.5,
        ),
        "label": ParagraphStyle(
            "NumerologyLabel", parent=base["Normal"], fontName="Inter-Bold",
            fontSize=6.8, leading=8.1, textColor=colors.HexColor(palette["primary"]),
            spaceAfter=2,
        ),
        "number": ParagraphStyle(
            "NumerologyNumber", parent=base["Normal"], fontName="LibreBaskerville-Bold",
            fontSize=23, leading=25, textColor=colors.HexColor(palette["navy"]),
        ),
        "table_head": ParagraphStyle(
            "NumerologyTableHead", parent=base["Normal"], fontName="Inter-Bold",
            fontSize=6.9, leading=8.3, textColor=colors.HexColor(palette["primary"]),
        ),
        "table": ParagraphStyle(
            "NumerologyTable", parent=base["Normal"], fontName="Inter",
            fontSize=7.15, leading=8.8, textColor=colors.HexColor(palette["ink"]),
        ),
        "table_small": ParagraphStyle(
            "NumerologyTableSmall", parent=base["Normal"], fontName="Inter",
            fontSize=6.2, leading=7.3, textColor=colors.HexColor(palette["ink"]),
        ),
        "center": ParagraphStyle(
            "NumerologyCenter", parent=base["Normal"], fontName="Inter",
            fontSize=7, leading=8, textColor=colors.HexColor(palette["muted"]),
            alignment=TA_CENTER,
        ),
        "right": ParagraphStyle(
            "NumerologyRight", parent=base["Normal"], fontName="Inter",
            fontSize=7, leading=8, textColor=colors.HexColor(palette["muted"]),
            alignment=TA_RIGHT,
        ),
    }


def _p(text: Any, styles: dict[str, ParagraphStyle], style: str = "body") -> Paragraph:
    return Paragraph(_safe_text(text), styles[style])


def _header(story: list[Any], styles: dict[str, ParagraphStyle], eyebrow: str, title: str, deck: str | None = None) -> None:
    story.append(_p(eyebrow.upper(), styles, "eyebrow"))
    story.append(_p(title, styles, "title"))
    if deck:
        story.append(_p(deck, styles, "deck"))


def _table(data: list[list[Any]], widths: list[float], palette: dict[str, str], *, compact: bool = False, header: bool = True) -> Table:
    top = 3.5 if compact else 5
    table = Table(data, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), top),
        ("BOTTOMPADDING", (0, 0), (-1, -1), top),
        ("BOX", (0, 0), (-1, -1), 0.35, colors.HexColor(palette["line"])),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor(palette["line"])),
        ("ROWBACKGROUNDS", (0, 1 if header else 0), (-1, -1), [colors.white, colors.HexColor(palette["paper"])]),
    ]
    if header:
        style.extend([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(palette["pale_blue"])),
            ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
        ])
    table.setStyle(TableStyle(style))
    return table


def _card(title: str, body: str, width: float, styles: dict[str, ParagraphStyle], palette: dict[str, str], *, accent: str | None = None) -> Table:
    card = Table([
        [_p(title, styles, "card_title")],
        [_p(body, styles, "body_tight")],
    ], colWidths=[width], hAlign="LEFT")
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["paper"])),
        ("BOX", (0, 0), (-1, -1), 0.35, colors.HexColor(palette["line"])),
        ("LINEBEFORE", (0, 0), (0, -1), 2.3, colors.HexColor(accent or palette["primary"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return card


def _number_card(record: dict[str, Any], width: float, styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> Table:
    card = Table([
        [_p(record["label"].upper(), styles, "label")],
        [_p(record["display"], styles, "number")],
        [_p(record.get("tagline") or "A symbolic theme for reflection", styles, "small")],
    ], colWidths=[width], hAlign="LEFT")
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette["paper"])),
        ("BOX", (0, 0), (-1, -1), 0.35, colors.HexColor(palette["line"])),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(palette["primary"])),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return card


class _FrequencyBar(Flowable):
    def __init__(self, count: int, maximum: int, width: float, palette: dict[str, str]):
        super().__init__()
        self.count = count
        self.maximum = max(1, maximum)
        self.width = width
        self.height = 8
        self.palette = palette

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width = min(self.width, avail_width)
        return self.width, self.height

    def draw(self) -> None:
        self.canv.saveState()
        self.canv.setFillColor(colors.HexColor("#E9ECEF"))
        self.canv.roundRect(0, 1, self.width, 6, 2, fill=1, stroke=0)
        if self.count:
            self.canv.setFillColor(colors.HexColor(self.palette["primary"]))
            self.canv.roundRect(0, 1, self.width * self.count / self.maximum, 6, 2, fill=1, stroke=0)
        self.canv.restoreState()


def _on_page(
    branding: dict[str, Any],
    palette: dict[str, str],
    prepared_date: str,
    rendered_pages: list[int],
):
    def draw(canvas: Any, doc: Any) -> None:
        page_number = canvas.getPageNumber()
        rendered_pages.append(page_number)
        if page_number > 1:
            canvas.saveState()
            canvas.setFillColor(colors.HexColor(palette["navy"]))
            canvas.setFont("Inter-Bold", 7.1)
            canvas.drawString(1.6 * cm, PAGE_HEIGHT - 0.95 * cm, "WHAT HOROSCOPE")
            canvas.setStrokeColor(colors.HexColor(palette["line"]))
            canvas.setLineWidth(0.45)
            canvas.line(1.6 * cm, PAGE_HEIGHT - 1.05 * cm, PAGE_WIDTH - 1.6 * cm, PAGE_HEIGHT - 1.05 * cm)
            canvas.restoreState()
        if page_number == 1:
            draw_brand_logo(canvas, 1.65 * cm, PAGE_HEIGHT - 3.05 * cm, 3.6 * cm, 1.1 * cm, branding)
        draw_report_footer(
            canvas,
            width=PAGE_WIDTH,
            height=PAGE_HEIGHT,
            prepared_date=prepared_date,
            page_number=page_number,
            report_label=REPORT_LABEL,
            primary_hex=palette["primary"],
            footer_font_size=7.0,
            label_font_size=6.8,
            page_number_font_size=7.0,
        )
    return draw


def _add_month_calendar(story: list[Any], month: dict[str, Any], styles: dict[str, ParagraphStyle], palette: dict[str, str]) -> None:
    rows: list[list[Any]] = [[_p(day[:3].upper(), styles, "table_head") for day in MONTHDAYS]]
    for week in month["calendar_weeks"]:
        row = []
        for cell in week:
            if cell["date"] is None:
                row.append("")
            else:
                day_style = ParagraphStyle(
                    f"Calendar_{month['month']}_{cell['date']}",
                    parent=styles["center"],
                    fontName="Inter-Bold" if cell["repeats_personal_month"] else "Inter",
                    fontSize=7.3,
                    leading=9.2,
                    textColor=colors.HexColor("#2F806F" if cell["repeats_personal_month"] else palette["ink"]),
                )
                value = f"{cell['date']}<br/><font size='9'>{cell['personal_day']}</font>"
                row.append(Paragraph(value, day_style))
        rows.append(row)
    table = Table(rows, colWidths=[CONTENT_WIDTH / 7] * 7, rowHeights=[16] + [34] * (len(rows) - 1), hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(palette["pale_blue"])),
        ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor(palette["paper"])),
        ("GRID", (0, 0), (-1, -1), 0.45, colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(table)


def render_numerology_report_pdf(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    branding: dict[str, Any] | None = None,
) -> str:
    """Render the 36-page report; all displayed values come from the report model."""
    register_reportlab_fonts()
    branding = dict(branding or {})
    palette = report_palette(branding.get("primary_hex"))
    styles = _styles(palette)
    prepared_date = report["profile"]["prepared_date_display"]
    profile = report["profile"]
    core = report["core_numbers"]
    extended = report["extended_numbers"]
    story: list[Any] = []

    # Page 1: cover.
    story.append(Spacer(1, 3.0 * cm))
    story.append(_p("PERSONALIZED NUMEROLOGY REPORT", styles, "label"))
    story.append(Spacer(1, 1.1 * cm))
    story.append(_p("PERSONAL", styles, "cover_title"))
    story.append(_p("NUMEROLOGY", styles, "cover_title"))
    story.append(_p("LIFE PATH & NAME ANALYSIS", styles, "section"))
    story.append(_p(f"{profile['forecast_year']} PERSONAL CYCLES", styles, "section"))
    story.append(_p("Understand your numbers. Reflect on your choices.", styles, "deck"))
    story.append(Spacer(1, 1.0 * cm))
    story.append(_card("PYTHAGOREAN-STYLE NUMEROLOGY | BIRTH DATE & FULL BIRTH NAME",
                       "Product-defined letter and reduction rules; see the calculation methodology on page 36.",
                       CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 0.5 * cm))
    story.append(_p("PREPARED EXCLUSIVELY FOR", styles, "label"))
    story.append(_p(profile["name"], styles, "title"))
    story.append(_p("Your core numbers, strengths, growth themes and personal cycles for the year ahead.", styles, "deck"))
    story.append(_p("BIRTH REFERENCE", styles, "label"))
    story.append(_p(f"{profile['birth_date_display']} | Full birth name: {profile['full_birth_name']}", styles, "body"))
    story.append(_p("A symbolic interpretation of numbers derived from a name and birth date. Numerology is a reflective tradition, not a scientifically validated prediction system.", styles, "small"))
    story.append(PageBreak())

    # Page 2: at-a-glance dashboard.
    _header(story, styles, "01 / Your numerology at a glance", "Your numbers tell a story",
            "A practical overview of this profile's date-based and name-based numbers.")
    cards = []
    for key in ("life_path", "expression", "soul_urge", "personality", "birthday", "attitude"):
        record = dict(core[key])
        if key == "expression":
            record["label"] = "Expression / Destiny"
        record["tagline"] = (
            profile_for(record["value"])["keyword"]
            if record.get("available", True) else "Unavailable"
        )
        cards.append(_number_card(record, (CONTENT_WIDTH - 12) / 2, styles, palette))
    for index in range(0, len(cards), 2):
        story.append(Table([[cards[index], cards[index + 1]]], colWidths=[(CONTENT_WIDTH - 12) / 2] * 2, hAlign="LEFT", style=TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ])))
    story.append(_p("THREE DEFINING THEMES", styles, "section"))
    for theme in report["defining_themes"]:
        story.append(_card(theme["title"], theme["body"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 4))
    story.append(PageBreak())

    # Page 3: contents and reading guide.
    _header(story, styles, "Guide", "Inside your numerology report",
            "Read the profile first, then use the life-area and timing sections as reflection prompts.")
    contents = [
        ["Your numbers and calculations", "04-05", "Birth date, letter values and core-number audit"],
        ["The core numbers", "06-10", "Life Path, Expression / Destiny, Soul Urge, Personality, Birthday and Attitude"],
        ["Extended name analysis", "11-13", "Maturity, Balance, Hidden Passion, lessons and distribution"],
        ["Life-area guidance", "14-17", "Career, money, relationships and well-being"],
        ["Long-term cycles", "18-19", "Pinnacles, Challenges and life periods"],
        ["Personal year cycle", "20-21", f"{profile['forecast_year']} focus and the next nine calendar years"],
        ["Monthly forecast and personal-day calendar", "22-33", f"Twelve months of {profile['forecast_year']} with dates and micro-actions"],
        ["Action plan and methodology", "34-36", "Personal-day reference, practical prompts and reproducible calculations"],
    ]
    data = [[_p("SECTION", styles, "table_head"), _p("PAGES", styles, "table_head"), _p("WHAT YOU'LL FIND", styles, "table_head")]]
    data.extend([[_p(a, styles, "table"), _p(b, styles, "table"), _p(c, styles, "table")] for a, b, c in contents])
    story.append(_table(data, [5.3 * cm, 1.6 * cm, CONTENT_WIDTH - 6.9 * cm], palette, compact=True))
    story.append(Spacer(1, 10))
    story.append(_card("HOW TO USE THE NUMBERS",
                       "Master numbers are shown with their reduced base, such as 11/2. Personal Year, Month and Day values in this edition always reduce to 1-9. Treat each forecast as an optional symbolic prompt, never as an instruction or event guarantee.", CONTENT_WIDTH, styles, palette))
    story.append(PageBreak())

    # Page 4: date arithmetic and number register.
    _header(story, styles, "02 / Calculation foundation", "Your numerology blueprint",
            "All values come from the birth date and exact A-Z spelling supplied for this report.")
    dc = report["date_components"]
    date_data = [
        [_p("COMPONENT", styles, "table_head"), _p("INPUT", styles, "table_head"), _p("CALCULATION", styles, "table_head"), _p("RESULT", styles, "table_head")],
        [_p("Month", styles, "table"), _p(calendar.month_name[date.fromisoformat(profile["birth_date"]).month], styles, "table"), _p(str(dc["month"]["raw"]), styles, "table"), _p(str(dc["month"]["reduced"]), styles, "table")],
        [_p("Day", styles, "table"), _p(str(date.fromisoformat(profile["birth_date"]).day), styles, "table"), _p(f"{date.fromisoformat(profile['birth_date']).day} reduced", styles, "table"), _p(str(dc["day"]["reduced"]), styles, "table")],
        [_p("Year", styles, "table"), _p(str(date.fromisoformat(profile["birth_date"]).year), styles, "table"), _p(f"Digit sum {dc['year']['raw']}, then reduce", styles, "table"), _p(str(dc["year"]["reduced"]), styles, "table")],
        [_p("Life Path", styles, "table"), _p("Date components", styles, "table"), _p(f"{dc['month']['reduced']}+{dc['day']['reduced']}+{dc['year']['reduced']} = {dc['life_path_raw']}", styles, "table"), _p(core["life_path"]["display"], styles, "table")],
    ]
    story.append(_table(date_data, [3.0 * cm, 3.4 * cm, 7.3 * cm, CONTENT_WIDTH - 13.7 * cm], palette, compact=True))
    story.append(_p("CORE-NUMBER REGISTER", styles, "section"))
    core_data = [[_p("NUMBER", styles, "table_head"), _p("RESULT", styles, "table_head"), _p("INPUT / COMPUTATION", styles, "table_head")]]
    core_data += [[_p("Expression / Destiny" if key == "expression" else core[key]["label"], styles, "table"), _p(core[key]["display"], styles, "table"), _p(core[key]["calculation"], styles, "table")] for key in ("life_path", "expression", "soul_urge", "personality", "birthday", "attitude")]
    story.append(_table(core_data, [4.1 * cm, 2.3 * cm, CONTENT_WIDTH - 6.4 * cm], palette, compact=True))
    story.append(_p("ADDITIONAL NUMBERS", styles, "section"))
    additional = [
        ["Maturity", extended["maturity"]["display"], extended["maturity"]["calculation"]],
        ["Balance", extended["balance"]["display"], extended["balance"]["calculation"]],
        ["Rational Thought", extended["rational_thought"]["display"], extended["rational_thought"]["calculation"]],
        ["Hidden Passion", ", ".join(map(str, extended["hidden_passion"])), "Most frequent letter value(s)"],
        ["Subconscious Self", str(extended["subconscious_self"]), "Distinct values in the name"],
        ["Karmic Lessons", ", ".join(map(str, extended["karmic_lessons"])) or "None", "Values absent from the name"],
    ]
    extra_data = [[_p("NUMBER", styles, "table_head"), _p("RESULT", styles, "table_head"), _p("INPUT / COMPUTATION", styles, "table_head")]]
    extra_data += [[_p(a, styles, "table"), _p(b, styles, "table"), _p(c, styles, "table")] for a, b, c in additional]
    story.append(_table(extra_data, [4.1 * cm, 2.3 * cm, CONTENT_WIDTH - 6.4 * cm], palette, compact=True))
    story.append(PageBreak())

    # Page 5: alphabet key and independent arithmetic audit.
    _header(story, styles, "02 / Calculation foundation", "How your name becomes numbers",
            "A-Z letters map to values 1-9 in repeating order. Spaces and punctuation are ignored.")
    alphabet = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    key_rows = [[_p(str(value), styles, "table_head") for value in range(1, 10)]]
    for start in range(0, 27, 9):
        key_rows.append([_p(alphabet[index], styles, "table") if index < 26 else _p("", styles, "table") for index in range(start, start + 9)])
    story.append(_p("LETTER-VALUE KEY USED IN THIS REPORT", styles, "section"))
    story.append(_table(key_rows, [CONTENT_WIDTH / 9] * 9, palette, compact=True, header=False))
    story.append(Spacer(1, 7))
    story.append(_p("LETTER-BY-LETTER AUDIT", styles, "section"))
    letter_data = [[_p("NAME PART", styles, "table_head"), _p("LETTERS AND VALUES", styles, "table_head"), _p("TOTAL", styles, "table_head")]]
    letter_data += [[_p(item["part"].upper(), styles, "table"), _p(item["letters_text"], styles, "table_small"), _p(str(item["raw_total"]), styles, "table")] for item in report["letter_parts"]]
    story.append(_table(letter_data, [3.0 * cm, CONTENT_WIDTH - 4.8 * cm, 1.8 * cm], palette, compact=True))
    story.append(Spacer(1, 7))
    name_audit = report["name_audit"]
    calc_data = [
        [_p("CALCULATION", styles, "table_head"), _p("RAW SUM", styles, "table_head"), _p("REDUCTION", styles, "table_head"), _p("RESULT", styles, "table_head")],
        [_p("Expression / Destiny", styles, "table"), _p(str(name_audit["total"]), styles, "table"), _p("Digit reduction; preserve master", styles, "table"), _p(core["expression"]["display"], styles, "table")],
        [_p("Soul Urge", styles, "table"), _p(str(name_audit["vowel_sum"]), styles, "table"), _p("Vowel total", styles, "table"), _p(core["soul_urge"]["display"], styles, "table")],
        [_p("Personality", styles, "table"), _p(str(name_audit["consonant_sum"]), styles, "table"), _p("Consonant total", styles, "table"), _p(core["personality"]["display"], styles, "table")],
    ]
    story.append(_table(calc_data, [3.0 * cm, 1.8 * cm, CONTENT_WIDTH - 7.0 * cm, 2.2 * cm], palette, compact=True))
    story.append(Spacer(1, 7))
    story.append(_card("ARITHMETIC CHECK",
                       f"Vowel sum {name_audit['vowel_sum']} + consonant sum {name_audit['consonant_sum']} = full name sum {name_audit['total']}. Each of the {name_audit['letter_count']} letters is counted once.", CONTENT_WIDTH, styles, palette))
    story.append(PageBreak())

    # Pages 6-9: four main-number readings.
    for key in ("life_path", "expression", "soul_urge", "personality"):
        item = next(section for section in report["core_sections"] if section["key"] == key)
        summary = (
            f"{item['calculation_detail']}. This result is unavailable under the report's stated spelling rules."
            if not item["available"] else
            f"{item['calculation_detail']}. {item['role']}"
        )
        _header(story, styles, "03 / Core numbers", f"{item['label']} {item['display']}",
                summary)
        story.append(_card(item["profile"]["keyword"].upper(),
                           item["profile"]["theme"].capitalize() + ". " + (item["profile"]["master_context"] or ""), CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 7))
        strength_heading = (
            "CORE STRENGTH / " + item["strength_title"]
            if item["available"] else item["strength_title"]
        )
        story.append(_card(strength_heading, item["profile"]["strength"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
        growth_heading = (
            "GROWTH EDGE / " + item["growth_title"]
            if item["available"] else item["growth_title"]
        )
        story.append(_card(growth_heading, item["profile"]["growth"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
        story.append(_card(item["integration_title"], item["integration"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
        story.append(_card("PRACTICAL MICRO-ACTION", item["action"], CONTENT_WIDTH, styles, palette, accent="#2F806F"))
        story.append(_p("REFLECTION PROMPTS", styles, "section"))
        story.extend([_p("- " + prompt, styles, "body_tight") for prompt in item["prompts"]])
        story.append(PageBreak())

    # Page 10: Birthday and Attitude.
    _header(story, styles, "03 / Core numbers", "Birthday and Attitude",
            "Two shorter birth-date indicators offer complementary prompts about everyday preferences and first responses.")
    birthday = next(section for section in report["core_sections"] if section["key"] == "birthday")
    attitude = next(section for section in report["core_sections"] if section["key"] == "attitude")
    story.append(Table([[
        _number_card({"label": "Birthday", "display": report["birthday_display_text"], "tagline": birthday["profile"]["keyword"]}, (CONTENT_WIDTH - 12) / 2, styles, palette),
        _number_card({"label": "Attitude", "display": attitude["display"], "tagline": attitude["profile"]["keyword"]}, (CONTENT_WIDTH - 12) / 2, styles, palette),
    ]], colWidths=[(CONTENT_WIDTH - 12) / 2] * 2, style=TableStyle([("VALIGN", (0,0),(-1,-1),"TOP"),("RIGHTPADDING",(0,0),(-1,-1),6)])))
    for item in (birthday, attitude):
        story.append(Spacer(1, 7))
        story.append(_card(f"{item['label'].upper()} {item['display']}",
                           f"{item['profile']['strength']} {item['profile']['growth']}", CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 6))
    story.append(_card("COMPOUND-NUMBER NOTE",
                       "Some traditions assign additional meanings to compound numbers. In this report, compound values are arithmetic context only; they do not imply guilt, predestined hardship or a need to buy remedies.", CONTENT_WIDTH, styles, palette, accent="#D5A152"))
    story.append(PageBreak())

    # Page 11: Maturity, Balance and Rational Thought.
    _header(story, styles, "04 / Extended analysis", "The numbers that develop over time",
            "Supplementary indicators combine different name and date inputs under this report's declared method.")
    for item in report["extended_sections"]:
        story.append(_card(f"{item['label'].upper()} {item['display']} - {item['profile']['keyword']}",
                           f"Calculation: {item['calculation']}. {item['context']} "
                           f"{item['profile']['strength']} {item['profile']['growth']}",
                           CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
    story.append(_card(
        "HOW TO READ THESE INDICATORS",
        "Maturity combines date- and name-based values; Balance uses initials; Rational Thought combines the first-name total and raw birth day. These are separate symbolic calculations, so repeated results are not independent proof of a trait.",
        CONTENT_WIDTH, styles, palette,
    ))
    story.append(PageBreak())

    # Page 12: frequency distribution.
    _header(story, styles, "04 / Extended analysis", "Hidden Passion and name frequency",
            f"Count the letter values under this report's stated mapping across the {extended['name_letter_count']} letters of the birth name. Frequency is not a measure of ability or psychological capacity.")
    maximum = max(1, max(row["count"] for row in report["frequency_rows"]))
    freq_data = [[_p("VALUE", styles, "table_head"), _p("SYMBOLIC KEYWORD", styles, "table_head"), _p("DISTRIBUTION", styles, "table_head"), _p("COUNT", styles, "table_head")]]
    for row in report["frequency_rows"]:
        freq_data.append([_p(str(row["value"]), styles, "table"), _p(row["profile"]["keyword"], styles, "table"), _FrequencyBar(row["count"], maximum, CONTENT_WIDTH * 0.55, palette), _p(str(row["count"]), styles, "table")])
    story.append(_table(freq_data, [1.2 * cm, 3.4 * cm, CONTENT_WIDTH - 6.2 * cm, 1.6 * cm], palette, compact=True))
    story.append(Spacer(1, 8))
    story.append(_card("HIDDEN PASSION", ", ".join(str(value) for value in extended["hidden_passion"]) + ". The most frequent value offers an optional reflection theme; it does not describe an observed skill.", CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 6))
    story.append(_card(f"SUBCONSCIOUS SELF {extended['subconscious_self']}",
                       f"Distinct values in the name: {', '.join(map(str, extended['present_values']))}. This is a count of number values, not evidence of resilience or ability.", CONTENT_WIDTH, styles, palette))
    secondary = report["secondary_frequency"]
    if secondary["values"]:
        secondary_labels = ", ".join(map(str, secondary["values"]))
        secondary_themes = "; ".join(
            f"{value}: {profile_for(value)['theme']}"
            for value in secondary["values"]
        )
        count_label = f"{secondary['count']} time" if secondary["count"] == 1 else f"{secondary['count']} times"
        if len(secondary["values"]) == 1:
            frequency_sentence = (
                f"The next most frequent value is {secondary_labels}, appearing {count_label}."
            )
        else:
            frequency_sentence = (
                f"The next most frequent values are {secondary_labels}, each appearing {count_label}."
            )
        secondary_body = (
            f"{frequency_sentence} {secondary_themes}. These are symbolic associations, "
            "not evidence of ability."
        )
    else:
        secondary_body = "There is no lower non-zero frequency in this name; all represented values occur equally often."
    story.append(Spacer(1, 6))
    story.append(_card("SECONDARY FREQUENCY", secondary_body, CONTENT_WIDTH, styles, palette))
    story.append(PageBreak())

    # Page 13: missing values and signature.
    _header(story, styles, "04 / Extended analysis", "Karmic lessons, debts & name signature",
            "Traditional terms are optional symbolic language. Missing values and compound labels never imply deficiency, guilt or punishment.")
    lessons = extended["karmic_lessons"]
    story.append(_card("MISSING VALUES", ", ".join(map(str, lessons)) if lessons else "No values are absent from the full name.", CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 7))
    for value in lessons[:3]:
        p = profile_for(value)
        story.append(_card(f"KARMIC LESSON {value}: {p['keyword'].lower()}",
                           f"The value {value} is absent from individual name-letter values. {p['practice']} Absence does not mean a lack of skill or capacity.", CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 5))
    audit = report["name_audit"]
    first_vowel = audit["first_vowel"]
    signature = [
        ["Cornerstone", f"{audit['cornerstone']['letter']}/{audit['cornerstone']['value']}", "First letter"],
        ["Capstone", f"{audit['capstone']['letter']}/{audit['capstone']['value']}", "Last letter"],
        ["First vowel", f"{first_vowel['letter']}/{first_vowel['value']}" if first_vowel else "Not present", "First A/E/I/O/U"],
    ]
    sig_data = [[_p("INDICATOR", styles, "table_head"), _p("LETTER / VALUE", styles, "table_head"), _p("BASIS", styles, "table_head")]]
    sig_data += [[_p(a, styles, "table"), _p(b, styles, "table"), _p(c, styles, "table")] for a, b, c in signature]
    story.append(_p("NAME SIGNATURE", styles, "section"))
    story.append(_table(sig_data, [3.8 * cm, 3.4 * cm, CONTENT_WIDTH - 7.2 * cm], palette, compact=True))
    special_numbers = report["special_numbers"]
    debts = special_numbers["karmic_debt"]
    debt_text = (
        "; ".join(
            f"{item['position']} {item['display']} via "
            + " -> ".join(map(str, item["reduction_path"]))
            for item in debts
        )
        if debts else
        "None detected in Life Path, Expression/Destiny, Soul Urge, Personality, Birthday, Maturity or the four Pinnacles under this report's rule."
    )
    story.append(Spacer(1, 6))
    story.append(_card(
        "KARMIC-DEBT COMPOUNDS",
        f"{debt_text} Exact reduction paths are shown for transparency; this is a traditional label, not a claim about guilt, past lives or predicted hardship.",
        CONTENT_WIDTH, styles, palette, accent="#D5A152",
    ))
    masters = special_numbers["master_numbers"]
    master_text = (
        "; ".join(f"{item['position']} {item['display']}" for item in masters)
        if masters else
        "None retained among the core numbers, extended numbers or Pinnacles."
    )
    story.append(Spacer(1, 5))
    story.append(_card("MASTER NUMBERS (11, 22, 33)", master_text, CONTENT_WIDTH, styles, palette))
    vibration = report["name_vibration"]
    story.append(Spacer(1, 5))
    story.append(_card(
        f"NAME VIBRATION: {vibration['label'].upper()} {vibration['display']}",
        f"The full birth-name total is {vibration['raw_total']} -> {vibration['display']} under this report's letter mapping.",
        CONTENT_WIDTH, styles, palette,
    ))
    story.append(Spacer(1, 5))
    story.append(_card(
        "NAME OPTIMIZATION TIPS (ACCURACY, NOT OUTCOMES)",
        "For calculation accuracy: " + " ".join(report["name_optimization_tips"]),
        CONTENT_WIDTH, styles, palette,
    ))
    story.append(PageBreak())

    # Pages 14-17: life-area guidance.
    for item in report["life_area_pages"]:
        _header(story, styles, "05 / Life-area guidance", item["title"], item["numbers_line"])
        for card in item["cards"]:
            story.append(_card(card["title"], card["body"], CONTENT_WIDTH, styles, palette))
            story.append(Spacer(1, 7))
        story.append(_p(item["limitation"], styles, "small"))
        story.append(_p("PRACTICAL MICRO-ACTION", styles, "section"))
        story.append(_card("A small step to try", item["micro_action"], CONTENT_WIDTH, styles, palette, accent="#2F806F"))
        story.append(_p("REFLECTION PROMPTS", styles, "section"))
        for prompt in item["prompts"]:
            story.append(_p("- " + prompt, styles, "body_tight"))
        story.append(PageBreak())

    # Page 18: Pinnacles and Challenges.
    timing = report["timing"]
    _header(story, styles, "06 / Long-term cycles", "Pinnacles and Challenges",
            "Four symbolic stages pair a Pinnacle theme with a Challenge. Ages change on birthdays in this edition.")
    for stage in timing["pinnacles"]:
        end_label = f"AGE {stage['age_label']}".upper()
        story.append(_card(f"STAGE {stage['stage']} | {end_label}",
                           f"PINNACLE {stage['pinnacle_display']} - {stage['pinnacle_profile']['keyword']}     |     CHALLENGE {stage['challenge']} - {stage['challenge_profile']['keyword']}\n{stage['integration']}. Pinnacle prompt: {stage['pinnacle_profile']['prompt']} Challenge prompt: {stage['challenge_profile']['prompt']}", CONTENT_WIDTH, styles, palette,
                           accent=palette["primary"] if stage["stage"] == report["current_pinnacle"]["stage"] else palette["line"]))
        story.append(Spacer(1, 5))
    ledger = [[_p("STAGE", styles, "table_head"), _p("PINNACLE FORMULA", styles, "table_head"), _p("CHALLENGE FORMULA", styles, "table_head")]]
    ledger += [
        [
            _p(str(stage["stage"]), styles, "table"),
            _p(stage["pinnacle_formula"], styles, "table"),
            _p(stage["challenge_formula"], styles, "table"),
        ]
        for stage in timing["pinnacles"]
    ]
    story.append(_p("CALCULATION LEDGER", styles, "section"))
    story.append(_table(ledger, [1.4 * cm, 7 * cm, CONTENT_WIDTH - 8.4 * cm], palette, compact=True))
    story.append(_p(f"First stage ends at age 36 - single-digit Life Path = {timing['first_pinnacle_end_age']}; stages 2 and 3 each last nine years; stage 4 continues thereafter.", styles, "small"))
    story.append(PageBreak())

    # Page 19: broader periods and current stage.
    _header(story, styles, "06 / Long-term cycles", "Your broader life periods",
            "This separate three-stage model uses the reduced birth month, day and year.")
    period_data = [[_p("LIFE PERIOD", styles, "table_head"), _p("AGE RANGE", styles, "table_head"), _p("NUMBER", styles, "table_head"), _p("SYMBOLIC THEME", styles, "table_head")]]
    for period in report["periods"]:
        period_data.append([_p(period["name"], styles, "table"), _p(period["age_label"], styles, "table"), _p(str(period["number"]), styles, "table"), _p(period["profile"]["keyword"], styles, "table")])
    story.append(_table(period_data, [3.5 * cm, 3.0 * cm, 1.6 * cm, CONTENT_WIDTH - 8.1 * cm], palette, compact=True))
    current = report["current_pinnacle"]
    current_period = report["current_period"]
    story.append(Spacer(1, 9))
    story.append(_card("CURRENT STAGE",
                       f"At age {profile['age']} on {prepared_date}, this is Stage {current['stage']}: Pinnacle {current['pinnacle_display']} / Challenge {current['challenge']}. The broader Period Cycle is {current_period['number']} ({profile_for(current_period['number'])['keyword']}).", CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 7))
    for label, value in (("CURRENT PINNACLE", current["pinnacle"]), ("CURRENT CHALLENGE", current["challenge"]), ("CURRENT LIFE PERIOD", current_period["number"])):
        p = profile_for(value)
        story.append(_card(f"{label}: {p['keyword']}", f"{p['theme'].capitalize()}. {p['practice']}", CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 5))
    story.append(PageBreak())

    # Page 20: nine-year cycle.
    _header(story, styles, "07 / Personal timing", "Your nine-year cycle",
            f"Personal Year values for {profile['forecast_year']} through {profile['forecast_year'] + 8}, using a January-to-December calendar.")
    previous_years = report["previous_personal_years"]
    if previous_years:
        previous_text = "; ".join(
            f"{item['year']} Personal Year {item['number']}"
            for item in previous_years
        )
        story.append(_p(f"PREVIOUS-YEAR REFERENCE: {previous_text}.", styles, "small"))
        story.append(Spacer(1, 4))
    cycle_rows = []
    for offset in range(0, 9, 3):
        cells = []
        for item in report["personal_years"][offset:offset + 3]:
            cells.append(_card(f"{item['year']} | {item['profile']['keyword']}",
                               f"Personal Year {item['number']}\n{item['profile']['theme'].capitalize()}.",
                               (CONTENT_WIDTH - 12) / 3, styles, palette))
        cycle_rows.append(cells)
    for row in cycle_rows:
        story.append(Table([row], colWidths=[(CONTENT_WIDTH - 12) / 3] * 3, style=TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("RIGHTPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)])))
    guide = [[_p("YEAR", styles, "table_head"), _p("KEYWORD", styles, "table_head"), _p("OPTIONAL REFLECTIVE FOCUS", styles, "table_head")]]
    for value in range(1, 10):
        p = profile_for(value)
        guide.append([_p(str(value), styles, "table"), _p(p["keyword"], styles, "table"), _p(p["practice"], styles, "table")])
    story.append(_p("CYCLE INTERPRETATION GUIDE", styles, "section"))
    story.append(_table(guide, [1.0 * cm, 3.3 * cm, CONTENT_WIDTH - 4.3 * cm], palette, compact=True))
    story.append(_p("Personal Years run from January 1 through December 31 in this edition; no birthday rollover is applied.", styles, "small"))
    story.append(PageBreak())

    # Page 21: the target Personal Year.
    annual = report["personal_year_profile"]
    _header(story, styles, "07 / Personal timing", f"Your Personal Year {report['personal_year']} in {profile['forecast_year']}",
            f"Birth month {dc['month']['reduced']} + reduced birth day {dc['day']['reduced']} + reduced {profile['forecast_year']} ({report['calculations']['forecast_year_digit_sum']}) = {report['personal_year']}. This value runs January 1 through December 31.")
    story.append(_card(f"{profile['forecast_year']} PERSONAL YEAR {report['personal_year']}", annual["theme"].capitalize() + ". " + annual["practice"], CONTENT_WIDTH, styles, palette))
    story.append(Spacer(1, 8))
    for title, area in (("LEARNING & FOCUS", "career"), ("REVIEW & STEWARDSHIP", "money"), ("CONNECTION & AUTONOMY", "relationships"), ("DAILY CARE", "wellbeing")):
        story.append(_card(title, LIFE_AREA_ACTIONS[area][report["personal_year"]], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
    transition = report["year_transition"]
    previous_transition = (
        f"{transition['previous']} ({transition['previous_number']})"
        if transition["previous"] is not None else "the beginning of the supported calendar"
    )
    next_transition = f"{transition['next']} ({transition['next_number']})"
    story.append(_card("ANNUAL INTENTION",
                       f"Reflect on the shift from {previous_transition} through {profile['forecast_year']} ({report['personal_year']}) toward {next_transition}. Keep a short record of decisions and practical evidence.", CONTENT_WIDTH, styles, palette, accent="#2F806F"))
    story.append(PageBreak())

    # Pages 22-33: twelve monthly pages with one personal-day calendar each.
    for month in report["monthly_pages"]:
        _header(story, styles, f"08 / Your {profile['forecast_year']} month by month", f"{month['name']} {profile['forecast_year']}", month["headline"])
        story.append(_card(f"PERSONAL MONTH {month['personal_month']}", month["summary"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
        story.append(_p("LIFE-AREA GUIDANCE", styles, "section"))
        area_data = []
        for area in month["areas"]:
            area_data.append([_p(area["label"].upper(), styles, "label"), _p(area["text"], styles, "body_tight")])
        story.append(_table(area_data, [3.2 * cm, CONTENT_WIDTH - 3.2 * cm], palette, compact=True, header=False))
        story.append(Spacer(1, 6))
        story.append(_p("PERSONAL-DAY CALENDAR", styles, "section"))
        _add_month_calendar(story, month, styles, palette)
        story.append(_p("Small number = calendar date. Large number = Personal Day. Green cells repeat the Personal Month theme; they are not lucky dates.", styles, "tiny"))
        story.append(Spacer(1, 6))
        story.append(_card(f"MICRO-ACTION FOR {month['name'].upper()}", month["micro_action"], CONTENT_WIDTH, styles, palette, accent="#2F806F"))
        story.append(PageBreak())

    # Page 34: personal-day reference and examples.
    _header(story, styles, "09 / Practical integration", "Using personal days",
            "A Personal Day is a calendar-based symbolic prompt. It does not predict an outcome or identify auspicious or unsafe dates.")
    day_rows = [[_p("DAY", styles, "table_head"), _p("KEYWORD", styles, "table_head"), _p("OPTIONAL REFLECTION OR ACTIVITY", styles, "table_head")]]
    for value in range(1, 10):
        p = profile_for(value)
        day_rows.append([_p(str(value), styles, "table"), _p(p["keyword"], styles, "table"), _p(p["practice"], styles, "table")])
    story.append(_p("PERSONAL-DAY REFERENCE", styles, "section"))
    story.append(_table(day_rows, [1.0 * cm, 3.2 * cm, CONTENT_WIDTH - 4.2 * cm], palette, compact=True))
    example_rows = [[_p("DATE", styles, "table_head"), _p("PERSONAL MONTH", styles, "table_head"), _p("CALCULATION", styles, "table_head"), _p("DAY", styles, "table_head")]]
    example_rows += [[_p(item["date"], styles, "table"), _p(str(item["personal_month"]), styles, "table"), _p(item["calculation"], styles, "table"), _p(str(item["personal_day"]), styles, "table")] for item in report["personal_day_examples"]]
    story.append(_p("THREE WORKED EXAMPLES", styles, "section"))
    story.append(_table(example_rows, [3.0 * cm, 3.0 * cm, CONTENT_WIDTH - 7.3 * cm, 1.3 * cm], palette, compact=True))
    story.append(Spacer(1, 6))
    story.append(_card("USE TIMING AS A PROMPT, NEVER AS A RULE",
                       "Keep medical, financial, legal, family and professional decisions tied to actual constraints, evidence and qualified advice. Do not cancel important care or choose investment dates based on numerology.", CONTENT_WIDTH, styles, palette, accent="#D5A152"))
    luck = report["lucky_associations"]
    story.append(Spacer(1, 6))
    story.append(_card(
        "LUCKY DATES, COLORS & DIRECTIONS",
        f"Dates: {luck['dates']} Colors: {luck['colors']} Directions: {luck['directions']}",
        CONTENT_WIDTH, styles, palette,
    ))
    story.append(PageBreak())

    # Page 35: 30-day practical plan and precautions.
    _header(story, styles, "09 / Practical integration", "Remedies and a 30-day action plan",
            "Low-cost, optional practices use repeating numbers as themes. No remedy is claimed to alter future events or outcomes.")
    for item in report["action_plan"]:
        title = (
            f"WEEK {item['week']} / {item['source'].upper()} {item['display']} — "
            f"{item['keyword'].upper()}"
        )
        story.append(_card(title, item["action"], CONTENT_WIDTH, styles, palette))
        story.append(Spacer(1, 6))
    story.append(_card("OPTIONAL NUMBER-THEMED REFLECTIVE RITUALS",
                       "Use a short planning session, conversation or journal as a reminder if it is useful. Durations and rituals are optional prompts, not requirements.", CONTENT_WIDTH, styles, palette, accent="#2F806F"))
    story.append(Spacer(1, 6))
    story.append(_card("PRECAUTIONS",
                       "There is no evidence that name changes, gemstones, lucky colors, chants or paid remedies change personal outcomes. Do not spend money or change medical care, relationships, identity documents or important plans based solely on a numerology reading.", CONTENT_WIDTH, styles, palette, accent="#D5A152"))
    story.append(PageBreak())

    # Page 36: reproducible methodology and limitations.
    _header(story, styles, "10 / Calculation methodology", "How this report was calculated",
            "“Pythagorean-style” names this product's letter-mapping convention; it does not imply scientific validation. Numerology schools differ, so the rules below define this report's method.")
    story.append(_p("CORE AND NAME-NUMBER RULES", styles, "section"))
    story.append(_p(report["methodology"]["core_and_name"], styles, "body_tight"))
    story.append(_p("CYCLES AND TIMING RULES", styles, "section"))
    story.append(_p(report["methodology"]["cycles"], styles, "body_tight"))
    story.append(_p("SPECIAL-NUMBER RULES", styles, "section"))
    story.append(_p(report["methodology"]["special_numbers"], styles, "body_tight"))
    story.append(Spacer(1, 5))
    story.append(_card("INTERPRETATION AND LIMITATIONS", report["methodology"]["interpretation"], CONTENT_WIDTH, styles, palette, accent="#D5A152"))

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        leftMargin=1.6 * cm,
        rightMargin=1.6 * cm,
        topMargin=1.45 * cm,
        bottomMargin=1.65 * cm,
        title=f"Personal Numerology Report - {profile['forecast_year']} - {profile['name']}",
        author="WhatHoroscope",
        subject="Numerology report using a product-defined Pythagorean-style convention",
    )
    rendered_pages: list[int] = []
    on_page = _on_page(branding, palette, prepared_date, rendered_pages)
    document.build(story, onFirstPage=on_page, onLaterPages=on_page)
    page_count = len(rendered_pages)
    if page_count != EXPECTED_PAGE_COUNT:
        raise ValueError(
            f"Numerology report layout produced {page_count} pages; expected {EXPECTED_PAGE_COUNT}."
        )
    return str(target)
