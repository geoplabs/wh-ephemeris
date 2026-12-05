"""Designed, deterministic ReportLab layout for the medium career report."""

from __future__ import annotations

# Included in API request fingerprints so deployments with a revised layout
# cannot return an earlier cached PDF for the same customer request.
CAREER_PDF_LAYOUT_VERSION = "career-pdf-layout-2.8.41"

from html import escape
from math import cos, radians, sin
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from .aspects import DEFAULT_ORB
from .career_house_system import midheaven_house_relationship
from .career_symbols import (
    ASPECT_ANGLES, ASPECT_CODEPOINTS, FONT_FILES, HOUSE_ICON_CODEPOINTS, HOUSE_ROMAN, HOUSE_THEMES,
    ZODIAC_NAMES, ZODIAC_CODEPOINTS, planet_glyph,
    planet_key, symbol_font, verify_symbol_fonts, wheel_body_positions,
)
from .reportlab_branding import (
    brand_logo_path,
    draw_report_footer,
    register_reportlab_fonts,
    report_palette,
)


def render_career_reportlab(
    career_forecast: Dict[str, Any], out: Path, branding: Dict[str, Any]
) -> str:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfdoc, pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (
        Flowable,
        Image as RLImage,
        KeepTogether,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    vm = career_forecast or {}
    report = vm.get("report_content") or {}
    easy_english = bool(report.get("plain_english") or report.get("career_story"))
    visuals = report.get("visuals") or {}
    header = vm.get("header") or {}
    profile = vm.get("career_profile") or {}
    positions = report.get("planetary_positions") or []
    aspects = report.get("aspects") or []
    palette = report_palette((branding or {}).get("primary_hex"))
    red = colors.HexColor(palette["primary"])
    navy = colors.HexColor(palette["navy"])
    # Keep small captions and technical notes readable after grayscale
    # printing (the previous value fell below 4.5:1 on the warm paper card).
    muted = colors.HexColor(palette["muted"])
    ink = colors.HexColor(palette["ink"])
    line = colors.HexColor(palette["line"])
    paper = colors.HexColor(palette["paper"])
    pale_blue = colors.HexColor(palette["pale_blue"])

    verify_symbol_fonts()
    register_reportlab_fonts()
    for name, path in FONT_FILES.items():
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(path)))
    base = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle(
            "CareerCoverTitle", parent=base["Title"], fontName="LibreBaskerville-Bold",
            fontSize=31, leading=37, alignment=TA_LEFT, textColor=navy, spaceAfter=8,
        ),
        "heading": ParagraphStyle(
            "CareerSectionHeading", parent=base["Heading1"], fontName="LibreBaskerville-Bold",
            fontSize=22, leading=27, textColor=navy, spaceBefore=1, spaceAfter=6,
            keepWithNext=True,
        ),
        "subheading": ParagraphStyle(
            "CareerSubheading", parent=base["Heading2"], fontName="Inter-Bold",
            fontSize=11.2, leading=14, textColor=red, spaceBefore=4, spaceAfter=3,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "CareerBody", parent=base["BodyText"], fontName="Inter",
            fontSize=10.4, leading=14.4, textColor=ink, spaceAfter=5,
        ),
        "story": ParagraphStyle(
            "CareerConnectedStory", parent=base["BodyText"], fontName="Inter",
            fontSize=11, leading=15.8, textColor=ink, spaceAfter=7,
        ),
        "small": ParagraphStyle(
            "CareerSmall", parent=base["BodyText"], fontName="Inter",
            fontSize=10.0, leading=13, textColor=muted, spaceAfter=2,
        ),
        "executive_inline": ParagraphStyle(
            "CareerExecutiveInline", parent=base["BodyText"], fontName="Inter",
            fontSize=10.0, leading=12.2, textColor=ink, spaceAfter=0.8,
        ),
        "label": ParagraphStyle(
            "CareerLabel", parent=base["BodyText"], fontName="Inter-Bold",
            fontSize=9.3, leading=11, textColor=muted, spaceAfter=3,
        ),
        "cover": ParagraphStyle(
            "CareerCoverDeck", parent=base["BodyText"], fontName="Inter",
            fontSize=12.5, leading=17, textColor=muted, spaceAfter=7,
        ),
        "cover_name": ParagraphStyle(
            "CareerCoverName", parent=base["Heading1"], fontName="LibreBaskerville-Bold",
            fontSize=23, leading=28, textColor=navy, spaceAfter=4,
        ),
        "diagram": ParagraphStyle(
            "CareerDiagramText", parent=base["BodyText"], fontName="Inter",
            fontSize=10.0, leading=13, textColor=ink, spaceAfter=1,
        ),
        "diagram_bold": ParagraphStyle(
            "CareerDiagramBold", parent=base["BodyText"], fontName="Inter-Bold",
            fontSize=10.0, leading=13, textColor=navy, spaceAfter=1,
        ),
    }
    for label, foreground, background in (
        ("supportive", "#20573A", "#E6F1EB"), ("mixed", "#274C70", "#E8EEF4"),
        ("demanding", "#854D0E", "#FEF3C7"), ("emphasis_only", "#46515D", "#ECEDEF"),
        ("no_clear_signal", "#46515D", "#ECEDEF"), ("unavailable", "#46515D", "#ECEDEF"),
    ):
        styles["month_" + label] = ParagraphStyle(
            "CareerMonth" + label.title(), parent=styles["diagram_bold"],
            textColor=colors.HexColor(foreground), backColor=colors.HexColor(background),
            borderPadding=4, spaceBefore=2, spaceAfter=7,
        )
    for label, foreground, background in (
        ("converging", "#1E3A5F", "#E8EEF5"),
        ("partial_activation", "#854D0E", "#FEF3C7"),
        ("no_activation", "#475569", "#F1F5F9"),
        ("transit_only", "#475569", "#F1F5F9"),
        ("insufficient_data", "#475569", "#F1F5F9"),
    ):
        styles["event_" + label] = ParagraphStyle(
            "CareerEvent" + label.title().replace("_", ""),
            parent=styles["diagram_bold"], fontName="Inter-Bold", fontSize=8.2,
            leading=10, textColor=colors.HexColor(foreground),
            backColor=colors.HexColor(background), borderPadding=3,
            spaceBefore=1, spaceAfter=3,
        )

    def safe(value: Any, fallback: str = "") -> str:
        if value in (None, ""):
            return fallback
        return escape(str(value)).replace("\n", "<br/>")

    def p(value: Any, style: str = "body", fallback: str = "") -> Paragraph:
        return Paragraph(safe(value, fallback), styles[style])

    def short(value: Any, limit: int = 520) -> str:
        text = str(value or "").strip()
        if len(text) <= limit:
            return text
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if end >= int(limit * 0.62):
            return cut[:end + 1]
        return cut.rsplit(" ", 1)[0].rstrip(" ,;:") + "..."

    def heading(number: str, title: str, deck: str, eyebrow: Optional[str] = None) -> List[Any]:
        heading_system = str(
            (report.get("header") or {}).get("system")
            or (report.get("event_forecast") or {}).get("system")
            or ""
        ).casefold()
        separator = " - " if heading_system == "western" else " / "
        parts = [
            p(f"{number}{separator}{(eyebrow or title).upper()}", "label"),
            p(title, "heading"),
        ]
        if deck:
            parts.append(p(deck, "small"))
        parts.append(Spacer(1, 5))
        return [KeepTogether(parts)]

    def panel(
        contents: List[Any], width: float, *, accent: bool = False,
        fill: Any = colors.white, compact: bool = False,
    ) -> Table:
        table = Table([[contents]], colWidths=[width])
        commands = [
            ("BACKGROUND", (0, 0), (-1, -1), fill),
            ("BOX", (0, 0), (-1, -1), 0.45, line),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 5 if compact else 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5 if compact else 8),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]
        if accent:
            commands.append(("LINEBEFORE", (0, 0), (0, -1), 2.5, red))
        table.setStyle(TableStyle(commands))
        return table

    def yoga_card(item: Dict[str, Any], width: float = None) -> Table:
        """Render one deterministic D1 yoga record without changing its status."""
        width = width or available_width
        status = str(item.get("status") or "unavailable")
        contents = [
            p(str(item.get("status_label") or status.replace("_", " ").capitalize()), "label"),
            p(item.get("title") or "Selected D1 combination", "diagram_bold"),
            p(item.get("llm_interpretation") or item.get("summary") or "No interpretation is available for this record.", "small"),
        ]
        evidence = [
            str(value.get("label") or "") for value in item.get("evidence") or []
            if isinstance(value, dict) and value.get("label")
        ]
        if evidence:
            contents.append(p("Calculated chart: " + "; ".join(evidence[:3]), "small"))
        unmet = [str(value) for value in item.get("unmet_conditions") or [] if value]
        if unmet:
            contents.append(p("Still missing or not met: " + "; ".join(unmet[:2]), "small"))
        return panel(
            contents, width, accent=status == "partial",
            fill=pale_blue if status == "formed" else paper,
            compact=True,
        )

    def wrapped_lines(value: Any, width: float, font_name: str, font_size: float) -> List[str]:
        from reportlab.lib.utils import simpleSplit
        return simpleSplit(str(value or ""), font_name, font_size, width)

    class CareerWheel(Flowable):
        """Vector natal wheel with calculated anchors and spaced symbol labels."""

        def __init__(self, chart: Dict[str, Any], size_cm: float = 10.7):
            super().__init__()
            self.chart = chart or {}
            self.width = size_cm * cm
            self.height = size_cm * cm

        def draw(self) -> None:
            cvs = self.canv
            cx, cy = self.width / 2, self.height / 2
            radius = min(self.width, self.height) * 0.45
            cvs.saveState()
            cvs.setStrokeColor(line)
            cvs.setLineWidth(0.8)
            cvs.circle(cx, cy, radius, stroke=1, fill=0)
            cvs.circle(cx, cy, radius * 0.72, stroke=1, fill=0)
            cvs.circle(cx, cy, radius * 0.46, stroke=1, fill=0)
            cvs.setFont("NotoSymbols", 13)
            cvs.setFillColor(navy)
            for index, sign in enumerate(ZODIAC_NAMES):
                theta = radians(90 - index * 30)
                cvs.line(
                    cx + radius * 0.72 * cos(theta), cy + radius * 0.72 * sin(theta),
                    cx + radius * cos(theta), cy + radius * sin(theta),
                )
                mid = radians(90 - (index * 30 + 15))
                cvs.drawCentredString(cx + radius * 0.86 * cos(mid), cy + radius * 0.86 * sin(mid) - 4, chr(ZODIAC_CODEPOINTS[sign]))
            for house in self.chart.get("houses") or []:
                try:
                    longitude = float(house.get("cusp_lon")) % 360
                except (AttributeError, TypeError, ValueError):
                    continue
                theta = radians(90 - longitude)
                cvs.setStrokeColor(red)
                cvs.setLineWidth(0.55)
                cvs.line(cx + radius * 0.1 * cos(theta), cy + radius * 0.1 * sin(theta), cx + radius * 0.72 * cos(theta), cy + radius * 0.72 * sin(theta))
                mid = radians(90 - (longitude + 8) % 360)
                cvs.setFillColor(red)
                cvs.setFont("Inter-Bold", 8.7)
                try:
                    number = int(house.get("num"))
                except (TypeError, ValueError):
                    continue
                if 1 <= number <= 12:
                    cvs.drawCentredString(cx + radius * 0.23 * cos(mid), cy + radius * 0.23 * sin(mid) - 3, HOUSE_ROMAN[number - 1])
            for body, x, y, anchor_x, anchor_y in wheel_body_positions(self.chart.get("bodies") or []):
                glyph = planet_glyph(body.get("name"))
                color = red if planet_key(body.get("name")) in {"northnode", "southnode", "chiron"} else navy
                bx, by = cx + radius * x, cy + radius * y
                ax, ay = cx + radius * anchor_x, cy + radius * anchor_y
                cvs.setStrokeColor(colors.HexColor("#AAB5BF"))
                cvs.setLineWidth(0.55)
                cvs.line(ax, ay, bx, by)
                cvs.setFillColor(color)
                cvs.circle(ax, ay, 1.8, stroke=0, fill=1)
                cvs.setFillColor(colors.white)
                cvs.setStrokeColor(color)
                cvs.setLineWidth(1)
                cvs.circle(bx, by, 8.7, stroke=1, fill=1)
                cvs.setFillColor(color)
                cvs.setFont(symbol_font(glyph), 11.2)
                cvs.drawCentredString(bx, by - 3.6, glyph)
            for key, label, color in (("ascendant", "ASC", red), ("mc", "MC", muted)):
                try:
                    theta = radians(90 - float((self.chart.get("angles") or {})[key]) % 360)
                except (KeyError, TypeError, ValueError):
                    continue
                cvs.setFillColor(color)
                cvs.setFont("Inter-Bold", 9)
                cvs.drawCentredString(cx + radius * 1.00 * cos(theta), cy + radius * 1.00 * sin(theta) - 3, label)
            cvs.restoreState()

    class CareerSignature(Flowable):
        def __init__(self, data: Dict[str, Any]):
            super().__init__()
            self.data = data
            self.width = 17.8 * cm
            self.height = 3.0 * cm

        def draw(self) -> None:
            cvs = self.canv
            cvs.saveState()
            gap, card_w, card_h = 5, (self.width - 10) / 3, self.height - 2
            for index, row in enumerate(self.data.get("signature_rows") or []):
                x = index * (card_w + gap)
                y = 1
                cvs.setFillColor(paper)
                cvs.setStrokeColor(line)
                cvs.roundRect(x, y, card_w, card_h, 5, stroke=1, fill=1)
                cvs.setFillColor(navy)
                cvs.setFont("Inter-Bold", 9.2)
                cvs.drawString(x + 7, y + card_h - 11, str(row.get("label") or "Chart factor"))
                cvs.setFillColor(muted)
                cvs.setFont("Inter", 9)
                cvs.drawString(x + 7, y + card_h - 25, "CALCULATED FACTORS")
                lines = wrapped_lines(row.get("evidence"), card_w - 14, "Inter", 9)
                for line_index, line_text in enumerate(lines[:2]):
                    cvs.drawString(x + 7, y + card_h - 36 - line_index * 10, line_text)
                cvs.setStrokeColor(line)
                cvs.setLineWidth(0.6)
                cvs.line(x + 7, y + 31, x + card_w - 7, y + 31)
                cvs.setFillColor(red)
                cvs.setFont("Inter-Bold", 9)
                cvs.drawString(x + 7, y + 20, "TRADITIONAL THEME")
                cvs.setFillColor(navy)
                cvs.setFont("Inter", 9.2)
                cue_lines = wrapped_lines(row.get("traditional_cues"), card_w - 14, "Inter", 9)
                if cue_lines:
                    cvs.drawString(x + 7, y + 8, cue_lines[0])
            cvs.restoreState()

    class CoverMotif(Flowable):
        """Quiet branded orbital illustration to balance the cover whitespace."""

        def __init__(self):
            super().__init__()
            self.width = 17.8 * cm
            self.height = 5.2 * cm

        def draw(self) -> None:
            cvs = self.canv
            cx, cy = self.width / 2, self.height / 2
            cvs.saveState()
            cvs.setStrokeColor(line)
            cvs.setLineWidth(0.8)
            for radius in (19, 38, 57):
                cvs.circle(cx, cy, radius, stroke=1, fill=0)
            cvs.setStrokeColor(colors.HexColor("#E7D7D7"))
            cvs.setLineWidth(0.55)
            for index in range(12):
                angle = radians(index * 30)
                cvs.line(
                    cx + 51 * cos(angle), cy + 51 * sin(angle),
                    cx + 57 * cos(angle), cy + 57 * sin(angle),
                )
            cvs.setStrokeColor(red)
            cvs.setLineWidth(1.1)
            cvs.arc(cx - 72, cy - 34, cx + 72, cy + 34, 18, 158)
            for x, y, radius, color in (
                (cx - 45, cy + 9, 3.2, red), (cx + 30, cy + 23, 2.8, navy),
                (cx + 52, cy - 15, 2.4, muted), (cx - 8, cy - 37, 2.2, red),
            ):
                cvs.setFillColor(color)
                cvs.circle(x, y, radius, stroke=0, fill=1)
            cvs.restoreState()

    class HouseDistribution(Flowable):
        """Compact house grid with named glyph chips and a semantic legend."""

        def __init__(self, data: Dict[str, Any]):
            super().__init__()
            self.rows = data.get("house_distribution") or []
            self.width = 17.8 * cm
            self.height = 8.4 * cm

        def draw(self) -> None:
            cvs = self.canv
            cvs.saveState()
            cvs.setFillColor(navy)
            cvs.setFont("NotoSymbols2", 11)
            cvs.drawString(2, self.height - 11, chr(0x2609))
            cvs.setFont("Inter", 9.3)
            cvs.drawString(17, self.height - 11, "Planet")
            cvs.setFillColor(red)
            cvs.setFont("NotoSymbols", 11)
            cvs.drawString(87, self.height - 11, chr(0x260A))
            cvs.setFillColor(navy)
            cvs.setFont("Inter", 9.3)
            cvs.drawString(103, self.height - 11, "Chart point (nodes / Chiron)")
            gap = 5
            card_w = (self.width - 2 * gap) / 3
            card_h = 46
            top = self.height - 21
            for index, row in enumerate(self.rows[:12]):
                col, grid_row = index % 3, index // 3
                x = col * (card_w + gap)
                y = top - (grid_row + 1) * (card_h + gap)
                number = int(row.get("house") or index + 1)
                cvs.setFillColor(colors.white)
                cvs.setStrokeColor(line)
                cvs.roundRect(x, y, card_w, card_h, 4, stroke=1, fill=1)
                cvs.setFillColor(red)
                cvs.setFont("Inter-Bold", 10)
                cvs.drawString(x + 7, y + card_h - 11, HOUSE_ROMAN[number - 1])
                cvs.setFillColor(navy)
                cvs.setFont("Inter-Bold", 9.1)
                cvs.drawString(x + 33, y + card_h - 11, HOUSE_THEMES[number - 1])
                icon = chr(HOUSE_ICON_CODEPOINTS[number - 1])
                cvs.setFillColor(muted)
                cvs.setFont(symbol_font(icon), 11)
                cvs.drawCentredString(x + card_w - 12, y + card_h - 12, icon)
                chip_x, chip_y = x + 7, y + 17
                names = list(row.get("planets") or []) + list(row.get("points") or [])
                for name in names:
                    glyph = planet_glyph(name)
                    if not glyph:
                        continue
                    chip_color = red if planet_key(name) in {"northnode", "southnode", "chiron"} else navy
                    label = str(name)
                    chip_w = 17 + pdfmetrics.stringWidth(label, "Inter", 9) + 7
                    if chip_x + chip_w > x + card_w - 5:
                        chip_x, chip_y = x + 7, chip_y - 16
                    if chip_y < y + 1:
                        break
                    cvs.setFillColor(colors.white)
                    cvs.setStrokeColor(chip_color)
                    cvs.roundRect(chip_x, chip_y, chip_w, 14, 7, stroke=1, fill=1)
                    cvs.setFillColor(chip_color)
                    cvs.setFont(symbol_font(glyph), 11)
                    cvs.drawCentredString(chip_x + 9, chip_y + 2.5, glyph)
                    cvs.setFillColor(navy)
                    cvs.setFont("Inter", 9)
                    cvs.drawString(chip_x + 17, chip_y + 3.2, label)
                    chip_x += chip_w + 3
                if not names:
                    cvs.setFillColor(muted)
                    cvs.setFont("Inter", 9)
                    cvs.drawString(x + 7, y + 17, "No listed placements")
            cvs.setFillColor(muted)
            cvs.setFont("Inter", 9)
            cvs.drawString(0, 0, "Placement concentration describes the chart; it does not measure ability or predict career outcomes.")
            cvs.restoreState()

    class AspectNetwork(Flowable):
        def __init__(self, data: List[Dict[str, Any]]):
            super().__init__()
            self.aspects = data[:4]
            self.width = 17.8 * cm
            self.height = 5.55 * cm

        def draw(self) -> None:
            cvs = self.canv
            cvs.saveState()
            if not self.aspects:
                cvs.setFillColor(muted)
                cvs.setFont("Inter", 10)
                cvs.drawString(4, self.height - 20, "No validated major natal aspects were supplied for this chart.")
                cvs.restoreState()
                return
            row_h = (self.height - 4) / len(self.aspects)
            for index, aspect in enumerate(self.aspects):
                y = self.height - (index + 1) * row_h + 3
                kind = str(aspect.get("type") or "").casefold()
                stroke = red if kind in {"square", "opposition"} else navy
                aspect_glyph = chr(ASPECT_CODEPOINTS[kind]) if kind in ASPECT_CODEPOINTS else ""
                angle_label = f" {ASPECT_ANGLES[kind]}°" if kind in ASPECT_ANGLES else ""
                cvs.setFillColor(colors.white)
                cvs.setStrokeColor(line)
                cvs.roundRect(0, y, 83, row_h - 5, 4, stroke=1, fill=1)
                cvs.roundRect(self.width - 83, y, 83, row_h - 5, 4, stroke=1, fill=1)
                cvs.setFillColor(navy)
                cvs.setFont("Inter-Bold", 9.2)
                cvs.drawCentredString(41.5, y + (row_h - 5) / 2 - 3, str(aspect.get("p1") or ""))
                cvs.drawCentredString(self.width - 41.5, y + (row_h - 5) / 2 - 3, str(aspect.get("p2") or ""))
                mid = self.width / 2
                cvs.setStrokeColor(stroke)
                cvs.setLineWidth(1.2)
                cvs.line(86, y + (row_h - 5) / 2, mid - 66, y + (row_h - 5) / 2)
                cvs.line(mid + 66, y + (row_h - 5) / 2, self.width - 86, y + (row_h - 5) / 2)
                cvs.setFillColor(colors.white)
                cvs.setStrokeColor(stroke)
                cvs.roundRect(mid - 66, y + 2, 132, row_h - 9, 8, stroke=1, fill=1)
                cvs.setFillColor(stroke)
                if aspect_glyph:
                    cvs.setFont(symbol_font(aspect_glyph), 12)
                    cvs.drawCentredString(mid - 48, y + row_h / 2 - 2, aspect_glyph)
                cvs.setFont("Inter-Bold", 9)
                cvs.drawCentredString(mid + 9, y + row_h / 2 + 2, str(aspect.get("type") or "").capitalize() + angle_label)
                cvs.setFillColor(navy)
                cvs.setFont("Inter", 9)
                cvs.drawCentredString(mid, y + row_h / 2 - 10, f"{aspect.get('orb_display') or 'Orb unavailable'} orb")
            cvs.restoreState()

    class CompetencyLadder(Flowable):
        def __init__(self, stages: List[Dict[str, Any]]):
            super().__init__()
            self.stages = stages[:4]
            self.width = 17.8 * cm
            heights = [61 + index * 12 for index in range(max(1, len(self.stages)))]
            self.height = max(heights) + 20

        def draw(self) -> None:
            cvs = self.canv
            cvs.saveState()
            count = max(1, len(self.stages))
            gap = 7
            card_w = (self.width - gap * (count - 1)) / count
            heights = [61 + index * 12 for index in range(count)]
            max_height = max(heights)
            baseline = 14
            for index, stage in enumerate(self.stages):
                x = index * (card_w + gap)
                height = heights[index]
                y = baseline + max_height - height
                cvs.setFillColor(paper if index % 2 == 0 else colors.white)
                cvs.setStrokeColor(red if index == 2 else line)
                cvs.setLineWidth(1.3 if index == 2 else 0.6)
                cvs.roundRect(x, y, card_w, height, 5, stroke=1, fill=1)
                cvs.setFillColor(red if index == 2 else navy)
                cvs.setFont("Inter-Bold", 9.1)
                title_lines = wrapped_lines(stage.get("stage"), card_w - 14, "Inter-Bold", 9.1)
                ty = y + height - 14
                for title_line in title_lines[:2]:
                    cvs.drawString(x + 7, ty, title_line)
                    ty -= 11
                cvs.setFillColor(muted)
                cvs.setFont("Inter", 9)
                for competency in stage.get("competencies") or []:
                    lines = wrapped_lines("-  " + str(competency), card_w - 14, "Inter", 9)
                    for competency_line in lines[:2]:
                        if ty < y + 6:
                            break
                        cvs.drawString(x + 7, ty, competency_line)
                        ty -= 11
                if index < count - 1:
                    cvs.setStrokeColor(red)
                    cvs.setLineWidth(1.2)
                    x2 = x + card_w + 2
                    cvs.line(x2, y + height / 2, x2 + 4, y + height / 2)
            cvs.restoreState()

    class CareerRoadmap(Flowable):
        def __init__(self, stages: List[Dict[str, Any]]):
            super().__init__()
            self.stages = stages[:4]
            self.width = 17.8 * cm
            count = max(1, len(self.stages))
            gap = 7
            card_w = (self.width - gap * (count - 1)) / count
            needed_heights = []
            for stage in self.stages:
                title_lines = wrapped_lines(stage.get("title"), card_w - 14, "Inter-Bold", 9.1)[:2]
                action_lines = wrapped_lines(stage.get("action"), card_w - 14, "Inter", 9)[:7]
                evidence_lines = wrapped_lines(
                    "Evidence: " + str(stage.get("evidence") or "review progress"),
                    card_w - 14,
                    "Inter-Bold",
                    9,
                )[:3]
                needed_heights.append(
                    82 + len(title_lines) * 11 + len(action_lines) * 10 + len(evidence_lines) * 10
                )
            self.height = max(5 * cm, max(needed_heights, default=0))

        def draw(self) -> None:
            cvs = self.canv
            cvs.saveState()
            count = max(1, len(self.stages))
            gap = 7
            card_w = (self.width - gap * (count - 1)) / count
            top = self.height - 6
            cvs.setStrokeColor(line)
            cvs.setLineWidth(1.5)
            cvs.line(card_w / 2, top - 13, self.width - card_w / 2, top - 13)
            for index, stage in enumerate(self.stages):
                x = index * (card_w + gap)
                center = x + card_w / 2
                cvs.setFillColor(red if index == 0 else navy)
                cvs.circle(center, top - 13, 5, stroke=0, fill=1)
                cvs.setFont("Inter-Bold", 9)
                cvs.drawCentredString(center, top + 2, str(stage.get("range") or "No dates assigned"))
                y = top - 33 - 4
                card_h = y - 4
                cvs.setFillColor(colors.white)
                cvs.setStrokeColor(line)
                cvs.roundRect(x, 4, card_w, card_h, 5, stroke=1, fill=1)
                cvs.setFillColor(red)
                cvs.setFont("Inter-Bold", 9)
                cvs.drawString(x + 7, y - 12, str(stage.get("quarter") or f"Stage {index + 1}"))
                cvs.setFillColor(navy)
                cvs.setFont("Inter-Bold", 9.1)
                title_lines = wrapped_lines(stage.get("title"), card_w - 14, "Inter-Bold", 9.1)
                text_y = y - 25
                for title_line in title_lines[:2]:
                    cvs.drawString(x + 7, text_y, title_line)
                    text_y -= 11
                cvs.setFillColor(muted)
                cvs.setFont("Inter", 9)
                action_lines = wrapped_lines(stage.get("action"), card_w - 14, "Inter", 9)
                for action_line in action_lines[:7]:
                    cvs.drawString(x + 7, text_y, action_line)
                    text_y -= 10
                cvs.setFillColor(navy)
                cvs.setFont("Inter-Bold", 9)
                evidence_lines = wrapped_lines("Evidence: " + str(stage.get("evidence") or "review progress"), card_w - 14, "Inter-Bold", 9)
                text_y -= 3
                for evidence_line in evidence_lines[:3]:
                    if text_y > 8:
                        cvs.drawString(x + 7, text_y, evidence_line)
                        text_y -= 10
            cvs.restoreState()

    class ReportCanvas(Canvas):
        def __init__(self, *args: Any, **kwargs: Any):
            super().__init__(*args, **kwargs)
            recipient = report.get("display_name") or header.get("name") or "Personal Report"
            self.setTitle(f"Career Pathways | {recipient} | WhatHoroscope")
            self.setAuthor("WhatHoroscope")
            self.setSubject("Personalized career interpretation and practical development guide")
            self.setCreator("WhatHoroscope")
            self.setKeywords("career, vocation, work style, natal chart, career planning")
            self._doc.Catalog.Lang = pdfdoc.PDFString("en-US")

        def beginText(self, x: float = 0, y: float = 0, direction: Any = None) -> Any:
            obj = super().beginText(x, y, direction=direction)
            obj.setCharSpace(0)
            return obj

    class CareerDoc(SimpleDocTemplate):
        def afterFlowable(self, flowable: Any) -> None:
            # Section headings are wrapped in KeepTogether so their eyebrow,
            # title, and deck do not become separated at a page boundary.
            # ReportLab calls afterFlowable on that wrapper, so inspect its
            # contents when creating bookmarks for section titles.
            heading_paragraphs = (
                [flowable]
                if isinstance(flowable, Paragraph)
                else [
                    item for item in getattr(flowable, "_content", [])
                    if isinstance(item, Paragraph)
                ]
            )
            title_paragraph = next(
                (item for item in heading_paragraphs if item.style.name == styles["title"].name),
                None,
            )
            section_heading = next(
                (item for item in heading_paragraphs if item.style.name == styles["heading"].name),
                None,
            )
            if title_paragraph is not None:
                self.canv.bookmarkPage("career-cover")
                self.canv.addOutlineEntry("Career Pathways", "career-cover", level=0, closed=False)
            elif section_heading is not None:
                index = getattr(self, "_section_index", 0) + 1
                self._section_index = index
                key = f"career-section-{index}"
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(section_heading.getPlainText(), key, level=0, closed=False)

    doc = CareerDoc(
        str(out), pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm,
        topMargin=1.55 * cm, bottomMargin=1.7 * cm,
        title=f"Career Pathways | {report.get('display_name') or header.get('name') or 'Personal Report'} | WhatHoroscope",
        author="WhatHoroscope",
    )
    story: List[Any] = []
    available_width = A4[0] - doc.leftMargin - doc.rightMargin
    display_name = report.get("display_name") or " ".join(str(header.get("name") or "Career report reader").split()).title()
    long_display_name = len(str(display_name)) > 60
    cover_name_style = "cover_name"
    if long_display_name:
        styles["cover_name_long"] = ParagraphStyle(
            "CareerCoverNameLong", parent=styles["cover_name"],
            fontSize=16, leading=20, spaceAfter=3,
        )
        cover_name_style = "cover_name_long"
    birth = report.get("birth_details") or {}
    is_western = str(header.get("system") or "").strip().lower() == "western"
    is_vedic = bool(report.get("is_vedic") or str(header.get("system") or "").strip().lower() == "vedic")
    event_forecast = report.get("event_forecast") or {}
    western_timing_section = str(header.get("system") or event_forecast.get("system") or "").lower() == "western"
    reader_content = report.get("reader_content") or {}
    career_context_model = (
        report.get("career_normalization")
        or visuals.get("career_normalization")
        or (report.get("executive_reading") or {}).get("career_normalization")
        or {}
    )
    supplied_career_context = bool(career_context_model.get("professional_context_supplied"))
    from .career_reader_content import CAREER_READER_VERSION
    if (is_vedic and not reader_content.get("planning")) or (
        supplied_career_context and reader_content.get("version") != CAREER_READER_VERSION
    ):
        from .career_reader_content import build_career_reader_content
        reader_content = build_career_reader_content(vm, report)
    western_cover = report.get("western_cover") or {}

    def format_cover_date(value: Any) -> str:
        from datetime import datetime

        raw = str(value or "").strip()
        for pattern in ("%Y-%m-%d", "%d %B %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(raw, pattern).strftime("%d %B %Y").lstrip("0")
            except ValueError:
                continue
        return raw

    def western_birth_time() -> str:
        from datetime import date, datetime
        from zoneinfo import ZoneInfo

        raw_time = str(birth.get("time") or "").strip()
        if not raw_time or not birth.get("time_known", header.get("time_known", True)):
            return "Birth time not supplied"
        parsed_time = None
        for pattern in ("%H:%M:%S", "%H:%M"):
            try:
                parsed_time = datetime.strptime(raw_time, pattern).time()
                break
            except ValueError:
                continue
        if parsed_time is None:
            return str(report.get("birth_time_display") or raw_time)
        birth_day = None
        try:
            birth_day = date.fromisoformat(str(birth.get("date") or ""))
        except ValueError:
            pass
        parsed = datetime.combine(birth_day or datetime.now().date(), parsed_time)
        timezone_name = str(birth.get("timezone") or "").strip()
        suffix = ""
        if timezone_name:
            try:
                suffix = f" {parsed.replace(tzinfo=ZoneInfo(timezone_name)).tzname()}"
            except Exception:
                suffix = ""
        return parsed.strftime("%I:%M %p").lstrip("0") + suffix

    def western_focus() -> Optional[str]:
        if western_cover.get("focus"):
            return str(western_cover["focus"])
        aspiration = " ".join(
            str(item) for item in report.get("professional_context") or []
            if str(item).lower().startswith(("primary aspiration:", "preferred path:"))
        ).lower()
        if not aspiration:
            return None
        if "promotion" in aspiration and any(word in aspiration for word in ("lead", "manager", "director", "grow", "advance")):
            return "Promotion and leadership advancement"
        if "promotion" in aspiration or "advance" in aspiration:
            return "Career advancement"
        if any(word in aspiration for word in ("change job", "job change", "new role", "switch", "move")):
            return "Career change and role fit"
        if "lead" in aspiration or "manager" in aspiration or "director" in aspiration:
            return "Leadership growth"
        return None

    def western_forecast_period() -> str:
        if western_cover.get("forecast_period"):
            return str(western_cover["forecast_period"])
        forecast = report.get("monthly_forecast") or {}
        months = forecast.get("months") or []
        if not months:
            return str(forecast.get("horizon_title") or "Selected planning horizon")
        start = format_cover_date(months[0].get("start_date"))
        end = format_cover_date(months[-1].get("end_date"))
        if start and end:
            return f"{start} to {end}"
        return str(forecast.get("horizon_title") or "Selected planning horizon")

    def footer(canvas: Any, document: Any) -> None:
        as_of_date = str(
            western_cover.get("prepared_date")
            if is_western and western_cover.get("prepared_date")
            else report.get("generated_at") or "date unavailable"
        )
        if is_western or is_vedic:
            report_label = (
                "CAREER PATHWAYS  /  VEDIC PERSONALIZED REPORT"
                if is_vedic else "CAREER PATHWAYS  /  WESTERN PERSONALIZED REPORT"
            )
            draw_report_footer(
                canvas,
                width=A4[0],
                height=A4[1],
                prepared_date=as_of_date,
                page_number=document.page,
                report_label=report_label,
                primary_hex=palette["primary"],
            )
        else:
            canvas.saveState()
            canvas.setStrokeColor(red)
            canvas.setLineWidth(0.65)
            canvas.line(1.6 * cm, 1.25 * cm, A4[0] - 1.6 * cm, 1.25 * cm)
            canvas.setFillColor(muted)
            canvas.setFont("Inter", 9)
            canvas.drawString(
                1.6 * cm, 0.88 * cm,
                f"WhatHoroscope  |  Private report  |  As of {as_of_date}",
            )
            if document.page > 1:
                canvas.setFillColor(navy)
                canvas.setFont("Inter-Bold", 8.8)
                canvas.drawRightString(A4[0] - 1.6 * cm, 0.88 * cm, str(document.page))
            canvas.restoreState()

    # 1. Cover. Keep Western and Vedic reports on the same branded template,
    # while naming the zodiac, house system, and ayanamsha actually used.
    logo_path = brand_logo_path(branding)
    if logo_path:
        logo = RLImage(str(logo_path), width=3.8 * cm, height=1.42 * cm)
        logo.hAlign = "LEFT"

    if is_western:
        if logo_path and logo_path.exists():
            story.extend([Spacer(1, 0.08 * cm), logo, Spacer(1, 0.34 * cm)])
        western_style = str(header.get("system") or "Western").strip().title()
        zodiac_style = str(header.get("zodiac") or "Tropical").replace("_", " ").title()
        house_style = str(header.get("house_system") or "").replace("_", " ").title()
        chart_style = str(western_cover.get("chart_style") or "") or f"{western_style} Astrology  \u00b7  {zodiac_style} Zodiac"
        if house_style and not western_cover.get("chart_style"):
            chart_style += f"  \u00b7  {house_style} Houses"
        birth_date = str(western_cover.get("birth_date") or format_cover_date(birth.get("date") or report.get("birth_date_display")))
        birth_date = birth_date or "Birth date not provided"
        place_label = str(western_cover.get("place_label") or birth.get("place_label") or "Birthplace not provided").strip()
        place_label = place_label.title() if place_label else "Birthplace not provided"
        focus = western_focus()

        story.extend([
            p("PERSONALIZED WESTERN ASTROLOGY REPORT", "label"),
            Spacer(1, 0.10 * cm),
            p("CAREER\nPATHWAYS", "title"),
            Spacer(1, 0.08 * cm),
            p("An in-depth Western astrology analysis of your professional strengths, advancement opportunities and career timing.", "cover"),
            Spacer(1, 0.34 * cm),
            p("PREPARED EXCLUSIVELY FOR", "label"),
            Spacer(1, 0.08 * cm),
            p(display_name, cover_name_style),
            Spacer(1, 0.08 * cm),
            p(f"{birth_date}  \u00b7  {western_cover.get('birth_time') or western_birth_time()}", "body"),
            Spacer(1, 0.07 * cm),
            p(place_label, "body"),
            Spacer(1, 0.07 * cm),
            p(chart_style, "small"),
            Spacer(1, 0.06 * cm),
            p(f"Forecast: {western_forecast_period()}", "small"),
        ])
        if focus:
            story.extend([Spacer(1, 0.10 * cm), p(f"Career focus: {focus}.", "diagram_bold")])
        story.extend([
            Spacer(1, 0.30 * cm),
            panel([
                p("HOW TO READ YOUR REPORT", "label"),
                p("Discover what your birth chart suggests about your professional strengths, career opportunities and potential challenges. Use these insights alongside your experience and real-world circumstances to make informed career decisions.", "body"),
                p("Astrological interpretations are symbolic and do not guarantee career outcomes.", "small"),
            ], available_width, accent=True, fill=paper, compact=True),
        ])
        story.extend([Spacer(1, 0.45 * cm), PageBreak()])
    else:
        if logo_path and logo_path.exists():
            story.extend([Spacer(1, 0.08 * cm), logo, Spacer(1, 0.34 * cm)])
        calculation = report.get("calculation") or {}
        vedic_system = str(header.get("system") or "Vedic").replace("_", " ").title()
        zodiac_style = str(header.get("zodiac") or "sidereal").replace("_", " ").title()
        house_style = str(header.get("house_system") or "").replace("_", " ").title()
        ayanamsha = str(calculation.get("ayanamsha_used") or header.get("ayanamsha") or "").replace("_", " ").title()
        method_parts = [f"{vedic_system} Astrology", f"{zodiac_style} Zodiac"]
        if ayanamsha:
            method_parts.append(f"{ayanamsha} Ayanamsha")
        if house_style:
            method_parts.append(f"{house_style} Houses")
        birth_date = format_cover_date(birth.get("date") or report.get("birth_date_display")) or "Birth date not provided"
        place_label = str(birth.get("place_label") or header.get("place_label") or "Birthplace not provided").strip()
        place_label = place_label.title() if place_label else "Birthplace not provided"
        story.extend([
            p("PERSONALIZED VEDIC ASTROLOGY REPORT", "label"),
            Spacer(1, 0.10 * cm),
            p("CAREER\nPATHWAYS", "title"),
            Spacer(1, 0.08 * cm),
            p("A sidereal Jyotisha reading of your professional themes, chart factors and selected career timing.", "cover"),
            Spacer(1, 0.34 * cm),
            p("PREPARED EXCLUSIVELY FOR", "label"),
            Spacer(1, 0.08 * cm),
            p(display_name, cover_name_style),
            Spacer(1, 0.08 * cm),
            p(f"{birth_date}  ·  {report.get('birth_time_display') or western_birth_time()}", "body"),
            Spacer(1, 0.07 * cm),
            p(place_label, "body"),
            Spacer(1, 0.07 * cm),
            p("  ·  ".join(method_parts), "small"),
            Spacer(1, 0.06 * cm),
            p(f"Forecast: {western_forecast_period()}", "small"),
            Spacer(1, 0.30 * cm),
            panel([
                p("HOW TO READ YOUR REPORT", "label"),
                p("Use these traditional chart themes as prompts for reflection and planning. Compare them with your experience, demonstrated skills and actual work options. They do not measure ability or guarantee a career outcome.", "body"),
            ], available_width, accent=True, fill=paper, compact=True),
        ])
        story.extend([Spacer(1, 0.45 * cm), PageBreak()])
        # Retain the former contents table only for the non-Western, non-Vedic
        # legacy report format. The Vedic cover now follows the Western cover.
        inside_rows = []
        if report.get("reader_content") and not report.get("is_vedic"):
            monthly_forecast = report.get("monthly_forecast") or {}
            event_forecast = report.get("event_forecast") or {}
            horizon_months = event_forecast.get("horizon_months") or monthly_forecast.get("horizon_months") or len(monthly_forecast.get("months") or [])
            forecast_title = f"{horizon_months}-month forecast and monthly event breakdown" if horizon_months else "Forecast and monthly event breakdown"
            inside_rows = [[p(left, "small"), p(right, "small")] for left, right in (
                ("01 - Report overview", "02 - Natal chart foundations and Planet Links"),
                ("03 - Career Aptitude and Promising Professional Fields", "04 - Professional Identity, Strengths and Working Style"),
                ("05 - Planetary Relationships and System-Specific Analysis", "06 - Career Paths, Leadership and Professional Growth"),
                ("07 - Work Environment, Earnings, Relationships and Mobility", "08 - Career Timing: Promotion, Job Change and Financial Growth"),
                ("09 - " + forecast_title, "10 - Career Planning Horizon and Practical Implications"),
                ("11 - Detailed Career Synthesis", "12 - Methodology, Calculation Notes and Optional Practices"),
            )]
        elif report.get("reader_content") and not is_vedic:
            monthly_forecast = report.get("monthly_forecast") or {}
            horizon_months = monthly_forecast.get("horizon_months") or len(monthly_forecast.get("months") or [])
            monthly_reading_label = f"{horizon_months} monthly readings" if horizon_months else "Monthly readings for the selected horizon"
            inside_rows = [[p(left, "small"), p(right, "small")] for left, right in (
                ("Your birth chart and career foundations", "Fields where your chart shows promise" if report.get("is_vedic") else "Career Aptitude and Promising Professional Fields"),
                ("Planet links and " + monthly_reading_label, "Promotion, job changes and money" if report.get("is_vedic") else "Career timing: promotion, job change and financial growth"),
                ("D9, D10, nakshatras and yogas" if report.get("is_vedic") else "Planet conditions and their combined effects", "Dated astrological planning"),
                ("Optional monthly remedies" if (report.get("monthly_forecast") or {}).get("remedies_enabled") else "Month-by-month astrological themes", "Detailed Career Synthesis"),
            )]
            inside_rows.append([
                p("Methodology, Calculation Notes and Optional Practices" if not report.get("is_vedic") else "About your reading", "small"),
                "",
            ])
        elif report.get("career_story") and not is_vedic:
            monthly_horizon_title = (report.get("monthly_forecast") or {}).get("horizon_title") or "Your selected planning horizon"
            inside_rows = [[p(left, "small"), p(right, "small")] for left, right in (
                ("Your direction and working style", "How the planet themes fit together"),
                ("Pay, pressure and working relationships", monthly_horizon_title + ", with clear labels"),
                ("Ideas, learning and practical examples", "The main career message"),
                ("Birth-chart positions and planet links", "Method and limits"),
            )]
        elif easy_english and not is_vedic:
            monthly_forecast = report.get("monthly_forecast") or {}
            monthly_horizon_title = monthly_forecast.get("horizon_title") or "Your selected planning horizon"
            inside_rows = [[p(left, "small"), p(right, "small")] for left, right in (
                ("Your birth chart, D9 and D10", "Planet meanings with work examples"),
                ("Planet links, nakshatras and yogas", monthly_horizon_title + ", with clear labels"),
                ("Pay, responsibilities and working relationships", "Your planning horizon and 90-day steps"),
                ("Career choices and the main message", "Calculation methods and limits"),
            )]
        if inside_rows:
            inside = Table(inside_rows, colWidths=[available_width / 2] * 2)
            inside.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("LINEBELOW", (0, 0), (-1, -1), 0.35, line),
                ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            story.append(inside)
            if not long_display_name:
                story.extend([Spacer(1, 0.25 * cm), CoverMotif()])
            story.append(PageBreak())

    # 2. Executive career reading: deterministic profession / achievement match,
    # then optional calculated timing or remaining evidence on a second page.
    executive_reading = report.get("executive_reading") or {}
    monthly_forecast = report.get("monthly_forecast") or {}
    event_forecast = report.get("event_forecast") or {}
    selected_months = event_forecast.get("horizon_months") or monthly_forecast.get("horizon_months")
    executive_period_label = f"{selected_months} months" if selected_months else "selected planning horizon"
    goal_supplied = bool(executive_reading.get("career_goal_supplied"))
    career_yoga_assessment = report.get("career_yoga_assessment") or executive_reading.get("career_yoga_assessment") or {}
    yoga_sections = career_yoga_assessment.get("section_rule_ids") or {}
    divisional_section_context = executive_reading.get("divisional_section_context") or {}
    executive_section_start = len(story)
    status_labels = {
        "strong_symbolic_alignment": "STRONG SYMBOLIC ALIGNMENT",
        "moderate_symbolic_alignment": "MODERATE SYMBOLIC ALIGNMENT",
        "mixed_indications": "MIXED SUPPORT AND TENSION",
        "limited_conventional_support": "LIMITED TRADITIONAL SUPPORT",
        "insufficient_data": "NOT ENOUGH RELIABLE CHART DATA",
    }
    if report.get("career_story"):
        status_labels.update({
            "strong_symbolic_alignment": "MANY MATCHING CHART THEMES",
            "moderate_symbolic_alignment": "SOME MATCHING CHART THEMES",
            "mixed_indications": "HELPFUL AND DEMANDING THEMES",
            "limited_conventional_support": "FEW MATCHING CHART THEMES",
            "insufficient_data": "NOT ENOUGH RELIABLE INFORMATION",
        })
    category = str(executive_reading.get("alignment") or "insufficient_data")
    verdict = status_labels.get(category, status_labels["insufficient_data"])
    story.extend(heading(
        "01", f"{report.get('display_name') or header.get('name') or 'Your'}'s career outlook",
        (
            "D1 is the main career chart; Jyotisha D9 and D10 add separately labeled context later in the report."
            if divisional_section_context.get("applicable")
            else "What traditional astrology says about the career direction you chose."
        ),
    ))
    ambition = str(executive_reading.get("career_goal") or "No career goal was supplied")
    story.append(panel([
        p("YOUR CAREER GOAL", "label"),
        p(ambition, "subheading"),
        p("Time period | " + executive_period_label + " | " + str(executive_reading.get("tradition_label") or "Selected astrology method"), "small"),
    ], available_width, accent=True, fill=pale_blue, compact=True))
    story.append(Spacer(1, 4))
    story.append(p("THE SHORT ANSWER", "label"))
    story.append(panel([
        p(verdict, "label"),
        p(executive_reading.get("executive_answer") or "No astrological alignment conclusion is available.", "executive_inline"),
    ], available_width, accent=True, fill=paper, compact=True))

    profession_assessments = executive_reading.get("profession_assessments") or []
    achievement_assessments = executive_reading.get("achievement_assessments") or []
    profession_summary = []
    for assessment in profession_assessments[:2]:
        current_category = str(assessment.get("alignment_category") or "insufficient_data")
        profession_summary.append(p(
            f"{assessment.get('title')}: {status_labels.get(current_category, status_labels['insufficient_data'])}",
            "diagram_bold",
        ))
        if assessment.get("llm_interpretation"):
            profession_summary.append(p(assessment["llm_interpretation"], "small"))
    if not profession_summary:
        profession_summary = [p("There is not enough chart information for this career assessment.", "small")]
    outcome_summary = [p("SEPARATE ACHIEVEMENT GOAL", "label")]
    for assessment in achievement_assessments[:3]:
        current_category = str(assessment.get("alignment_category") or "insufficient_data")
        outcome_summary.append(p(
            f"{assessment.get('title')}: {status_labels.get(current_category, status_labels['insufficient_data'])}",
            "small",
        ))
        if assessment.get("llm_interpretation"):
            outcome_summary.append(p(assessment["llm_interpretation"], "small"))
    if not achievement_assessments:
        outcome_summary.append(p("No separate achievement was specified.", "small"))
    alignment_summary = Table([[profession_summary, outcome_summary]], colWidths=[available_width / 2] * 2)
    alignment_summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), pale_blue), ("BOX", (0, 0), (-1, -1), 0.4, line),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.extend([alignment_summary, Spacer(1, 4), p("CAREER-RELATED CHART THEMES", "label"), p("Traditional astrology symbols, not a measure of your ability.", "small")])
    prose_by_rule = {
        str(item.get("rule_id")): str(item.get("interpretation") or "")
        for item in executive_reading.get("factor_interpretations") or [] if isinstance(item, dict)
    }
    key_factors = executive_reading.get("ranked_key_indicators") or []
    for item in key_factors[:2]:
        relation_titles = list(dict.fromkeys(
            str(relation.get("title")) for relation in item.get("applies_to") or [] if relation.get("title")
        ))
        factor_evidence = item.get("evidence") or item.get("observed_evidence") or []
        evidence_labels = [str(evidence.get("label") or "") for evidence in factor_evidence]
        left = [
            p("POSSIBLE CHALLENGE" if item.get("polarity") == "tension" else {
                "matched": "TRADITIONAL MATCH", "partial": "PARTIAL MATCH",
                "contrasting": "POSSIBLE CHALLENGE", "non_prominent": "NOT PROMINENT",
            }.get(str(item.get("status") or "matched"), "CHART THEME").upper(), "label"),
            p(item.get("title"), "diagram_bold"),
            p(" | ".join(relation_titles), "small"),
        ]
        factor_prose = prose_by_rule.get(str(item.get("rule_id")))
        right = []
        if factor_prose or not executive_reading.get("llm_narrative_generated"):
            right.append(p(short(factor_prose or item.get("traditional_rationale"), 260), "small"))
        right.append(p(
            "Chart details | " + ("; ".join(evidence_labels[:2]) or str(item.get("evaluation_note") or "No clear match in this method.")),
            "small",
        ))
        factor = Table([[left, right]], colWidths=[4.3 * cm, available_width - 4.3 * cm])
        factor.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FBFAF7")),
            ("BOX", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(KeepTogether([factor, Spacer(1, 3)]))
    if not key_factors and not executive_reading.get("llm_narrative_generated"):
        story.append(p("There are no clear career-related chart themes to show from the available information.", "small"))
    if career_yoga_assessment.get("status") not in (None, "not_applicable"):
        story.append(panel([
            p("SELECTED JYOTISHA COMBINATIONS IN D1", "label"),
            p((career_yoga_assessment.get("summary") or {}).get("text") or "Selected D1 combinations were checked under the rule set described in the appendix.", "small"),
            p("These checks are separate from the profession-alignment result and are not career predictions.", "small"),
        ], available_width, accent=True, fill=pale_blue, compact=True))

    if executive_reading.get("page_two_required"):
        story.append(PageBreak())
        story.extend(heading(
            "01", "Career themes and timing",
            "More chart themes, career options and any timing calculated for your selected period.",
        ))

    role_guidance = executive_reading.get("role_direction_guidance") or []
    primary_guidance = role_guidance[0] if role_guidance else {}
    role_text = [p("CAREER THEMES IN THIS CHART", "label")]
    if executive_reading.get("llm_narrative_generated"):
        if primary_guidance.get("llm_interpretation"):
            role_text.append(p(primary_guidance["llm_interpretation"], "small"))
        evidence = primary_guidance.get("supporting_evidence") or []
        if evidence:
            role_text.append(p("Chart evidence | " + "; ".join(evidence[:2]), "small"))
    elif primary_guidance.get("role_contexts"):
        role_text.append(p("; ".join(str(item) for item in primary_guidance.get("role_contexts")[:3]), "small"))
        evidence = primary_guidance.get("supporting_evidence") or primary_guidance.get("supporting_indicators") or []
        role_text.append(p("Chart details | " + "; ".join(evidence[:2]), "small"))
    else:
        role_text.append(p(primary_guidance.get("not_supported_note") or "There are no clear chart themes for specific roles or industries.", "small"))
    daily_work = next((
        item for item in visuals.get("signature_rows") or []
        if item.get("label") == "Daily work conditions"
    ), None)
    work_style_content = [p("WORK-STYLE THEMES", "label")]
    work_style_themes = primary_guidance.get("work_style_themes") or []
    if executive_reading.get("llm_narrative_generated"):
        if executive_reading.get("llm_work_style_interpretation"):
            work_style_content.append(p(executive_reading["llm_work_style_interpretation"], "small"))
    elif work_style_themes:
        work_style_content.append(p("; ".join(work_style_themes[:3]), "small"))
    elif report.get("work_style"):
        work_style_content.append(p(short(report.get("work_style"), 180), "small"))
    elif daily_work:
        work_style_content.append(p(short(daily_work.get("traditional_cues"), 180), "small"))
    else:
        work_style_content.append(p("No chart-based work-style interpretation is available.", "small"))
    if daily_work:
        work_style_content.append(p("Work-related chart detail | " + short(daily_work.get("evidence"), 105), "small"))
    role_and_work = Table([[role_text, work_style_content]], colWidths=[available_width / 2] * 2)
    role_and_work.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), paper), ("BOX", (0, 0), (-1, -1), 0.4, line),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([
        Spacer(1, 3), role_and_work,
    ])

    contrasting = executive_reading.get("contrasting_indicators") or []
    less_prominent = executive_reading.get("non_prominent_indicators") or []
    if executive_reading.get("llm_narrative_generated"):
        limits_text = str(executive_reading.get("llm_limits_interpretation") or "")
    elif contrasting:
        limits_text = "; ".join(
            short(item.get("plain_explanation") or (str(item.get("title") or "This chart theme") + " may be a challenge in this traditional reading."), 190)
            for item in contrasting[:1]
        )
    elif less_prominent:
        limits_text = short(less_prominent[0].get("plain_explanation") or "This chart theme is not prominent in the selected method.", 190)
    else:
        limits_text = "No clear challenge was identified by the selected rules."
    if limits_text:
        story.extend([Spacer(1, 3), panel([
            p("POSSIBLE CHALLENGE", "label"), p(limits_text, "small"),
            p("This does not rule out the career.", "small"),
        ], available_width, fill=paper, compact=True)])
    executive_tail = [Spacer(1, 4), panel([
        p("INTEGRATED CONCLUSION", "label"),
        p(short(
            executive_reading.get("conclusion")
            if executive_reading.get("llm_narrative_generated")
            else (executive_reading.get("conclusion") or executive_reading.get("methodology_limit") or "Symbolic correspondence only; no career outcome is predicted."),
            420,
        ), "small"),
    ], available_width, accent=True, fill=pale_blue, compact=True), p("Few chart signs do not rule out a career. Timing appears only when an astrology contact was calculated for a relevant chart factor.", "small")]

    if executive_reading.get("page_two_required"):
        pathway_rows = []
        for assessment in executive_reading.get("pathway_comparison") or []:
            path_evidence = assessment.get("matched_indicators") or assessment.get("partial_indicators") or []
            path_labels = []
            for indicator in path_evidence[:2]:
                facts = [
                    str(evidence.get("label") or "")
                    for evidence in indicator.get("evidence") or [] if evidence.get("label")
                ]
                rule_title = str(indicator.get("title") or "Selected signature rule")
                path_labels.append(rule_title + (": " + facts[0] if facts else ""))
            pathway_rows.append([
                p(str(assessment.get("pathway_label") or assessment.get("title") or "Career path"), "diagram_bold"),
                p(status_labels.get(assessment.get("alignment_category"), status_labels["insufficient_data"]), "label"),
                p(
                    str(assessment.get("llm_interpretation") or "")
                    if executive_reading.get("llm_narrative_generated")
                    else short(assessment.get("alignment_rationale") or "", 145),
                    "small",
                ),
                p("Chart details | " + (short(path_labels[0], 145) if path_labels else "No clear match in this method"), "small"),
            ])
        if pathway_rows:
            pathway_table = Table([pathway_rows], colWidths=[available_width / len(pathway_rows)] * len(pathway_rows))
            pathway_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), paper), ("BOX", (0, 0), (-1, -1), 0.4, line),
                ("INNERGRID", (0, 0), (-1, -1), 0.35, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.extend([p("EMPLOYMENT OR ENTREPRENEURSHIP?", "label"), pathway_table, Spacer(1, 2)])
        growth_rows = []
        growth_by_id = {
            str(item.get("archetype_id")): item
            for item in executive_reading.get("career_growth_assessments") or []
        }
        for archetype_id, title in (
            ("professional_advancement", "Promotion / professional advancement"),
            ("financial_growth", "Earnings / livelihood growth"),
        ):
            assessment = growth_by_id.get(archetype_id)
            if not assessment:
                growth_rows.append([p(title, "label"), p("No assessment is available under the selected chart system.", "small")])
                continue
            evidence = assessment.get("matched_indicators") or assessment.get("partial_indicators") or []
            evidence_labels = [
                str(fact.get("label") or "")
                for indicator in evidence[:2]
                for fact in indicator.get("evidence") or [] if fact.get("label")
            ]
            growth_timing = next((
                item for item in executive_reading.get("career_growth_timing") or []
                if item.get("archetype_id") == archetype_id
            ), None)
            detail_parts = []
            if assessment.get("llm_interpretation"):
                detail_parts.append(str(assessment["llm_interpretation"]))
            elif not executive_reading.get("llm_narrative_generated"):
                detail_parts.append(short(assessment.get("alignment_rationale") or "", 180))
            if growth_timing and growth_timing.get("llm_interpretation"):
                detail_parts.append(str(growth_timing["llm_interpretation"]))
            elif growth_timing and not executive_reading.get("llm_narrative_generated"):
                detail_parts.append(str(growth_timing.get("note") or ""))
            if evidence_labels:
                detail_parts.append("Chart detail: " + evidence_labels[0])
            elif not executive_reading.get("llm_narrative_generated") and growth_timing and growth_timing.get("status") == "no_natal_signature":
                growth_label = "promotion" if archetype_id == "professional_advancement" else "earnings"
                detail_parts.append("No matched " + growth_label + " indicator; no specific window")
            elif not executive_reading.get("llm_narrative_generated"):
                detail_parts.append("No prominent natal indicator in this rule set")
            if growth_timing:
                windows = growth_timing.get("items") or []
                if windows:
                    period = windows[0]
                    detail_parts.append(
                        "Window: " + str(period.get("planet_or_point") or "Contact") + " "
                        + str(period.get("start_date") or "") + " to " + str(period.get("end_date") or "")
                    )
                elif not executive_reading.get("llm_narrative_generated") and growth_timing.get("status") == "no_calculated_window":
                    growth_label = "promotion" if archetype_id == "professional_advancement" else "earnings"
                    detail_parts.append("No " + growth_label + " contact in this horizon")
                elif not executive_reading.get("llm_narrative_generated") and growth_timing.get("status") == "unavailable":
                    detail_parts.append("No timing calculation is available for this method")
            growth_rows.append([
                [p(title, "label"), p(status_labels.get(assessment.get("alignment_category"), status_labels["insufficient_data"]), "diagram_bold")],
                [p(" | ".join(detail_parts), "small")],
            ])
        growth_table = Table([growth_rows], colWidths=[available_width / 2] * 2)
        growth_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), pale_blue), ("BOX", (0, 0), (-1, -1), 0.4, line),
            ("INNERGRID", (0, 0), (-1, -1), 0.35, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.extend([p("PROMOTION AND EARNINGS THEMES", "label"), growth_table, Spacer(1, 2)])
        timing = executive_reading.get("timing_assessment") or {}
        if timing.get("available"):
            timing_contents = [
                p("ASTROLOGICAL TIMING (CALCULATED) | " + str(timing.get("technique") or "TIMING") + " | " + str(timing.get("selected_horizon") or "Selected period"), "label"),
            ]
            for period in (timing.get("items") or [])[:3]:
                theme_titles = list(period.get("linked_theme_titles") or [])[:3]
                linked_growth = [
                    str(rule.get("archetype_id")) for rule in period.get("linked_career_rules") or []
                    if rule.get("scope") == "growth"
                ]
                if linked_growth:
                    # Growth dates are already shown with their matching
                    # promotion or earnings assessment above.
                    continue
                timing_contents.extend([
                    p(
                        str(period.get("planet_or_point") or "Career contact") + " | "
                        + str(period.get("start_date") or "") + " to " + str(period.get("end_date") or "")
                        + " | " + "; ".join(theme_titles[:2] or ["Selected career signature"]),
                        "diagram_bold",
                    ),
                    p(short(
                        period.get("llm_interpretation")
                        if executive_reading.get("llm_narrative_generated")
                        else (period.get("traditional_interpretation") or ""),
                        230,
                    ), "small"),
                    p(short(period.get("exact_calculation") or "", 120), "small"),
                ])
            if len(timing_contents) == 1:
                timing_text = (
                    executive_reading.get("timing_interpretation")
                    if executive_reading.get("llm_narrative_generated")
                    else "No separate timing contact was calculated for this career goal and period."
                )
                if timing_text:
                    timing_contents.append(p(short(timing_text, 320), "small"))
            story.append(panel(timing_contents, available_width, accent=True, fill=paper, compact=True))
        else:
            timing_text = (
                executive_reading.get("timing_interpretation")
                if executive_reading.get("llm_narrative_generated")
                else (timing.get("unavailable_reason") or "No calculated timing contact is available for the selected horizon.")
            )
            if timing_text:
                story.append(panel([
                    p(short(timing_text, 320), "small"),
                ], available_width, fill=paper, compact=True))
        story.extend(executive_tail)
    else:
        story.extend(executive_tail)
    if "career_factors" in executive_reading:
        # Keep the fallback renderer in step with the HTML template. Reuse the
        # same calculated positions, matcher groups, and accepted LLM prose.
        del story[executive_section_start:]
        story.extend(heading(
            "01", "Your career overview" if report.get("career_story") else "Executive career reading",
            "Your chart details come first. The story then explains what they mean for work." if report.get("career_story") else
            "Your stated career direction and how the selected astrology method relates to the birth chart." if is_vedic else
            "Calculated planetary positions, followed by the career themes emphasized by the selected astrology method.",
        ))
        if executive_reading.get("career_goal_supplied"):
            goal_lines = [
                p("YOUR CAREER GOAL", "label"),
                p(executive_reading.get("career_goal"), "diagram_bold"),
            ]
            goal_meta = []
            if executive_reading.get("planning_horizon_label") not in (None, "", "Not supplied"):
                goal_meta.append("Time period: " + executive_period_label)
            if executive_reading.get("tradition_label"):
                goal_meta.append(str(executive_reading.get("tradition_label")))
            if goal_meta:
                goal_lines.append(p(" | ".join(goal_meta), "small"))
            story.extend([panel(goal_lines, available_width, accent=True, fill=paper, compact=True), Spacer(1, 4)])

        position_cells = []
        for body in ([] if is_vedic else (executive_reading.get("planetary_positions") or positions)):
            glyph = body.get("glyph") or planet_glyph(body.get("name"))
            is_point = bool(body.get("is_chart_point"))
            glyph_markup = (
                f'<font name="{symbol_font(glyph)}" color="{(red if is_point else navy).hexval()}">{glyph}</font> '
                if glyph else ""
            )
            position_name = glyph_markup + safe(body.get("name"), "Planet")
            sign_degree = " ".join(
                part for part in (str(body.get("sign") or ""), str(body.get("degree") or "")) if part
            )
            house_data_available = bool((executive_reading.get("chart_method") or {}).get("house_data_available"))
            house = (
                f"H{body.get('house')}" if body.get("house")
                else "House unavailable"
            ) if house_data_available else ""
            motion = "Rx" if body.get("retro") else ""
            placement_details = " | ".join(part for part in (sign_degree, house, motion) if part)
            position_cells.append(Paragraph(
                "<b>" + position_name + "</b>"
                + (" | " + safe(placement_details) if placement_details else ""),
                styles["small"],
            ))
        position_rows = []
        for index in range(0, len(position_cells), 3):
            row = position_cells[index:index + 3]
            while len(row) < 3:
                row.append("")
            position_rows.append(row)
        if not is_vedic:
            story.append(p("CALCULATED PLANETARY POSITIONS", "label"))
            chart_method = executive_reading.get("chart_method") or {}
            method_parts = [str(executive_reading.get("tradition_label") or "Selected astrology method")]
            if chart_method.get("house_system"):
                method_parts.append(str(chart_method.get("house_system")).replace("_", " ").title() + " houses")
            if chart_method.get("house_data_available"):
                method_parts.append("H = house; Rx = retrograde")
            story.append(p(" | ".join(method_parts), "small"))
            if not (executive_reading.get("chart_method") or {}).get("house_data_available"):
                story.append(p("House placements are unavailable from this birth-time data, so the list shows signs and degrees only.", "small"))
        if position_rows:
            position_table = Table(
                position_rows,
                colWidths=[available_width / 3] * 3,
            )
            position_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), paper), ("GRID", (0, 0), (-1, -1), 0.3, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
            ]))
            story.append(position_table)
        elif not is_vedic:
            story.append(p("No planetary positions are available in the calculated chart data.", "small"))
        story.extend([Spacer(1, 5), p(
            "HOW THE NATAL CHART RELATES TO THIS CAREER" if goal_supplied else "CAREER GOAL NOT PROVIDED",
            "label",
        )])
        if goal_supplied:
            category = str(executive_reading.get("alignment") or "insufficient_data")
            verdict = status_labels.get(category, status_labels["insufficient_data"])
            rationale = executive_reading.get("executive_answer") or executive_reading.get("alignment_rationale")
            story.append(panel([
                p(verdict, "label"),
                p(rationale or "There is not enough reliable chart information for this comparison.", "small"),
            ], available_width, accent=True, fill=pale_blue, compact=True))
        else:
            story.append(panel([
                p("You have not named a specific career goal. This report therefore looks at general work themes." if report.get("career_story") else "The chart is calculated, but no career direction was supplied for a goal-specific comparison.", "small"),
            ], available_width, fill=pale_blue, compact=True))
            aptitude = report.get("career_aptitude") or {}
            general_comparison = (aptitude.get("dimensions") or {}).get("archetype_comparison") or {}
            general_assessments = general_comparison.get("assessments") or []
            if general_assessments:
                story.extend([
                    Spacer(1, 4),
                    p("GENERAL CAREER THEMES FROM THE SELECTED RULES", "label"),
                ])
                for assessment in general_assessments[:2]:
                    assessment_category = str(assessment.get("alignment_category") or "insufficient_data")
                    assessment_evidence = []
                    for indicator in assessment.get("supporting_indicators") or []:
                        for evidence in indicator.get("evidence") or []:
                            label = evidence.get("label") if isinstance(evidence, dict) else None
                            if label and label not in assessment_evidence:
                                assessment_evidence.append(str(label))
                        if len(assessment_evidence) >= 2:
                            break
                    general_content = [
                        p(status_labels.get(assessment_category, status_labels["insufficient_data"]), "label"),
                        p(assessment.get("title") or "Career theme", "diagram_bold"),
                        p(("Some signs in the chart fit this theme. Read the full story for the main links and the points that need care." if assessment_category == "moderate_symbolic_alignment" else
                           "Fewer signs match this theme under the selected rules. This does not close the path. Your experience and real opportunities still matter." if assessment_category == "limited_conventional_support" else
                           "Read this comparison alongside the full chart story and your real work experience.") if report.get("career_story") else
                          assessment.get("summary") or assessment.get("alignment_rationale") or "No summary is available for this chart theme.", "small"),
                    ]
                    if assessment_evidence:
                        general_content.append(p("Calculated chart: " + "; ".join(assessment_evidence[:2]), "small"))
                    story.append(panel(general_content, available_width, fill=paper, compact=True))
                story.append(p(
                    "These are broad symbolic comparisons. They do not select a profession or predict an outcome.",
                    "small",
                ))

        factors = executive_reading.get("career_factors") or []
        support_factors = [item for item in factors if item.get("group") == "support"]
        obstruction_factors = [item for item in factors if item.get("group") == "obstruction"]
        # Section 01 is an at-a-glance assessment. Keep the two strongest
        # findings here; the full calculated factor set remains in Sections
        # 04/09 and the appendix. This prevents a long factor list from
        # pushing only the summary onto a nearly empty page.
        selected_factors = [*support_factors[:2]]
        if obstruction_factors and not any(
            item in selected_factors for item in obstruction_factors
        ):
            selected_factors = selected_factors[:1] + obstruction_factors[:1]
        selected_factor_ids = {id(item) for item in selected_factors}
        selected_factors.sort(key=lambda item: next(
            (index for index, candidate in enumerate(factors) if candidate is item),
            len(factors),
        ))
        last_factor_card_start = None
        for group, title, tag in (
            ("support", "Supporting chart factors", "SUPPORTING FACTOR"),
            ("obstruction", "Possible chart tensions", "POSSIBLE TENSION"),
            ("less_prominent", "Less prominent signs in this method", "NOT PROMINENT"),
        ):
            selected = (
                [item for item in factors if item.get("group") == group and id(item) in selected_factor_ids]
                if group in {"support", "obstruction"}
                else [item for item in factors if item.get("group") == group]
            )
            if not selected:
                continue
            story.extend([Spacer(1, 4), p(title.upper(), "label")])
            if group == "less_prominent":
                story.append(p(
                    "Some factors checked by this method are not prominent in this chart. "
                    "They are limitations of this symbolic comparison, not obstacles or a reason to rule out the career.",
                    "small",
                ))
                continue
            for item in selected:
                evidence = item.get("evidence") or item.get("observed_evidence") or []
                evidence_labels = list(dict.fromkeys(
                    str(record.get("label") or "") for record in evidence
                    if isinstance(record, dict) and record.get("label")
                ))
                relations = list(dict.fromkeys(
                    str(relation.get("title") or "") for relation in item.get("applies_to") or []
                    if isinstance(relation, dict) and relation.get("title")
                ))
                card_lines = [
                    p(tag + (" | PARTIAL" if item.get("status") == "partial" else "") + " | " + str(item.get("title") or "Chart factor"), "label"),
                    p(item.get("llm_interpretation") or item.get("plain_interpretation") or item.get("traditional_rationale"), "small"),
                ]
                detail_parts = []
                if evidence_labels:
                    detail_parts.append("Calculated chart: " + "; ".join(evidence_labels))
                elif item.get("evaluation_note"):
                    detail_parts.append(str(item.get("evaluation_note")))
                if relations:
                    detail_parts.append("Relevant to: " + "; ".join(relations))
                if detail_parts:
                    card_lines.append(p(" | ".join(detail_parts), "small"))
                last_factor_card_start = len(story)
                story.append(panel(card_lines, available_width, fill=paper, compact=True))

        omitted_factor_count = max(0, len(support_factors) + len(obstruction_factors) - len(selected_factors))
        if omitted_factor_count:
            story.append(p(
                f"The two highest-priority factors are shown here; {omitted_factor_count} additional evaluated factors appear in the career-aptitude section and appendix.",
                "small",
            ))

        if not factors and goal_supplied:
            story.append(panel([
                p("No supporting, challenging, or less prominent career factors could be assessed from the available calculated data.", "small"),
            ], available_width, fill=paper, compact=True))
        support_titles = list(dict.fromkeys(
            str(item.get("title") or "") for item in factors
            if item.get("group") == "support" and item.get("title")
        ))
        obstacle_titles = list(dict.fromkeys(
            str(item.get("title") or "") for item in factors
            if item.get("group") == "obstruction" and item.get("title")
        ))
        support_summary = (
            executive_reading.get("llm_support_summary")
            or (", ".join(support_titles[:2]) if support_titles else "No clear supporting factor was identified.")
        )
        obstacle_summary = (
            executive_reading.get("llm_obstacle_summary")
            or (", ".join(obstacle_titles[:2]) if obstacle_titles else "No clear chart tension was identified by these rules.")
        )
        if goal_supplied:
            summary_text = (
                "Support: " + short(support_summary, 95)
                + "  |  Possible tension: " + short(obstacle_summary, 95)
            )
            support_summary_panel = panel([
                p("SUMMARY OF SUPPORT AND LIMITS", "label"),
                p(short(summary_text, 230), "small"),
            ], available_width, fill=pale_blue, compact=True)
            if last_factor_card_start is not None:
                # A short summary must travel with its preceding evidence,
                # rather than becoming an almost empty continuation page.
                story[last_factor_card_start:] = [KeepTogether([
                    *story[last_factor_card_start:], support_summary_panel,
                ])]
            else:
                story.append(support_summary_panel)
    # Open with a concise overview. Vedic retains its separate direction,
    # chart-relevance and calculation-frame blocks; Western keeps its own page.
    executive_summary_body = story[executive_section_start + 4:]
    del story[executive_section_start:]
    if is_vedic:
        summary_timing = report.get("executive_summary_timing_windows") or {}
        summary_context = report.get("career_normalization") or report.get("professional_context") or {}
        if not isinstance(summary_context, dict):
            summary_context = {}
        promotion_goal = any(
            term in " ".join(
                str(summary_context.get(key) or "")
                for key in ("primary_aspiration", "preferred_path")
            ).casefold()
            for term in ("promot", "advancement", "advance", "leadership move")
        )
        if promotion_goal:
            summary_assessment = next((
                item for item in executive_reading.get("achievement_assessments") or []
                if isinstance(item, dict)
                and (
                    str(item.get("archetype_id") or "").casefold() == "professional_advancement"
                    or "professional advancement" in str(item.get("title") or "").casefold()
                )
            ), {})
        else:
            summary_assessment = (executive_reading.get("profession_assessments") or [{}])[0]
        summary_category = str(
            summary_assessment.get("alignment_category")
            or executive_reading.get("alignment")
            or "insufficient_data"
        )
        vedic_summary_labels = {
            "strong_symbolic_alignment": "STRONG SYMBOLIC ALIGNMENT",
            "moderate_symbolic_alignment": "MODERATE SYMBOLIC ALIGNMENT",
            "mixed_indications": "MIXED SUPPORT AND QUALIFICATIONS",
            "limited_conventional_support": "LIMITED TRADITIONAL SUPPORT",
            "insufficient_data": "NOT ENOUGH RELIABLE CHART DATA",
        }
        summary_verdict = vedic_summary_labels.get(summary_category, vedic_summary_labels["insufficient_data"])
        if promotion_goal:
            chart_relation_text = (
                "The selected assessment is professional advancement, based on the D1 career chart. "
                "It is a symbolic comparison and does not predict a promotion."
            )
        else:
            chart_relation_text = (
                executive_reading.get("executive_answer")
                or "The chart comparison is symbolic and does not predict a career outcome."
            )

        executive_summary_story = [
            p("01 / REPORT OVERVIEW", "label"),
            p("Career direction at a glance", "heading"),
            p(
                "A concise overview of your stated direction, the Vedic chart themes and the timing covered by your "
                "selected horizon.",
                "small",
            ),
            Spacer(1, 5),
        ]
        if goal_supplied:
            executive_summary_story.extend([
                panel([
                    p("YOUR STATED CAREER DIRECTION", "label"),
                    p(
                        executive_reading.get("reader_stated_direction")
                        or executive_reading.get("career_goal")
                        or "A career direction was supplied.",
                        "small",
                    ),
                ], available_width, accent=True, fill=paper, compact=True),
                Spacer(1, 4),
            ])
        executive_summary_story.extend([
            panel([
                p("THE MAIN MESSAGE", "label"),
                p(report.get("executive_summary") or "A whole-report summary is not available.", "body"),
            ], available_width, accent=True, fill=pale_blue, compact=True),
            Spacer(1, 5),
            p("HOW THE CHART RELATES TO YOUR DIRECTION", "label"),
            panel([
                p(summary_verdict, "label"),
                p(chart_relation_text, "small"),
            ], available_width, accent=True, fill=pale_blue, compact=True),
        ])
        calculation = report.get("calculation") or {}
        method_parts = ["Vedic sidereal astrology"]
        ayanamsha = str(
            calculation.get("ayanamsha_used") or header.get("ayanamsha") or ""
        ).replace("_", " ").strip()
        house_system = str(
            calculation.get("house_system") or header.get("house_system") or ""
        ).replace("_", " ").strip()
        if ayanamsha:
            method_parts.append(f"{ayanamsha.title()} ayanamsha")
        if house_system:
            method_parts.append(f"{house_system.title()} houses")
        executive_summary_story.extend([
            Spacer(1, 4),
            p("CALCULATION FRAME  |  " + "  ·  ".join(method_parts), "small"),
            Spacer(1, 5),
            p("TIMING WINDOWS FOR PLANNING", "label"),
        ])
        if summary_timing.get("horizon_months"):
            executive_summary_story.append(p(
                "Selected forecast horizon: " + str(summary_timing["horizon_months"]) + " months",
                "small",
            ))
        timing_rows = [[
            p("CAREER AREA", "label"),
            p("DATES WITHIN HORIZON", "label"),
            p("HOW TO USE IT", "label"),
        ]]
        for window in summary_timing.get("windows") or []:
            timing_rows.append([
                p(window.get("topic") or "Career timing", "small"),
                p(window.get("date_range") or "No selected dates", "small"),
                p(window.get("practical_focus") or "Plan and review", "small"),
            ])
        if len(timing_rows) > 1:
            timing_table = Table(
                timing_rows,
                colWidths=[available_width * 0.31, available_width * 0.25, available_width * 0.44],
                repeatRows=1,
            )
            timing_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                ("GRID", (0, 0), (-1, -1), 0.35, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            executive_summary_story.append(timing_table)
            executive_summary_story.extend([
                Spacer(1, 4),
                p(
                    summary_timing.get("note")
                    or "Use these periods for planning and review; they do not promise an event or outcome.",
                    "small",
                ),
            ])
        else:
            executive_summary_story.append(p(
                summary_timing.get("note") or "No topic-specific event window is highlighted for this horizon. The dated assessment appears later in the report.",
                "small",
            ))
        story[executive_section_start:executive_section_start] = [
            *executive_summary_story,
            PageBreak(),
        ]
    else:
        executive_summary_story = [
            p("01 - REPORT OVERVIEW", "label"),
            p("Career direction at a glance", "heading"),
            p(
                "A concise guide to your stated direction, the chart themes that support or qualify it, and timing "
                "for your selected horizon. The report explains the evidence and practical checks.",
                "small",
            ),
            Spacer(1, 5),
            panel([
                p("THE MAIN MESSAGE", "label"),
                p(report.get("executive_summary") or "A whole-report summary is not available.", "body"),
            ], available_width, accent=True, fill=pale_blue, compact=True),
            Spacer(1, 7),
            p("TIMING WINDOWS FOR PLANNING", "label"),
        ]
        summary_timing = report.get("executive_summary_timing_windows") or {}
        if summary_timing.get("horizon_months"):
            executive_summary_story.append(p(
                "Selected forecast horizon: " + str(summary_timing["horizon_months"]) + " months",
                "small",
            ))
        timing_rows = [[
            p("CAREER AREA", "label"),
            p("DATES WITHIN HORIZON", "label"),
            p("HOW TO USE IT", "label"),
        ]]
        for window in summary_timing.get("windows") or []:
            timing_rows.append([
                p(window.get("topic") or "Career timing", "small"),
                p(window.get("date_range") or "Dates unavailable", "small"),
                p(window.get("practical_focus") or "Plan and review", "small"),
            ])
        if len(timing_rows) > 1:
            timing_table = Table(
                timing_rows,
                colWidths=[available_width * 0.31, available_width * 0.25, available_width * 0.44],
                repeatRows=1,
            )
            timing_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                ("GRID", (0, 0), (-1, -1), 0.35, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            executive_summary_story.append(timing_table)
        else:
            executive_summary_story.append(p(
                summary_timing.get("note") or "No key calculated timing window is available for this horizon.",
                "small",
            ))
        if summary_timing.get("windows"):
            executive_summary_story.extend([
                Spacer(1, 4),
                p(
                    summary_timing.get("note")
                    or "Use these periods for planning and review; they do not promise an event or outcome.",
                    "small",
                ),
            ])
        # Open with the overview directly after the branded cover.
        story[executive_section_start:executive_section_start] = [
            *executive_summary_story,
            PageBreak(),
        ]

    # 3. Natal chart and house concentration. Vedic chart data and settings
    # are gathered under a single Section 02, with minimal interpretation.
    natal_foundation_heading = heading(
        "02",
        "Birth Chart and Calculation References" if is_vedic else "Your birth chart" if easy_english else "Natal chart foundations",
        "D1 Rashi chart, house placements, planetary degrees, D9/D10 references and calculation settings." if is_vedic else
        "The wheel shows where the planets were at birth. The boxes below show their houses." if easy_english else
        "The wheel shows calculated longitude placements. The distribution below separates planets from named chart points.",
    )
    wheel = CareerWheel(vm.get("career_chart") or {})
    wheel.hAlign = "CENTER"
    chart_point_explanations = Table(
        [[
            [
        p("Ascendant (ASC) - Your Rising Sign", "diagram_bold"),
                p("Represents your approach to life, personal direction and how you initiate action.", "small"),
            ],
            [
        p("Midheaven (MC) - Your Career Angle", "diagram_bold"),
                p("Represents professional aspirations, public reputation and the responsibilities through which you seek recognition.", "small"),
            ],
        ]],
        colWidths=[(available_width - 16) / 2, (available_width - 16) / 2],
    )
    chart_point_explanations.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    if is_vedic:
        chart_point_contents = [
            p("VEDIC CHART REFERENCES", "label"),
            p("D1 (Rashi) is the primary birth chart. D9 (Navamsa) and D10 (Dashamsa) are supplementary references.", "small"),
        ]
    else:
        chart_point_contents = [p("TWO IMPORTANT POINTS IN YOUR BIRTH CHART", "label"), chart_point_explanations]
    chart_point_panel = panel(
        chart_point_contents,
        available_width,
        accent=True,
        fill=pale_blue,
        compact=True,
    )
    natal_foundation_chart = [*natal_foundation_heading, wheel, Spacer(1, 5), chart_point_panel]
    natal_foundation_caption = [
        Spacer(1, 1),
        p(
            "D1 sidereal chart wheel. Planetary positions and calculation settings are listed with the D1, D9 and D10 references below." if is_vedic else
            "The outer ring runs from Aries to Pisces. Planet symbols are navy; the nodes and Chiron are red. Exact positions are in the reference tables that follow." if easy_english else
            "Outer ring: Aries through Pisces. Planet glyphs are navy; nodes and Chiron are red. Exact positions and names appear in the appendix.",
            "small",
        ),
    ]
    natal_foundation_distribution = [p("HOUSE PLACEMENT DISTRIBUTION", "label")]
    if visuals.get("house_distribution_available"):
        natal_foundation_distribution.append(HouseDistribution(visuals))
    else:
        natal_foundation_distribution.append(panel([p("House distribution is omitted because reliable birth-time house data is unavailable.", "body")], available_width, fill=paper))
    selected_house_system = (report.get("calculation") or {}).get("house_system") or header.get("house_system")
    if is_vedic:
        house_label = str(selected_house_system or "configured").replace("_", " ").title()
        natal_foundation_distribution.append(p(
            f"D1 house placements use {house_label} houses. An empty house is still part of the chart; it is read through its ruler.",
            "small",
        ))
    else:
        mc_house_note = midheaven_house_relationship(selected_house_system)
        natal_foundation_distribution.append(p(
            "A house is one part of the chart. An empty house does not mean that area is missing. "
            + mc_house_note,
            "small",
        ))
    divisional = report.get("divisional_charts") or {}
    if divisional.get("status") != "calculated" and str((report.get("calculation") or {}).get("system") or "").casefold() == "vedic":
        natal_foundation_distribution.append(panel([
            p("JYOTISHA DIVISIONAL CHARTS UNAVAILABLE", "label"),
            p(divisional.get("reason") or "D1/D9/D10 chart data could not be prepared from the supplied inputs.", "small"),
        ], available_width, accent=True, fill=paper, compact=True))
    # Keep the wheel and its point definitions together; allow the house
    # distribution to continue separately if the added explanation needs room.
    if executive_reading.get("career_goal_supplied"):
        story.append(KeepTogether([*natal_foundation_chart, *natal_foundation_caption]))
        story.append(KeepTogether(natal_foundation_distribution))
    else:
        # With no stated career question the executive assessment is brief.
        # Use that available space for the chart wheel, then continue the
        # house distribution naturally instead of leaving an almost empty page.
        story.append(KeepTogether(natal_foundation_chart))
        story.extend(natal_foundation_caption)
        story.append(KeepTogether(natal_foundation_distribution))
    if is_vedic:
        calculation = report.get("calculation") or {}
        chart_header = report.get("header") or header
        chart_data = vm.get("career_chart") or {}
        position_rows = [[
            p("GRAHA / POINT", "label"), p("D1 SIGN", "label"),
            p("DEGREE", "label"), p("HOUSE", "label"), p("MOTION", "label"),
        ]]
        for angle_key, angle_label in (("ascendant", "Ascendant (Lagna)"), ("mc", "Midheaven")):
            try:
                longitude = float((chart_data.get("angles") or {}).get(angle_key)) % 360.0
                sign = ZODIAC_NAMES[int(longitude // 30)]
                degree = f"{longitude % 30.0:.2f}°"
            except (TypeError, ValueError, OverflowError):
                continue
            position_rows.append([
                p(angle_label, "diagram_bold"), p(sign, "small"), p(degree, "small"),
                p("—", "small"), p("—", "small"),
            ])
        for body in report.get("planetary_positions") or positions:
            if not isinstance(body, dict) or body.get("name") in {"Ascendant", "Midheaven", "ASC", "MC"}:
                continue
            degree_text = str(body.get("degree") or "Unavailable").strip()
            degree_text = re.sub(r"\s+deg(?:rees?)?$", "\u00b0", degree_text, flags=re.IGNORECASE)
            position_rows.append([
                p(body.get("name") or "Planet", "diagram_bold"),
                p(body.get("sign") or "Unavailable", "small"),
                p(degree_text, "small"),
                p(str(body.get("house") or "Unavailable"), "small"),
                p("Retrograde" if body.get("retro") else "Direct", "small"),
            ])
        position_table = Table(
            position_rows,
            colWidths=[available_width * 0.25, available_width * 0.21, available_width * 0.17, available_width * 0.13, available_width * 0.24],
            repeatRows=1,
        )
        position_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))

        varga_charts = (divisional.get("charts") or {})
        d1_records = {
            str(item.get("name")): item
            for item in (varga_charts.get("d1") or {}).get("placements") or []
            if isinstance(item, dict)
        }
        d9_records = {
            str(item.get("name")): item
            for item in (varga_charts.get("d9") or {}).get("placements") or []
            if isinstance(item, dict)
        }
        d10_records = {
            str(item.get("name")): item
            for item in (varga_charts.get("d10") or {}).get("placements") or []
            if isinstance(item, dict)
        }

        def divisional_cell(record: Optional[Dict[str, Any]]) -> str:
            if not record:
                return "Not available"
            parts = [str(record.get("sign") or "Unavailable")]
            try:
                parts.append(f"{float(record.get('degree_within_sign')):.2f}°")
            except (TypeError, ValueError, OverflowError):
                pass
            if record.get("house") is not None:
                parts.append("H" + str(record["house"]))
            if record.get("near_division_boundary"):
                parts.append("boundary-sensitive")
            return " · ".join(parts)

        varga_rows = [[
            p("GRAHA", "label"), p("D1 / RASHI", "label"),
            p("D9 / NAVAMSA", "label"), p("D10 / DASHAMSA", "label"),
        ]]
        for name in ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"):
            varga_rows.append([
                p(name, "diagram_bold"),
                p(divisional_cell(d1_records.get(name)), "small"),
                p(divisional_cell(d9_records.get(name)), "small"),
                p(divisional_cell(d10_records.get(name)), "small"),
            ])
        varga_table = Table(
            varga_rows,
            colWidths=[available_width * 0.16, available_width * 0.28, available_width * 0.28, available_width * 0.28],
            repeatRows=1,
        )
        varga_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))

        house_system_label = str(calculation.get("house_system") or chart_header.get("house_system") or "Not specified").replace("_", " ").title()
        ayanamsha_label = str(calculation.get("ayanamsha_used") or chart_header.get("ayanamsha") or "Not specified").replace("_", " ").title()
        birth_time_label = "Supplied" if birth.get("time_known", header.get("time_known", True)) and birth.get("time") else "Not supplied"
        settings_rows = [[p("CALCULATION SETTING", "label"), p("VALUE", "label")]]
        for setting, value in (
            ("Astrological system", "Vedic / Jyotisha"),
            ("Zodiac", str(calculation.get("zodiac") or chart_header.get("zodiac") or "Sidereal").replace("_", " ").title()),
            ("Ayanamsha", ayanamsha_label),
            ("D1 house system", house_system_label),
            ("D9 / D10 houses", "Whole-sign houses from each divisional Ascendant"),
            ("Birth time", birth_time_label + ("; accuracy was not specified" if birth_time_label == "Supplied" and birth.get("birth_time_precision") == "unknown" else "")),
        ):
            settings_rows.append([p(setting, "small"), p(value, "small")])
        settings_table = Table(settings_rows, colWidths=[available_width * 0.34, available_width * 0.66], repeatRows=1)
        settings_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.extend([
            PageBreak(),
            p("D1 PLANETARY POSITIONS", "label"),
            position_table,
            Spacer(1, 7),
            p("D1, D9 AND D10 REFERENCE", "label"),
            p("D1 is the primary birth chart. D9 and D10 are supplementary chart references; they do not replace the D1 assessment.", "small"),
            varga_table,
            Spacer(1, 7),
            p("CALCULATION SETTINGS", "label"),
            settings_table,
        ])
    # Keep Section 04's heading with its first interpretation card on a clean
    # page; in the no-goal layout the chart foundation may share pages with the
    # concise executive overview, but the next section still starts distinctly.
    story.append(PageBreak())

    if report.get("career_inferences"):
        from .career_inferences import validate_career_inferences
        from .career_inference_layout import inference_reportlab_story

        validate_career_inferences(report["career_inferences"], vm, report)
        if report.get("career_story"):
            from .career_story import validate_career_story

            validate_career_story(report["career_story"], vm, report)
        story.extend(inference_reportlab_story(
            vm, report, p=p, panel=panel, width=available_width,
            colors=colors, paper=paper, line=line, pale_blue=pale_blue, accent_color=red,
        ))
        doc.build(story, onFirstPage=footer, onLaterPages=footer, canvasmaker=ReportCanvas)
        return str(out)

    # 4. Identity, work style and exact natal aspects.
    identity_deck = "Traditional chart themes are symbolic; work-style themes are not facts about behavior."
    if divisional_section_context.get("applicable"):
        identity_deck += " The D9 cross-check describes the condition of the D1 career ruler."
    story.extend(heading(
        "04" if western_timing_section else "03",
        "Professional Identity, Strengths and Working Style" if western_timing_section else "Professional identity and work style",
        identity_deck,
    ))
    d9_section = divisional_section_context.get("d9") or {}
    d9_factor = d9_section.get("factor") or {}
    if divisional_section_context.get("applicable"):
        work_style_panel = panel([
            p("WORK STYLE  |  ASTROLOGICAL INTERPRETATION", "label"),
            p(short(report.get("work_style"), 300), "small"),
        ], available_width / 2 - 3, accent=True, fill=paper, compact=True)
        d9_content = [p("D9 NAVAMSA  |  D1 CAREER-RULER CONDITION", "label")]
        if d9_factor and d9_factor.get("status") != "unavailable":
            d9_content.extend([
                p(d9_factor.get("title") or "Condition of the D1 career ruler in D9", "diagram_bold"),
                p(d9_factor.get("llm_interpretation") or d9_factor.get("interpretation") or "No interpretation was supplied for this calculated factor.", "small"),
            ])
            d9_evidence = [
                str(item.get("label") or "") for item in d9_factor.get("evidence") or []
                if isinstance(item, dict) and item.get("label")
            ]
            if d9_evidence:
                d9_content.append(p("Calculated chart: " + "; ".join(d9_evidence[:2]), "small"))
        else:
            d9_content.append(p(d9_section.get("reason") or "This D9 condition is unavailable because the D1 career ruler or its D9 placement could not be confirmed.", "small"))
        d9_content.append(p("Supporting context only; D1 remains the primary career assessment.", "small"))
        d9_panel = panel(d9_content, available_width / 2 - 3, accent=True, fill=paper, compact=True)
        identity_row = Table([[work_style_panel, d9_panel]], colWidths=[available_width / 2] * 2)
        identity_row.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        story.append(identity_row)
    else:
        story.append(panel([p("WORK STYLE  |  ASTROLOGICAL INTERPRETATION", "label"), p(short(report.get("work_style"), 580), "body")], available_width, accent=True, fill=paper))
    blind_spots = report.get("blind_spots") or []
    if blind_spots:
        first_challenge = blind_spots[0]
        story.append(panel([
            p("POTENTIAL CHALLENGE TO TEST", "label"),
            p(first_challenge.get("theme"), "diagram_bold"),
            p(short(first_challenge.get("challenge"), 115), "small"),
        ], available_width, fill=colors.white, compact=True))
    story.extend([Spacer(1, 4), p("SELECTED NATAL ASPECTS  |  CALCULATED ORBS", "label"), AspectNetwork(visuals.get("aspect_network") or [])])
    aspect_key = []
    for kind in ("conjunction", "sextile", "square", "trine", "opposition"):
        glyph = chr(ASPECT_CODEPOINTS[kind])
        aspect_key.append(f'<font name="{symbol_font(glyph)}" color="{navy.hexval()}">{glyph}</font> {kind.title()} {ASPECT_ANGLES[kind]}°')
    story.append(Paragraph("Aspect key: " + " &nbsp; ".join(aspect_key), styles["small"]))
    aspect_interpretations = report.get("aspect_interpretations") or []
    if aspect_interpretations:
        aspect_rows = []
        for aspect in aspect_interpretations[:4]:
            name = f"{aspect.get('p1')} {str(aspect.get('type') or '').capitalize()} {aspect.get('p2')}"
            if aspect.get("orb_display"):
                name += f"  |  {aspect['orb_display']} orb"
            aspect_rows.append([p(name, "diagram_bold"), p(short(aspect.get("interpretation"), 210), "small")])
        aspect_table = Table(aspect_rows, colWidths=[5.5 * cm, available_width - 5.5 * cm])
        aspect_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("LINEBELOW", (0, 0), (-1, -1), 0.35, line),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(aspect_table)
    story.append(p("Aspect meanings follow the selected astrological tradition; they do not establish behavior or events.", "small"))
    # Yoga cards are presented in the career-astrology section and appendix.
    # Repeating them at the end of the identity section could leave a single
    # card stranded on an otherwise empty continuation page.
    story.append(PageBreak())

    # 5. Astrology-led career interpretation and calculated timing.
    career_timing = executive_reading.get("timing_assessment") or {}
    event_forecast = report.get("event_forecast") or {}
    western_timing_section = str(header.get("system") or event_forecast.get("system") or "").lower() == "western"
    story.extend(heading(
        "04", "Your career themes and timing",
        "Natal chart themes and calculated timing for your chosen period. Symbolic interpretation, not an event forecast.",
        eyebrow="Career astrology",
    ))
    if executive_reading.get("career_goal_supplied"):
        story.append(panel([
            p("CAREER GOAL IN THIS READING", "label"),
            p(executive_reading.get("career_goal"), "subheading"),
            p(
                str(executive_reading.get("tradition_label") or "Selected astrology method")
                + "  |  Selected period: "
                + str(executive_reading.get("planning_horizon_label") or "Not supplied"),
                "small",
            ),
        ], available_width, accent=True, fill=pale_blue, compact=True))

    event_timings = career_timing.get("event_assessments") or []
    if not (career_timing.get("items") or []) and not event_timings and not event_forecast.get("reading"):
        story.append(p(
            "TIMING: NO CALCULATED WINDOW AVAILABLE. " + short(
                career_timing.get("unavailable_reason")
                or "No ambition-linked timing result was calculated for the selected period.",
                190,
            ),
            "small",
        ))

    career_conclusion = (
        executive_reading.get("conclusion")
        or executive_reading.get("executive_answer")
        or executive_reading.get("alignment_rationale")
        or "The calculated natal chart factors for this career question are listed below."
    )
    story.append(panel([
        p("NATAL CHART AND CAREER DIRECTION", "label"),
        p(short(career_conclusion, 360), "body"),
    ], available_width, accent=True, fill=paper, compact=True))

    factor_items = [
        item for item in executive_reading.get("career_factors") or []
        if item.get("group") in {"support", "obstruction"}
    ][:3]
    story.append(p("NATAL FACTORS LINKED TO THIS CAREER QUESTION", "label"))
    if factor_items:
        for item in factor_items:
            group_label = "POSSIBLE CHART TENSION" if item.get("group") == "obstruction" else "SUPPORTING CHART THEME"
            evidence = item.get("evidence") or item.get("observed_evidence") or []
            evidence_labels = list(dict.fromkeys(
                str(source.get("label") or "") for source in evidence
                if isinstance(source, dict) and source.get("label")
            ))
            factor_content = [
                p(group_label, "label"),
                p(item.get("title") or "Calculated chart factor", "diagram_bold"),
                p(short(
                    item.get("llm_interpretation")
                    or item.get("plain_explanation")
                    or item.get("traditional_rationale")
                    or "No interpretation was supplied for this calculated factor.",
                    260,
                ), "small"),
            ]
            if evidence_labels:
                factor_content.append(p("Calculated chart: " + "; ".join(evidence_labels[:3]), "small"))
            story.append(panel(
                factor_content, available_width,
                fill=paper if item.get("group") == "support" else colors.white,
                compact=True,
            ))
    else:
        story.append(p("The selected rules found no supporting or challenging natal factor for this career question.", "small"))

    career_yoga_highlights = [
        item for item in career_yoga_assessment.get("records") or []
        if item.get("rule_id") in yoga_sections.get("career_astrology", [])
        and item.get("status") in {"formed", "partial"}
    ]
    if career_yoga_assessment.get("status") not in (None, "not_applicable"):
        story.append(p("SELECTED D1 JYOTISHA COMBINATIONS", "label"))
        if career_yoga_highlights:
            for item in career_yoga_highlights[:3]:
                story.append(yoga_card(item))
            if len(career_yoga_highlights) > 3:
                story.append(p("Further formed or partial checks, and rules that were not formed or could not be assessed, are listed in the appendix.", "small"))
        else:
            story.append(p(short((career_yoga_assessment.get("summary") or {}).get("text") or "No listed D1 combination was confirmed; see the appendix for each check and any unavailable data.", 250) + " This is not a negative career prediction.", "small"))

    d10_section = divisional_section_context.get("d10") or {}
    divisional_factors = [
        item for item in d10_section.get("factors") or []
        if item.get("status") != "unavailable"
    ]
    if divisional_section_context.get("applicable"):
        story.extend([
            Spacer(1, 3),
            p("D10 DASHAMSA  |  CAREER-EXPRESSION CONTEXT", "label"),
            p("These configured D10 career-axis factors add Jyotisha context to D1 but do not change the profession or achievement assessment. Transit windows use D1 factors; a D10 connection may appear only as a cross-check on a calculated Dasha lord.", "small"),
        ])
        for item in divisional_factors[:3]:
            evidence = item.get("evidence") or []
            evidence_labels = [str(value.get("label") or "") for value in evidence if isinstance(value, dict) and value.get("label")]
            group = item.get("group")
            tag = "CAREER-AXIS CONNECTION" if group == "support" else "CONDITION TO WEIGH" if group == "tension" else "DESCRIPTIVE CHART CONTEXT"
            panel_content = [
                p(str(item.get("chart") or "Divisional chart") + "  |  " + tag, "label"),
                p(item.get("title") or "Career factor", "diagram_bold"),
                p(item.get("llm_interpretation") or item.get("interpretation") or "No interpretation was supplied for this calculated factor.", "small"),
            ]
            if evidence_labels:
                panel_content.append(p("Calculated chart: " + "; ".join(evidence_labels[:2]), "small"))
            story.append(panel(panel_content, available_width, fill=paper, compact=True))
        if not divisional_factors:
            story.append(panel([
                p("D10 HOUSE-BASED READING UNAVAILABLE", "label"),
                p(d10_section.get("reason") or "D10 Ascendant and house placements could not be confirmed from the supplied birth-time data. Planet positions, when calculated, remain in the appendix.", "small"),
            ], available_width, accent=True, fill=paper, compact=True))

    if western_timing_section:
        event_horizon_months = int(event_forecast.get("horizon_months") or 0)
        event_horizon_label = f"selected {event_horizon_months}-month" if event_horizon_months else "selected"
        story.append(PageBreak())
        story.extend(heading(
            "08", "Career Timing: Promotion, Job Change and Financial Growth",
            "Separate assessments for promotion, job changes and income, with the chart evidence and practical questions shown for each. These are symbolic timing themes, not outcome predictions.",
            eyebrow="Career timing",
        ))
        transit_contacts = event_forecast.get("contacts") or []
        mc_contacts = [
            contact for contact in transit_contacts
            if "angle:mc" in (contact.get("calculation_references") or [])
        ]
        tenth_house = (profile.get("career_houses") or {}).get("10") or profile.get("tenth_house") or {}
        career_ruler = (tenth_house.get("ruler") or {}).get("name")
        ruler_contacts = [
            contact for contact in transit_contacts
            if "ruler:10" in (contact.get("calculation_references") or [])
        ]
        method_content = [
            p("TIMING METHODS AND CHART EVIDENCE", "label"),
            p("CALCULATED HERE - WESTERN PLANETARY TRANSITS", "diagram_bold"),
            p(
                f"The event method samples planetary transits daily across the {event_horizon_label} window. "
                "Each assessment below identifies the active dates, transiting planet, aspect, natal target, "
                "the target's career role and a practical interpretation. The evidence organizes periods for review; it does not estimate the chance of an event.",
                "small",
            ),
        ]
        if str(event_forecast.get("transit_status") or "").startswith("calculated"):
            mc_text = f"Midheaven (MC): {len(mc_contacts)} calculated contact window(s)."
            if mc_contacts:
                mc_examples = [
                    f"Transiting {item.get('transit_body')} {item.get('relation')} natal Midheaven, {item.get('start_date')} to {item.get('end_date')}"
                    for item in mc_contacts[:2]
                ]
                mc_text += " Examples: " + "; ".join(mc_examples) + "."
            method_content.append(p(mc_text, "small"))
            if career_ruler:
                ruler_text = f"10th-house ruler ({career_ruler}): {len(ruler_contacts)} calculated contact window(s)."
                if ruler_contacts:
                    ruler_examples = [
                        f"Transiting {item.get('transit_body')} {item.get('relation')} natal {career_ruler}, {item.get('start_date')} to {item.get('end_date')}"
                        for item in ruler_contacts[:2]
                    ]
                    ruler_text += " Examples: " + "; ".join(ruler_examples) + "."
                method_content.append(p(ruler_text, "small"))
            else:
                method_content.append(p("10th-house ruler contacts are unavailable because the calculated career-house ruler is not available.", "small"))
        else:
            method_content.append(p("The transit calculation is unavailable for this period, so no MC or 10th-house-ruler contact counts are shown.", "small"))
        complementary = event_forecast.get("complementary_timing") or {}
        supplementary_methods = complementary.get("methods") or {}
        story.append(panel(method_content, available_width, accent=True, fill=paper, compact=True))
        story.extend([
            p("COMPLEMENTARY METHODS - SEPARATE CALCULATED EVIDENCE", "diagram_bold"),
            p("Progressions and solar arcs compare to the natal Midheaven and 10th-house ruler, using a 1-degree maximum orb, weekly candidate sampling and daily contact refinement. Solar returns show career-house emphasis at the supplied birthplace. These readings add context; they do not alter the transit event labels or predict outcomes.", "small"),
        ])
        for key, label in (("secondary_progressions", "SECONDARY PROGRESSIONS"), ("solar_arcs", "SOLAR ARCS")):
            evidence = supplementary_methods.get(key) or {}
            status = evidence.get("status") or "unavailable"
            evidence_content = [p(label + " - " + status.replace("_", " ").upper(), "label")]
            if evidence.get("method"):
                evidence_content.append(p(evidence["method"], "small"))
            if status == "unavailable":
                evidence_content.append(p(evidence.get("unavailable_reason") or "This calculation is unavailable from the supplied chart data.", "small"))
            elif evidence.get("contacts"):
                examples = []
                closest_contacts = sorted(
                    evidence["contacts"],
                    key=lambda item: (float(item.get("orb_degrees", 999)), item.get("start_date") or ""),
                )[:3]
                for contact in closest_contacts:
                    date_range = str(contact.get("start_date") or "")
                    if contact.get("end_date") and contact.get("end_date") != date_range:
                        date_range += " to " + str(contact["end_date"])
                    role = "Midheaven" if contact.get("is_midheaven_contact") else "10th-house ruler" if contact.get("is_career_ruler_contact") else "career factor"
                    examples.append(f"{date_range}: {contact.get('moving_point')} {contact.get('aspect')} natal {contact.get('natal_target')} ({role}); closest {contact.get('closest_date')} ({contact.get('orb_degrees')} deg orb)")
                evidence_content.append(p("Contacts closest to exact (up to three): " + "; ".join(examples) + ".", "small"))
            else:
                evidence_content.append(p("Calculated across the report window; no career-factor contact fell within the 1-degree orb.", "small"))
            story.append(panel(evidence_content, available_width, accent=True, fill=paper, compact=True))
        return_evidence = supplementary_methods.get("solar_returns") or {}
        return_status = return_evidence.get("status") or "unavailable"
        return_content = [p("SOLAR RETURNS - " + return_status.replace("_", " ").upper(), "label")]
        if return_evidence.get("method"):
            return_content.append(p(return_evidence["method"], "small"))
        if return_status == "unavailable":
            return_content.append(p(return_evidence.get("unavailable_reason") or "This calculation is unavailable from the supplied chart data.", "small"))
        else:
            if return_evidence.get("location_assumption"):
                return_content.append(p(return_evidence["location_assumption"], "small"))
            return_content.append(p("The return-chart Midheaven describes the year's symbolic public-role theme; the natal career ruler's return house shows where that theme connects in the annual chart. Neither predicts an event.", "small"))
            annual_returns = (return_evidence.get("returns") or [])[:3]
            for annual in annual_returns:
                ruler_placement = annual.get("career_ruler_placement") or {}
                line = (f"{annual.get('return_datetime_display') or annual.get('return_datetime_local') or annual.get('return_datetime_utc')}: return MC in {annual.get('mc_sign') or 'unavailable'}; "
                        f"natal 10th-house ruler {annual.get('career_ruler') or 'unavailable'} in return "
                        f"{('house ' + str(ruler_placement.get('house')) + ', ' + str(ruler_placement.get('sign'))) if ruler_placement else 'placement unavailable'}")
                occupants = annual.get("career_house_occupants") or {}
                house_labels = {2: "income", 6: "daily work", 10: "career", 11: "networks and gains"}
                line += "; return-chart planets: " + "; ".join(f"{house_labels[house]}: {', '.join(occupants.get(str(house)) or []) or 'none'}" for house in (2, 6, 10, 11))
                close_contacts = annual.get("natal_career_contacts") or []
                if close_contacts:
                    first = close_contacts[0]
                    line += f"; closest return-to-natal contact: {first.get('return_planet')} {first.get('aspect')} natal {first.get('natal_target')} ({first.get('orb_degrees')} deg)"
                return_content.append(p(line + ".", "small"))
            if not annual_returns:
                return_content.append(p("No annual return date falls inside this report window.", "small"))
        story.append(panel(return_content, available_width, accent=True, fill=paper, compact=True))
        story.append(p("Timing evidence shows whether the combined criteria for a listed window were met. Contact tone classifies selected symbolic contacts as supportive, demanding, mixed or unrated. Neither label predicts a promotion, job offer or pay change.", "small"))
        for topic in event_forecast.get("reading") or []:
            story.extend([Spacer(1, 4), p(topic.get("title") or "Career timing assessment", "subheading")])
            if topic.get("summary"):
                story.append(p(topic["summary"], "small"))
            for item in topic.get("highlights") or []:
                card = item.get("card") or {}
                if not card:
                    continue
                timing = card.get("timing_evidence") or card.get("status") or {}
                tone = card.get("contact_tone") or {"label": "Tone not classified"}
                date_label = str(card.get("dates") or item.get("display_range") or item.get("start_date") or "")
                if card.get("year"):
                    date_label += " " + str(card["year"])
                card_content = [
                    p(date_label, "diagram_bold"),
                    p("Timing: " + str(timing.get("label") or item.get("activation_label") or "Timing window") + "  |  Tone: " + str(tone.get("label")) + ("  |  " + str(card.get("headline")) if card.get("headline") else ""), "label"),
                ]
                if card.get("period_line"):
                    card_content.append(p(card["period_line"], "small"))
                factors = [str(factor.get("text") or "") for factor in card.get("factors") or [] if factor.get("text")]
                if factors:
                    card_content.extend([p("CALCULATED TRANSIT EVIDENCE", "label"), p(" ".join(factors), "small")])
                why = [str(text) for text in card.get("why") or [] if text]
                if why:
                    card_content.append(p("WHY THESE FACTORS MATTER IN THIS CHART", "label"))
                    card_content.extend(p(text, "small") for text in why[:4])
                if card.get("interpretation"):
                    card_content.extend([p("INTERPRETATION", "label"), p(card["interpretation"], "small")])
                if card.get("example"):
                    card_content.append(p("Example: " + str(card["example"]), "small"))
                if card.get("practical_reading"):
                    card_content.extend([p("PRACTICAL READING", "label"), p(card["practical_reading"], "small")])
                qualifications = [str(text) for text in card.get("qualifications") or [] if text]
                if qualifications:
                    card_content.append(p("QUALIFICATIONS", "label"))
                    card_content.extend(p(text, "small") for text in qualifications[:3])
                story.append(panel(card_content, available_width, accent=True, fill=colors.white, compact=True))

    timing_items = career_timing.get("items") or []
    # Vedic event records already expose the relevant Maha/Antar/Pratyantar
    # periods and transit contacts. Avoid repeating the generic dasha cards.
    if event_timings:
        timing_items = []
    if timing_items:
        window_label = "Prepared " + str(career_timing.get("generated_on") or executive_reading.get("generated_on") or report.get("generated_at") or "date unavailable")
        if career_timing.get("window_start") and career_timing.get("window_end"):
            window_label += "  |  Window: " + str(career_timing["window_start"]) + " to " + str(career_timing["window_end"])
        else:
            window_label += "  |  Selected period: " + str(career_timing.get("selected_horizon") or executive_reading.get("planning_horizon_label") or "Not supplied")
        if career_timing.get("technique"):
            window_label += "  |  " + str(career_timing["technique"])
        story.extend([Spacer(1, 3), p("CALCULATED TIMING FOR THIS PERIOD", "label"), p(window_label, "small")])
        if career_timing.get("technique") == "Western tropical transits":
            story.append(p("Transit windows use sampled daily contacts; their boundaries are approximate.", "small"))
        for item in timing_items[:2]:
            timing_content = [
                p(
                    str(item.get("planet_or_point") or item.get("technique") or "Calculated period")
                    + "  |  " + str(item.get("start_date") or "")
                    + " to " + str(item.get("end_date") or ""),
                    "diagram_bold",
                ),
                p("TRADITIONAL READING FOR THIS CAREER QUESTION", "label"),
                p(short(
                    item.get("career_development_interpretation")
                    or item.get("llm_interpretation")
                    or item.get("traditional_interpretation"),
                    820,
                ), "body"),
            ]
            linked_themes = [str(value) for value in item.get("linked_theme_titles") or [] if value]
            if linked_themes:
                link_text = (
                    "Why it is linked: This contact reaches a natal factor used in the chart themes for "
                    + " and ".join(linked_themes) + "."
                )
                timing_content.append(p(link_text, "small"))
            elif item.get("ambition_relevance"):
                timing_content.append(p(
                    "Why it is linked: " + short(item.get("ambition_relevance"), 260), "small"
                ))
            if item.get("calculated_natal_placement"):
                timing_content.append(p("Natal factor: " + str(item["calculated_natal_placement"]), "small"))
            if item.get("exact_calculation"):
                timing_content.append(p("Calculation: " + str(item["exact_calculation"]), "small"))
            if item.get("limitations"):
                timing_content.append(p("Limit: " + short(item["limitations"], 260), "small"))
            story.append(panel(timing_content, available_width, fill=colors.white, compact=True))
    if event_timings:
        story.extend([
            Spacer(1, 3),
            p("CAREER-EVENT TIMING CHECKS", "label"),
            p("These traditional house associations were selected for the stated goal. They organize chart factors for review; they do not predict an event.", "small"),
        ])
        for event in event_timings:
            houses_text = ", ".join(str(value) for value in event.get("candidate_houses") or [])
            if event.get("additional_house_links"):
                houses_text += " (additional: " + ", ".join(str(value) for value in event["additional_house_links"]) + ")"
            if event.get("condition_house"):
                houses_text += " (10th-house condition considered)"
            event_content = [
                p(str(event.get("title") or "Career event") + "  |  candidate houses " + (houses_text or "not available"), "diagram_bold"),
                p(short(event.get("house_rule_note") or "Curated candidate associations, not event triggers.", 150), "small"),
            ]
            linked_periods = event.get("period_highlights") or []
            if linked_periods:
                event_content.append(p("Active Maha-Antar-Pratyantar chain as of " + str(career_timing.get("generated_on") or "the report date") + ".", "small"))
                if event.get("period_links"):
                    event_content.append(p(f"{len(event['period_links'])} linked Dasha period(s) fall within the selected horizon; links are symbolic, not event dates.", "small"))
                event_content.append(p(short((event.get("dasha_convergence") or {}).get("interpretation") or "Calculated period links are symbolic only.", 200), "small"))
                for period in linked_periods[:3]:
                    level_name = {1: "Mahadasha", 2: "Antardasha", 3: "Pratyantardasha"}.get(period.get("level"), "Dasha")
                    period_text = (
                        f"{level_name}: {period.get('lord')} ({period.get('start_date')} to {period.get('end_date')})"
                    )
                    if period.get("level", 0) > 1 and period.get("mahadasha"):
                        period_text += f" within Maha {period['mahadasha']}"
                    if period.get("level", 0) > 2 and period.get("antardasha"):
                        period_text += f", Antar {period['antardasha']}"
                    if period.get("d1_placement_relevant"):
                        period_text += f"; placed in event house {period.get('d1_placement_house')}"
                    elif period.get("d1_placement_general_career_relevant"):
                        period_text += f"; placed in career house {period.get('d1_placement_house')}"
                    if period.get("rules_event_houses"):
                        period_text += "; rules event house(s) " + ", ".join(map(str, period["rules_event_houses"]))
                    if period.get("rules_general_career_houses"):
                        period_text += "; also rules career house(s) " + ", ".join(map(str, period["rules_general_career_houses"]))
                    if not period.get("has_direct_chart_link"):
                        period_text += "; no direct D1 career or selected-event link under these rules"
                    elif period.get("period_relevance") == "general_career_link":
                        period_text += "; broader career link only, not a direct link to the selected event houses"
                    d10 = period.get("d10_crosscheck") or {}
                    if d10.get("status") == "symbolic_career_structure_link":
                        period_text += "; D10: " + "; ".join(d10.get("roles") or [])
                        if d10.get("reliability_note"):
                            period_text += "; " + str(d10["reliability_note"])
                    elif d10.get("status") in {"unavailable", "unavailable_near_division_boundary"}:
                        period_text += "; D10 cross-check unavailable"
                    event_content.append(p(short(period_text, 210), "small"))
            elif event.get("dasha_status") == "not_requested":
                event_content.append(p("Vimshottari was not requested for this report.", "small"))
            elif event.get("dasha_status") == "unavailable_birth_time_unknown":
                event_content.append(p("Vimshottari is unavailable because birth time is marked unknown.", "small"))
            else:
                event_content.append(p("No period lord linked to these event houses during the selected horizon.", "small"))
            transit = event.get("transit_assessment") or {}
            transit_windows = transit.get("windows") or []
            if transit_windows:
                event_content.append(p(f"{len(transit_windows)} Saturn/Jupiter contact window(s) calculated; one is highlighted below.", "small"))
                window = transit_windows[0]
                event_content.append(p(
                    short(
                        f"{window.get('transit_body')} transit: {window.get('relation')} to {window.get('target')}, "
                        f"{window.get('start_date')} to {window.get('end_date')}. "
                        f"{window.get('traditional_interpretation')}",
                        290,
                    ),
                    "small",
                ))
            else:
                event_content.append(p(short(transit.get("reason") or "No relevant Saturn/Jupiter contact was calculated.", 150), "small"))
            story.append(panel(event_content, available_width, accent=True, fill=paper, compact=True))
    if western_timing_section and event_forecast.get("events"):
        from .career_event_forecast import monthly_event_summary_rows
        event_months = monthly_event_summary_rows(event_forecast)
        if event_months:
            story.append(PageBreak())
            story.extend(heading(
                "09", f"{event_horizon_months or len(event_months)}-Month Forecast and Monthly Event Breakdown",
                f"This summary covers the {event_horizon_label} horizon. Complete and partial activations are labeled separately, with exact active dates and leading contacts; Section 12 retains full timing records. Dates do not predict an event.",
            ))
            story.append(p("Combined criteria met means every configured condition aligns. Partial: some criteria met means a relevant activation appears, but the full combination is not met. Months without either may still contain other career contacts listed in the technical reference.", "small"))
            event_rows = [[
                p("MONTH / EXACT DATES", "label"), p("PROMOTION TIMING", "label"),
                p("JOB-CHANGE TIMING", "label"), p("PAY-REVIEW TIMING", "label"),
            ]]
            for month in event_months:
                event_cells = []
                status_cells = month.get("timing_statuses") or []
                for event_index, cell in enumerate(month["cells"]):
                    contents = []
                    if event_index < len(status_cells):
                        contents.extend(
                            p(status.get("label"), "event_" + str(status.get("key") or "insufficient_data"))
                            for status in status_cells[event_index]
                        )
                    contents.extend(p(text, "small") for text in cell)
                    event_cells.append(contents)
                event_rows.append([
                    [p("Month " + str(month["index"]), "diagram_bold"),
                     p(month["start_date"] + " to " + month["end_date"], "small")],
                    *event_cells,
                ])
            event_table = Table(
                event_rows,
                colWidths=[available_width * 0.19] + [available_width * 0.81 / 3] * 3,
                repeatRows=1,
            )
            event_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.append(event_table)
    monthly_forecast = report.get("monthly_forecast") or vm.get("monthly_forecast") or {}
    monthly_periods = monthly_forecast.get("months") or []
    if monthly_periods:
        from .career_monthly_forecast import monthly_career_display_rows, monthly_career_method_summary
        event_forecast = report.get("event_forecast") or {}
        display_months = monthly_career_display_rows(monthly_forecast, event_forecast)
        story_months = {item.get("index"): item for item in (report.get("career_story") or {}).get("months") or []}
        if not (western_timing_section and event_forecast.get("events")):
            story.append(PageBreak())
        if is_vedic:
            forecast_months = monthly_forecast.get("horizon_months") or len(monthly_periods)
            story.extend(heading(
                "09", "Month Forecast and Monthly Event Breakdown",
                f"A chronological timeline for the selected {forecast_months}-month horizon. Each month combines the Vedic monthly transit reading, Vimshottari period context, and separate promotion, job-change and income timing assessments.",
            ))
        elif western_timing_section and not event_forecast.get("events"):
            forecast_months = monthly_forecast.get("horizon_months") or len(monthly_periods)
            story.extend(heading(
                "09", f"{forecast_months}-Month Forecast and Monthly Event Breakdown",
                "Monthly transit contacts and event timing across the selected horizon.",
            ))
        story.append(p("MONTH-BY-MONTH FORECAST", "subheading"))
        story.append(p("Monthly transit tone: Supportive means selected supportive contacts and no selected demanding contact; Mixed means both tones are present; Demanding means a demanding contact is selected without a supportive one. Emphasis only and No clear signal indicate no directional tone. Unavailable means required timing data is incomplete. These labels describe symbolic contacts, not career outcomes.", "small"))
        story.append(p("Combined criteria met means all configured topic-timing conditions align. Partial: some criteria met means at least one relevant activation appears, but the complete combination is not met. These event statuses are separate from the monthly transit tone.", "small"))
        story.append(p("Each row is chronological. Vimshottari context and the three career-event assessments are separate techniques and can differ from monthly transit tone.", "small") if is_vedic else p("Each row separates broad background themes from dated contacts active during that rolling period.", "small"))
        story.append(p("Background themes describe broader monthly context. Active transit contacts name dated windows to natal factors and may cover only part of a month. Other methods are shown separately and do not change event-timing assessments.", "small"))
        for method_note in monthly_career_method_summary(monthly_forecast, event_forecast):
            story.append(p(method_note, "small"))
        if monthly_forecast.get("status") in {"partial", "unavailable"}:
            notes = list(dict.fromkeys(
                note for month in monthly_periods for note in month.get("cautions") or []
            ))
            for note in notes:
                story.append(p(note, "small"))
        rows = [[p("MONTH / EXACT DATES", "label"), p("MONTHLY TRANSIT, VIMSHOTTARI CONTEXT AND CAREER EVENT ASSESSMENTS" if is_vedic else "BACKGROUND THEME, ACTIVE CONTACTS AND OTHER TIMING CONTEXT", "label")]]
        for month in display_months:
            detail = [p("MONTHLY TRANSIT TONE", "label"),
                      p(month.get("career_inference_display_label") or "Unavailable", "month_" + str(month.get("career_inference_display_label") or "Unavailable").casefold().replace(" ", "_")),
                      p(month.get("career_inference_display_reason") or "No monthly tone explanation is available.", "small"),
                      p("BACKGROUND THEME", "label"), p(month.get("outlook_label") or "Timing unavailable", "diagram_bold"),
                      p(month.get("summary") or "No monthly summary is available.", "small")]
            if is_vedic and month.get("transit_day_summary"):
                detail.extend([p("MOON-RELATIVE JUPITER/SATURN TRANSIT DAYS", "label"),
                               p(month["transit_day_summary"], "small")])
            if month.get("background_period_context"):
                detail.append(p("VIMSHOTTARI PERIOD CONTEXT" if is_vedic else "BACKGROUND PERIOD CONTEXT", "label"))
                detail.extend(p(text, "small") for text in month["background_period_context"][:3])
            if is_vedic and month.get("event_assessments"):
                detail.append(p("PROMOTION, JOB-CHANGE AND INCOME ASSESSMENTS", "label"))
                for assessment in month["event_assessments"]:
                    detail.append(p(assessment.get("title") or "Career event", "diagram_bold"))
                    assessment_details = assessment.get("details") or []
                    for status in assessment.get("timing_statuses") or []:
                        duration = " (" + str(status.get("duration")) + ")" if status.get("duration") else ""
                        detail.append(p(
                            str(status.get("label") or "Timing status") + duration,
                            "event_" + str(status.get("key") or "insufficient_data"),
                        ))
                    if assessment_details:
                        remaining = assessment_details[1:] if assessment.get("timing_statuses") else assessment_details
                        if not assessment.get("timing_statuses"):
                            detail.append(p(remaining[0], "diagram_bold"))
                            remaining = remaining[1:]
                        detail.extend(p(text, "small") for text in remaining)
            if month.get("active_natal_contacts"):
                detail.append(p("ACTIVE ROLLING TRANSIT WINDOWS TO NATAL FACTORS", "label"))
                detail.extend(p(text, "small") for text in month["active_natal_contacts"])
                if month.get("active_natal_contact_count", 0) > len(month["active_natal_contacts"]):
                    detail.append(p(str(month["active_natal_contact_count"] - len(month["active_natal_contacts"])) + " additional active contact(s) in this period.", "small"))
            elif monthly_forecast.get("transit_status") == "unavailable":
                detail.append(p("Active transit contacts: unavailable for this period.", "small"))
            else:
                detail.append(p("No career-relevant natal transit contact is active in this rolling month; the broader theme is not an event trigger.", "small"))
            if month.get("progressed_contacts"):
                detail.append(p("SECONDARY PROGRESSED ASPECTS", "label"))
                detail.extend(p(text, "small") for text in month["progressed_contacts"])
                if month.get("progressed_contact_count", 0) > len(month["progressed_contacts"]):
                    detail.append(p(str(month["progressed_contact_count"] - len(month["progressed_contacts"])) + " additional progressed contact(s) in this period.", "small"))
            if month.get("solar_arc_contacts"):
                detail.append(p("SOLAR ARC CONTACTS", "label"))
                detail.extend(p(text, "small") for text in month["solar_arc_contacts"])
            if month.get("annual_profection_context"):
                detail.append(p("OPTIONAL ANNUAL PROFECTION CONTEXT", "label"))
                detail.extend(p(text, "small") for text in month["annual_profection_context"])
            narrative_month = story_months.get(month.get("index"))
            narrative = ([month.get("monthly_interpretation")] if is_vedic and month.get("monthly_interpretation") else
                         narrative_month.get("paragraphs") if narrative_month else month.get("interpretation_paragraphs"))
            if narrative:
                detail.append(p("CHART INTERPRETATION", "label"))
                detail.extend(p(text, "small") for text in narrative)
            if month.get("status") in {"partial", "unavailable"}:
                detail.append(p("Timing data: " + str(month["status"]) + ". See the monthly limitations above.", "small"))
            rows.append([
                [p(f"Period {month.get('index')}", "diagram_bold"),
                 p(f"{month.get('start_date')} to {month.get('end_date')}", "small")],
                detail,
            ])
        monthly_table = Table(rows, colWidths=[available_width * 0.23, available_width * 0.77], repeatRows=1)
        monthly_table.setStyle(TableStyle([
            ("NOSPLIT", (0, -2), (-1, -1)),
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(monthly_table)

    # 6. Real-world pathway comparison. The matrix contains no astrology-derived scores.
    matrix_heading = heading(
        "06",
        "Career Paths, Leadership and Professional Growth",
        "Compare specialist, management, executive leadership and entrepreneurial paths. Chart factors that support or qualify the stated direction are shown separately from practical role requirements.",
    )
    matrix = visuals.get("pathway_matrix") or {}
    columns = matrix.get("columns") or ["Specialist", "Manager / team lead", "Founder / independent"]
    matrix_rows = [[p("REAL-WORLD CRITERION", "label")] + [p(name.upper(), "label") for name in columns]]
    selected = matrix.get("selected") or "Not specified"
    pathway_limit = "The matrix describes common responsibility patterns. Actual authority, commercial exposure and risk vary by role and organization."
    if divisional_section_context.get("applicable"):
        pathway_limit += " The configured D10 rules do not compare employment with entrepreneurship."
    for row in matrix.get("rows") or []:
        matrix_rows.append([p(row.get("criterion"), "diagram_bold")] + [p(value, "diagram") for value in row.get("values") or []])
    preference_row = len(matrix_rows)
    matrix_rows.append([
        p("USER PREFERENCE", "label"),
        p(str(selected) + " | " + pathway_limit, "small"),
        *([""] * (len(columns) - 1)),
    ])
    criterion_width = 2.7 * cm if len(columns) >= 4 else 3.0 * cm
    col_widths = [criterion_width] + [(available_width - criterion_width) / len(columns)] * len(columns)
    matrix_table = Table(matrix_rows, colWidths=col_widths, repeatRows=1)
    selected_index = (matrix["selected_index"] + 1) if matrix.get("selected_index") is not None else next((index + 1 for index, name in enumerate(columns) if name.casefold() in selected.casefold()), None)
    table_commands = [
        ("BACKGROUND", (0, 0), (-1, 0), pale_blue), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
        ("GRID", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("SPAN", (1, preference_row), (len(columns), preference_row)),
        ("BACKGROUND", (0, preference_row), (len(columns), preference_row), paper),
    ]
    if selected_index is not None:
        table_commands.extend([
            ("LINEBEFORE", (selected_index, 0), (selected_index, -1), 1.6, red),
            ("LINEAFTER", (selected_index, 0), (selected_index, -1), 1.6, red),
        ])
    matrix_table.setStyle(TableStyle(table_commands))
    story.append(KeepTogether([*matrix_heading, matrix_table, Spacer(1, 9)]))
    remedy_items = report.get("remedies") or []
    if remedy_items:
        remedy_lines = [
            p("OPTIONAL TRADITIONAL PRACTICES", "label"),
            p("These suggestions follow traditional dignity classifications and are for personal reflection.", "small"),
        ]
        for remedy in remedy_items:
            remedy_lines.append(p(
                f"{remedy.get('planet')} ({remedy.get('issue')}): "
                + short(remedy.get("recommendation"), 130)
                + " " + short(remedy.get("reflection"), 150),
                "small",
            ))
        story.append(panel(remedy_lines, available_width, fill=colors.white, compact=True))
    story.append(PageBreak())

    # 7. Financial security, networks, partnerships, transitions and mobility.
    story.extend(heading(
        "07",
        "Work Environment, Earnings, Relationships and Mobility",
        "Chart themes are symbolic. Practical questions below rely on observable market conditions and personal constraints.",
    ))
    advancement = report.get("advancement") or {}
    coaching_checks = report.get("coaching_checks") or {}
    event_timings = (executive_reading.get("timing_assessment") or {}).get("event_assessments") or []
    timing_event_map = {str(item.get("event_id")): item for item in event_timings if isinstance(item, dict)}
    cards = [
        ("Earnings and financial security", advancement.get("earnings"), coaching_checks.get("earnings", ""), "salary_increase"),
        ("Professional networks and reputation", advancement.get("networks"), coaching_checks.get("networks", ""), "public_recognition"),
        ("Partnerships and job changes", (advancement.get("partnerships") or "") + " " + (advancement.get("change") or ""), coaching_checks.get("partnerships_and_change", ""), "job_change"),
        ("International or remote opportunities", advancement.get("mobility"), coaching_checks.get("mobility", ""), "international_assignment"),
    ]
    card_cells = []
    for index, (title, chart_text, practical_text, event_id) in enumerate(cards):
        card_content = [
            p(title.upper(), "label"),
            p("ASTROLOGICAL INTERPRETATION", "diagram_bold"),
            p(short(chart_text, 360), "small"),
        ]
        event_record = timing_event_map.get(event_id)
        if event_record:
            event_period_count = len(event_record.get("period_links") or [])
            transit_count = len(((event_record.get("transit_assessment") or {}).get("windows") or []))
            card_content.append(p(
                f"ASTROLOGICAL TIMING CHECK  |  {event_period_count} linked Dasha period(s); {transit_count} Saturn/Jupiter transit contact(s). Symbolic links, not an event or income forecast.",
                "small",
            ))
        card_content.extend([
            p("CAREER-COACHING CHECK", "diagram_bold"),
            p(practical_text, "small"),
        ])
        card_cells.append(panel(card_content, (available_width - 8) / 2, accent=index == 0, fill=paper if index in (0, 3) else colors.white, compact=True))
    for index in range(0, len(card_cells), 2):
        row = Table([card_cells[index:index + 2]], colWidths=[available_width / 2] * 2)
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        story.append(row)
    story.append(panel([
        p("DECISION CHECK", "label"),
        p("Before changing roles, organizations or geography, compare scope, decision authority, market demand, financial impact and personal fit. These are coaching criteria, not astrological conclusions.", "body"),
    ], available_width, accent=True, fill=pale_blue, compact=True))
    if divisional_section_context.get("applicable"):
        story.append(p("Earnings and network themes here use D1. The current D9/D10 rules do not calculate salary, wealth, or commercial outcomes.", "small"))
    # Detailed D1 livelihood/gains yoga checks already appear in Career Aptitude
    # Synthesis and the technical appendix. Repeating them here could push a
    # small panel onto its own continuation page after the four financial and
    # mobility cards. Keep this section focused on the chart-linked themes and
    # decision context; the full yoga evidence remains in those later sections.
    story.append(PageBreak())

    # Keep the selected horizon and its first practical checkpoints together.
    planning_model = reader_content.get("planning") or {}
    planning_title = (
        "Career Planning Horizon and Practical Implications"
        if western_timing_section or is_vedic else visuals.get("roadmap_title") or "Your planning horizon"
    )
    planning_deck = (
        planning_model.get("intro") or "Use the selected planning horizon as a sequence of practical decision checkpoints."
        if is_vedic else "A practical planning sequence for the selected horizon; it is not astrological timing."
    )
    planning_content = heading(
        "10" if western_timing_section or is_vedic else "08",
        planning_title,
        planning_deck,
    )
    roadmap = visuals.get("roadmap") or []
    goal_practical_considerations = planning_model.get("goal_practical_considerations") or []
    if not planning_model and supplied_career_context:
        from .career_reader_content import _goal_practical_considerations
        goal_practical_considerations = _goal_practical_considerations(report)

    def append_goal_practical_checks() -> None:
        if not goal_practical_considerations:
            return
        contents = [p("PRACTICAL CONSIDERATIONS FOR YOUR CAREER CONTEXT", "label")]
        for check in goal_practical_considerations:
            contents.extend([
                p(check.get("title") or "Practical check", "diagram_bold"),
                p(check.get("text") or "", "small"),
            ])
        planning_content.append(panel(contents, available_width, accent=True, fill=pale_blue, compact=True))

    display_roadmap = [
        {
            **stage,
            "title": stage.get("llm_title") or stage.get("title"),
            "action": stage.get("llm_action") or stage.get("action"),
            "evidence": stage.get("llm_evidence") or stage.get("evidence"),
        }
        for stage in roadmap
    ]
    if is_vedic:
        planning_content.append(panel([
            p("PLANNING HORIZON AND FORECAST COVERAGE", "label"),
            p(planning_model.get("horizon_summary") or planning_model.get("note") or "Dated monthly forecast coverage is unavailable.", "body"),
        ], available_width, accent=True, fill=pale_blue, compact=True))
        append_goal_practical_checks()
        planning_content.extend([
            Spacer(1, 5),
            p("DECISION CALENDAR", "diagram_bold"),
            p(planning_model.get("calendar_intro") or "Review evidence and practical constraints at each checkpoint.", "small"),
        ])
        calendar = planning_model.get("decision_calendar") or []
        if calendar:
            card_width = (available_width - 8) / 2
            cards = []
            for item in calendar:
                contents = [
                    p(str(item.get("period") or "Planning checkpoint") + "  |  " + str(item.get("date_range") or item.get("range") or ""), "label"),
                    p(item.get("title") or "Review the next step", "diagram_bold"),
                    p(item.get("action") or "Review work evidence, opportunities and constraints.", "small"),
                    p("Evidence to review: " + str(item.get("evidence") or "Work evidence, feedback and a written decision."), "small"),
                ]
                highlights = item.get("timing_highlights") or []
                if highlights:
                    highlight = highlights[0]
                    contents.extend([
                        p("CALCULATED ASTROLOGICAL CONTEXT", "label"),
                        p(str(highlight.get("date_range") or "") + " | " + str(highlight.get("title") or "Calculated timing"), "small"),
                    ])
                    if highlight.get("summary"):
                        contents.append(p(highlight["summary"], "small"))
                else:
                    contents.append(p(item.get("coverage_note") or "See the monthly forecast for dated chart context.", "small"))
                cards.append(panel(contents, card_width, accent=True, fill=paper, compact=True))
            for card_index in range(0, len(cards), 2):
                pair = [cards[card_index], cards[card_index + 1] if card_index + 1 < len(cards) else ""]
                row = Table([pair], colWidths=[card_width, card_width])
                row.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                if card_index:
                    planning_content.append(KeepTogether([p("DECISION CALENDAR, CONTINUED", "label"), row]))
                else:
                    planning_content.append(row)
        else:
            planning_content.append(p("No practical stage calendar was supplied. Use the monthly forecast, where available, as dated timing context.", "body"))
        planning_content.append(p(planning_model.get("note"), "small"))
    elif roadmap:
        planning_content.append(Spacer(1, 2))
        append_goal_practical_checks()
        planning_content.append(CareerRoadmap(display_roadmap))
    elif not is_vedic:
        append_goal_practical_checks()
    if not is_vedic and visuals.get("roadmap") and report.get("professional_context"):
        planning_content.append(p("Milestones follow your selected horizon; they are review points, not predictions.", "small"))
    elif not is_vedic:
        planning_content.append(p("No calendar horizon was supplied; stages have no assigned dates.", "small"))

    # 9. Personalized, practical 90-day experiment, laid out in wide rows to avoid a sparse spill page.
    plan = visuals.get("plan") or report.get("plan") or {}
    plan_stages = visuals.get("plan_stages") or []
    steps = [
        ("DAYS 01-30", plan_stages[0]["title"], plan.get("days_01_30"), plan_stages[0]["evidence"]),
        ("DAYS 31-60", plan_stages[1]["title"], plan.get("days_31_60"), plan_stages[1]["evidence"]),
        ("DAYS 61-90", plan_stages[2]["title"], plan.get("days_61_90"), plan_stages[2]["evidence"]),
    ]
    plan_rows = [[
        p("PERIOD", "label"), p("DEVELOPMENT ACTION", "label"), p("EVIDENCE TO KEEP", "label"),
    ]]
    for index, (period, title, action, output) in enumerate(steps):
        plan_rows.append([
            p(period.replace("DAYS ", "Days "), "label"),
            [p(title, "diagram_bold"), p(action, "small")],
            p(output, "small"),
        ])
    plan_table = Table(
        plan_rows,
        colWidths=[2.3 * cm, 9.1 * cm, available_width - 11.4 * cm],
        repeatRows=1,
    )
    plan_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
        ("GRID", (0, 0), (-1, -1), 0.35, line),
        ("LINEBEFORE", (0, 1), (0, -1), 2, red),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    planning_content.extend([
        Spacer(1, 4),
    ])
    if western_timing_section:
        planning_content.extend([p("Your 90-day development plan", "subheading"), plan_table])
    elif is_vedic:
        planning_content.append(KeepTogether([
            p("10 / CAREER PLANNING HORIZON AND PRACTICAL IMPLICATIONS, CONTINUED", "label"),
            p("FIRST 90 DAYS", "subheading"),
            plan_table,
        ]))
    else:
        planning_content.extend(heading("09", "Your 90-day development plan", "Practical actions use the stated role and goal; they are not derived from astrology."))
        planning_content.append(plan_table)
    planning_content.append(Spacer(1, 4))
    questions = visuals.get("conversation_prompts") or report.get("reader_questions") or []
    if questions:
        planning_content.append(panel([p("CONVERSATION PROMPTS", "label")] + [p(f"{i}. {question}", "small") for i, question in enumerate(questions[:3], 1)], available_width, fill=pale_blue, compact=True))
    else:
        planning_content.append(panel([
            p("CONVERSATION PROMPTS", "label"),
            p("What evidence matters for the stated goal? Which opportunity can I test now? Whose informed feedback would help?", "small"),
        ], available_width, fill=pale_blue, compact=True))
    planning_content.extend([
        Spacer(1, 4),
        p("Keep a monthly record of relevant work, informed feedback, real opportunities and the conditions that help you do your best work. Adjust the experiment to your responsibilities.", "small"),
    ])
    if is_vedic:
        story.extend(planning_content)
    else:
        story.append(KeepTogether(planning_content))
    story.append(PageBreak())

    # 9. Unified, deterministic career-aptitude synthesis. All factual fields
    # come from existing chart, signature, yoga, divisional, and timing results.
    aptitude = report.get("career_aptitude") or visuals.get("career_aptitude") or {}
    aptitude_dimensions = aptitude.get("dimensions") or {}
    story.extend(heading(
        "11" if western_timing_section or is_vedic else "10",
        "Detailed Career Synthesis" if western_timing_section or is_vedic else "Career aptitude synthesis",
        "A combined view of traditional profession themes, achievement themes, chart cross-checks, and calculated timing.",
    ))
    method = aptitude.get("chart_method") or {}
    method_text = " | ".join(part for part in (
        str(method.get("astrological_system") or "Selected chart system").capitalize(),
        str(method.get("zodiac") or "").capitalize(),
        (str(method.get("house_system") or "").replace("_", " ").title() + " houses") if method.get("house_system") else "",
        (str(method.get("ayanamsha_used")) + " ayanamsha") if method.get("ayanamsha_used") else "",
    ) if part)
    story.append(p(
        "Each result compares the calculated chart with the named traditional rules. It is not a measure of ability, practical fit, or career success. Supplied roles and options are not independently verified.",
        "small",
    ))
    if method_text or aptitude.get("version"):
        story.append(p(
            "Method: " + method_text + (" | Synthesis " + str(aptitude.get("version")) if aptitude.get("version") else ""),
            "small",
        ))

    def aptitude_item_panel(item: Dict[str, Any], width: float = None) -> Table:
        width = width or available_width
        status_text = status_labels.get(item.get("alignment_category"), status_labels["insufficient_data"])
        contents = [
            p(str(item.get("title") or "Career theme") + "  |  " + status_text, "label"),
            p(item.get("llm_interpretation") or item.get("summary") or "No interpretation is available for this comparison.", "small"),
        ]
        for field, label in (
            ("supporting_indicators", "Support"),
            ("limiting_indicators", "Tensions"),
            ("non_prominent_indicators", "Not prominent"),
        ):
            factors = item.get(field) or []
            if not factors:
                continue
            details = []
            for factor in factors[:2]:
                evidence = factor.get("evidence") or factor.get("observed_evidence") or []
                ref = str(evidence[0].get("label") or "") if evidence and isinstance(evidence[0], dict) else ""
                details.append(str(factor.get("title") or "Selected factor") + (" (" + ref + ")" if ref else ""))
            contents.append(p(label + ": " + "; ".join(details), "small"))
        crosscheck = item.get("d1_d10_crosscheck") or {}
        if crosscheck:
            contents.append(p(
                "D1/D10: " + str(crosscheck.get("label") or "Cross-check status unavailable") + ". "
                + str(crosscheck.get("interpretation") or ""),
                "small",
            ))
        yoga = item.get("yoga_assessment") or {}
        yoga_parts = [str(yoga.get("note") or "Yoga assessment unavailable.")]
        for record in yoga.get("records") or []:
            yoga_parts.append(str(record.get("title") or record.get("rule_id") or "Yoga") + ": " + str(record.get("status_label") or record.get("status") or "unavailable"))
        if yoga_parts:
            contents.append(p("Yoga checks: " + " ".join(yoga_parts), "small"))
        rules = item.get("calculation_rules") or []
        if rules:
            contents.append(p(
                "Rules: " + "; ".join(
                    str(rule.get("rule_id") or rule.get("title") or "Rule") + " [" + str(rule.get("status") or "not assessed") + "]"
                    for rule in rules
                ),
                "small",
            ))
        return panel(contents, width, fill=paper, compact=True)

    def append_aptitude_group(title: str, items: List[Dict[str, Any]], fallback: str = "", trailing: List[Any] = None) -> None:
        """Keep each aptitude heading with at least the first useful content block."""
        group = [p(title, "label")]
        if items:
            group.append(aptitude_item_panel(items[0]))
        else:
            group.append(p(fallback or "No assessment is available.", "small"))
        if trailing:
            group.extend(trailing)
        story.append(KeepTogether(group))
        for item in items[1:]:
            story.append(aptitude_item_panel(item))

    comparison = aptitude_dimensions.get("archetype_comparison") or {}
    comparison_items = comparison.get("assessments") or []
    append_aptitude_group(
        "PROFESSION AND CAREER-PATH COMPARISON",
        comparison_items,
        comparison.get("summary") or "No profession archetype was available to compare.",
    )
    yoga_records = comparison.get("general_d1_career_yogas") or []
    if yoga_records:
        formed_yogas = [item for item in yoga_records if item.get("status") == "formed"]
        partial_yogas = [item for item in yoga_records if item.get("status") == "partial"]
        unavailable_yogas = [item for item in yoga_records if item.get("status") == "unavailable"]
        yoga_summary = [
            "General D1 Jyotisha combinations are checked separately from profession alignment.",
        ]
        if formed_yogas:
            yoga_summary.append("Fully formed: " + ", ".join(str(item.get("title") or item.get("rule_id")) for item in formed_yogas[:4]) + ("." if len(formed_yogas) <= 4 else ", and others."))
        if partial_yogas:
            yoga_summary.append("Partial: " + ", ".join(str(item.get("title") or item.get("rule_id")) for item in partial_yogas[:3]) + ("." if len(partial_yogas) <= 3 else ", and others."))
        if not formed_yogas and not partial_yogas and not unavailable_yogas:
            yoga_summary.append("No listed combination met its configured conditions; this is not a career disqualification.")
        if unavailable_yogas:
            yoga_summary.append(f"{len(unavailable_yogas)} combination check(s) are unavailable from the chart data.")
        story.append(panel([p("GENERAL D1 CAREER COMBINATIONS", "label")] + [p(line, "small") for line in yoga_summary], available_width, fill=paper, compact=True))

    authority = aptitude_dimensions.get("authority_and_advancement") or {}
    authority_items = authority.get("assessments") or []
    append_aptitude_group(
        "AUTHORITY AND ADVANCEMENT",
        authority_items,
        authority.get("summary") or "No authority or advancement assessment is available.",
    )

    finance = aptitude_dimensions.get("financial_potential") or {}
    finance_items = [finance["assessment"]] if finance.get("assessment") else []
    append_aptitude_group(
        "FINANCIAL POTENTIAL THROUGH CAREER",
        finance_items,
        finance.get("summary") or "No financial career-signature assessment is available.",
        trailing=[p("This symbolic comparison does not estimate income, salary, or wealth.", "small")],
    )

    stability = aptitude_dimensions.get("stability_vs_transformation") or {}
    stability_items = [stability.get(key) for key in (
        "stability_assessment", "transition_assessment", "independent_path_assessment",
    ) if stability.get(key)]
    stability_items.extend(stability.get("pathway_comparison") or [])
    append_aptitude_group(
        "STABILITY VERSUS TRANSFORMATION",
        stability_items,
        stability.get("summary") or "No stability or transition assessment is available.",
    )

    timing = aptitude_dimensions.get("timing_and_opportunities") or {}
    event_assessments = timing.get("event_assessments") or []
    timing_contacts = timing.get("calculated_contacts") or []
    events_with_calculated_periods = [
        event for event in event_assessments
        if event.get("period_links")
        or ((event.get("transit_assessment") or {}).get("windows") or [])
    ]
    has_calculated_timing = bool(timing_contacts or events_with_calculated_periods)
    if has_calculated_timing:
        timing_meta = "Selected horizon: " + str(timing.get("selected_horizon") or "Not supplied")
        if timing.get("generated_on"):
            timing_meta += " | Prepared " + str(timing["generated_on"])
        timing_meta += " | Status: " + str(timing.get("status") or "available").replace("_", " ")
        timing_group = [p("TIMING AND OPPORTUNITIES", "label"), panel([
            p(timing_meta, "small"),
            p(timing.get("summary") or "Calculated contacts are listed below.", "small"),
        ], available_width, fill=paper, compact=True)]
        story.append(KeepTogether(timing_group))
        for event in events_with_calculated_periods:
            story.append(p(
                str(event.get("title") or event.get("event_id") or "Selected event")
                + " is the timing category linked to this report's career question. "
                + "Its calculated period and transit detail is shown in Section 04; "
                + "house combinations organize factors to inspect and do not trigger events.",
                "small",
            ))
        if not events_with_calculated_periods:
            contact_content = []
            for contact in timing_contacts[:3]:
                contact_content.append(p(
                    str(contact.get("planet_or_point") or contact.get("technique") or "Calculated contact")
                    + (" | " + str(contact.get("start_date")) + " to " + str(contact.get("end_date")) if contact.get("start_date") else "")
                    + ". Single-technique contact; combined timing was not assessed.",
                    "small",
                ))
            story.append(panel(contact_content, available_width, fill=paper, compact=True))
    calculation_record = report.get("calculation") or {}
    method_notes = calculation_record.get("method_notes") or []
    method_text = (
        "The reading uses the 10th house and its ruler for career direction. "
        + midheaven_house_relationship(
            calculation_record.get("house_system") or header.get("house_system")
        )
        + " Other houses are used only when birth-time data supports them. Aspect labels and orbs come from the calculated chart."
    )
    career_yoga_assessment = report.get("career_yoga_assessment") or (report.get("executive_reading") or {}).get("career_yoga_assessment") or {}
    limits = "No salary, promotion, job offer, business outcome, or relocation outcome is forecast. Astrology is not a scientifically validated career-prediction method."
    method_content = [
        p("CALCULATION AND INTERPRETATION NOTES", "label"),
        p("Chart positions, house cusps and aspects are calculated from the supplied birth details and selected chart settings. Timing windows use the planetary contacts and techniques described in this report.", "small"),
        p(method_text, "small"),
    ]
    if is_western:
        method_content.append(p(
            f"Natal aspect orb limits: {DEFAULT_ORB['default']:.2f}° by default and "
            f"{max(DEFAULT_ORB.get('Sun', DEFAULT_ORB['default']), DEFAULT_ORB.get('Moon', DEFAULT_ORB['default'])):.2f}° "
            "when Sun or Moon is an endpoint. Each pair uses the larger endpoint limit; this rule also applies to ASC/MC contacts and does not vary by aspect type.",
            "small",
        ))
    method_content.extend(p("-  " + str(note), "small") for note in method_notes[:2])
    fact_boundary = aptitude.get("fact_boundary") or {}
    fact_notes = [
        fact_boundary.get("chart_facts"),
        fact_boundary.get("professional_context"),
        fact_boundary.get("real_world_assessment"),
        fact_boundary.get("interpretation"),
    ]
    for note in fact_notes:
        if note:
            method_content.append(p(note, "small"))
    method_content.extend([
        p("Professional context used: " + ("; ".join(report.get("professional_context") or []) or "No professional context supplied; practical recommendations remain exploratory."), "small"),
        p(limits, "small"),
    ])
    source_refs = (career_yoga_assessment.get("reference_library") or {}).get("source_references") or {}
    linked_sources = [
        (str(value.get("title") or key), str(value.get("url") or ""))
        for key, value in sorted(source_refs.items())
        if isinstance(value, dict) and value.get("url")
    ]
    if linked_sources:
        source_links = "; ".join(
            f'<link href="{escape(url, quote=True)}" color="{navy.hexval()}">{escape(title)}</link>'
            for title, url in linked_sources
        )
        method_content.append(Paragraph("Selected yoga-rule sources: " + source_links, styles["small"]))
    # 10. Complete technical appendix and exact supplied aspect orbs.
    story.append(PageBreak())
    story.extend(heading(
        "12" if western_timing_section or is_vedic else "10",
        "Methodology, Calculation Notes and Optional Practices" if western_timing_section else "Natal data and methodology appendix",
        "The positions and aspects below come from the calculated chart payload used to build this report.",
    ))
    story.append(panel(method_content, available_width, accent=True, fill=pale_blue, compact=True))
    birth_rows = [
        [p("Birth information", "label"), p(f"{report.get('birth_date_display') or birth.get('date') or 'Not provided'}  |  {report.get('birth_time_display') or birth.get('time') or 'Not provided'}", "small")],
        [p("Place and timezone", "label"), p(f"{birth.get('place_label') or 'Not provided'}  |  {birth.get('timezone') or 'Not provided'}", "small")],
        [p("Chart settings", "label"), p(f"{str((report.get('calculation') or {}).get('system') or header.get('system') or 'Not provided').capitalize()} / {str((report.get('calculation') or {}).get('zodiac') or header.get('zodiac') or 'Not provided').capitalize()}  |  {report.get('house_system_display') or header.get('house_system') or 'House system not provided'}", "small")],
    ]
    if birth.get("lat") is not None and birth.get("lon") is not None:
        birth_rows.append([p("Coordinates", "label"), p(f"{birth['lat']}, {birth['lon']}", "small")])
    birth_sensitivity = report.get("birth_time_sensitivity") or {}
    if birth_sensitivity.get("status"):
        precision_labels = {
            "verified": "Marked verified by caller",
            "approximate": "Marked approximate by caller",
            "unknown": "Not specified",
        }
        precision_text = "Clock-time accuracy: " + precision_labels.get(
            str(birth.get("birth_time_precision") or "unknown"), "Not specified"
        ) + ". " + str(birth_sensitivity.get("reason") or "Sensitivity was not evaluated.")
        if birth.get("birth_time_uncertainty_minutes") is not None:
            precision_text += f" (±{birth['birth_time_uncertainty_minutes']} minutes; {birth_sensitivity.get('sample_count', 0)} samples)."
        birth_rows.append([p("Clock-time accuracy and sensitivity", "label"), p(precision_text, "small")])
    calculation_record = report.get("calculation") or {}
    if calculation_record.get("divisional_chart_version"):
        birth_rows.append([
            p("Divisional chart method", "label"),
            p(
                str(calculation_record.get("divisional_chart_version"))
                + "  |  Career rules: "
                + str(calculation_record.get("divisional_career_rule_version") or "not specified"),
                "small",
            ),
        ])
    birth_table = Table(birth_rows, colWidths=[3.2 * cm, available_width - 3.2 * cm])
    birth_table.setStyle(TableStyle([
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [paper, colors.white]), ("GRID", (0, 0), (-1, -1), 0.3, line),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    divisional = report.get("divisional_charts") or {}
    varga_charts = divisional.get("charts") or {}
    story.extend([birth_table, Spacer(1, 5)])
    if divisional.get("status") != "calculated" and not is_vedic:
        position_heading = p("BIRTH CHART POSITIONS", "label")
        position_rows = [[p("Glyph", "label"), p("Planet / angle", "label"), p("Position", "label"), p("House", "label"), p("Motion", "label")]]
        career_chart = vm.get("career_chart") or {}
        if is_western:
            for angle_key, angle_name in (("ascendant", "Ascendant (ASC)"), ("mc", "Midheaven (MC)")):
                try:
                    longitude = round(float((career_chart.get("angles") or {}).get(angle_key)) % 360.0, 2) % 360.0
                    position = f"{ZODIAC_NAMES[int(longitude // 30)]} {longitude % 30.0:.2f}°"
                except (OverflowError, TypeError, ValueError):
                    continue
                position_rows.append([
                    p("", "diagram"), p(angle_name, "diagram_bold"),
                    p(position, "diagram"), p("-", "diagram"), p("-", "diagram"),
                ])
        for body in positions:
            glyph = planet_glyph(body.get("name"))
            is_point = planet_key(body.get("name")) in {"northnode", "southnode", "chiron"}
            glyph_cell = (Paragraph(
                f'<font name="{symbol_font(glyph)}" color="{(red if is_point else navy).hexval()}">{glyph}</font>',
                styles["diagram"],
            ) if glyph else p("", "diagram"))
            position_rows.append([
                glyph_cell, p(body.get("name"), "diagram_bold"),
                p(f"{body.get('sign') or ''} {body.get('degree') or ''}".strip(), "diagram"),
                p(str(body.get("house")) if body.get("house") else "Not shown", "diagram"),
                p("Retrograde" if body.get("retro") else "Direct", "diagram"),
            ])
        position_table = Table(position_rows, colWidths=[1.7 * cm, 3.2 * cm, 5.0 * cm, 3.0 * cm, available_width - 12.9 * cm], repeatRows=1)
        position_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        # Keep the small final rows from becoming a page by themselves when
        # the appendix is nearly full. The table fits on a fresh A4 page.
        position_block = [position_heading, position_table]
        if is_western:
            house_system = str(header.get("house_system") or "whole_sign").replace("_", " ").replace("-", " ").title()
            if house_system.casefold().endswith(" houses"):
                house_system = house_system[:-7]
            position_block.extend([
                Spacer(1, 4),
                p(
                    f"About these calculations: Positions use the tropical zodiac and {house_system} houses. "
                    "Traditional planetary rulers are used for house interpretation, with modern planets "
                    "included as supplementary influences. ASC and MC are calculated chart angles rather than planets.",
                    "small",
                ),
            ])
        story.append(KeepTogether(position_block))
    if divisional.get("status") == "calculated" and not is_vedic:
        varga_title = p("JYOTISHA DIVISIONAL POSITIONS  |  D1 / D9 / D10", "label")
        varga_description = p("This table covers the nine Jyotisha grahas; other calculated bodies remain in Section 01. D9 follows movable-from-itself, fixed-from-the-ninth and dual-from-the-fifth. D10 follows odd-sign-from-itself and even-sign-from-the-ninth. D1 retains the configured house system; D9/D10 use whole-sign houses. These are selected chart factors, not a complete classical yoga judgment.", "small")
        d1_placements = varga_charts.get("d1", {}).get("placements") or []
        d9_by_name = {
            str(item.get("name")): item
            for item in varga_charts.get("d9", {}).get("placements") or []
            if isinstance(item, dict)
        }
        d10_by_name = {
            str(item.get("name")): item
            for item in varga_charts.get("d10", {}).get("placements") or []
            if isinstance(item, dict)
        }
        varga_rows = [[
            p("Graha / point", "label"), p("D1 Rashi", "label"),
            p("D9 Navamsa", "label"), p("D10 Dashamsa", "label"),
        ]]
        for placement in d1_placements:
            name = str(placement.get("name") or "")
            row = [p(name, "small")]
            for chart_record in (placement, d9_by_name.get(name), d10_by_name.get(name)):
                if not chart_record:
                    row.append(p("Not available", "small"))
                    continue
                position_text = str(chart_record.get("sign") or "")
                degree = chart_record.get("degree_within_sign")
                if degree is not None:
                    position_text += f" {float(degree):.2f}°"
                if chart_record.get("house"):
                    position_text += f"  |  House {chart_record['house']}"
                row.append(p(position_text, "small"))
            varga_rows.append(row)
        if len(varga_rows) > 1:
            varga_widths = [available_width * 0.17, available_width * 0.276, available_width * 0.277, available_width * 0.277]
            def style_varga_table(table: Table) -> None:
                table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                ("GRID", (0, 0), (-1, -1), 0.3, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]))
            # Keep the appendix heading and explanation with the table header
            # and first graha row. The remaining eight grahas fit on one page
            # in this compact table, so do not repeat the header mid-page.
            first_varga_table = Table(varga_rows[:2], colWidths=varga_widths, repeatRows=1)
            style_varga_table(first_varga_table)
            story.append(KeepTogether([Spacer(1, 3), varga_title, varga_description, first_varga_table]))
            if len(varga_rows) > 2:
                remaining_varga_table = Table(varga_rows[2:], colWidths=varga_widths)
                style_varga_table(remaining_varga_table)
                story.append(remaining_varga_table)
    if career_yoga_assessment.get("status") not in (None, "not_applicable"):
        story.extend([
            Spacer(1, 4),
            p("VERSIONED D1 CAREER-YOGA ASSESSMENT", "label"),
            p(f"Rule set {career_yoga_assessment.get('version') or 'not specified'}. These rules use D1 sidereal Rashi signs and whole-sign houses. D9/D10 do not confirm, strengthen, or cancel a listed D1 yoga.", "small"),
            p("This is a selected rule set, not an exhaustive judgment of every yoga lineage. Formation is symbolic and does not establish ability, strength, or a career result.", "small"),
        ])
        yoga_rows = [[p("Combination", "label"), p("Result", "label"), p("Calculated evidence, conditions and limits", "label")]]
        for item in career_yoga_assessment.get("records") or []:
            evidence_labels = [
                str(value.get("label") or "") for value in item.get("evidence") or []
                if isinstance(value, dict) and value.get("label")
            ]
            conditions = item.get("unmet_conditions") or item.get("checked_conditions") or item.get("required_conditions") or []
            evidence_and_conditions = str(item.get("summary") or "")
            if evidence_labels:
                evidence_and_conditions += " Calculated: " + "; ".join(evidence_labels[:3]) + "."
            if conditions:
                evidence_and_conditions += " Conditions / limits: " + "; ".join(str(value) for value in conditions[:3]) + "."
            yoga_rows.append([
                p(item.get("title"), "diagram_bold"),
                p(item.get("status_label") or item.get("status"), "small"),
                p(evidence_and_conditions, "small"),
            ])
        yoga_table = Table(
            yoga_rows,
            colWidths=[available_width * 0.22, available_width * 0.15, available_width * 0.63],
            repeatRows=1,
        )
        yoga_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(yoga_table)
    doc.build(story, onFirstPage=footer, onLaterPages=footer, canvasmaker=ReportCanvas)
    return str(out)
