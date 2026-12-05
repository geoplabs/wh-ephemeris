"""WhatHoroscope branded renderer for full Western and Vedic natal reports."""

from __future__ import annotations

import html
import re
from datetime import date as date_type, datetime, time as time_type, timedelta, timezone
from math import asin, atan2, cos, degrees, floor, isfinite, radians, sin
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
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
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .career_symbols import FONT_FILES as SYMBOL_FONT_FILES, planet_glyph, symbol_font, verify_symbol_fonts
from .derivations import ELEMENT as _ELEMENT, MODALITY as _MODALITY, EXALT as _EXALT, RULERS as _RULERS
from .dignities import FALL as _FALL, dignity_for as _western_dignity_for
from .monthly_forecast_pdf import PAGE_MARGIN, _safe_primary_hex
from .monthly_horoscope_pdf import MONTHLY_PDF_TYPE, _NatalChartWheel
from .report_editorial_quality import audit_rendered_pdf_advisory
from .reportlab_branding import (
    draw_brand_logo,
    draw_report_footer,
    register_reportlab_fonts,
    report_palette,
)


REPORT_LABEL = "NATAL CHART  /  PERSONALIZED REPORT"
SECTION_NAMES = (
    "Your Natal Blueprint",
    "Birth Chart",
    "Sun, Moon & Ascendant",
    "Your Chart Ruler",
    "Planetary Strengths and Conditions",
    "Your Natal Aspects and Patterns",
    "Personality and Inner Psychology",
    "Love, Relationships and Partnership",
    "Career, Ambition and Vocation",
    "Money, Resources and Financial Behaviour",
    "Family, Home and Emotional Foundations",
    "Communication, Learning and Thinking",
    "Friendships, Community and Networks",
    "Creativity, Joy and Self-expression",
    "Wellbeing, Habits and Personal Balance",
    "North Node and Developmental Direction",
    "Your Twelve Houses Explained",
    "Your Personal Integration Guide",
    "Technical Appendix and Methodology",
)

_SIGN_THEMES = {
    "Aries": "initiative and direct action",
    "Taurus": "steadiness and practical values",
    "Gemini": "curiosity and exchange of ideas",
    "Cancer": "care and emotional security",
    "Leo": "creative expression and visibility",
    "Virgo": "careful analysis and improvement",
    "Libra": "cooperation and balance",
    "Scorpio": "depth and sustained focus",
    "Sagittarius": "exploration and wider perspective",
    "Capricorn": "structure and long-term aims",
    "Aquarius": "independent thinking and shared ideals",
    "Pisces": "imagination and sensitivity",
}
_HOUSE_THEMES = {
    1: "identity and self-direction",
    2: "income, values, and resources",
    3: "communication, learning, and everyday exchange",
    4: "home, family, and foundations",
    5: "creativity and self-expression",
    6: "routines, service, and daily work",
    7: "partnerships and agreements",
    8: "shared resources and significant transitions",
    9: "higher learning, travel, and wider perspectives",
    10: "career direction and public responsibility",
    11: "networks, groups, and long-term aims",
    12: "private reflection, preparation, and restoration",
}
_HOUSE_BLUEPRINT_LABELS = {
    1: "self-direction", 2: "values and resources", 3: "communication and learning",
    4: "home and foundations", 5: "creative expression", 6: "daily work and service",
    7: "partnerships and agreements", 8: "shared obligations", 9: "learning and wider horizons",
    10: "public contribution", 11: "networks and future aims", 12: "private reflection and preparation",
}
_HOUSE_QUESTIONS = {
    1: "Where would clearer self-direction be most useful right now?",
    2: "Which values or resources deserve the most attention?",
    3: "What conversation, skill, or plan would benefit from greater clarity?",
    4: "Which foundation would help you feel more settled?",
    5: "What creative interest deserves deliberate time?",
    6: "Which everyday routines support your longer-term aims?",
    7: "What does a clear and fair agreement look like to you?",
    8: "Which shared responsibility would benefit from clearer boundaries?",
    9: "What experience could broaden your perspective?",
    10: "Which responsibilities align with the contribution you want to make?",
    11: "Which relationships or group goals support the future you want to build?",
    12: "What conditions help you reflect, recover, or prepare?",
}
_TRADITIONAL_RULERS = {
    "Aries": "Mars", "Taurus": "Venus", "Gemini": "Mercury",
    "Cancer": "Moon", "Leo": "Sun", "Virgo": "Mercury",
    "Libra": "Venus", "Scorpio": "Mars", "Sagittarius": "Jupiter",
    "Capricorn": "Saturn", "Aquarius": "Saturn", "Pisces": "Jupiter",
}
_PLANET_THEMES = {
    "sun": "purpose", "moon": "emotional needs", "mercury": "communication",
    "venus": "values", "mars": "initiative", "jupiter": "growth",
    "saturn": "discipline", "uranus": "experimentation",
    "neptune": "imagination", "pluto": "deep change",
}
_PERSONAL_PATTERN_TITLES = {
    "Aries": "An initiative-led personal approach",
    "Taurus": "A steady, values-led personal style",
    "Gemini": "A curious, communicative personal style",
    "Cancer": "A responsive and protective personal style",
    "Leo": "An expressive and visible personal style",
    "Virgo": "An observant, improvement-oriented personal style",
    "Libra": "A relational outlook shaped by balance",
    "Scorpio": "A focused and perceptive personal style",
    "Sagittarius": "An exploratory, broad-minded outlook",
    "Capricorn": "A deliberate, long-view personal style",
    "Aquarius": "An independent identity with a wider view",
    "Pisces": "An imaginative and receptive personal style",
}
_SUN_SIGN_FOCUS = {
    "Aries": "initiative and direct action", "Taurus": "steadiness and tangible values",
    "Gemini": "curiosity and exchange of ideas", "Cancer": "care and emotional security",
    "Leo": "creative expression and visibility", "Virgo": "careful analysis and improvement",
    "Libra": "cooperation and balanced choices", "Scorpio": "depth and sustained focus",
    "Sagittarius": "learning and a wider perspective", "Capricorn": "structure and long-term effort",
    "Aquarius": "independent judgment and shared ideals", "Pisces": "imagination and sensitivity",
}
_MOON_NEEDS = {
    "Aries": "room to respond honestly and act on what matters",
    "Taurus": "predictability and tangible reassurance",
    "Gemini": "conversation and room to explore options",
    "Cancer": "care, familiarity and emotional security",
    "Leo": "warmth, recognition and creative expression",
    "Virgo": "usefulness, order and scope to improve what is not working",
    "Libra": "fair exchange, calm dialogue and shared perspective",
    "Scorpio": "trust, privacy and emotional honesty",
    "Sagittarius": "meaning, openness and room to learn",
    "Capricorn": "reliability, clear expectations and progress",
    "Aquarius": "independence and connection to a wider purpose",
    "Pisces": "quiet, imagination and sensitivity to atmosphere",
}
_RELATIONSHIP_SIGN_THEMES = {
    "Aries": "directness, initiative and visible desire",
    "Taurus": "steadiness, sensual comfort and reliability",
    "Gemini": "conversation, curiosity and variety",
    "Cancer": "care, familiarity and emotional safety",
    "Leo": "warmth, recognition and generous expression",
    "Virgo": "practical care, attentiveness and shared improvement",
    "Libra": "mutuality, fairness and thoughtful negotiation",
    "Scorpio": "trust, depth and emotional honesty",
    "Sagittarius": "shared meaning, openness and room to explore",
    "Capricorn": "reliability, commitment and long-range planning",
    "Aquarius": "friendship, equality and room for independence",
    "Pisces": "tenderness, imagination and compassion",
}
_MARS_RELATIONSHIP_STYLES = {
    "Aries": "acting directly and addressing friction quickly",
    "Taurus": "moving steadily and resisting pressure to rush",
    "Gemini": "using conversation, questions and flexibility",
    "Cancer": "protecting what matters and responding to emotional cues",
    "Leo": "expressing desire warmly and taking personal initiative",
    "Virgo": "showing commitment through practical effort and specific changes",
    "Libra": "negotiating and looking for a fair way forward",
    "Scorpio": "acting with focus and seeking honesty beneath the surface",
    "Sagittarius": "being candid and needing room to explore",
    "Capricorn": "taking a measured, responsible approach to commitment",
    "Aquarius": "seeking autonomy and solving problems in an original way",
    "Pisces": "responding sensitively and following intuition",
}
_CAREER_SIGN_THEMES = {
    "Aries": "initiative, decisiveness and starting work directly",
    "Taurus": "steady effort, practical value and results that endure",
    "Gemini": "communication, information exchange and variety",
    "Cancer": "responsiveness, care and attention to people's needs",
    "Leo": "creative contribution, visibility and confident ownership",
    "Virgo": "analysis, craft and improving how work is done",
    "Libra": "collaboration, negotiation and fair agreements",
    "Scorpio": "concentration, complex responsibilities and meaningful change",
    "Sagittarius": "learning, teaching and work with a wider reach",
    "Capricorn": "structure, accountability and long-term progress",
    "Aquarius": "innovation, systems thinking and group goals",
    "Pisces": "imagination, service and work guided by meaning",
}
_CAREER_PLANET_THEMES = {
    "sun": "purpose and visible ownership", "moon": "responsiveness and changing needs",
    "mercury": "communication and information", "venus": "cooperation and shared values",
    "mars": "initiative and execution", "jupiter": "learning and wider perspective",
    "saturn": "structure and sustained responsibility", "uranus": "innovation and experimentation",
    "neptune": "imagination and ideals", "pluto": "deep change and complex dynamics",
    "northnode": "a direction for growth", "truenode": "a direction for growth", "rahu": "a direction for growth",
    "meannode": "a direction for growth", "southnode": "familiar patterns", "ketu": "familiar patterns",
}
_RESOURCE_SIGN_THEMES = {
    "Aries": "acting quickly when a resource decision feels urgent",
    "Taurus": "valuing consistency, tangible security and steady accumulation",
    "Gemini": "considering options, information and more than one source of value",
    "Cancer": "seeking security and protecting what feels personally important",
    "Leo": "linking resources with confidence, recognition and generous expression",
    "Virgo": "tracking details, improving systems and checking practical value",
    "Libra": "weighing fairness, agreements and the interests of everyone involved",
    "Scorpio": "approaching shared obligations with privacy, depth and careful trust",
    "Sagittarius": "connecting resources with growth, learning and wider plans",
    "Capricorn": "planning for durability, responsibility and long-term results",
    "Aquarius": "considering group priorities, independence and unconventional choices",
    "Pisces": "bringing empathy and ideals to decisions that still need clear limits",
}
_RESOURCE_PLANET_THEMES = {
    "sun": "ownership and personal priorities", "moon": "security and changing needs",
    "mercury": "records, information and negotiation", "venus": "values, exchange and agreement",
    "mars": "initiative, urgency and risk-taking", "jupiter": "growth, confidence and wider plans",
    "saturn": "limits, obligations and long-range planning", "uranus": "change and independence",
    "neptune": "ideals and uncertainty", "pluto": "control, trust and major transitions",
    "chiron": "sensitivity around security and opportunities for repair",
    "northnode": "a developing direction", "truenode": "a developing direction",
    "meannode": "a developing direction", "rahu": "a developing direction",
    "southnode": "familiar patterns", "ketu": "familiar patterns",
}
_RESOURCE_HOUSE_TOPICS = {
    2: "personal income, possessions and values",
    8: "shared money, debt, obligations and financial trust",
    11: "groups, networks and longer-term aims or gains",
}
_FAMILY_HOME_THEMES = {
    "Aries": "independence, movement and room to act",
    "Taurus": "comfort, continuity and dependable routines",
    "Gemini": "conversation, variety and an exchange of ideas",
    "Cancer": "familiarity, care and emotional safety",
    "Leo": "warmth, pride and creative expression",
    "Virgo": "order, practical care and improving daily life",
    "Libra": "calm, fairness and shared decisions",
    "Scorpio": "privacy, trust and emotional honesty",
    "Sagittarius": "openness, learning and a sense of space",
    "Capricorn": "stability, responsibility and long-term foundations",
    "Aquarius": "independence, inclusion and room for difference",
    "Pisces": "quiet, sensitivity and a restorative atmosphere",
}
_ASC_APPROACH = {
    "Aries": "meeting unfamiliar situations directly and testing a next step through action",
    "Taurus": "establishing what is dependable before making a commitment",
    "Gemini": "asking questions, exchanging information and adapting as details change",
    "Cancer": "noticing the mood and whether a setting feels safe and welcoming",
    "Leo": "bringing visible warmth and a wish to contribute personally",
    "Virgo": "looking for practical details and where a small adjustment could help",
    "Libra": "weighing the people involved and looking for a workable balance",
    "Scorpio": "observing carefully before revealing a position",
    "Sagittarius": "looking for context, meaning and future possibilities",
    "Capricorn": "noticing responsibilities, structure and what can be sustained",
    "Aquarius": "leading with independent thought and a wider perspective",
    "Pisces": "responding to atmosphere and possibilities not yet fully articulated",
}
_HOUSE_RULERSHIP_THEMES = {
    1: "self-direction", 2: "resources", 3: "communication", 4: "home and foundations",
    5: "creative expression", 6: "daily work", 7: "partnerships", 8: "shared resources",
    9: "learning and wider horizons", 10: "public contribution", 11: "networks",
    12: "private preparation",
}


def _clean_text(value: Any, fallback: str = "") -> str:
    text = str(value if value is not None else fallback).strip()
    return html.escape(text).replace("\n", "<br/>")


def _repair_letter_spaced_prose(value: str) -> str:
    """Reject prose accidentally emitted with one space between each character."""
    tokens = str(value or "").split()
    words = [token for token in tokens if any(char.isalnum() for char in token)]
    if len(words) < 18:
        return str(value or "")
    single_chars = sum(len(token) == 1 and token.isalnum() for token in words)
    if single_chars / len(words) < 0.68:
        return str(value or "")
    # Word boundaries are lost when every character is separated, so rebuilding
    # can invent incorrect word joins. The renderer should use its calculated,
    # readable sentence as a safe fallback instead.
    return ""


def _body_name(name: Any, system: str) -> str:
    raw = str(name or "").strip()
    key = re.sub(r"[ _-]", "", raw).casefold()
    if key in {"truenode", "meannode", "northnode"}:
        return "Rahu" if system == "vedic" else "North Node"
    if key == "southnode":
        return "Ketu" if system == "vedic" else "South Node"
    return raw or "Planet"


def _profile(vm: dict[str, Any]) -> dict[str, Any]:
    header = vm.get("header") or {}
    meta = (vm.get("core_chart") or {}).get("meta") or {}
    system = str(header.get("system") or "western").casefold()
    zodiac = str(meta.get("zodiac") or header.get("zodiac") or ("sidereal" if system == "vedic" else "tropical"))
    house = str(meta.get("house_system") or header.get("house_system") or ("whole_sign" if system == "vedic" else "placidus"))
    ayanamsha = meta.get("ayanamsha") or header.get("ayanamsha")
    method = [f"{system.title()} Astrology", f"{zodiac.replace('_', ' ').title()} Zodiac"]
    if ayanamsha:
        method.append(f"{str(ayanamsha).replace('_', ' ').title()} Ayanamsha")
    method.append(f"{house.replace('_', ' ').replace('-', ' ').title()} Houses")
    place = str(header.get("place_label") or "Birthplace not provided")
    # Older viewmodels do not retain input metadata; chart fields are copied
    # into the header by the current orchestrator below.
    timezone_name = str(header.get("timezone") or "")
    coordinates = ""
    try:
        latitude = float(meta.get("latitude"))
        longitude = float(meta.get("longitude"))
        if isfinite(latitude) and isfinite(longitude):
            coordinates = (
                f"{abs(latitude):.6f} {'N' if latitude >= 0 else 'S'}, "
                f"{abs(longitude):.6f} {'E' if longitude >= 0 else 'W'}"
            )
    except (TypeError, ValueError, OverflowError):
        pass
    birth_date = str(header.get("birth_date") or "")
    if birth_date:
        try:
            birth_date = datetime.strptime(birth_date, "%Y-%m-%d").strftime("%d %B %Y")
        except ValueError:
            pass
    else:
        birth_date = "Birth date not provided"
    prepared = datetime.now(ZoneInfo(timezone_name)) if timezone_name else datetime.now().astimezone()
    display_name = " ".join(str(header.get("name") or "").split())
    if display_name.casefold() in {"qa", "test", "testing", "sample", "demo", "your name", "personalized report"}:
        display_name = ""
    return {
        "name": display_name,
        "system": system,
        "method": " | ".join(method),
        "house_system": house,
        "zodiac": zodiac,
        "ayanamsha": ayanamsha,
        "place": place,
        "birth_date": birth_date,
        "birth_time": str(header.get("birth_time_label") or "Birth time not provided"),
        "timezone": timezone_name,
        "coordinates": coordinates,
        "prepared_date": prepared.strftime("%d %B %Y"),
    }


def _uses_timed_chart(header: dict[str, Any], requested: bool | None = None) -> bool:
    """Use angles and houses only when a supplied birth time is considered usable."""
    available = bool(header.get("time_known", True))
    if requested is not None:
        available = available and bool(requested)
    precision = str(header.get("birth_time_precision") or "").casefold()
    return available and precision != "unknown"


def _birth_time_caveat(header: dict[str, Any]) -> str | None:
    """Return a precise, reader-facing caveat for time-sensitive chart claims."""
    precision = str(header.get("birth_time_precision") or "").casefold()
    if precision == "approximate":
        return "the supplied birth time is approximate"
    if precision == "unknown" or header.get("time_known", True) is False:
        return "the birth time is unknown"
    return None


def _birth_time_limitation_text(header: dict[str, Any]) -> str:
    """Describe why angle and house interpretation is omitted, when applicable."""
    precision = str(header.get("birth_time_precision") or "").casefold()
    if header.get("time_known", True) is False:
        return "Birth time is unknown; the Ascendant, Midheaven and time-sensitive house placements are omitted."
    if precision == "unknown":
        return "A clock time was supplied, but its accuracy was not specified; the Ascendant, Midheaven and house-based interpretations are omitted."
    return ""


class _NatalCover(Flowable):
    """White WhatHoroscope natal cover aligned with the monthly report family."""

    def __init__(self, profile: dict[str, Any], branding: dict[str, Any], primary: str):
        super().__init__()
        self.profile = profile
        self.branding = branding
        self.primary = colors.HexColor(primary)

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        self.width, self.height = avail_width, avail_height
        return self.width, self.height

    def draw(self) -> None:
        pdf = self.canv
        width, height = self.width, self.height
        ink = colors.HexColor("#292929")
        muted = colors.HexColor("#5D6B79")
        hero_bottom = height * 0.50
        pdf.saveState()
        draw_brand_logo(pdf, 0.2 * cm, height - 1.7 * cm, 3.7 * cm, 1.35 * cm, self.branding)
        pdf.setFillColor(ink)
        pdf.setFont("Inter-Bold", 8.5)
        pdf.drawString(0.22 * cm, height - 2.25 * cm, "PERSONALIZED ASTROLOGY REPORT")

        pdf.setFillColor(ink)
        pdf.setFont("LibreBaskerville-Bold", 37)
        pdf.drawString(0.22 * cm, height - 5.15 * cm, "YOUR NATAL")
        pdf.setFont("LibreBaskerville-Bold", 43)
        pdf.drawString(0.22 * cm, height - 7.05 * cm, "BLUEPRINT")
        pdf.setFont("Inter-Bold", 17)
        pdf.drawString(0.22 * cm, height - 8.85 * cm, "BIRTH CHART")
        _draw_natal_cover_line(
            pdf,
            "A personal reference to your placements and chart patterns.",
            0.22 * cm,
            height - 9.65 * cm,
            width - 0.55 * cm,
            "Inter",
            9.5,
            13,
            muted,
        )

        method = self.profile["method"].upper()
        pill_width = min(width * 0.78, max(9.1 * cm, pdfmetrics.stringWidth(method, "Inter-Bold", 8.2) + 1.0 * cm))
        pill_height = 1.1 * cm
        pill_y = hero_bottom - 0.48 * cm
        pdf.setFillColor(colors.white)
        pdf.setStrokeColor(self.primary)
        pdf.setLineWidth(0.8)
        pdf.roundRect(0.2 * cm, pill_y, pill_width, pill_height, 7, fill=1, stroke=1)
        pdf.setFillColor(self.primary)
        pdf.roundRect(0.2 * cm, pill_y, 0.12 * cm, pill_height, 3, fill=1, stroke=0)
        size = 8.2
        while size > 7 and pdfmetrics.stringWidth(method, "Inter-Bold", size) > pill_width - 0.8 * cm:
            size -= 0.2
        pdf.setFont("Inter-Bold", size)
        pdf.drawString(0.5 * cm, pill_y + 0.4 * cm, method)

        pdf.setFillColor(self.primary)
        pdf.setFont("Inter-Bold", 8.5)
        if self.profile.get("name"):
            pdf.drawString(0.22 * cm, hero_bottom - 1.55 * cm, "PREPARED EXCLUSIVELY FOR")
            name = self.profile["name"]
            name_size = 25
            while name_size > 15 and pdfmetrics.stringWidth(name, "LibreBaskerville-Bold", name_size) > width - 0.55 * cm:
                name_size -= 1
            pdf.setFillColor(ink)
            pdf.setFont("LibreBaskerville-Bold", name_size)
            pdf.drawString(0.22 * cm, hero_bottom - 3.05 * cm, name)
        else:
            pdf.drawString(0.22 * cm, hero_bottom - 1.55 * cm, "YOUR PERSONAL NATAL CHART")
            pdf.setFillColor(ink)
            pdf.setFont("LibreBaskerville-Bold", 23)
            pdf.drawString(0.22 * cm, hero_bottom - 3.05 * cm, "A reference to your birth chart")

        _draw_natal_cover_line(
            pdf,
            "A personal guide to your chart's placements, patterns and life themes.",
            0.22 * cm,
            hero_bottom - 4.0 * cm,
            width - 0.55 * cm,
            "LibreBaskerville",
            11.5,
            15,
            ink,
        )

        pdf.setStrokeColor(colors.HexColor("#D7D7D7"))
        pdf.setLineWidth(0.65)
        divider_y = hero_bottom - 5.15 * cm
        pdf.line(0.22 * cm, divider_y, width - 0.22 * cm, divider_y)
        pdf.setFillColor(self.primary)
        pdf.setFont("Inter-Bold", 8.2)
        pdf.drawString(0.22 * cm, hero_bottom - 5.72 * cm, "BIRTH REFERENCE")
        birth = " | ".join(
            value for value in (self.profile.get("birth_date"), self.profile.get("birth_time"), self.profile.get("place"))
            if value and "not provided" not in str(value).casefold()
        )
        y = hero_bottom - 6.38 * cm
        y = _draw_natal_cover_line(pdf, birth, 0.22 * cm, y, width - 0.55 * cm, "Inter", 9.5, 13, ink)
        location = " | ".join(
            value for value in (self.profile.get("coordinates"), self.profile.get("timezone")) if value
        )
        if location:
            _draw_natal_cover_line(pdf, location, 0.22 * cm, y - 0.12 * cm, width - 0.55 * cm, "Inter", 9.5, 13, muted)

        guide_y = 3.4 * cm
        pdf.setFillColor(self.primary)
        pdf.setFont("Inter-Bold", 8.2)
        pdf.drawString(0.22 * cm, guide_y + 1.05 * cm, "YOUR NATAL GUIDE")
        _draw_natal_cover_line(
            pdf,
            "A personalized reading of your calculated chart. Its astrological themes are for reflection, not fixed outcomes.",
            0.22 * cm,
            guide_y + 0.45 * cm,
            width - 0.55 * cm,
            "Inter",
            9.5,
            13,
            muted,
        )
        pdf.restoreState()


def _draw_natal_cover_line(
    pdf: Any,
    text: str,
    x: float,
    y: float,
    max_width: float,
    font: str,
    size: float,
    leading: float,
    color: Any,
) -> float:
    """Draw wrapped cover copy and return the baseline below the final line."""
    pdf.setFillColor(color)
    pdf.setFont(font, size)
    lines = _wrap_text(text, font, size, max_width) if text else []
    for line in lines:
        pdf.drawString(x, y, line)
        y -= leading
    return y

def _wrap_text(text: str, font: str, size: float, width: float) -> list[str]:
    from reportlab.lib.utils import simpleSplit
    return simpleSplit(str(text or ""), font, size, width)


def _styles(primary: str) -> dict[str, ParagraphStyle]:
    palette = report_palette(primary)
    label_size, label_leading = MONTHLY_PDF_TYPE["label"]
    page_size, page_leading = MONTHLY_PDF_TYPE["page_title"]
    section_size, section_leading = MONTHLY_PDF_TYPE["section_heading"]
    body_size, body_leading = MONTHLY_PDF_TYPE["body"]
    table_size, table_leading = MONTHLY_PDF_TYPE["table"]
    support_size, support_leading = MONTHLY_PDF_TYPE["support"]
    return {
        "eyebrow": ParagraphStyle("natalEyebrow", fontName="Inter-Bold", fontSize=label_size, leading=label_leading, textColor=colors.HexColor(primary), spaceAfter=4),
        "title": ParagraphStyle("natalTitle", fontName="LibreBaskerville-Bold", fontSize=page_size, leading=page_leading, textColor=colors.HexColor(palette["navy"]), spaceAfter=5),
        "deck": ParagraphStyle("natalDeck", fontName="Inter", fontSize=body_size, leading=body_leading, textColor=colors.HexColor(palette["muted"]), spaceAfter=12),
        "section": ParagraphStyle("natalSection", fontName="Inter-Bold", fontSize=section_size, leading=section_leading, textColor=colors.HexColor(primary), spaceBefore=3, spaceAfter=8),
        "card_title": ParagraphStyle("natalCardTitle", fontName="Inter-Bold", fontSize=9.2, leading=12, textColor=colors.HexColor(palette["navy"]), spaceAfter=4),
        "pattern_title": ParagraphStyle("natalPatternTitle", fontName="LibreBaskerville-Bold", fontSize=13.1, leading=16.2, textColor=colors.HexColor(palette["navy"]), spaceBefore=2, spaceAfter=3),
        "body": ParagraphStyle("natalBody", fontName="Inter", fontSize=body_size, leading=body_leading, textColor=colors.HexColor(palette["ink"]), spaceAfter=4),
        "small": ParagraphStyle("natalSmall", fontName="Inter", fontSize=support_size, leading=support_leading, textColor=colors.HexColor(palette["muted"])),
        "table_header": ParagraphStyle("natalTableHeader", fontName="Inter-Bold", fontSize=table_size, leading=table_leading, textColor=colors.white),
        "table_body": ParagraphStyle("natalTableBody", fontName="Inter", fontSize=table_size, leading=table_leading, textColor=colors.HexColor(palette["ink"])),
        "label": ParagraphStyle("natalLabel", fontName="Inter-Bold", fontSize=label_size, leading=label_leading, textColor=colors.HexColor(primary), spaceAfter=3),
    }


def _p(value: Any, style: ParagraphStyle, fallback: str = "") -> Paragraph:
    return Paragraph(_clean_text(value, fallback) or " ", style)


def _section(
    number: int, title: str, deck: str, styles: dict[str, ParagraphStyle],
    eyebrow: str = "NATAL CHART",
) -> list[Any]:
    return [
        Paragraph(f"{number:02d} / {html.escape(eyebrow)}", styles["eyebrow"]),
        Paragraph(html.escape(title), styles["title"]),
        Paragraph(html.escape(deck), styles["deck"]),
    ]


def _card(
    title: str,
    body: Any,
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    *,
    min_height: float = 0,
) -> Table:
    # Keep the heading and its body in one physical table row. With separate
    # title/body rows, ReportLab can split between them at a page boundary and
    # leave an orphaned heading at the bottom of a page.
    content = [_p(title, styles["card_title"]), Spacer(1, 4), _p(body, styles["body"])]

    def build_card(flowables: list[Any]) -> Table:
        table = Table(
            [[flowables]], colWidths=[width], splitByRow=1, splitInRow=0,
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F3F4")),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#D8DDE0")),
            ("LINEBEFORE", (0, 0), (0, -1), 2.2, colors.HexColor(primary)),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return table

    cell = build_card(content)
    if min_height > 0:
        _, current_height = cell.wrap(width, 100000)
        filler_height = max(0.0, float(min_height) - current_height)
        if filler_height > 0.1:
            content.append(Spacer(1, filler_height))
            cell = build_card(content)
    return cell


def _card_pair(
    left_title: str,
    left_body: Any,
    right_title: str,
    right_body: Any,
    width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
    *,
    gap: float = 0.28 * cm,
) -> Table:
    """Build a two-card row with equal widths, aligned tops, and aligned bottoms."""
    gap = max(0.0, float(gap))
    card_width = max(1.0, (float(width) - gap) / 2.0)
    left = _card(left_title, left_body, card_width, styles, primary)
    right = _card(right_title, right_body, card_width, styles, primary)
    left_height = left.wrap(card_width, 100000)[1]
    right_height = right.wrap(card_width, 100000)[1]
    equal_height = max(left_height, right_height)
    left = _card(left_title, left_body, card_width, styles, primary, min_height=equal_height)
    right = _card(right_title, right_body, card_width, styles, primary, min_height=equal_height)
    row = Table(
        [[left, Spacer(gap, equal_height), right]],
        colWidths=[card_width, gap, card_width],
        hAlign="LEFT",
    )
    row.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return row


def _table(headers: list[str], rows: list[list[Any]], widths: list[float], styles: dict[str, ParagraphStyle], *, repeat: int = 1) -> LongTable:
    rendered = [[_p(item, styles["table_header"]) for item in headers]]
    for row in rows:
        rendered.append([item if isinstance(item, Paragraph) else _p(item, styles["table_body"]) for item in row])
    table = LongTable(rendered, colWidths=widths, repeatRows=repeat, splitByRow=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172A43")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8DDE0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8F7F4")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


class _BalanceBars(Flowable):
    """Compact horizontal count chart for the elemental and modality balance."""

    def __init__(self, title: str, counts: dict[str, int], width: float, primary: str):
        super().__init__()
        self.title = title
        self.counts = counts
        self.width = width
        self.height = 22 + len(counts) * 14
        self.primary = colors.HexColor(primary)

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return min(self.width, avail_width), self.height

    def draw(self) -> None:
        self.canv.saveState()
        self.canv.setFillColor(colors.HexColor("#172A43"))
        self.canv.setFont("Inter-Bold", 8.2)
        self.canv.drawString(0, self.height - 10, self.title.upper())
        maximum = max(self.counts.values(), default=0)
        label_width = 61
        count_width = 18
        bar_width = max(22, self.width - label_width - count_width - 8)
        y = self.height - 26
        for label, value in self.counts.items():
            self.canv.setFillColor(colors.HexColor("#334155"))
            self.canv.setFont("Inter", 7.6)
            self.canv.drawString(0, y + 2, label.title())
            self.canv.setFillColor(colors.HexColor("#E5E9EC"))
            self.canv.roundRect(label_width, y, bar_width, 8, 3, fill=1, stroke=0)
            if value and maximum:
                self.canv.setFillColor(self.primary)
                self.canv.roundRect(label_width, y, max(2, bar_width * value / maximum), 8, 3, fill=1, stroke=0)
            self.canv.setFillColor(colors.HexColor("#334155"))
            self.canv.drawRightString(self.width, y + 1, str(value))
            y -= 14
        self.canv.restoreState()


class _SouthIndianRashiChart(Flowable):
    """Vedic fixed-sign Rashi diagram, rendered from calculated placements."""

    _SIGN_ORDER = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )
    _CELL = {
        "Aries": (0, 3), "Taurus": (1, 3), "Gemini": (2, 3), "Cancer": (3, 3),
        "Leo": (3, 2), "Virgo": (3, 1), "Libra": (3, 0), "Scorpio": (2, 0),
        "Sagittarius": (1, 0), "Capricorn": (0, 0), "Aquarius": (0, 1), "Pisces": (0, 2),
    }
    _SIGN_ABBR = {
        "Aries": "Ari", "Taurus": "Tau", "Gemini": "Gem", "Cancer": "Can",
        "Leo": "Leo", "Virgo": "Vir", "Libra": "Lib", "Scorpio": "Sco",
        "Sagittarius": "Sag", "Capricorn": "Cap", "Aquarius": "Aqu", "Pisces": "Pis",
    }
    _BODY_ABBR = {
        "sun": "Su", "moon": "Mo", "mercury": "Me", "venus": "Ve",
        "mars": "Ma", "jupiter": "Ju", "saturn": "Sa", "rahu": "Ra",
        "northnode": "Ra", "truenode": "Ra", "meannode": "Ra",
        "ketu": "Ke", "southnode": "Ke",
    }

    def __init__(
        self,
        placements: list[dict[str, Any]],
        *,
        size: float,
        label: str,
        ascendant_sign: str | None = None,
        show_houses: bool = False,
        primary: str = "#C93432",
    ) -> None:
        super().__init__()
        self.width = self.height = float(size)
        self.label = label
        self.ascendant_sign = ascendant_sign if ascendant_sign in self._SIGN_ORDER else None
        self.show_houses = bool(show_houses and self.ascendant_sign)
        self.primary = colors.HexColor(primary)
        self.by_sign: dict[str, list[tuple[str, bool]]] = {}
        for body in placements:
            sign = str(body.get("sign") or "")
            name_key = re.sub(r"[ _-]", "", str(body.get("name") or "")).casefold()
            abbreviation = self._BODY_ABBR.get(name_key)
            if sign not in self._CELL or not abbreviation:
                continue
            self.by_sign.setdefault(sign, []).append((
                abbreviation,
                bool(body.get("boundary_sensitive_at_0_1_degree")),
            ))

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        canvas.saveState()
        cell = self.width / 4.0
        stroke = colors.HexColor("#B7C8D4")
        canvas.setStrokeColor(stroke)
        canvas.setLineWidth(0.75)
        canvas.rect(0, 0, self.width, self.height, fill=0, stroke=1)
        for x_index in (1, 3):
            x = cell * x_index
            canvas.line(x, 0, x, self.height)
        for x_index in (2,):
            x = cell * x_index
            canvas.line(x, 0, x, cell)
            canvas.line(x, self.height - cell, x, self.height)
        for y_index in (1, 3):
            y = cell * y_index
            canvas.line(0, y, self.width, y)
        for y_index in (2,):
            y = cell * y_index
            canvas.line(0, y, cell, y)
            canvas.line(self.width - cell, y, self.width, y)

        center_x, center_y = cell, cell
        canvas.setFillColor(colors.HexColor("#F2F5F6"))
        canvas.rect(center_x, center_y, 2 * cell, 2 * cell, fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor("#172A43"))
        canvas.setFont("Inter-Bold", 8 if self.width >= 9 * cm else 7.2)
        center_lines = [self.label]
        if self.ascendant_sign:
            center_lines.append(f"Lagna: {self._SIGN_ABBR[self.ascendant_sign]}")
        center_y_text = center_y + cell + (len(center_lines) - 1) * 5
        for index, line in enumerate(center_lines):
            canvas.drawCentredString(center_x + cell, center_y_text - index * 10, line)

        sign_indexes = {sign: index for index, sign in enumerate(self._SIGN_ORDER)}
        for sign, (column, row) in self._CELL.items():
            x, y = column * cell, row * cell
            canvas.setFillColor(colors.HexColor("#24364B"))
            canvas.setFont("Inter-Bold", 6.9 if self.width >= 9 * cm else 6.3)
            canvas.drawString(x + 4, y + cell - 10, self._SIGN_ABBR[sign])
            if self.show_houses and self.ascendant_sign:
                house = (sign_indexes[sign] - sign_indexes[self.ascendant_sign]) % 12 + 1
                canvas.setFont("Inter", 6.4 if self.width >= 9 * cm else 5.9)
                canvas.drawRightString(x + cell - 4, y + cell - 10, f"H{house:02d}")

            items = self.by_sign.get(sign, [])
            if not items:
                continue
            canvas.setFillColor(self.primary)
            canvas.setFont("Inter-Bold", 7.0 if self.width >= 9 * cm else 6.4)
            per_line = 3
            line_height = 9
            for item_index, (abbreviation, boundary) in enumerate(items):
                line = item_index // per_line
                offset = item_index % per_line
                text = abbreviation + ("†" if boundary else "")
                canvas.drawString(
                    x + 4 + offset * (cell - 8) / per_line,
                    y + cell - 23 - line * line_height,
                    text,
                )
        canvas.restoreState()


def _ordinal(value: int) -> str:
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def _join_names(names: list[str]) -> str:
    if len(names) < 2:
        return names[0] if names else "No listed bodies"
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _natal_blueprint(viewmodel: dict[str, Any], timed_chart: bool) -> dict[str, Any]:
    """Build three chart-grounded natal signatures from the calculated viewmodel."""
    header = viewmodel.get("header") or {}
    timed_chart = _uses_timed_chart(header, timed_chart)
    core = viewmodel.get("core_chart") or {}
    analysis = viewmodel.get("analysis") or {}
    system = str(header.get("system") or "western").casefold()
    bodies = list(core.get("bodies") or [])
    by_key = {
        re.sub(r"[ _-]", "", str(item.get("name", ""))).casefold(): item
        for item in bodies
    }
    classical = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    western_planets = classical | {"uranus", "neptune", "pluto"}
    allowed = classical if system == "vedic" else western_planets
    pattern_bodies = [
        item for item in bodies
        if re.sub(r"[ _-]", "", str(item.get("name", ""))).casefold() in allowed
    ]

    house_mode = timed_chart and any(item.get("house") for item in pattern_bodies)
    grouped: dict[Any, list[dict[str, Any]]] = {}
    for item in pattern_bodies:
        key = item.get("house") if house_mode else item.get("sign")
        if key is not None:
            grouped.setdefault(key, []).append(item)
    clusters = [
        {"key": key, "items": values}
        for key, values in grouped.items()
        if len(values) >= 2
    ]
    clusters.sort(
        key=lambda cluster: (
            -len(cluster["items"]),
            -(1 if house_mode and int(cluster["key"]) in {1, 4, 7, 10} else 0),
            int(cluster["key"]) if house_mode else str(cluster["key"]),
        )
    )

    def cluster_title(cluster: dict[str, Any], secondary: bool = False) -> str:
        if house_mode:
            house = int(cluster["key"])
            if house == 10:
                return "A public-facing concentration"
            if house == 12:
                return "The quieter side of the chart matters too"
            if secondary:
                return f"A second focus on {_HOUSE_THEMES.get(house, 'another life area')}"
            return f"A strong focus on {_HOUSE_THEMES.get(house, 'a life area')}"
        sign = str(cluster["key"])
        return f"A repeated emphasis in {sign}"

    def cluster_details(
        cluster: dict[str, Any], *, secondary: bool = False, primary_topic: str | None = None
    ) -> tuple[str, str, str]:
        items = cluster["items"]
        names = _join_names([_body_name(item.get("name"), system) for item in items])
        function_list = [
            _PLANET_THEMES.get(
                re.sub(r"[ _-]", "", str(item.get("name", ""))).casefold(),
                "planetary themes",
            )
            for item in items
        ]
        functions = (
            f"{', '.join(function_list[:-1])}, and {function_list[-1]}"
            if len(function_list) > 2
            else _join_names(function_list)
        )
        signs = list(dict.fromkeys(str(item.get("sign") or "") for item in items if item.get("sign")))
        if house_mode:
            house = int(cluster["key"])
            location = f"the {_ordinal(house)} house"
            if len(signs) == 1:
                location += f" in {signs[0]}"
            topic = _HOUSE_THEMES.get(house, "this area of life")
            evidence = f"Key placements: {names} in {location}."
            if secondary and house == 12 and primary_topic and (
                "public role" in primary_topic or "public responsibility" in primary_topic
            ):
                body = (
                    f"{names} form a second group in {location}. Their themes of {functions} center on "
                    "quiet planning and restoration alongside the chart's public responsibilities. "
                    "This does not imply isolation; both visible and less-visible work have a place in the pattern."
                )
            elif secondary:
                body = (
                    f"{names} form a second group in {location}. Their themes of {functions} bring "
                    f"{topic} into the chart's main picture as a distinct thread alongside {primary_topic or 'the strongest concentration'}."
                )
            else:
                body = (
                    f"{names} occupy {location}. Their themes of {functions} converge around {topic}, "
                    "making this one of the chart's strongest structural influences."
                )
            return body, evidence, topic
        sign = str(cluster["key"])
        topic = _SIGN_THEMES.get(sign, "the themes associated with this sign")
        evidence = f"Key sign group: {names} in {sign}."
        if secondary:
            body = (
                f"{names} form a second concentration in {sign}. Their themes of {functions} bring {topic} "
                f"into the picture alongside {primary_topic or 'the first sign emphasis'} as a distinct thread."
            )
        else:
            body = (
                f"{names} share {sign}. Their themes of {functions} meet through {topic}, "
                "making this the chart's strongest repeated sign pattern."
            )
        return body, evidence, topic

    angles = core.get("angles") or {}
    asc_lon = angles.get("ascendant") if timed_chart else None
    asc_sign = None
    if asc_lon is not None:
        from .constants import sign_name_from_lon
        asc_sign = sign_name_from_lon(float(asc_lon))
    sun = by_key.get("sun")
    moon = by_key.get("moon")
    asc_quality = _SIGN_THEMES.get(asc_sign or "", "the Ascendant's sign themes")
    sun_sign = str((sun or {}).get("sign") or "")
    moon_sign = str((moon or {}).get("sign") or "")
    personal_body_parts: list[str] = []
    if asc_sign and sun_sign and asc_sign == sun_sign:
        sun_place = f" in the {_ordinal(int(sun['house']))} house" if timed_chart and sun and sun.get("house") else ""
        personal_body_parts.append(
            f"{asc_sign} rising and the Sun in {sun_sign}{sun_place} make {asc_quality} a clear personal signature."
        )
    elif asc_sign and sun_sign:
        personal_body_parts.append(
            f"The Ascendant in {asc_sign} brings {asc_quality} to the chart's approach to life, "
            f"while the Sun in {sun_sign} emphasizes {_SIGN_THEMES.get(sun_sign, 'its sign themes')} in identity and purpose."
        )
    elif asc_sign:
        personal_body_parts.append(f"The Ascendant in {asc_sign} brings {asc_quality} to the chart's approach to life.")
    elif sun_sign:
        sun_place = f" in the {_ordinal(int(sun['house']))} house" if timed_chart and sun and sun.get("house") else ""
        personal_body_parts.append(
            f"The Sun in {sun_sign}{sun_place} emphasizes {_SIGN_THEMES.get(sun_sign, 'its sign themes')} in identity and purpose."
        )
    if moon_sign:
        moon_place = f" in the {_ordinal(int(moon['house']))} house" if timed_chart and moon and moon.get("house") else ""
        personal_body_parts.append(
            f"The Moon in {moon_sign}{moon_place} adds {_SIGN_THEMES.get(moon_sign, 'its sign themes')} to emotional responses."
        )
    personal_body = " ".join(personal_body_parts) or "The chart does not contain enough calculated personal placements to summarize this pattern."

    ruler_name = _TRADITIONAL_RULERS.get(asc_sign or "")
    ruler = by_key.get(str(ruler_name or "").casefold()) if ruler_name else None
    if ruler and asc_sign:
        ruler_sign = str(ruler.get("sign") or "")
        ruler_house = f" in the {_ordinal(int(ruler['house']))} house" if timed_chart and ruler.get("house") else ""
        ruler_topic = (
            _HOUSE_BLUEPRINT_LABELS.get(int(ruler["house"]), "a connected life area")
            if timed_chart and ruler.get("house") else _SIGN_THEMES.get(ruler_sign, "its sign themes")
        )
        personal_body += (
            f" {ruler_name}, the traditional ruler of {asc_sign}, is in {ruler_sign}{ruler_house}, "
            f"linking that personal style with {ruler_topic}."
        )
    personal_evidence_items = []
    if asc_sign and asc_lon is not None:
        personal_evidence_items.append(f"Ascendant {asc_sign} {float(asc_lon) % 30:.1f} degrees")
    for label, item in (("Sun", sun), ("Moon", moon), (ruler_name or "Chart ruler", ruler)):
        if item:
            placement = str(item.get("sign") or "")
            if timed_chart and item.get("house"):
                placement += f", house {item['house']}"
            personal_evidence_items.append(f"{label} in {placement}")
    personal_evidence = "Key chart factors: " + "; ".join(personal_evidence_items) + "." if personal_evidence_items else "Key chart factors: Sun and Moon signs."

    patterns = [{
        "title": _PERSONAL_PATTERN_TITLES.get(
            asc_sign,
            "Purpose and feeling: the Sun-Moon pattern" if sun_sign and moon_sign else "Personal chart anchors",
        ),
        "body": personal_body,
        "evidence": personal_evidence,
    }]
    cluster_topics: list[str] = []
    for index, cluster in enumerate(clusters[:2]):
        body, evidence, topic = cluster_details(
            cluster,
            secondary=index > 0,
            primary_topic=cluster_topics[0] if cluster_topics else None,
        )
        patterns.append({
            "title": cluster_title(cluster, secondary=index > 0),
            "body": body,
            "evidence": evidence,
        })
        cluster_topics.append(topic)

    aspects = list(core.get("aspects") or [])
    aspect_type_order = {"conjunction": 0, "opposition": 1, "square": 2, "trine": 3, "sextile": 4, "quincunx": 5}
    eligible_aspects = []
    if system != "vedic":
        for aspect in aspects:
            p1_key = re.sub(r"[ _-]", "", str(aspect.get("p1", ""))).casefold()
            p2_key = re.sub(r"[ _-]", "", str(aspect.get("p2", ""))).casefold()
            aspect_type = str(aspect.get("type") or "").casefold()
            if p1_key not in allowed or p2_key not in allowed or aspect_type not in aspect_type_order:
                continue
            try:
                orb = float(aspect.get("orb"))
            except (TypeError, ValueError):
                continue
            eligible_aspects.append((orb, aspect_type_order[aspect_type], aspect))
        eligible_aspects.sort(key=lambda entry: (entry[0], entry[1]))
    closest_aspect = eligible_aspects[0][2] if eligible_aspects else None

    if len(patterns) < 3 and system == "vedic":
        vedic_links = _vedic_drishti_relationships(core)
        if vedic_links:
            link = vedic_links[0]
            p1, p2 = link["source_name"], link["target_name"]
            source = link["source"]
            target = link["target"]
            source_house = f", { _ordinal(int(source['house']))} house" if timed_chart and source.get("house") else ""
            target_house = f", { _ordinal(int(target['house']))} house" if timed_chart and target.get("house") else ""
            source_theme = _PLANET_THEMES.get(link["source_key"], "planetary themes")
            target_theme = _PLANET_THEMES.get(link["target_key"], "planetary themes")
            body = (
                f"From {source.get('sign')}, {p1} casts its {_ordinal(link['count'])} graha drishti "
                f"to {p2} in {target.get('sign')}. This Vedic relationship links {source_theme} with {target_theme} "
                "through sign-based graha drishti rather than degree proximity."
            )
            patterns.append({
                "title": "A Vedic sign-based planetary connection",
                "body": body,
                "evidence": f"Calculated relationship: {p1} in {source.get('sign')}{source_house}; {_ordinal(link['count'])} graha drishti to {p2} in {target.get('sign')}{target_house}.",
            })

    if len(patterns) < 3 and closest_aspect:
        p1 = _body_name(closest_aspect.get("p1"), system)
        p2 = _body_name(closest_aspect.get("p2"), system)
        aspect_type = str(closest_aspect.get("type") or "contact").casefold()
        p1_item = by_key.get(re.sub(r"[ _-]", "", str(closest_aspect.get("p1", ""))).casefold()) or {}
        p2_item = by_key.get(re.sub(r"[ _-]", "", str(closest_aspect.get("p2", ""))).casefold()) or {}
        place_terms = []
        for name, item in ((p1, p1_item), (p2, p2_item)):
            placement = str(item.get("sign") or "")
            if timed_chart and item.get("house"):
                placement += f", house {item['house']}"
            if placement:
                place_terms.append(f"{name} in {placement}")
        if aspect_type in {"trine", "sextile"}:
            link = "a comparatively cooperative connection"
        elif aspect_type == "conjunction":
            link = "a close blending of two planetary functions"
        else:
            link = "a connection that can call for adjustment"
        orb = float(closest_aspect.get("orb", 0) or 0)
        body = (
            f"The closest calculated planetary aspect is {p1} {aspect_type} {p2} "
            f"(orb {orb:.2f} degrees), {link}. "
            f"It links {_PLANET_THEMES.get(str(closest_aspect.get('p1', '')).casefold(), 'one planetary theme')} "
            f"with {_PLANET_THEMES.get(str(closest_aspect.get('p2', '')).casefold(), 'another planetary theme')}."
        )
        if place_terms:
            body += " The placements are " + " and ".join(place_terms) + "."
        patterns.append({
            "title": "A close planetary connection",
            "body": body,
            "evidence": f"Calculated contact: {p1} {aspect_type} {p2}; orb {orb:.2f} degrees.",
        })

    if len(patterns) < 3:
        elements = {key: 0 for key in ("fire", "earth", "air", "water")}
        from .derivations import ELEMENT as element_by_sign
        for item in pattern_bodies:
            element = element_by_sign.get(str(item.get("sign") or ""))
            if element:
                elements[element] += 1
        total = sum(int(value or 0) for value in elements.values())
        if elements and total:
            element, count = max(elements.items(), key=lambda item: int(item[1] or 0))
            patterns.append({
                "title": "A recurring elemental tone",
                "body": (
                    f"{str(element).title()} is the most represented element, with {count} of {total} counted placements. "
                    f"Its symbolic emphasis is {_SIGN_THEMES.get({'fire': 'Aries', 'earth': 'Taurus', 'air': 'Gemini', 'water': 'Cancer'}.get(str(element).casefold(), ''), 'a recurring quality')} "
                    "alongside the chart's more specific planetary patterns."
                ),
                "evidence": f"Calculated balance: {str(element).title()} {count} of {total}.",
            })

    primary_cluster = clusters[0] if clusters else None
    secondary_cluster = clusters[1] if len(clusters) > 1 else None
    if primary_cluster:
        _, primary_evidence, primary_topic = cluster_details(primary_cluster)
    else:
        primary_evidence = "No repeated sign or house cluster stands out among the selected planetary placements."
        primary_topic = "the individual planetary placements"
    if secondary_cluster:
        _, secondary_evidence, secondary_topic = cluster_details(secondary_cluster)
    else:
        secondary_evidence = "No second sign or house cluster was identified."
        secondary_topic = None

    if asc_sign:
        personal_focus = f"the {asc_sign} approach to life"
    elif sun_sign and moon_sign:
        personal_focus = f"Sun in {sun_sign} and Moon in {moon_sign}"
    elif sun_sign:
        personal_focus = f"Sun in {sun_sign}"
    else:
        personal_focus = "the calculated personal placements"
    if secondary_topic and house_mode and primary_cluster and secondary_cluster:
        primary_house = int(primary_cluster["key"])
        secondary_house = int(secondary_cluster["key"])
        synthesis = (
            f"This chart combines {personal_focus} with {_HOUSE_BLUEPRINT_LABELS.get(primary_house, primary_topic)} "
            f"in the {_ordinal(primary_house)} house and {_HOUSE_BLUEPRINT_LABELS.get(secondary_house, secondary_topic)} "
            f"in the {_ordinal(secondary_house)} house. Together, these are its clearest recurring emphases."
        )
    elif secondary_topic:
        synthesis = (
            f"This chart combines {personal_focus} with repeated emphasis in {primary_topic} and {secondary_topic}. "
            "Together, these are the chart's clearest recurring themes, rather than a single defining trait."
        )
    else:
        synthesis = (
            f"This chart brings {personal_focus} together with emphasis on {primary_topic}. "
            "Its defining picture comes from how these personal anchors and planetary placements work together, "
            "not from a single trait or guaranteed outcome."
        )

    def influence_label(cluster: dict[str, Any], prefix: str) -> str:
        count = len(cluster["items"])
        unit = "grahas" if system == "vedic" else "planets"
        if house_mode:
            location = f"the {_ordinal(int(cluster['key']))} house"
            signs = list(dict.fromkeys(str(item.get("sign") or "") for item in cluster["items"] if item.get("sign")))
            if len(signs) == 1:
                location += f" in {signs[0]}"
            return f"{prefix}: {count} {unit} concentrated in {location}."
        return f"{prefix}: {count} {unit} concentrated in {cluster['key']}."

    influence_lines = [
        influence_label(primary_cluster, "Primary emphasis")
        if primary_cluster else primary_evidence
    ]
    if secondary_cluster:
        influence_lines.append(influence_label(secondary_cluster, "Also prominent"))
    if closest_aspect:
        influence_lines.append(
            f"Closest major-planet aspect: {_body_name(closest_aspect.get('p1'), system)} "
            f"{str(closest_aspect.get('type') or 'contact').casefold()} "
            f"{_body_name(closest_aspect.get('p2'), system)}, {float(closest_aspect.get('orb') or 0):.2f} degrees."
        )
    influences = "\n".join(influence_lines)
    question = (
        _HOUSE_QUESTIONS.get(int(primary_cluster["key"]), "What part of this pattern feels most relevant now?")
        if primary_cluster and house_mode
        else (
            f"Where could the qualities linked with {primary_cluster['key']} be useful to you now?"
            if primary_cluster else "Which calculated chart influence feels most relevant to your current choices?"
        )
    )
    if secondary_topic:
        takeaway = (
            "The value is in noticing which of these themes is most relevant in a given situation, "
            "rather than treating any one placement as a fixed description or promised outcome."
        )
    else:
        takeaway = f"Use {primary_topic} as one lens alongside {personal_focus}; the chart offers reflection points, not a fixed verdict."
    time_note = ""
    if str(header.get("birth_time_precision") or "").casefold() == "approximate" and timed_chart:
        uncertainty = header.get("birth_time_uncertainty_minutes")
        uncertainty_text = f" The stated uncertainty is plus or minus {int(uncertainty)} minutes." if uncertainty is not None else ""
        time_note = (
            "The supplied birth time is approximate. Ascendant and house placements depend on that time "
            "and may shift if the clock time differs." + uncertainty_text
        )
    elif _birth_time_limitation_text(header):
        time_note = _birth_time_limitation_text(header)
    return {
        "synthesis": synthesis,
        "patterns": patterns[:3],
        "influences": influences,
        "question": question,
        "takeaway": takeaway,
        "time_note": time_note,
    }


class _NatalDocTemplate(BaseDocTemplate):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._natal_outline: set[int] = set()
        super().__init__(*args, **kwargs)

    def afterFlowable(self, flowable: Any) -> None:
        super().afterFlowable(flowable)
        if not isinstance(flowable, Paragraph) or getattr(flowable.style, "name", "") != "natalEyebrow":
            return
        match = re.match(r"^(\d{2})\s*/", flowable.getPlainText())
        if not match:
            return
        number = int(match.group(1))
        if number in self._natal_outline:
            return
        self._natal_outline.add(number)
        key = f"natal_section_{number}"
        self.canv.bookmarkPage(key)
        self.canv.addOutlineEntry(f"{number:02d} - {SECTION_NAMES[number - 1]}", key, level=0, closed=False)


def _natal_section02_bodies(
    core: dict[str, Any], *, system: str, timed_chart: bool,
) -> list[dict[str, Any]]:
    """Return reference positions, including Vedic Ketu opposite the calculated Rahu."""
    bodies = [dict(body) for body in (core.get("bodies") or [])]
    if str(system or "").casefold() != "vedic":
        return bodies
    if any(re.sub(r"[ _-]", "", str(body.get("name") or "")).casefold() in {"southnode", "ketu"} for body in bodies):
        return bodies
    node = next((
        body for wanted in ("truenode", "meannode", "northnode", "rahu")
        for body in bodies
        if re.sub(r"[ _-]", "", str(body.get("name") or "")).casefold() == wanted
        and body.get("lon") is not None
    ), None)
    if node is None:
        return bodies
    ketu_longitude = (float(node["lon"]) + 180.0) % 360.0
    from .constants import sign_name_from_lon
    ketu: dict[str, Any] = {
        "name": "SouthNode",
        "lon": ketu_longitude,
        "sign": sign_name_from_lon(ketu_longitude),
        "retro": bool(node.get("retro")),
        "speed": node.get("speed"),
        "derived_from_north_node": True,
    }
    if timed_chart and node.get("house") is not None:
        ketu["house"] = ((int(node["house"]) - 1 + 6) % 12) + 1
    bodies.append(ketu)
    return bodies


def _wheel_model(vm: dict[str, Any]) -> dict[str, Any]:
    core = vm.get("core_chart") or {}
    meta = core.get("meta") or {}
    header = vm.get("header") or {}
    system = str(header.get("system") or "western").casefold()
    timed_chart = _uses_timed_chart(header)
    bodies = _natal_section02_bodies(core, system=system, timed_chart=timed_chart)
    houses = core.get("houses") or []
    asc = (core.get("angles") or {}).get("ascendant")
    return {
        "angles": core.get("angles") or {},
        "houses": [{"house": item.get("num"), "cusp_longitude": item.get("cusp_lon")} for item in houses],
        "bodies": [{**item, "longitude": item.get("lon")} for item in bodies],
        "time_known": timed_chart,
        "house_system": meta.get("house_system") or header.get("house_system"),
        "system": system,
        "lagna_sign_index": int(float(asc) // 30) % 12 if asc is not None else None,
    }


def _format_sign_degree(longitude: Any) -> str:
    """Format an ecliptic longitude as a sign and degree-minute position."""
    if longitude is None:
        return "Not available"
    from .constants import sign_name_from_lon

    value = float(longitude) % 360.0
    sign_index = int(value // 30.0)
    minutes_in_sign = int(round((value - sign_index * 30.0) * 60.0))
    if minutes_in_sign >= 30 * 60:
        sign_index = (sign_index + 1) % 12
        minutes_in_sign = 0
    sign = sign_name_from_lon(sign_index * 30.0)
    degree, minute = divmod(minutes_in_sign, 60)
    return f"{sign} {degree:02d}\u00b0{minute:02d}'"


def _format_degree_in_sign(longitude: Any, sign: str | None = None) -> str:
    """Format a decimal degree without rounding across a sign boundary."""
    if longitude is None:
        return "Not available"
    from .constants import sign_name_from_lon

    longitude_value = float(longitude) % 360.0
    degree_value = longitude_value % 30.0
    # Core positions are rounded for serialization. If that rounding lands
    # exactly on the next sign boundary, retain the already-calculated sign.
    if sign and sign_name_from_lon(longitude_value) != sign and degree_value < 0.0001:
        degree_value = 29.9999
    value = min(29.99, floor(degree_value * 100.0 + 1e-9) / 100.0)
    return f"{value:.2f}\u00b0"


def _is_western_placidus(
    core: dict[str, Any], system: str, header: dict[str, Any] | None = None,
) -> bool:
    """Keep Placidus-specific angle and cusp treatment out of other report modes."""
    if str(system or "western").casefold() != "western":
        return False
    header = header or {}
    meta = core.get("meta") or {}
    house_system = str(meta.get("house_system") or header.get("house_system") or "")
    house_system = house_system.casefold().replace("-", "_").replace(" ", "_")
    return house_system == "placidus"


def _natal_chart_concentrations(
    core: dict[str, Any], timed_chart: bool, system: str,
    header: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Describe the largest calculated house/sign groups without inferring a verdict."""
    system = str(system or "western").casefold()
    allowed = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    if system != "vedic":
        allowed |= {"uranus", "neptune", "pluto"}
    grouped: dict[Any, list[str]] = {}
    for body in core.get("bodies") or []:
        key = re.sub(r"[ _-]", "", str(body.get("name") or "")).casefold()
        if key not in allowed:
            continue
        place = body.get("house") if timed_chart else body.get("sign")
        if place is not None:
            grouped.setdefault(place, []).append(_body_name(body.get("name"), "vedic" if system == "vedic" else "western"))

    ordered = sorted(grouped.items(), key=lambda pair: (-len(pair[1]), str(pair[0])))
    if not ordered:
        return (
            "No planetary concentration can be summarized from the available positions.",
            "The chart reference below lists each calculated planetary position.",
        )

    def group_label(place: Any, names: list[str]) -> str:
        if timed_chart:
            number = int(place)
            house_text = f"{_ordinal(number)} house"
            cusp = next((
                row.get("cusp_lon") for row in core.get("houses") or []
                if int(row.get("num") or 0) == number and row.get("cusp_lon") is not None
            ), None)
            if cusp is not None:
                from .constants import sign_name_from_lon
                cusp_sign = sign_name_from_lon(float(cusp))
                if _is_western_placidus(core, system, header):
                    house_text += f" ({cusp_sign} cusp)"
                else:
                    house_text += f" / {cusp_sign}"
            return f"{house_text}: {_join_names(names)}"
        return f"{place}: {_join_names(names)}"

    first_place, first_names = ordered[0]
    if len(first_names) > 1:
        first = group_label(first_place, first_names)
    else:
        first = f"No multi-planet concentration is present; the largest group is {group_label(first_place, first_names)}."

    remaining = [item for item in ordered[1:] if len(item[1]) > 1]
    if remaining:
        second_place, second_names = remaining[0]
        second = group_label(second_place, second_names)
    elif len(ordered) > 1:
        second = "Other listed planets are distributed across separate houses." if timed_chart else "Other listed planets are distributed across separate signs."
    else:
        second = "No separate secondary concentration is present."
    return first, second


def _planet_key(value: Any) -> str:
    return re.sub(r"[ _-]", "", str(value or "")).casefold()


def _vedic_drishti_relationships(
    core: dict[str, Any], focus_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return sign-based Vedic graha drishti links, without degree-orb aspects."""
    sign_index = {
        sign: index for index, sign in enumerate((
            "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
            "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
        ))
    }
    classical = ("sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn")
    offsets = {
        "sun": {7}, "moon": {7}, "mercury": {7}, "venus": {7},
        "mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10},
    }
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    links: list[dict[str, Any]] = []
    seen_mutual_seventh: set[tuple[str, str]] = set()
    for source_key in classical:
        source = bodies.get(source_key)
        source_sign = str((source or {}).get("sign") or "")
        if not source or source_sign not in sign_index:
            continue
        for target_key in classical:
            if source_key == target_key or (
                focus_keys and source_key not in focus_keys and target_key not in focus_keys
            ):
                continue
            target = bodies.get(target_key)
            target_sign = str((target or {}).get("sign") or "")
            if not target or target_sign not in sign_index:
                continue
            count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
            if count not in offsets[source_key]:
                continue
            pair = tuple(sorted((source_key, target_key)))
            if count == 7:
                if pair in seen_mutual_seventh:
                    continue
                seen_mutual_seventh.add(pair)
            links.append({
                "source_key": source_key,
                "target_key": target_key,
                "source_name": _body_name(source.get("name") or source_key, "vedic"),
                "target_name": _body_name(target.get("name") or target_key, "vedic"),
                "source": source,
                "target": target,
                "count": count,
                "priority": _ASPECT_PLANET_PRIORITY.get(source_key, 0.0) + _ASPECT_PLANET_PRIORITY.get(target_key, 0.0),
            })
    links.sort(key=lambda item: (
        -item["priority"], item["count"] == 7,
        item["source_key"], item["target_key"],
    ))
    return links


def _natal_house_rulerships(core: dict[str, Any], planet: str, timed_chart: bool) -> list[int]:
    if not timed_chart:
        return []
    from .constants import sign_name_from_lon

    ruled: list[int] = []
    for house in core.get("houses") or []:
        if house.get("cusp_lon") is None:
            continue
        sign = sign_name_from_lon(float(house["cusp_lon"]))
        if _TRADITIONAL_RULERS.get(sign) == planet:
            try:
                ruled.append(int(house.get("num")))
            except (TypeError, ValueError):
                continue
    return sorted(set(ruled))


def _natal_anchor_aspects(core: dict[str, Any], system: str = "western") -> list[str]:
    """Read only aspects already present in the calculated natal aspect table."""
    if str(system or "western").casefold() == "vedic":
        # The calculated natal aspect table is degree-based. Do not present it
        # as a Vedic relationship; the Vedic reading uses sign associations and
        # graha drishti in its system-specific sections.
        return []
    names = {"sun": "Sun", "moon": "Moon", "ascendant": "Ascendant"}
    descriptions = {
        "conjunction": "brings the two functions close together",
        "trine": "can support an easier exchange between the two functions",
        "sextile": "offers a cooperative link between the two functions",
        "square": "can make the two functions pull for active coordination",
        "opposition": "sets the two functions in dialogue and asks for balance",
    }
    output: list[str] = []
    for aspect in core.get("aspects") or []:
        p1 = _planet_key(aspect.get("p1") or aspect.get("planet1") or aspect.get("body1"))
        p2 = _planet_key(aspect.get("p2") or aspect.get("planet2") or aspect.get("body2"))
        if p1 not in names or p2 not in names or p1 == p2:
            continue
        aspect_type = str(aspect.get("type") or aspect.get("aspect") or "").casefold().replace("_", " ")
        if not aspect_type:
            continue
        pair = " and ".join(sorted((names[p1], names[p2]), key=lambda item: (item != "Sun", item != "Moon", item)))
        orb = aspect.get("orb")
        orb_text = f", orb {float(orb):.2f}°" if orb is not None else ""
        description = descriptions.get(aspect_type, "connects the two functions")
        output.append(f"The calculated {pair} {aspect_type} {description}{orb_text}.")
    return output


_NATAL_ASPECT_VERBS = {
    "conjunction": "conjoins", "sextile": "forms a sextile to", "square": "squares",
    "trine": "trines", "opposition": "opposes", "quincunx": "forms a quincunx to",
}
_NATAL_ASPECT_ANGLES = {
    "conjunction": 0.0, "sextile": 60.0, "square": 90.0,
    "trine": 120.0, "quincunx": 150.0, "opposition": 180.0,
}
_FLOWING_ASPECTS = {"trine", "sextile"}
_ADJUSTMENT_ASPECTS = {"square", "opposition", "quincunx"}
_ASPECT_PLANET_PRIORITY = {
    "sun": 2.5, "moon": 2.5, "mercury": 1.7, "venus": 1.7, "mars": 1.7,
    "jupiter": 0.9, "saturn": 0.9, "uranus": 0.2, "neptune": 0.2, "pluto": 0.2,
    "chiron": -1.5, "truenode": -1.5, "meannode": -1.5,
    "northnode": -1.5, "southnode": -1.5,
}


def _valid_natal_aspect_measurement(
    p1: str, p2: str, aspect_type: str, orb: float,
    bodies: dict[str, dict[str, Any]],
) -> bool:
    """Reject aspect records that exceed the natal calculator's orb policy or disagree with positions."""
    if p1 == p2 or aspect_type not in _NATAL_ASPECT_ANGLES or not isfinite(orb) or orb < 0:
        return False
    # _compute_core uses the shared natal aspect defaults: 5 degrees generally,
    # with an 8 degree allowance when either endpoint is the Sun or Moon.
    orb_limit = max(8.0 if key in {"sun", "moon"} else 5.0 for key in (p1, p2))
    if orb > orb_limit + 0.01:
        return False
    first, second = bodies.get(p1), bodies.get(p2)
    if not first or not second:
        return False
    if first.get("lon") is None or second.get("lon") is None:
        return True
    try:
        lon1, lon2 = float(first["lon"]), float(second["lon"])
    except (TypeError, ValueError, OverflowError):
        return False
    if not isfinite(lon1) or not isfinite(lon2):
        return False
    separation = abs((lon1 - lon2 + 180.0) % 360.0 - 180.0)
    measured_orb = abs(separation - _NATAL_ASPECT_ANGLES[aspect_type])
    # Core longitudes and orbs are rounded before they reach the report.
    return abs(measured_orb - orb) <= 0.03


def _validated_calculated_natal_aspects(core: dict[str, Any]) -> list[dict[str, Any]]:
    """Return calculated body-to-body aspects that agree with their chart positions."""
    bodies = {
        _planet_key(body.get("name")): body
        for body in core.get("bodies") or []
        if isinstance(body, dict) and body.get("name")
    }
    validated: list[dict[str, Any]] = []
    for raw in core.get("aspects") or []:
        if not isinstance(raw, dict):
            continue
        p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
        p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
        kind = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
        if kind == "inconjunct":
            kind = "quincunx"
        try:
            orb = float(raw.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not p1 or not p2 or not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
            continue
        item = dict(raw)
        item.update({"p1": p1, "p2": p2, "type": kind, "orb": orb})
        validated.append(item)
    return sorted(validated, key=lambda item: (item["orb"], item["p1"], item["p2"], item["type"]))


def _placidus_midheaven_contacts(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Measure Western Placidus body-to-MC aspects using the shared natal orb policy.

    The MC is an angle, not a planet. Its speed is intentionally not used to
    classify an aspect as applying or separating.
    """
    if not timed_chart or not _is_western_placidus(core, system, header):
        return []
    angles = core.get("angles") or {}
    try:
        mc_longitude = float(angles.get("mc")) % 360.0
    except (TypeError, ValueError, OverflowError):
        return []
    if not isfinite(mc_longitude):
        return []

    positions: dict[str, dict[str, float]] = {}
    bodies_by_name: dict[str, dict[str, Any]] = {}
    for body in core.get("bodies") or []:
        if not isinstance(body, dict) or not body.get("name"):
            continue
        name = str(body["name"])
        try:
            longitude = float(body.get("lon")) % 360.0
        except (TypeError, ValueError, OverflowError):
            continue
        if not isfinite(longitude):
            continue
        try:
            speed = float(body.get("speed_lon", body.get("speed", 0.0)) or 0.0)
        except (TypeError, ValueError, OverflowError):
            speed = 0.0
        positions[name] = {"lon": longitude, "speed_lon": speed if isfinite(speed) else 0.0}
        bodies_by_name[name] = body
    if not positions:
        return []
    positions["Midheaven"] = {"lon": mc_longitude, "speed_lon": 0.0}

    from .aspects import find_aspects

    contacts: list[dict[str, Any]] = []
    for item in find_aspects(positions):
        if "Midheaven" not in {item.get("p1"), item.get("p2")}:
            continue
        planet_name = item["p2"] if item["p1"] == "Midheaven" else item["p1"]
        body = bodies_by_name.get(planet_name) or {}
        contacts.append({
            "planet": _body_name(planet_name, "western"),
            "planet_key": _planet_key(planet_name),
            "planet_sign": str(body.get("sign") or ""),
            "planet_house": body.get("house"),
            "aspect_type": str(item.get("type") or ""),
            "orb": float(item.get("orb") or 0.0),
            "phase": None,
        })
    return sorted(contacts, key=lambda item: (item["orb"], item["planet_key"]))


def _placidus_midheaven_contact_text(
    contact: dict[str, Any], *, explain_cusp_convention: bool = True,
) -> str:
    """Explain one calculated Placidus planet-to-Midheaven contact plainly."""
    planet = str(contact.get("planet") or "The planet")
    sign = str(contact.get("planet_sign") or "")
    house = contact.get("planet_house")
    placement = planet + (f" in {sign}" if sign else "")
    house_number: int | None = None
    try:
        house_number = int(house) if house is not None else None
    except (TypeError, ValueError, OverflowError):
        house_number = None
    if house_number:
        placement += f" ({_ordinal(house_number)} house)"
    relation = str(contact.get("aspect_type") or "contact").casefold()
    verb = {
        "conjunction": "is conjunct",
        "sextile": "forms a sextile to",
        "square": "squares",
        "trine": "trines",
        "opposition": "opposes",
        "quincunx": "forms a quincunx to",
    }.get(relation, f"forms a {relation} to")
    orb = float(contact.get("orb") or 0.0)
    sentence = f"{placement} {verb} the Midheaven at {orb:.2f}\u00b0."
    if house_number:
        house_theme = _HOUSE_THEMES.get(house_number, "its house themes")
        if explain_cusp_convention:
            sentence += (
                f" In Placidus, the Midheaven is also the 10th-house cusp; {planet} remains in the "
                f"{_ordinal(house_number)} house, linking {house_theme} with public direction."
            )
        else:
            sentence += (
                f" {planet} remains in the {_ordinal(house_number)} house, linking "
                f"{house_theme} with public direction."
            )
    else:
        sentence += " In Placidus, the Midheaven is also the 10th-house cusp, linking this planet's themes with public direction."
    return sentence


def _natal_integration_relationship_reading(
    core: dict[str, Any], system: str, bodies: dict[str, dict[str, Any]],
    aspect_reading: dict[str, Any], use_houses: bool,
) -> dict[str, str]:
    """Build the Section 18 relationship panel from the selected tradition's evidence."""
    system = str(system or "western").casefold()
    if system == "vedic":
        selected_rows = [row for row in aspect_reading.get("rows") or [] if len(row) > 1][:3]
        evidence = "; ".join(f"{row[0]} ({row[1]})" for row in selected_rows)
        if evidence:
            distinctions: list[str] = []
            if any("graha drishti" in f"{row[0]} {row[1]}".casefold() for row in selected_rows):
                distinctions.append("Graha drishti is counted by sign.")
            if any("same-sign association" in str(row[1]).casefold() for row in selected_rows):
                distinctions.append("A shared sign is an association, not necessarily a close yuti.")
            if any(
                "conjunction" in str(row[1]).casefold() and "separation" in str(row[1]).casefold()
                for row in selected_rows
            ):
                distinctions.append("The close-yuti entry includes its measured degree separation.")
            evidence += " " + " ".join(distinctions)
            text = (
                "The selected Vedic relationships connect " + "; ".join(row[0] for row in selected_rows) + ". "
                "Consider each planet's role and condition before reading a connection as supportive or demanding."
            )
        else:
            evidence = "No selected classical graha-drishti or same-sign relationship was available for this synthesis."
            text = "No specific Vedic planetary relationship was selected for this summary; the individual placements remain the basis for reflection."
        return {
            "label": "Chart relationships to integrate",
            "text": text,
            "evidence": evidence,
            "action": (
                "Notice how these connected themes meet in a real choice and choose one step that gives each a useful role."
                if selected_rows else
                "Reflect on which chart themes matter in the current choice; do not infer a conflict from a relationship that was not selected."
            ),
            "evidence_label": "Relationships",
        }

    candidates: list[tuple[float, float, str, str, str]] = []
    selected_records = aspect_reading.get("_selected_aspects")
    aspect_records = (core.get("aspects") or []) if selected_records is None else selected_records
    for raw in aspect_records:
        if not isinstance(raw, dict):
            continue
        p1 = _planet_key(raw.get("p1_key") or raw.get("p1") or raw.get("planet1") or raw.get("body1"))
        p2 = _planet_key(raw.get("p2_key") or raw.get("p2") or raw.get("planet2") or raw.get("body2"))
        kind = str(raw.get("aspect_type") or raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
        if kind == "inconjunct":
            kind = "quincunx"
        if kind not in _ADJUSTMENT_ASPECTS:
            continue
        try:
            orb = float(raw.get("orb_value", raw.get("orb")))
        except (TypeError, ValueError, OverflowError):
            continue
        if not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
            continue
        priority = _ASPECT_PLANET_PRIORITY.get(p1, 0.0) + _ASPECT_PLANET_PRIORITY.get(p2, 0.0)
        candidates.append((-priority, orb, p1, p2, kind))
    candidates.sort()
    if candidates:
        _, orb, p1, p2, kind = candidates[0]

        def planet_label(key: str) -> str:
            return _body_name((bodies.get(key) or {}).get("name") or key, system)

        def placement(key: str) -> str:
            body = bodies.get(key) or {}
            text = f"{planet_label(key)} in {body.get('sign') or 'an unavailable sign'}"
            if use_houses and body.get("house") is not None:
                try:
                    text += f", {_ordinal(int(body['house']))} house"
                except (TypeError, ValueError, OverflowError):
                    pass
            return text

        theme1 = _PLANET_THEMES.get(p1, "one chart theme")
        theme2 = _PLANET_THEMES.get(p2, "another chart theme")
        return {
            "label": "Recurring tensions",
            "text": (
                f"The clearest selected adjustment is {planet_label(p1)} {kind} {planet_label(p2)}. "
                f"It can bring {theme1} and {theme2} into competing demands. "
                "Treat this as a prompt to coordinate needs, not as evidence of a fixed problem."
            ),
            "evidence": f"{placement(p1)}; {placement(p2)}; orb {orb:.2f} degrees.",
            "action": (
                f"When {theme1} and {theme2} compete in a real decision, name what each side needs "
                "and choose one practical adjustment before adding a commitment."
            ),
            "evidence_label": "Tension",
        }
    return {
        "label": "Recurring tensions",
        "text": str(aspect_reading.get("adjusting") or "No validated natal adjustment contact was selected."),
        "evidence": "No validated square, opposition, or quincunx was selected among the calculated natal contacts.",
        "action": "When a choice feels difficult, write down the competing needs and check which facts or limits still need attention.",
        "evidence_label": "Tension",
    }


def _natal_vedic_relationship_synthesis(
    core: dict[str, Any], bodies: dict[str, dict[str, Any]], use_houses: bool,
    header: dict[str, Any],
) -> dict[str, Any]:
    """Summarize classical Vedic sign relationships without Western degree aspects."""
    from .constants import sign_name_from_lon
    from .natal_vedic_assessments import assess_natal_vedic_conditions

    drishti_links = _vedic_drishti_relationships(core)
    assessment = assess_natal_vedic_conditions(core, {
        "system": "vedic",
        "time_known": header.get("time_known", True),
        "birth_time_precision": header.get("birth_time_precision"),
    })

    def finite_rule_number(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if isfinite(number) else None

    drishti_rows: list[tuple[float, tuple[str, str], list[str]]] = []

    def placement(key: str) -> str:
        body = bodies.get(key) or {}
        name = _body_name(body.get("name") or key, "vedic")
        sign = str(body.get("sign") or "an unavailable sign")
        try:
            house = int(body.get("house")) if use_houses and body.get("house") is not None else None
        except (TypeError, ValueError, OverflowError):
            house = None
        return f"{name} in {sign}" + (f", {_ordinal(house)} house" if house else "")

    for link in drishti_links:
        source_key, target_key = link["source_key"], link["target_key"]
        count = int(link["count"])
        source_name, target_name = link["source_name"], link["target_name"]
        label = f"{source_name}'s {_ordinal(count)}-sign graha drishti to {target_name}"
        basis = f"{_ordinal(count)}-sign relationship"
        interpretation = (
            f"{placement(source_key)} casts its {_ordinal(count)}-sign graha drishti to the sign occupied by "
            f"{placement(target_key)}. This connects their Vedic planetary themes by sign; it is not a degree-exact aspect "
            "or, by itself, a verdict that the connection is supportive or difficult."
        )
        priority = float(link.get("priority") or 0.0)
        drishti_rows.append((priority, (source_key, target_key), [label, basis, interpretation]))

    signs_by_key = {
        key: str(body.get("sign") or "") for key, body in bodies.items()
        if key in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    }
    same_sign_rows: list[tuple[float, tuple[str, str], list[str]]] = []
    classical_keys = sorted(signs_by_key, key=lambda key: (-_ASPECT_PLANET_PRIORITY.get(key, 0.0), key))
    for index, left in enumerate(classical_keys):
        for right in classical_keys[index + 1:]:
            shared_sign = signs_by_key[left]
            if not shared_sign or shared_sign != signs_by_key[right]:
                continue
            left_name = _body_name((bodies.get(left) or {}).get("name") or left, "vedic")
            right_name = _body_name((bodies.get(right) or {}).get("name") or right, "vedic")
            label = f"{left_name} and {right_name} share {shared_sign}"
            separation_note = ""
            separation: float | None = None
            try:
                lon1, lon2 = float(bodies[left]["lon"]), float(bodies[right]["lon"])
                if isfinite(lon1) and isfinite(lon2):
                    separation = abs((lon1 - lon2 + 180.0) % 360.0 - 180.0)
                    separation_note = f" Their calculated longitudes are {separation:.2f} degrees apart."
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
            if {left, right} == {"sun", "saturn"} and separation is not None and separation <= 1.0:
                pair_house = (bodies.get(left) or {}).get("house") if use_houses else None
                location = f" in the {_ordinal(int(pair_house))} house" if pair_house is not None else ""
                closeness = (
                    f" Their {separation:.2f}-degree gap makes this a particularly close yuti by degree, "
                    "as well as a same-sign association."
                )
                ascendant = (core.get("angles") or {}).get("ascendant")
                ruler_context = ""
                if use_houses and ascendant is not None:
                    asc_sign = sign_name_from_lon(float(ascendant))
                    asc_index = next((i for i, sign in enumerate(_RULERS) if sign == asc_sign), None)
                    if asc_index is not None:
                        owned: dict[str, list[int]] = {"sun": [], "saturn": []}
                        for house_number in range(1, 13):
                            sign = list(_RULERS)[(asc_index + house_number - 1) % 12]
                            lord = _RULERS.get(sign)
                            if lord and _planet_key(lord) in owned:
                                owned[_planet_key(lord)].append(house_number)
                        sun_houses, saturn_houses = owned["sun"], owned["saturn"]
                        if sun_houses or saturn_houses:
                            rulership_parts = []
                            if sun_houses:
                                sun_house_labels = [_ordinal(value) + " house" for value in sun_houses]
                                rulership_parts.append("the Sun rules the " + _join_names(sun_house_labels))
                            if saturn_houses:
                                saturn_house_labels = [_ordinal(value) + " house" for value in saturn_houses]
                                rulership_parts.append("Saturn rules the " + _join_names(saturn_house_labels))
                            ruler_context = (
                                f" For {asc_sign} rising, " + "; ".join(rulership_parts)
                                + ", linking those topics with the house they occupy."
                            )
                saturn_condition = (assessment.get("combustion") or {}).get("Saturn") or {}
                combustion_context = ""
                if str(saturn_condition.get("classification") or "").casefold() == "combust":
                    threshold = finite_rule_number(saturn_condition.get("threshold_degrees"))
                    separation = finite_rule_number(saturn_condition.get("solar_separation_degrees"))
                    motion = str(saturn_condition.get("motion_class") or "").strip().casefold()
                    if threshold is not None:
                        motion_label = f" {motion}-motion" if motion in {"direct", "retrograde"} else ""
                        rule_detail = f" The selected{motion_label} Saturn combustion threshold is {threshold:g} degrees"
                        if separation is not None:
                            rule_detail += f", and the calculated Sun-Saturn separation is {separation:.2f} degrees"
                        rule_detail += "."
                        combustion_context = (
                            f"{rule_detail} This meets the selected Vedic combustion rule. "
                            "Lineages use different thresholds, so treat it as one qualification, not a complete strength judgment."
                        )
                    else:
                        combustion_context = (
                            " The selected Vedic combustion rule classifies Saturn as combust. "
                            "Lineages use different thresholds, so treat it as one qualification, not a complete strength judgment."
                        )
                interpretation = (
                    f"Sun and Saturn share {(bodies.get(left) or {}).get('sign') or 'an unavailable sign'} and closely join the Sun's authority and purpose with Saturn's discipline and responsibility{location}."
                    f"{closeness}{ruler_context}{combustion_context} This describes linked themes, not a guaranteed result."
                )
            else:
                interpretation = (
                    f"{placement(left)} and {placement(right)} form a same-sign association in Vedic reading."
                    f"{separation_note} A shared sign does not mean every pair is a close degree conjunction."
                )
            priority = _ASPECT_PLANET_PRIORITY.get(left, 0.0) + _ASPECT_PLANET_PRIORITY.get(right, 0.0)
            if {left, right} == {"sun", "saturn"} and separation is not None and separation <= 1.0:
                row_label = "Sun–Saturn close yuti"
                row_basis = f"Same-sign conjunction; {separation:.2f}° separation"
            else:
                row_label = label
                row_basis = "Same-sign association"
            same_sign_rows.append((priority, (left, right), [row_label, row_basis, interpretation]))

    drishti_rows.sort(key=lambda item: (-item[0], item[1]))
    same_sign_rows.sort(key=lambda item: (-item[0], item[1]))
    # A complete Vedic appendix inventory, distinct from the shorter
    # prioritized list used in Section 06. It includes only graha drishti and
    # same-sign associations among classical planets.
    reference_rows: list[list[str]] = []
    for _, (source_key, target_key), _row in drishti_rows:
        link = next((
            item for item in drishti_links
            if item["source_key"] == source_key and item["target_key"] == target_key
        ), None)
        if not link:
            continue
        count = int(link["count"])
        source_name = _body_name((bodies.get(source_key) or {}).get("name") or source_key, "vedic")
        target_name = _body_name((bodies.get(target_key) or {}).get("name") or target_key, "vedic")
        reference_rows.append([
            f"{source_name} to {target_name}",
            f"{_ordinal(count)}-sign graha drishti",
            f"{placement(source_key)} directs its sign-based influence to {placement(target_key)}.",
        ])
    for _, (left, right), row in same_sign_rows:
        left_name = _body_name((bodies.get(left) or {}).get("name") or left, "vedic")
        right_name = _body_name((bodies.get(right) or {}).get("name") or right, "vedic")
        shared_sign = str((bodies.get(left) or {}).get("sign") or "the same sign")
        if row[1].startswith("Same-sign conjunction"):
            measured_gap = row[1].split(";", 1)[-1].strip()
            basis = f"Close yuti; {measured_gap}"
            details = f"Both grahas occupy {shared_sign}; the measured separation supports a close yuti."
            saturn_condition = (assessment.get("combustion") or {}).get("Saturn") or {}
            if str(saturn_condition.get("classification") or "").casefold() == "combust":
                details += " Saturn is classified combust under the selected rule."
        else:
            basis = "Same-sign association"
            details = f"Both grahas occupy {shared_sign}; this is a sign-based association, not a claim of close yuti."
        reference_rows.append([f"{left_name} and {right_name}", basis, details])
    reference_rows.sort(key=lambda row: (0 if "graha drishti" in row[1] else 1, row[0].casefold()))

    selected_same_sign = same_sign_rows[:3]
    close_sun_saturn = next((
        item for item in same_sign_rows
        if set(item[1]) == {"sun", "saturn"}
        and "particularly close yuti" in item[2][2]
    ), None)
    if close_sun_saturn and all(set(item[1]) != {"sun", "saturn"} for item in selected_same_sign):
        if selected_same_sign:
            selected_same_sign[-1] = close_sun_saturn
        else:
            selected_same_sign = [close_sun_saturn]
    chosen = drishti_rows[:7] + selected_same_sign
    chosen.sort(key=lambda item: (-item[0], item[2][1].startswith("Same-sign"), item[1]))
    rows = [item[2] for item in chosen]

    graph: dict[str, set[str]] = {}
    for _, (left, right), _ in chosen:
        graph.setdefault(left, set()).add(right)
        graph.setdefault(right, set()).add(left)
    components: list[set[str]] = []
    unseen = set(graph)
    while unseen:
        seed = unseen.pop()
        component, frontier = {seed}, [seed]
        while frontier:
            current = frontier.pop()
            for neighbor in graph.get(current, set()):
                if neighbor not in component:
                    component.add(neighbor)
                    unseen.discard(neighbor)
                    frontier.append(neighbor)
        if len(component) >= 3:
            components.append(component)
    components.sort(key=lambda item: (-len(item), sorted(item)))
    connected = [
        "The selected sign relationships do not form a three-planet group. Read each Vedic link on its own; no Western aspect pattern is inferred."
    ]
    if components:
        connected = []
        for component in components[:2]:
            names = [_body_name((bodies.get(key) or {}).get("name") or key, "vedic") for key in sorted(component)]
            connected.append(
                f"The selected sign relationships connect {_join_names(names)}. They show linked planetary topics, "
                "not a guaranteed result or an automatic judgment of strength."
            )

    drishti_text = (
        "Graha drishti shows sign-based influence between the linked placements; assess it with each planet's role and condition."
        if drishti_rows else "No classical graha drishti between the listed planets was available to summarize."
    )
    same_sign_text = (
        "Same-sign placements bring planetary themes together by sign; their degree separation is shown only when calculated."
        if same_sign_rows else "No same-sign association among the listed classical planets was selected."
    )
    conventions = (
        "Vedic graha drishti is counted by sign. Western degree-based aspects and orbs are not used here; "
        "Mars, Jupiter, and Saturn have additional sign aspects."
    )
    return {
        "rows": rows, "count": len(rows), "connected": connected,
        "reference_rows": reference_rows,
        "flowing": drishti_text, "adjusting": same_sign_text,
        "conventions": conventions,
        "table_headers": ["Vedic relationship", "Basis", "Interpretive thread"],
        "presentation_mode": "vedic",
    }


def _natal_aspect_synthesis(
    core: dict[str, Any], system: str, timed_chart: bool, header: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Prioritize calculated natal aspects and summarize links among them."""
    header = header or {}
    use_houses = timed_chart and header.get("time_known", True) is not False and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    aspect_themes = {
        **_PLANET_THEMES,
        "chiron": "learning through difficulty",
        "truenode": "direction and development", "meannode": "direction and development",
        "northnode": "direction and development", "southnode": "release and familiar patterns",
    }
    angles = core.get("angles") or {}
    chart_ruler = None
    if use_houses and angles.get("ascendant") is not None:
        from .constants import sign_name_from_lon

        chart_ruler = _planet_key(_TRADITIONAL_RULERS.get(sign_name_from_lon(float(angles["ascendant"]))))

    def placement(key: str) -> str:
        body = bodies.get(key)
        name = _body_name(body.get("name"), system) if body else key.title()
        if not body:
            return name
        sign = str(body.get("sign") or "")
        house = body.get("house") if use_houses else None
        if sign and house is not None:
            return f"{name} in {sign} ({_ordinal(int(house))})"
        if sign:
            return f"{name} in {sign}"
        return name

    def theme(key: str) -> str:
        return aspect_themes.get(key, "the themes of " + placement(key).split(" in ")[0])

    if str(system or "western").casefold() == "vedic":
        return _natal_vedic_relationship_synthesis(core, bodies, use_houses, header)

    eligible: list[dict[str, Any]] = []
    for raw in core.get("aspects") or []:
        p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
        p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
        aspect_type = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
        if aspect_type == "inconjunct":
            aspect_type = "quincunx"
        if not p1 or not p2 or p1 == p2 or aspect_type not in _NATAL_ASPECT_VERBS:
            continue
        try:
            orb = float(raw.get("orb"))
            if not 0 <= orb <= 30:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        if not _valid_natal_aspect_measurement(p1, p2, aspect_type, orb, bodies):
            continue
        keys = (p1, p2)
        relevance = sum(_ASPECT_PLANET_PRIORITY.get(key, 0.0) for key in keys)
        if chart_ruler and chart_ruler in keys:
            relevance += 1.1
        item = dict(raw)
        item.update({"p1_key": p1, "p2_key": p2, "aspect_type": aspect_type, "orb_value": orb, "priority": relevance})
        eligible.append(item)
    eligible.sort(key=lambda item: (-item["priority"], item["orb_value"], item["p1_key"], item["p2_key"]))
    selected = eligible[:10]
    rows: list[list[str]] = []
    for item in selected:
        p1, p2, aspect_type = item["p1_key"], item["p2_key"], item["aspect_type"]
        p1_name = _body_name((bodies.get(p1) or {}).get("name") or p1, system)
        p2_name = _body_name((bodies.get(p2) or {}).get("name") or p2, system)
        contact = f"{p1_name} {aspect_type} {p2_name}"
        themes = f"{theme(p1)} and {theme(p2)}"
        practical_readings = {
            "conjunction": f"Concentrate {themes}; give each function a clear role.",
            "sextile": f"Join {themes} through deliberate choices.",
            "trine": f"Exchange between {themes} can be easier; engage it consciously.",
            "square": f"Tension between {themes} calls for coordination.",
            "opposition": f"Balance {themes} instead of letting one side dominate.",
            "quincunx": f"Adjust how {themes} fit; small revisions may help.",
        }
        interpretation = (
            f"{placement(p1)} {_NATAL_ASPECT_VERBS[aspect_type]} {placement(p2)}: "
            f"{practical_readings[aspect_type]}"
        )
        rows.append([contact, f"{item['orb_value']:.2f}°", interpretation])

    # Build connected groups only from the aspects that are actually shown.
    graph: dict[str, set[str]] = {}
    for item in selected:
        p1, p2 = item["p1_key"], item["p2_key"]
        graph.setdefault(p1, set()).add(p2)
        graph.setdefault(p2, set()).add(p1)
    components: list[set[str]] = []
    unseen = set(graph)
    while unseen:
        seed = unseen.pop()
        component, frontier = {seed}, [seed]
        while frontier:
            current = frontier.pop()
            for neighbor in graph.get(current, set()):
                if neighbor not in component:
                    component.add(neighbor)
                    unseen.discard(neighbor)
                    frontier.append(neighbor)
        if len(component) >= 3:
            components.append(component)
    components.sort(key=lambda comp: (-sum(1 for item in selected if item["p1_key"] in comp and item["p2_key"] in comp), sorted(comp)))

    connected_texts = []
    for component in components[:2]:
        component_aspects = [item for item in selected if item["p1_key"] in component and item["p2_key"] in component]
        names = [_body_name((bodies.get(key) or {}).get("name") or key, system) for key in sorted(component)]
        names_text = _join_names(names)
        kinds = {item["aspect_type"] for item in component_aspects}
        house_numbers = sorted({
            int((bodies.get(key) or {}).get("house"))
            for key in component
            if use_houses and (bodies.get(key) or {}).get("house") is not None
        })
        area_text = _join_names([f"{_ordinal(number)} house" for number in house_numbers[:4]]) if house_numbers else "the planetary themes shown in the table"
        strongest_tension = next((item for item in component_aspects if item["aspect_type"] in _ADJUSTMENT_ASPECTS), None)
        strongest_flow = next((item for item in component_aspects if item["aspect_type"] in _FLOWING_ASPECTS), None)
        if kinds & _FLOWING_ASPECTS and kinds & _ADJUSTMENT_ASPECTS:
            tension_label = f"{_body_name((bodies.get(strongest_tension['p1_key']) or {}).get('name') or strongest_tension['p1_key'], system)} {strongest_tension['aspect_type']} {_body_name((bodies.get(strongest_tension['p2_key']) or {}).get('name') or strongest_tension['p2_key'], system)}"
            flow_label = f"{_body_name((bodies.get(strongest_flow['p1_key']) or {}).get('name') or strongest_flow['p1_key'], system)} {strongest_flow['aspect_type']} {_body_name((bodies.get(strongest_flow['p2_key']) or {}).get('name') or strongest_flow['p2_key'], system)}"
            interaction = f"{tension_label} concentrates the adjustment point; {flow_label} offers a cooperative bridge within the same group."
        elif kinds & _ADJUSTMENT_ASPECTS:
            interaction = "The selected links in this group lean toward tension or adjustment; this describes coordination needs, not an inevitable problem."
        elif kinds & _FLOWING_ASPECTS:
            interaction = "The selected links in this group lean toward easier exchange; supportive symbolism still benefits from deliberate use."
        else:
            interaction = "Conjunctions concentrate these themes, but do not decide how they will be expressed."
        connected_texts.append(f"{names_text} form a connected group across {area_text}. {interaction}")
    if not connected_texts:
        connected_texts.append(
            "The prioritized contacts do not form a selected three-planet aspect group. Read the individual links below as separate influences rather than combining them into a configuration."
        )

    flowing = [item for item in selected if item["aspect_type"] in _FLOWING_ASPECTS]
    adjusting = [item for item in selected if item["aspect_type"] in _ADJUSTMENT_ASPECTS]

    def influence_summary(items: list[dict[str, Any]], empty: str, lead: str) -> str:
        if not items:
            return empty
        themes = []
        labels = []
        for item in items[:2]:
            for key in (item["p1_key"], item["p2_key"]):
                value = theme(key)
                if value not in themes:
                    themes.append(value)
            labels.append(f"{_body_name((bodies.get(item['p1_key']) or {}).get('name') or item['p1_key'], system)} {item['aspect_type']} {_body_name((bodies.get(item['p2_key']) or {}).get('name') or item['p2_key'], system)}")
        return f"{lead} ({_join_names(labels)}) connect { _join_names(themes[:4])}."

    if selected:
        conventions = "Selection favors contacts involving the Sun, Moon, chart ruler and personal planets, then compares orb closeness. An orb measures angular closeness, not importance or certainty."
    else:
        conventions = "No calculated natal aspects were available to interpret."
    if str(header.get("birth_time_precision") or "").casefold() == "approximate" and use_houses:
        conventions += " House references use the supplied approximate time and may change if the actual time differs."
    angle_rows: list[list[str]] = []
    mc_contacts = _placidus_midheaven_contacts(core, system, timed_chart, header)
    if mc_contacts:
        contact = mc_contacts[0]
        angle_rows.append([
            f"{contact['planet']} {contact['aspect_type']} Midheaven (angle)",
            f"{contact['orb']:.2f}\u00b0",
            _placidus_midheaven_contact_text(contact),
        ])
    return {
        "rows": rows,
        "count": len(rows),
        "angle_rows": angle_rows,
        "_selected_aspects": selected,
        "connected": connected_texts,
        "flowing": influence_summary(flowing, "No trine or sextile appears in the prioritized list.", "The more cooperative links"),
        "adjusting": influence_summary(adjusting, "No square, opposition or quincunx appears in the prioritized list.", "The contacts calling for more coordination"),
        "conventions": conventions,
        "table_headers": ["Natal contact", "Orb", "Interpretive thread"],
        "presentation_mode": "western",
    }


_MERCURY_DECISION_STYLES = {
    "Aries": ("direct and quick to reach a position", "pause to check consequences before committing"),
    "Taurus": ("practical and attentive to what is dependable", "compare the immediate choice with what can be sustained"),
    "Gemini": ("curious, comparative and responsive to new information", "write the main options side by side before deciding"),
    "Cancer": ("attuned to context, memory and personal meaning", "separate current evidence from past associations"),
    "Leo": ("clear in framing ideas and expressing conviction", "invite a second viewpoint before closing the question"),
    "Virgo": ("analytical and alert to details that can be improved", "set a stopping point so analysis can lead to action"),
    "Libra": ("inclined to weigh perspectives and seek workable terms", "state your own preference as clearly as others' needs"),
    "Scorpio": ("investigative, focused and interested in what lies beneath the surface", "ask what information is still missing before deciding"),
    "Sagittarius": ("guided by meaning, context and the larger direction", "test the big picture against practical details and timing"),
    "Capricorn": ("structured and attentive to consequences and responsibilities", "define a realistic sequence and who is responsible for each step"),
    "Aquarius": ("independent, conceptual and open to unconventional options", "translate the original idea into one testable next step"),
    "Pisces": ("imaginative and receptive to subtle context", "pair intuition with one concrete fact-check"),
}

def _natal_personality_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Synthesize motivation, emotions, choices and growth from calculated placements."""
    header = header or {}
    system = str(system or "western").casefold()
    use_houses = timed_chart and header.get("time_known", True) is not False and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}

    def get_house(body: dict[str, Any] | None) -> int | None:
        value = body.get("house") if body and use_houses else None
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def placement(name: str) -> str:
        body = bodies.get(_planet_key(name))
        if not body:
            return f"{name}'s calculated placement is unavailable"
        sign = str(body.get("sign") or "an unavailable sign")
        house = get_house(body)
        return f"{name} in {sign}" + (f", { _ordinal(house)} house" if house else "")

    sun, moon, mercury, saturn = (bodies.get(key) for key in ("sun", "moon", "mercury", "saturn"))
    sun_sign = str((sun or {}).get("sign") or "")
    moon_sign = str((moon or {}).get("sign") or "")
    mercury_sign = str((mercury or {}).get("sign") or "")
    saturn_sign = str((saturn or {}).get("sign") or "")
    sun_focus = _SUN_SIGN_FOCUS.get(sun_sign, "a sense of direction shaped by the Sun's sign")
    moon_need = _MOON_NEEDS.get(moon_sign, "emotional steadiness and a sense of what feels supportive")

    motivation = (
        f"{placement('Sun')} centers motivation on {sun_focus}."
        if sun else "The Sun placement needed to describe motivation is unavailable in this chart."
    )
    sun_house = get_house(sun)
    if sun_house:
        motivation += f" This direction may be especially visible through {_HOUSE_THEMES.get(sun_house, 'that area of life')}."

    emotional = (
        f"{placement('Moon')} points to emotional needs for {moon_need}."
        if moon else "The Moon placement needed to describe emotional patterns is unavailable in this chart."
    )
    moon_house = get_house(moon)
    if moon_house:
        emotional += f" Those needs may be more noticeable in matters of {_HOUSE_THEMES.get(moon_house, 'that area of life')}."
    if system != "vedic" and moon:
        moon_links = []
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if "moon" not in {p1, p2}:
                continue
            other = p2 if p1 == "moon" else p1
            if other not in {"sun", "mercury", "venus", "mars", "jupiter", "saturn"}:
                continue
            aspect_type = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if aspect_type == "inconjunct":
                aspect_type = "quincunx"
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if aspect_type in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                if not _valid_natal_aspect_measurement("moon", other, aspect_type, orb, bodies):
                    continue
                moon_links.append((orb, other, aspect_type))
        if moon_links:
            orb, other, aspect_type = min(moon_links, key=lambda item: (item[0], item[1]))
            other_function = _PLANET_THEMES.get(other, "another planetary function")
            emotional_effect = {
                "conjunction": f"brings {other_function} close to emotional needs",
                "sextile": f"offers a cooperative link between emotional needs and {other_function}",
                "trine": f"can make exchange between emotional needs and {other_function} easier",
                "square": f"can put {other_function} in tension with emotional needs",
                "opposition": f"asks for balance between emotional needs and {other_function}",
                "quincunx": f"asks for adjustment between emotional needs and {other_function}",
            }[aspect_type]
            other_name = _body_name((bodies.get(other) or {}).get("name") or other, system)
            emotional += f" The closest measured link is Moon {aspect_type} {other_name}; it {emotional_effect}."

    decision_style, decision_action = _MERCURY_DECISION_STYLES.get(
        mercury_sign, ("a thinking style shaped by Mercury's sign", "check the available facts and define a clear next step"),
    )
    decisions = (
        f"{placement('Mercury')} describes a decision style that is {decision_style}. A useful check is to {decision_action}."
        if mercury else "Mercury's placement is unavailable, so a sign-based decision style is not inferred."
    )
    mercury_house = get_house(mercury)
    if mercury_house and mercury:
        decisions += f" This style may be especially engaged in {_HOUSE_THEMES.get(mercury_house, 'that area of life')}."
    if system != "vedic" and mercury:
        mercury_links = []
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if "mercury" not in {p1, p2}:
                continue
            other = p2 if p1 == "mercury" else p1
            if other not in {"mars", "saturn", "jupiter", "moon", "sun"}:
                continue
            aspect_type = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if aspect_type == "inconjunct":
                aspect_type = "quincunx"
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if aspect_type not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            if not _valid_natal_aspect_measurement("mercury", other, aspect_type, orb, bodies):
                continue
            mercury_links.append((orb, other, aspect_type))
        if mercury_links:
            orb, other, aspect_type = min(mercury_links, key=lambda item: (item[0], item[1]))
            other_function = _PLANET_THEMES.get(other, "another planetary function")
            aspect_effect = {
                "conjunction": f"blends reasoning with {other_function}",
                "sextile": f"offers a cooperative link between reasoning and {other_function}",
                "trine": f"can make exchange between reasoning and {other_function} easier",
                "square": f"can bring reasoning into tension with {other_function}",
                "opposition": f"asks for balance between reasoning and {other_function}",
                "quincunx": f"calls for adjustment between reasoning and {other_function}",
            }[aspect_type]
            other_name = _body_name((bodies.get(other) or {}).get("name") or other, system)
            decisions += f" Its closest measured link is a {aspect_type} to {other_name}; it {aspect_effect}."

    central_personal = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    tension_candidates = []
    if system != "vedic":
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            aspect_type = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if aspect_type == "inconjunct":
                aspect_type = "quincunx"
            if p1 not in central_personal or p2 not in central_personal or aspect_type not in _ADJUSTMENT_ASPECTS:
                continue
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not _valid_natal_aspect_measurement(p1, p2, aspect_type, orb, bodies):
                continue
            tension_candidates.append((orb, p1, p2, aspect_type))
    if tension_candidates:
        orb, p1, p2, aspect_type = min(tension_candidates, key=lambda item: (item[0], item[1], item[2]))
        name1 = _body_name((bodies.get(p1) or {}).get("name") or p1, system)
        name2 = _body_name((bodies.get(p2) or {}).get("name") or p2, system)
        function1 = _PLANET_THEMES.get(p1, "one personal priority")
        function2 = _PLANET_THEMES.get(p2, "another personal priority")
        behavior = {
            "square": "can make these priorities compete for attention",
            "opposition": "can make it difficult to honor both priorities at once",
            "quincunx": "can reveal needs that take adjustment to reconcile",
        }[aspect_type]
        contradiction = (
            f"The clearest calculated tension among the personal planets is {name1} {aspect_type} {name2} "
            f"({placement(name1)} and {placement(name2)}). It links {function1} with {function2} and {behavior}. "
            "Naming both needs before acting can help prevent one from automatically overriding the other."
        )
    elif system == "vedic" and sun and moon:
        contradiction = (
            f"The solar and lunar placements foreground different priorities: {sun_focus} and a need for {moon_need}. "
            "This is a contrast between calculated sign themes, not a calculated aspect or a claim that the placements must conflict."
        )
    else:
        contradiction = (
            "No square, opposition or quincunx among the seven classical planets was selected for this synthesis. "
            "The Sun, Moon and Mercury still describe different motivations, emotional needs and ways of deciding; those differences need not be conflicts."
        )

    if saturn:
        growth = f"{placement('Saturn')} brings growth themes of responsibility, patience and sustainable boundaries."
        saturn_house = get_house(saturn)
        if saturn_house:
            growth += f" In {_HOUSE_THEMES.get(saturn_house, 'that area of life')}, steady effort and clear limits can turn pressure into a skill that develops over time."
        else:
            growth += " A practical growth step is to set a realistic limit, then build consistency within it."
    else:
        growth = "Saturn's placement is unavailable, so a Saturn-based growth theme is not inferred. Use the chart's stated Sun, Moon and Mercury themes as reflection prompts instead."

    integrated = (
        f"The Sun's emphasis on {sun_focus} and the Moon's need for {moon_need} describe two priorities to keep in view; "
        "they need not conflict. Mercury adds a way to weigh choices: "
        f"{decision_style}. These are symbolic tendencies to reflect on, not fixed traits or a diagnosis."
    )
    if str(header.get("birth_time_precision") or "").casefold() == "approximate" and use_houses:
        integrated += " House-based details use the supplied approximate time and may change if the actual time differs."
    if not use_houses:
        integrated += " House-based details are omitted because the birth time is not treated as reliable."
    return {
        "motivation": motivation,
        "emotional": emotional,
        "decisions": decisions,
        "contradiction": contradiction,
        "growth": growth,
        "integration": integrated,
    }


def _natal_relationship_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Synthesize partnership themes from the 7th-house lord and relationship planets."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    signs = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces")

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not body or not use_houses:
            return None
        try:
            return int(body.get("house")) if body.get("house") is not None else None
        except (TypeError, ValueError):
            return None

    def body_placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()}'s calculated placement is unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        house = body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(house)} house" if house else "")

    def house_topic(body: dict[str, Any] | None) -> str | None:
        house = body_house(body)
        return _HOUSE_THEMES.get(house) if house else None

    # The 7th-house sign comes from its calculated cusp. When the cusp row is
    # missing, derive the opposite sign from the Ascendant only if birth time is usable.
    seventh_sign = None
    if use_houses:
        seventh_cusp = next(
            (
                item.get("cusp_lon") for item in core.get("houses") or []
                if str(item.get("num") or "").strip() in {"7", "7.0"} and item.get("cusp_lon") is not None
            ),
            None,
        )
        if seventh_cusp is not None:
            seventh_sign = sign_name_from_lon(float(seventh_cusp))
        else:
            asc = (core.get("angles") or {}).get("ascendant")
            if asc is not None:
                asc_sign = sign_name_from_lon(float(asc))
                seventh_sign = signs[(signs.index(asc_sign) + 6) % 12]

    ruler_name = _TRADITIONAL_RULERS.get(seventh_sign or "")
    ruler_key = _planet_key(ruler_name)
    ruler = bodies.get(ruler_key) if ruler_key else None
    ruler_label = "sign lord" if system == "vedic" else "traditional ruler"
    if not use_houses:
        axis = (
            "The birth time is not treated as reliable, so the 7th-house sign and its ruler are omitted. "
            "The Venus, Moon and Mars themes below use calculated planetary signs and do not depend on houses."
        )
    elif not seventh_sign:
        axis = (
            "The 7th-house cusp and Ascendant were not available in the calculated chart, so a partnership ruler cannot be identified. "
            "The Venus, Moon and Mars themes below remain available from their calculated placements."
        )
    elif not ruler:
        axis = f"The 7th house begins in {seventh_sign}, whose {ruler_label} is {ruler_name}, but that planet's placement is unavailable."
    else:
        system_name = str((core.get("meta") or {}).get("house_system") or header.get("house_system") or "").casefold().replace("-", "_")
        if system_name == "whole_sign":
            axis_start = f"In this Whole Sign chart, {seventh_sign} is the sign of the 7th house"
        else:
            axis_start = f"The 7th-house cusp is in {seventh_sign}"
        ruler_sign = str(ruler.get("sign") or "an unavailable sign")
        ruler_house = body_house(ruler)
        axis = (
            f"{axis_start}, so {ruler_name} is its {ruler_label}. {body_placement(ruler_key)} "
            f"connects partnership themes with {_HOUSE_THEMES.get(ruler_house, 'the life area shown by its sign and planetary role') if ruler_house else _SIGN_THEMES.get(ruler_sign, 'its sign themes')}. "
            "This links relationship agreements with the priorities shown by the ruler's placement."
        )

    venus = bodies.get("venus")
    if venus:
        venus_sign = str(venus.get("sign") or "")
        venus_style = _RELATIONSHIP_SIGN_THEMES.get(venus_sign, "the qualities associated with this sign")
        venus_topic = house_topic(venus)
        venus_text = (
            f"{body_placement('venus')} describes attraction, values and reciprocity through {venus_style}."
        )
        if venus_topic:
            venus_text += f" In {_ordinal(body_house(venus))} house matters, this can connect affection with {venus_topic}."
    else:
        venus_style = "the available values and reciprocity themes"
        venus_text = "Venus's placement is unavailable, so a sign-based reading of affection and reciprocity is not inferred."

    moon = bodies.get("moon")
    moon_sign = str((moon or {}).get("sign") or "")
    moon_need = _MOON_NEEDS.get(moon_sign, "emotional steadiness and a sense of what feels supportive")
    moon_topic = house_topic(moon)
    moon_text = (
        f"{body_placement('moon')} points to emotional needs for {moon_need}."
        if moon else "The Moon's placement is unavailable, so emotional needs are not inferred from a sign."
    )
    if moon_topic:
        moon_text += f" These needs may be especially noticeable in {moon_topic}."

    mars = bodies.get("mars")
    mars_sign = str((mars or {}).get("sign") or "")
    mars_style = _MARS_RELATIONSHIP_STYLES.get(mars_sign, "the way initiative is expressed through its sign")
    mars_topic = house_topic(mars)
    mars_text = (
        f"{body_placement('mars')} describes how desire, initiative and disagreement may be expressed through {mars_style}."
        if mars else "Mars's placement is unavailable, so a sign-based reading of initiative and disagreement is not inferred."
    )
    if mars_topic:
        mars_text += f" The {_ordinal(body_house(mars))} house places this expression in matters of {mars_topic}."
    moon_mars = moon_text + " " + mars_text

    relationship_keys = {key for key in ("venus", "moon", "mars", ruler_key) if key}
    contact_text = ""
    if system != "vedic":
        western_planet_keys = {_planet_key(name) for name in _WESTERN_TEN_PLANETS}
        candidates = []
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if p1 == p2 or p1 not in western_planet_keys or p2 not in western_planet_keys or not ({p1, p2} & relationship_keys):
                continue
            if p1 not in bodies or p2 not in bodies:
                continue
            aspect_type = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if aspect_type == "inconjunct":
                aspect_type = "quincunx"
            if aspect_type not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not _valid_natal_aspect_measurement(p1, p2, aspect_type, orb, bodies):
                continue
            both_focus = int(p1 in relationship_keys and p2 in relationship_keys)
            candidates.append((-both_focus, orb, p1, p2, aspect_type))
        if candidates:
            themes = {
                "sun": "identity and self-direction", "moon": "emotional security", "mercury": "communication",
                "venus": "affection and reciprocity", "mars": "desire and initiative", "jupiter": "growth and expectations",
                "saturn": "commitment and boundaries", "uranus": "independence", "neptune": "ideals", "pluto": "intensity and change",
            }
            def describe_relationship_contact(item: tuple[int, float, str, str, str]) -> str:
                _, orb_value, left_key, right_key, kind = item
                left_name = _body_name(bodies[left_key].get("name") or left_key, system)
                right_name = _body_name(bodies[right_key].get("name") or right_key, system)
                effect = {
                    "conjunction": "the two themes may be experienced together, so it helps to distinguish their roles",
                    "sextile": "deliberate choices can help the two themes work together",
                    "trine": "the two themes may reinforce one another with relative ease",
                    "square": "the competing priorities may call for direct coordination",
                    "opposition": "both sides need acknowledgment and balance",
                    "quincunx": "small adjustments may help the needs work together",
                }[kind]
                return (
                    f"{left_name} {kind} {right_name} (orb {orb_value:.2f} degrees) connects "
                    f"{themes.get(left_key, 'one relationship theme')} with {themes.get(right_key, 'another chart theme')}; {effect}."
                )

            cooperative = [item for item in candidates if item[4] in {"trine", "sextile"}]
            qualifying = [item for item in candidates if item[4] in {"square", "opposition", "quincunx"}]
            conjunctions = [item for item in candidates if item[4] == "conjunction"]
            selected_contacts = []
            if cooperative:
                selected_contacts.append(("The clearest cooperative calculated link is ", min(cooperative)))
            if qualifying:
                selected_contacts.append(("A separate calculated contact to handle with care is ", min(qualifying)))
            if not selected_contacts and conjunctions:
                selected_contacts.append(("The closest calculated relationship contact is ", min(conjunctions)))
            if selected_contacts:
                contact_text = " " + " ".join(prefix + describe_relationship_contact(item) for prefix, item in selected_contacts)
    elif any(bodies.get(key) and bodies[key].get("sign") in signs for key in relationship_keys):
        # Jyotisha relationship evidence is kept sign-based here; Western angular
        # aspect labels from the shared natal table are intentionally not reused.
        sign_index = {sign: index for index, sign in enumerate(signs)}
        drishti_offsets = {
            "mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10},
        }
        vedic_links = []
        target_keys = {"venus", "moon", "mars", ruler_key} - {""}
        for source_key, source_body in bodies.items():
            if source_key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}:
                continue
            source_sign = source_body.get("sign")
            if source_sign not in sign_index:
                continue
            offsets = drishti_offsets.get(source_key, {7})
            for target_key in target_keys:
                target_body = bodies.get(target_key)
                if not target_body or target_key == source_key or target_body.get("sign") not in sign_index:
                    continue
                count = ((sign_index[target_body["sign"]] - sign_index[source_sign]) % 12) + 1
                if count in offsets:
                    priority = int(source_key == ruler_key) + int(source_key in {"venus", "moon", "mars"})
                    vedic_links.append((-priority, source_key, target_key, count))
        if vedic_links:
            _, source_key, target_key, count = sorted(vedic_links)[0]
            source_name = _body_name(bodies[source_key].get("name") or source_key, system)
            target_name = _body_name(bodies[target_key].get("name") or target_key, system)
            ordinal_count = _ordinal(count)
            contact_text = (
                f" A relevant Vedic connection is {source_name}'s {ordinal_count}-sign graha drishti to "
                f"{target_name}'s sign, linking {_PLANET_THEMES.get(source_key, 'one relationship theme')} "
                f"with {_PLANET_THEMES.get(target_key, 'another relationship theme')}. This is a sign-based relationship, not a degree-exact aspect."
            )
        else:
            same_sign_pairs = []
            target_keys_ordered = [key for key in (ruler_key, "venus", "moon", "mars") if key and bodies.get(key)]
            for index, left in enumerate(target_keys_ordered):
                for right in target_keys_ordered[index + 1:]:
                    if bodies[left].get("sign") and bodies[left].get("sign") == bodies[right].get("sign"):
                        same_sign_pairs.append((left, right, str(bodies[left]["sign"])))
            if same_sign_pairs:
                left, right, shared_sign = same_sign_pairs[0]
                contact_text = (
                    f" {left.title()} and {right.title()} share {shared_sign}, a sign association that brings their themes together; "
                    "it does not by itself mean a close degree conjunction."
                )

    venus_sign_theme = _RELATIONSHIP_SIGN_THEMES.get(str((venus or {}).get("sign") or ""), "the values and reciprocity shown by Venus")
    mars_sign_theme = _MARS_RELATIONSHIP_STYLES.get(mars_sign, "the way initiative is expressed")
    integration = (
        f"Venus points toward {venus_sign_theme}; the Moon describes a need for {moon_need}; and Mars shows a style of "
        f"{mars_sign_theme}. Together, these factors invite an honest balance between what feels mutual, what helps each person feel secure, "
        "and how each person acts when needs differ."
        + contact_text
    )
    strengths = (
        f"Make room for {venus_sign_theme}, name the Moon's need for {moon_need}, and express Mars's way of acting as a clear request. "
        "This keeps reciprocity, security and disagreement in the conversation rather than relying on assumptions."
    )
    questions = (
        "What does reciprocity look like in everyday actions? What helps each person feel secure without giving up needed independence? "
        "When disagreement arises, what would a fair repair look like?"
    )
    if str(header.get("birth_time_precision") or "").casefold() == "approximate" and use_houses:
        axis += " House-based details use the supplied approximate time and may change if the actual time differs."
    note = "Read these as prompts about closeness, security and autonomy, not as a clinical attachment-style assessment, compatibility rating, or prediction of an outcome."
    if not use_houses:
        note += " House-dependent conclusions are omitted because the birth time is not treated as reliable."
    return {
        "axis": axis,
        "venus": venus_text,
        "moon_mars": moon_mars,
        "integration": integration,
        "strengths": strengths,
        "questions": questions,
        "note": note,
    }


def _natal_western_dignity(analysis: dict[str, Any] | None, planet_key: str) -> str:
    """Return a planet's already-calculated Western sign dignity, if present."""
    target = _planet_key(planet_key)
    for item in (analysis or {}).get("dignities") or []:
        if isinstance(item, dict) and _planet_key(item.get("planet")) == target:
            return str(item.get("dignity") or "").casefold()
    return ""


def _natal_career_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None, analysis: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Build a career interpretation from calculated angles, houses, rulers and links."""
    from .constants import sign_name_from_lon

    header = header or {}
    analysis = analysis or {}
    system = str(system or "western").casefold()
    use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    core_meta = core.get("meta") or {}
    house_system = str(core_meta.get("house_system") or header.get("house_system") or "").casefold().replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    angles = core.get("angles") or {}
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    signs = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces")

    def cusp(number: int) -> float | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                house_number = int(item.get("num") or item.get("house") or 0)
            except (TypeError, ValueError):
                continue
            if house_number == number and item.get("cusp_lon") is not None:
                try:
                    return float(item["cusp_lon"]) % 360.0
                except (TypeError, ValueError, OverflowError):
                    return None
        return None

    asc_longitude = angles.get("ascendant") if use_houses else None
    asc_sign = sign_name_from_lon(float(asc_longitude)) if asc_longitude is not None else None
    tenth_cusp = cusp(10)
    if tenth_cusp is not None:
        tenth_sign = sign_name_from_lon(tenth_cusp)
    elif use_houses and house_system == "whole_sign" and asc_sign:
        tenth_sign = signs[(signs.index(asc_sign) + 9) % 12]
    else:
        tenth_sign = None
    tenth_ruler = _TRADITIONAL_RULERS.get(tenth_sign or "")
    tenth_ruler_key = _planet_key(tenth_ruler)
    ruler_body = bodies.get(tenth_ruler_key) if tenth_ruler_key else None

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not body or not use_houses:
            return None
        try:
            value = body.get("house")
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()}'s calculated placement is unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        number = body_house(body)
        house_label = (
            f" ({_ordinal(number)} house)"
            if number and house_system == "placidus" else
            f", {_ordinal(number)} house" if number else ""
        )
        return f"{name} in {sign}{house_label}"

    def sign_theme(sign: str | None) -> str:
        return _CAREER_SIGN_THEMES.get(str(sign or ""), "the qualities associated with this sign")

    def house_theme(number: int | None) -> str | None:
        return _HOUSE_THEMES.get(number) if number else None

    mc_longitude = angles.get("mc") if use_houses else None
    mc_sign = sign_name_from_lon(float(mc_longitude)) if mc_longitude is not None else None
    mc_house = None
    if mc_longitude is not None and use_houses:
        if house_system == "whole_sign" and asc_sign:
            mc_house = ((signs.index(mc_sign) - signs.index(asc_sign)) % 12) + 1
        else:
            for number in range(1, 13):
                start = cusp(number)
                end = cusp(1 if number == 12 else number + 1)
                if start is None or end is None:
                    continue
                arc = (float(mc_longitude) - start) % 360.0
                width = (end - start) % 360.0
                if arc < width or abs(arc) < 1e-8:
                    mc_house = number
                    break

    tenth_house_start = (
        f"The 10th Whole Sign house is in {tenth_sign}"
        if house_system == "whole_sign" and tenth_sign else
        f"The 10th-house cusp is in {tenth_sign}"
    )
    if not use_houses:
        axis = (
            "The birth time is not treated as reliable, so the Midheaven, 10th-house sign and career-house ruler are omitted. "
            "A 10th-house career interpretation would depend on those time-sensitive factors."
        )
        tenth_house = "The 10th house and its ruler cannot be assessed without a reliable birth time."
    elif not tenth_sign or not tenth_ruler:
        axis = "The calculated chart does not provide a usable 10th-house cusp, so its sign and traditional ruler cannot be identified."
        tenth_house = axis
    elif not ruler_body:
        ruler_label = "lord" if system == "vedic" else "traditional ruler"
        axis = f"{tenth_house_start}, with {tenth_ruler} as its {ruler_label}, but the ruler's placement is unavailable."
        tenth_house = axis
    else:
        axis = (
            "The Midheaven describes public direction; the 10th house and its ruler show career responsibilities "
            "and where those themes connect elsewhere in the chart."
        )
        ruler_sign = str(ruler_body.get("sign") or "an unavailable sign")
        ruler_house = body_house(ruler_body)
        house_link = house_theme(ruler_house)
        ruler_label = "lord" if system == "vedic" else "traditional ruler"
        ruler_position = placement(tenth_ruler_key)
        if ruler_house == 10:
            ruler_interpretation = (
                f"{ruler_position} brings {sign_theme(ruler_sign)} directly into public contribution and responsibility."
            )
        elif ruler_house and house_link:
            ruler_interpretation = (
                f"{ruler_position} links {sign_theme(ruler_sign)} with {house_link}."
            )
        else:
            ruler_interpretation = (
                f"{ruler_position} brings {sign_theme(ruler_sign)} to career responsibilities; "
                "its house connection is unavailable."
            )
        tenth_house = f"{tenth_house_start}, with {tenth_ruler} as its {ruler_label}. {ruler_interpretation}"

    if (
        _is_western_placidus(core, system, header)
        and ruler_body
        and _natal_western_dignity(analysis, tenth_ruler_key) == "domicile"
    ):
        tenth_house += (
            f" {_body_name(ruler_body.get('name') or tenth_ruler, system)}, the 10th-house ruler, "
            f"is in its own sign {ruler_body.get('sign')}; this is a traditional dignity of the ruler, "
            "not a prediction of career success."
        )

    if mc_sign:
        degree = float(mc_longitude) % 30.0
        if system == "vedic":
            mc_text = (
                f"The calculated Midheaven is in {mc_sign} at {degree:.1f} degrees"
                + (f" and falls in the {_ordinal(mc_house)} house" if mc_house else "")
                + ". In this Vedic reading, the 10th-house sign and lord remain the primary career references; the MC is separate angle context."
            )
        elif house_system == "placidus":
            mc_text = f"The Midheaven is in {mc_sign} at {degree:.1f} degrees. In Placidus, it also marks the 10th-house cusp, so its sign matches the 10th-house cusp sign."
        elif house_system == "whole_sign":
            mc_text = (
                f"The Midheaven is in {mc_sign} at {degree:.1f} degrees"
                + (f" in the {_ordinal(mc_house)} Whole Sign house" if mc_house else "")
                + ". It is an angle distinct from the Whole Sign 10th-house sign and ruler."
            )
        else:
            mc_text = (
                f"The Midheaven is in {mc_sign} at {degree:.1f} degrees"
                + (f" in the {_ordinal(mc_house)} house" if mc_house else "")
                + f". It is an angle read separately from the selected {house_system.replace('_', ' ')} house divisions."
            )
        if mc_sign and mc_sign != tenth_sign:
            mc_text += f" Its sign brings {sign_theme(mc_sign)} to public direction."
    else:
        mc_text = "The Midheaven is omitted because a reliable birth time or calculated angle was not available."

    allowed = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    if system != "vedic":
        allowed |= {"uranus", "neptune", "pluto"}
    else:
        # Rahu/Ketu are Jyotish factors; modern outer planets and Chiron stay
        # outside the core Vedic career-house interpretation.
        allowed |= {"truenode", "meannode", "northnode", "southnode", "rahu", "ketu"}
    tenth_occupants = [
        key for key, body in bodies.items()
        if use_houses and body_house(body) == 10 and key in allowed
    ]
    if tenth_occupants:
        occupant_names = [_body_name(bodies[key].get("name") or key, system) for key in tenth_occupants]
        occupant_themes = [_CAREER_PLANET_THEMES.get(key, "its planetary themes") for key in tenth_occupants]
        if len(occupant_names) == 1:
            occupants_text = (
                f"{occupant_names[0]} occupies the 10th house, emphasizing {occupant_themes[0]} in public work. "
                "This is symbolic context, not evidence of a qualification or level of authority."
            )
        else:
            occupants_text = (
                f"{_join_names(occupant_names)} occupy the 10th house, linking public contribution with "
                + ", ".join(occupant_themes)
                + ". Together, these themes bring initiative, accountability and complex responsibilities into focus; they do not establish qualifications or seniority."
            )
    elif use_houses:
        occupants_text = "No listed planet occupies the 10th house; its sign and ruler still provide the main career-house interpretation."
    else:
        sign_only = []
        for key in ("sun", "saturn", "mars", "jupiter"):
            body = bodies.get(key)
            if body and body.get("sign"):
                sign_only.append(f"{_body_name(body.get('name') or key, system)} in {body['sign']}")
        occupants_text = (
            "Without a reliable time, house placements are withheld. Sign-only work themes remain: "
            + ", ".join(sign_only)
            + ". These do not replace an MC or 10th-house assessment."
            if sign_only else
            "Without a reliable time, house placements are withheld and no 10th-house occupancy is inferred."
        )

    strength_contact = ""
    challenge_contact = ""
    if system != "vedic" and tenth_ruler_key:
        focus = set(tenth_occupants) | {tenth_ruler_key}
        eligible = []
        for item in core.get("aspects") or []:
            p1 = _planet_key(item.get("p1") or item.get("planet1") or item.get("body1"))
            p2 = _planet_key(item.get("p2") or item.get("planet2") or item.get("body2"))
            if p1 == p2 or not ({p1, p2} & focus) or p1 not in bodies or p2 not in bodies:
                continue
            kind = str(item.get("type") or item.get("aspect") or "").casefold().replace("_", " ")
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            try:
                orb = float(item.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
                continue
            eligible.append((int(not (p1 in focus and p2 in focus)), orb, p1, p2, kind))

        def contact_sentence(record: tuple[int, float, str, str, str]) -> str:
            _, orb, p1, p2, kind = record
            name1 = _body_name(bodies[p1].get("name") or p1, system)
            name2 = _body_name(bodies[p2].get("name") or p2, system)
            def placement_hint(key: str) -> str:
                body = bodies[key]
                sign = str(body.get("sign") or "")
                number = body_house(body)
                parts = [f"in {sign}" if sign else ""]
                if number:
                    parts.append(f"{_ordinal(number)} house")
                return " " + ", ".join(part for part in parts if part) if any(parts) else ""

            theme1 = _CAREER_PLANET_THEMES.get(p1, "a related planetary theme")
            theme2 = _CAREER_PLANET_THEMES.get(p2, "another planetary theme")
            meanings = {
                "conjunction": "The contact brings these themes together, so it helps to distinguish their roles.",
                "sextile": "The contact may help these themes cooperate when used deliberately.",
                "trine": "The contact may make it easier to draw on both themes.",
                "square": "The contact can create competing demands that call for clear priorities.",
                "opposition": "The contact can highlight a need to balance the two themes.",
                "quincunx": "The contact may call for adjustments between needs that do not immediately fit.",
            }
            if kind in {"square", "opposition", "quincunx"} and {p1, p2} & {"northnode", "truenode", "meannode"}:
                meanings[kind] = "This may call for balancing established responsibilities with a direction that is still developing."
            elif kind in {"square", "opposition", "quincunx"} and "southnode" in {p1, p2}:
                meanings[kind] = "This invites a look at how familiar approaches can support current responsibilities without limiting change."
            return (
                f"{name1}{placement_hint(p1)} {kind} {name2}{placement_hint(p2)} "
                f"(orb {orb:.2f} degrees). It links {theme1} with {theme2}. {meanings[kind]}"
            )

        flowing = [item for item in eligible if item[4] in {"trine", "sextile"}]
        tensions = [item for item in eligible if item[4] in {"square", "opposition", "quincunx"}]
        if flowing:
            strength_contact = " One cooperative natal aspect is " + contact_sentence(min(flowing))
        if tensions:
            challenge_contact = " One natal factor to manage is " + contact_sentence(min(tensions))
        if not challenge_contact:
            challenge_contact = (
                "No square, opposition or quincunx to the 10th-house ruler or its occupants appears in the supplied aspect list. "
                "That leaves no specific aspect-based friction to single out; it does not imply a friction-free career path."
            )
    elif system == "vedic" and use_houses and tenth_sign:
        sign_index = {sign: index for index, sign in enumerate(signs)}
        offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        links = []
        target_signs = {tenth_sign}
        if ruler_body and ruler_body.get("sign"):
            target_signs.add(str(ruler_body["sign"]))
        drishti_sources = allowed if system != "vedic" else {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
        for key in drishti_sources:
            source = bodies.get(key)
            source_sign = str((source or {}).get("sign") or "")
            if not source or source_sign not in sign_index:
                continue
            for target_sign in target_signs:
                count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
                if count in offsets.get(key, {7}):
                    links.append((int(key != tenth_ruler_key), key, target_sign, count))
        if links:
            _, key, target_sign, count = sorted(links)[0]
            name = _body_name(bodies[key].get("name") or key, system)
            target_label = (
                "the 10th-house sign" if target_sign == tenth_sign else
                f"the sign occupied by {tenth_ruler}, the 10th-house lord"
            )
            strength_contact = (
                f" A Vedic sign-based relationship is {name}'s {_ordinal(count)}-sign graha drishti to {target_label}, "
                f"connecting {_CAREER_PLANET_THEMES.get(key, 'its planetary theme')} with the 10th-house pattern. "
                "This is sign-based, not a degree-exact aspect, and is not automatically supportive or difficult."
            )
            challenge_contact = "This graha-drishti is a relationship between chart factors, not an automatic benefit or obstacle. Assess its practical meaning alongside the planets' condition and the real responsibilities of a role."
        else:
            challenge_contact = "No direct Parashari graha drishti to the 10th-house sign or its ruler was identified among the supplied classical planetary signs. This is a neutral observation, not an obstacle verdict."
    else:
        challenge_contact = "A specific aspect-based qualification is unavailable without a reliable 10th-house ruler and its calculated contacts."

    if tenth_sign and tenth_ruler:
        strengths = occupants_text + strength_contact
    else:
        strengths = occupants_text + strength_contact

    sixth_cusp = cusp(6)
    sixth_sign = sign_name_from_lon(sixth_cusp) if sixth_cusp is not None else None
    if not sixth_sign and use_houses and house_system == "whole_sign" and asc_sign:
        sixth_sign = signs[(signs.index(asc_sign) + 5) % 12]
    sixth_ruler = _TRADITIONAL_RULERS.get(sixth_sign or "")
    sixth_body = bodies.get(_planet_key(sixth_ruler)) if sixth_ruler else None
    if sixth_sign and sixth_ruler and sixth_body:
        sixth_house = body_house(sixth_body)
        work_environment = (
            f"The 6th house of routines and service begins in {sixth_sign}; its ruler is {placement(_planet_key(sixth_ruler))}. "
        )
        if sixth_house:
            work_environment += f"This links daily work with {house_theme(sixth_house)}."
        else:
            work_environment += f"Its sign, {sixth_body.get('sign') or 'not listed'}, adds {sign_theme(str(sixth_body.get('sign') or ''))} to the work-routine picture."
        if sixth_ruler == tenth_ruler:
            work_environment += " The same planet rules both the 6th and 10th houses, directly joining daily routines with public responsibilities."
    elif not use_houses:
        work_environment = "The 6th-house ruler and time-sensitive work conditions are omitted because the birth time is not treated as reliable."
    else:
        work_environment = "The 6th-house sign or its ruler is unavailable, so specific daily-work conditions cannot be summarized."

    if tenth_sign and tenth_ruler:
        work_topic = house_theme(body_house(sixth_body)) or "the routines you can sustain"
        career_filter = (
            f"When weighing a role, ask whether its daily conditions support the contribution you want to make. "
            f"Does the work let you use {sign_theme(str((ruler_body or {}).get('sign') or tenth_sign))}, "
            f"and does its day-to-day setting fit {work_topic}?"
        )
    else:
        career_filter = "Compare actual authority, responsibilities, working conditions and time demands with your skills and priorities; this chart cannot supply the missing house-based career details."

    time_note = ""
    if str(header.get("birth_time_precision") or "").casefold() == "approximate" and use_houses:
        time_note = "House-based details use the supplied approximate birth time and may change if the actual time differs."
    symbolic_note = "These are symbolic career themes, not proof of ability, a job title, professional status or an outcome."
    placidus_ruler_condition_note = ""
    if (
        _is_western_placidus(core, system, header)
        and ruler_body
        and _natal_western_dignity(analysis, tenth_ruler_key) == "domicile"
    ):
        placidus_ruler_condition_note = (
            f"{_body_name(ruler_body.get('name') or tenth_ruler, system)}, the 10th-house ruler, is in its own sign "
            f"{ruler_body.get('sign')}; this traditional dignity describes the ruler's sign condition, not a career outcome."
        )
    return {
        "axis": axis,
        "midheaven": mc_text,
        "tenth_house": tenth_house,
        "placidus_ruler_condition_note": placidus_ruler_condition_note,
        "strengths": strengths,
        "work_environment": work_environment,
        "challenges": challenge_contact,
        "filter": career_filter,
        "note": " ".join(part for part in (time_note, symbolic_note) if part),
    }


def _natal_financial_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret personal resources, shared obligations and long-term gains from houses 2, 8 and 11."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    signs = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces")
    meta = core.get("meta") or {}
    house_system = str(meta.get("house_system") or header.get("house_system") or "").casefold().replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    angles = core.get("angles") or {}
    asc = angles.get("ascendant") if use_houses else None
    asc_sign = sign_name_from_lon(float(asc)) if asc is not None else None

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not body or not use_houses:
            return None
        try:
            return int(body.get("house")) if body.get("house") is not None else None
        except (TypeError, ValueError):
            return None

    def house_sign(number: int) -> str | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                if int(item.get("num") or item.get("house") or 0) == number and item.get("cusp_lon") is not None:
                    return sign_name_from_lon(float(item["cusp_lon"]))
            except (TypeError, ValueError, OverflowError):
                continue
        if house_system == "whole_sign" and asc_sign:
            return signs[(signs.index(asc_sign) + number - 1) % 12]
        return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()}'s calculated placement is unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        number = body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(number)} house" if number else "")

    house_data: dict[int, dict[str, Any]] = {}
    focus_keys: set[str] = set()
    ruler_to_houses: dict[str, list[int]] = {}
    occupant_keys = set(_RESOURCE_PLANET_THEMES)
    if system == "vedic":
        occupant_keys -= {"uranus", "neptune", "pluto", "chiron"}
    for number in (2, 8, 11):
        sign = house_sign(number)
        ruler_name = _TRADITIONAL_RULERS.get(sign or "")
        ruler_key = _planet_key(ruler_name)
        ruler = bodies.get(ruler_key) if ruler_key else None
        occupants = [
            (key, body) for key, body in bodies.items()
            if body_house(body) == number and key in occupant_keys
        ]
        if ruler_key:
            ruler_to_houses.setdefault(ruler_key, []).append(number)
            focus_keys.add(ruler_key)
        focus_keys.update(key for key, _ in occupants)
        house_data[number] = {
            "sign": sign, "ruler": ruler_name, "ruler_key": ruler_key,
            "ruler_body": ruler, "occupants": occupants,
        }

    def describe_house(number: int) -> str:
        topic = _RESOURCE_HOUSE_TOPICS[number]
        data = house_data[number]
        sign = data["sign"]
        if not sign:
            return f"The {number}{'nd' if number == 2 else 'th'} house of {topic} is omitted because its sign is unavailable."
        ruler_name = data["ruler"]
        ruler_key = data["ruler_key"]
        ruler_body = data["ruler_body"]
        sign_style = _RESOURCE_SIGN_THEMES.get(sign, "the values associated with this sign")
        ruler_label = "lord" if system == "vedic" else "traditional ruler"
        text = f"The {number}{'nd' if number == 2 else 'th'} house in {sign} covers {topic}. Its sign frames resource choices through {sign_style}."
        if ruler_name and ruler_body:
            text += f" Its {ruler_label} is {placement(ruler_key)}."
            ruler_house = body_house(ruler_body)
            ruler_topic = _HOUSE_THEMES.get(ruler_house) if ruler_house else None
            if ruler_topic:
                text += f" This connects {topic} with {ruler_topic}."
            else:
                ruler_sign = str(ruler_body.get("sign") or "")
                if ruler_sign:
                    text += f" The ruler's sign adds { _RESOURCE_SIGN_THEMES.get(ruler_sign, 'its sign themes')} to this connection."
        elif ruler_name:
            text += f" {ruler_name} rules this house, but its calculated placement is unavailable."
        else:
            text += " The house ruler could not be identified from the supplied chart data."

        occupants = data["occupants"]
        if occupants:
            themes = [_RESOURCE_PLANET_THEMES.get(key, "its planetary themes") for key, _ in occupants]
            placed = [placement(key) for key, _ in occupants]
            text += (
                f" Also placed here: {_join_names(placed)}. "
                f"These placements add {', '.join(themes)} to the house's financial picture."
            )
        else:
            text += " No listed planet occupies the house, so its ruler provides the main chart link."
        return text

    personal = describe_house(2)
    shared = describe_house(8)
    networks = describe_house(11)
    if use_houses and all(house_data[number]["sign"] for number in (2, 8, 11)):
        second = house_data[2]
        eighth = house_data[8]
        second_key, eighth_key = second["ruler_key"], eighth["ruler_key"]
        second_ruler, eighth_ruler = second["ruler_body"], eighth["ruler_body"]
        second_house, eighth_house = body_house(second_ruler), body_house(eighth_ruler)
        if second_key and second_key == eighth_key and second_ruler:
            shared_ruler_name = _body_name(second_ruler.get("name") or second_key, system)
            shared_ruler_house = second_house
            connection = (
                f"{shared_ruler_name} rules both the 2nd and 8th houses, linking personal resources "
                "with shared obligations"
            )
            if shared_ruler_house:
                connection += f" through {_HOUSE_THEMES.get(shared_ruler_house, 'another life area')}"
            connection += "."
        elif second_ruler and eighth_ruler and second_house and second_house == eighth_house:
            second_ruler_name = _body_name(second_ruler.get("name") or second_key, system)
            eighth_ruler_name = _body_name(eighth_ruler.get("name") or eighth_key, system)
            ruler_signs = {
                str(second_ruler.get("sign") or ""),
                str(eighth_ruler.get("sign") or ""),
            } - {""}
            shared_sign = next(iter(ruler_signs)) if len(ruler_signs) == 1 else None
            connection = (
                f"The 2nd-house ruler {second_ruler_name} and 8th-house ruler {eighth_ruler_name} "
                f"both occupy the {_ordinal(second_house)} house. "
            )
            if shared_sign:
                connection += f"Their placements in {shared_sign} connect "
            else:
                connection += "This connects "
            connection += (
                f"personal resources and shared obligations with "
                f"{_HOUSE_THEMES.get(second_house, 'the same life area')}."
            )
        elif second_ruler and eighth_ruler:
            second_topic = _HOUSE_THEMES.get(second_house) if second_house else "its sign themes"
            eighth_topic = _HOUSE_THEMES.get(eighth_house) if eighth_house else "its sign themes"
            connection = (
                f"The 2nd-house ruler, {placement(second_key)}, links personal resources with {second_topic}; "
                f"the 8th-house ruler, {placement(eighth_key)}, links shared obligations with {eighth_topic}."
            )
        else:
            connection = (
                "The 2nd- and 8th-house ruler placements are incomplete, so their relationship cannot be compared here."
            )

        eleventh = house_data[11]
        eleventh_key, eleventh_ruler = eleventh["ruler_key"], eleventh["ruler_body"]
        eleventh_house = body_house(eleventh_ruler)
        ruler_label = "lord" if system == "vedic" else "ruler"
        if eleventh_ruler:
            eleventh_topic = _HOUSE_THEMES.get(eleventh_house) if eleventh_house else "its sign themes"
            if eleventh_key in {second_key, eighth_key} and eleventh_key:
                gains = (
                    f"The same {_body_name(eleventh_ruler.get('name') or eleventh_key, system)} also rules the 11th house, "
                    f"linking networks and longer-term aims with {eleventh_topic}; "
                    "treat projected gains as possibilities until they are confirmed."
                )
            else:
                gains = (
                    f"The 11th-house {ruler_label}, {placement(eleventh_key)}, links networks and longer-term aims "
                    f"with {eleventh_topic}; treat projected gains as possibilities until they are confirmed."
                )
        else:
            gains = (
                "The 11th-house ruler's placement is unavailable, so longer-term gains remain a general house theme; "
                "treat projections as possibilities until confirmed."
            )
        decision_pattern = connection + " " + gains
    else:
        decision_pattern = (
            "Without reliable house positions, the chart cannot show which houses govern personal or shared resources. "
            "Use a written budget and confirmed terms for practical decisions."
        )
    connections: list[str] = []

    if use_houses and system != "vedic":
        aspects = []
        for item in core.get("aspects") or []:
            p1 = _planet_key(item.get("p1") or item.get("planet1") or item.get("body1"))
            p2 = _planet_key(item.get("p2") or item.get("planet2") or item.get("body2"))
            if p1 == p2 or not ({p1, p2} & focus_keys) or p1 not in bodies or p2 not in bodies:
                continue
            kind = str(item.get("type") or item.get("aspect") or "").casefold().replace("_", " ")
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            try:
                orb = float(item.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
                continue
            aspects.append((int(not (p1 in focus_keys and p2 in focus_keys)), orb, p1, p2, kind))

        def western_contact(record: tuple[int, float, str, str, str]) -> str:
            _, orb, p1, p2, kind = record
            placements = [placement(key) for key in (p1, p2)]
            planet_themes = [
                _RESOURCE_PLANET_THEMES.get(key, "a related resource theme")
                for key in (p1, p2)
            ]
            effect = {
                "conjunction": "brings these themes together, so their roles are worth separating clearly",
                "sextile": "may help coordinate these themes when handled deliberately",
                "trine": "may make it easier to coordinate these themes",
                "square": "can set competing priorities that call for a closer review",
                "opposition": "can highlight a need to balance the two themes",
                "quincunx": "may call for adjustments between priorities that do not immediately fit",
            }[kind]
            return (
                f"{placements[0]} {kind} {placements[1]} (orb {orb:.2f} degrees). "
                f"It connects {planet_themes[0]} with {planet_themes[1]}. This {effect}."
            )

        flowing = [item for item in aspects if item[4] in {"trine", "sextile"}]
        qualifying = [item for item in aspects if item[4] in {"square", "opposition", "quincunx"}]
        if flowing:
            connections.append("One cooperative natal contact is " + western_contact(min(flowing)))
        if qualifying:
            connections.append("One resource-related contact to review is " + western_contact(min(qualifying)))
        if not connections:
            connections.append(
                "The supplied natal aspect list has no selected major contact between planets ruling or occupying these three houses. "
                "The house and ruler placements above remain the basis of this reading."
            )
    elif use_houses:
        sign_index = {sign: index for index, sign in enumerate(signs)}
        offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        links = []
        for source_key in focus_keys:
            source = bodies.get(source_key)
            source_sign = str((source or {}).get("sign") or "")
            if source_key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"} or source_sign not in sign_index:
                continue
            for target_key in focus_keys:
                target = bodies.get(target_key)
                target_sign = str((target or {}).get("sign") or "")
                if source_key == target_key or target_sign not in sign_index:
                    continue
                count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
                if count in offsets.get(source_key, {7}):
                    priority = int(source_key in ruler_to_houses) + int(target_key in ruler_to_houses)
                    links.append((-priority, source_key, target_key, count))
        if links:
            _, source_key, target_key, count = sorted(links)[0]
            source_name = _body_name(bodies[source_key].get("name") or source_key, system)
            target_name = _body_name(bodies[target_key].get("name") or target_key, system)
            target_houses = ruler_to_houses.get(target_key, [])
            target_role = (
                f", ruler of the {_join_names([_ordinal(house) for house in target_houses])} house"
                if target_houses else ""
            )
            connections.append(
                f"A Vedic relationship is {source_name}'s {_ordinal(count)}-sign graha drishti to {target_name}{target_role}. "
                f"It links {_RESOURCE_PLANET_THEMES.get(source_key, 'one resource theme')} with {_RESOURCE_PLANET_THEMES.get(target_key, 'another resource theme')}. "
                "This is a sign-based connection, not a degree-exact aspect or an automatic benefit or difficulty."
            )
        else:
            same_sign = []
            relevant_keys = sorted(focus_keys)
            for index, left in enumerate(relevant_keys):
                for right in relevant_keys[index + 1:]:
                    left_sign = str((bodies.get(left) or {}).get("sign") or "")
                    right_sign = str((bodies.get(right) or {}).get("sign") or "")
                    if left_sign and left_sign == right_sign:
                        same_sign.append((left, right, left_sign))
            if same_sign:
                left, right, shared_sign = same_sign[0]
                connections.append(
                    f"{_body_name(bodies[left].get('name') or left, system)} and {_body_name(bodies[right].get('name') or right, system)} share {shared_sign}, "
                    "a sign association that brings their resource themes together; it does not by itself establish a close conjunction."
                )
            else:
                connections.append(
                    "No direct Parashari graha drishti was identified between the rulers or occupants of these houses. "
                    "This is neutral; their separate house and ruler placements still matter."
                )

    overlap = [
        (key, numbers) for key, numbers in ruler_to_houses.items() if len(numbers) > 1
    ]
    if overlap:
        key, numbers = overlap[0]
        planet_name = _body_name((bodies.get(key) or {}).get("name") or key, system)
        linked_topics = [_RESOURCE_HOUSE_TOPICS[number] for number in numbers]
        synthesis = (
            f"{planet_name} rules both the {_join_names([_ordinal(number) for number in numbers])} houses, linking "
            f"{linked_topics[0]} with {linked_topics[1]}. Read this through {placement(key)} and the contacts above."
        )
    else:
        synthesis = (
            "Keep personal resources (2nd house), shared or owed money (8th), and network-linked plans or gains (11th) distinct. "
            "The chart connects these areas through their rulers and calculated contacts, but does not promise income or returns."
        )
    if connections:
        synthesis += " " + " ".join(connections)

    practical = (
        "Before a financial commitment, write down what you control, what is shared or owed, and what is only an expected future gain. "
        "Check the amount, timing, responsibilities and fallback plan; do not budget an unconfirmed return as income."
    )
    note_parts = []
    if not use_houses:
        note_parts.append(
            "The birth time is not treated as reliable, so house signs, rulers and house placements are omitted; "
            "no chart-specific 2nd-, 8th- or 11th-house financial pattern is inferred."
        )
    elif str(header.get("birth_time_precision") or "").casefold() == "approximate":
        note_parts.append("House-based details use the supplied approximate birth time and may change if the actual time differs.")
    note_parts.append("These are symbolic reflection themes, not a prediction of earnings, debt, investment performance or financial security.")
    return {
        "available": use_houses and all(house_data[number]["sign"] for number in (2, 8, 11)),
        "use_houses": use_houses,
        "personal": personal,
        "shared": shared,
        "networks": networks,
        "decision_pattern": decision_pattern,
        "synthesis": synthesis,
        "practical": practical,
        "note": " ".join(note_parts),
        "untimed": note_parts[0] if not use_houses else "",
    }


def _natal_family_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret the 4th house, IC and Moon as chart-specific home and belonging themes."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    meta = core.get("meta") or {}
    house_system = str(
        meta.get("house_system") or header.get("house_system") or ""
    ).casefold().replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    angles = core.get("angles") or {}
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )

    def house_cusp(number: int) -> float | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                item_number = int(float(item.get("num") or item.get("house") or 0))
                if item_number == number and item.get("cusp_lon") is not None:
                    return float(item["cusp_lon"]) % 360.0
            except (TypeError, ValueError, OverflowError):
                continue
        return None

    def house_sign(number: int) -> str | None:
        cusp = house_cusp(number)
        if cusp is not None:
            return sign_name_from_lon(cusp)
        if house_system == "whole_sign" and use_houses and angles.get("ascendant") is not None:
            asc_sign = sign_name_from_lon(float(angles["ascendant"]))
            return signs[(signs.index(asc_sign) + number - 1) % 12]
        return None

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not use_houses or not body or body.get("house") is None:
            return None
        try:
            return int(float(body["house"]))
        except (TypeError, ValueError, OverflowError):
            return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()}'s calculated placement is unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        number = body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(number)} house" if number else "")

    fourth_sign = house_sign(4)
    ruler_name = _TRADITIONAL_RULERS.get(fourth_sign or "")
    ruler_key = _planet_key(ruler_name)
    fourth_ruler = bodies.get(ruler_key) if ruler_key else None
    moon = bodies.get("moon")
    moon_sign = str((moon or {}).get("sign") or "")
    moon_need = _MOON_NEEDS.get(
        moon_sign, "emotional steadiness and a sense of what feels supportive"
    )

    if not use_houses:
        fourth = (
            "The birth time is not treated as reliable, so the 4th house, its ruler and house placement are omitted. "
            "No house-based claim about home or family is inferred."
        )
    elif not fourth_sign:
        fourth = (
            "The calculated 4th-house cusp or Whole Sign starting sign is unavailable, "
            "so its sign and ruler cannot be interpreted."
        )
    else:
        fourth = (
            f"The 4th house in {fourth_sign} describes home, family roots and private foundations. "
            f"Its sign colors belonging through {_FAMILY_HOME_THEMES.get(fourth_sign, 'the qualities associated with this sign')}."
        )
        if ruler_name and fourth_ruler:
            ruler_house = body_house(fourth_ruler)
            fourth += f" Its {'lord' if system == 'vedic' else 'traditional ruler'} is {placement(ruler_key)}."
            if ruler_house:
                fourth += f" This connects home and family foundations with {_HOUSE_THEMES.get(ruler_house, 'the life area shown by the ruler')}"
                fourth += ", as a symbolic association rather than a fixed family outcome."
            elif fourth_ruler.get("sign"):
                fourth += f" The ruler's sign adds {_SIGN_THEMES.get(str(fourth_ruler['sign']), 'its sign themes')} to this private-life picture."
        elif ruler_name:
            fourth += f" {ruler_name} rules this house, but its calculated placement is unavailable."
        else:
            fourth += " The house ruler could not be identified from the calculated sign."
        allowed_occupants = _natal_house_occupant_keys(system)
        occupants = [
            (key, body) for key, body in bodies.items()
            if body_house(body) == 4 and key in allowed_occupants
        ]
        if occupants:
            placed = [placement(key) for key, _ in occupants]
            node_themes = {
                "northnode": "a developing sense of direction", "truenode": "a developing sense of direction",
                "meannode": "a developing sense of direction", "rahu": "a developing sense of direction",
                "southnode": "familiar patterns", "ketu": "familiar patterns",
            }
            themes = [_PLANET_THEMES.get(key, node_themes.get(key, "its chart themes")) for key, _ in occupants]
            fourth += f" Also placed here: {_join_names(placed)}; these add {', '.join(themes)} to the home and family picture."
        else:
            occupant_scope = "classical graha or node" if system == "vedic" else "listed planet or point"
            fourth += f" No {occupant_scope} occupies the house in this reading, so its sign and ruler provide the main chart links."

    ic_lon = angles.get("ic")
    ic_is_derived = False
    if ic_lon is None and angles.get("mc") is not None:
        ic_lon = (float(angles["mc"]) + 180.0) % 360.0
        ic_is_derived = True
    if not use_houses:
        ic_text = "The IC is omitted because the birth time is not treated as reliable."
    elif ic_lon is None:
        ic_text = "The IC is unavailable in the calculated chart, so this angle cannot be interpreted."
    else:
        source = "the point opposite the calculated Midheaven" if ic_is_derived else "the calculated chart angle"
        ic_text = f"The IC is {_format_sign_degree(ic_lon)}, {source}, and describes the chart's private-foundation angle."
        cusp4 = house_cusp(4)
        if house_system == "whole_sign":
            if fourth_sign:
                ic_sign = sign_name_from_lon(float(ic_lon))
                if ic_sign == fourth_sign:
                    ic_text += f" In Whole Sign houses, the IC is separate from the 4th house, though both fall in {fourth_sign}; read them together, not as identical."
                else:
                    ic_text += f" In Whole Sign houses, it is separate from the 4th house in {fourth_sign}; read the angle and house together, not as identical."
            else:
                ic_text += " In Whole Sign houses, the IC is a separate angle from the sign-based 4th house."
        elif cusp4 is not None:
            separation = abs(((float(ic_lon) - cusp4 + 180.0) % 360.0) - 180.0)
            if separation <= 0.1:
                ic_text += f" It coincides with the calculated 4th-house cusp in the selected {house_system.replace('_', ' ').title()} chart."
            else:
                ic_text += f" It is distinct from the calculated 4th-house cusp in the selected {house_system.replace('_', ' ').title()} chart."
        if str(header.get("birth_time_precision") or "").casefold() == "approximate":
            ic_text += " Its sign and degree can shift if the recorded time is off."

    if moon:
        moon_number = body_house(moon)
        moon_text = f"{placement('moon')} describes emotional needs around {moon_need}."
        if moon_number:
            moon_text += f" The {_ordinal(moon_number)} house places these needs in {_HOUSE_THEMES.get(moon_number, 'that area of life')}"
            moon_text += ", which can shape where a sense of belonging is sought."
    else:
        moon_text = "The Moon's calculated placement is unavailable, so no sign-based emotional-needs interpretation is inferred."

    contact_texts: list[str] = []
    focus_keys = {key for key in ("moon", ruler_key) if key and key in bodies}
    if use_houses:
        focus_keys.update(
            key for key, body in bodies.items()
            if body_house(body) == 4 and key in _natal_house_occupant_keys(system)
        )
    if use_houses and system != "vedic":
        candidates = []
        for item in core.get("aspects") or []:
            p1 = _planet_key(item.get("p1") or item.get("planet1") or item.get("body1"))
            p2 = _planet_key(item.get("p2") or item.get("planet2") or item.get("body2"))
            if p1 == p2 or not ({p1, p2} & focus_keys) or p1 not in bodies or p2 not in bodies:
                continue
            kind = str(item.get("type") or item.get("aspect") or "").casefold().replace("_", " ")
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            try:
                orb = float(item.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
                candidates.append((int(not (p1 in focus_keys and p2 in focus_keys)), orb, p1, p2, kind))
        effects = {
            "conjunction": "brings the two themes together and may make it useful to distinguish their needs",
            "sextile": "offers a cooperative link that can be developed through deliberate choices",
            "trine": "can make it easier for the two themes to support one another",
            "square": "can bring competing needs that call for discussion and adjustment",
            "opposition": "asks for balance between the two themes",
            "quincunx": "may call for small adjustments between needs that do not immediately fit",
        }
        for kind_set, label in (({"trine", "sextile"}, "A cooperative natal contact"), ({"square", "opposition", "quincunx"}, "A contact to handle with care")):
            choices = [item for item in candidates if item[4] in kind_set]
            if not choices:
                continue
            _, orb, p1, p2, kind = min(choices)
            contact_texts.append(
                f"{label}: {placement(p1)} {kind} {placement(p2)} (orb {orb:.2f} degrees); "
                f"this {effects[kind]}."
            )
    elif use_houses and system == "vedic":
        sign_index = {sign: index for index, sign in enumerate(signs)}
        offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        links = []
        for source_key, source in bodies.items():
            source_sign = str(source.get("sign") or "")
            if source_key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"} or source_sign not in sign_index:
                continue
            for target_key in focus_keys:
                target = bodies.get(target_key)
                target_sign = str((target or {}).get("sign") or "")
                if source_key == target_key or target_sign not in sign_index:
                    continue
                count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
                if count in offsets.get(source_key, {7}):
                    priority = int(source_key == ruler_key) + int(target_key == ruler_key)
                    links.append((-priority, source_key, target_key, count))
        if links:
            _, source_key, target_key, count = sorted(links)[0]
            source_name = _body_name(bodies[source_key].get("name") or source_key, system)
            target_name = _body_name(bodies[target_key].get("name") or target_key, system)
            contact_texts.append(
                f"A Vedic relationship is {source_name}'s {_ordinal(count)}-sign graha drishti to {target_name}'s sign. "
                "This is a sign-based link, not a degree-exact aspect."
            )
        elif ruler_key == "moon" and moon:
            contact_texts.append(
                "The Moon itself rules the 4th house, so its placement carries both emotional-needs and home-foundation themes; "
                "this is a rulership link, not a separate aspect."
            )
        elif moon and fourth_ruler and ruler_key != "moon" and moon.get("sign") and moon.get("sign") == fourth_ruler.get("sign"):
            contact_texts.append(
                f"The Moon and 4th-house lord share {moon.get('sign')}, associating emotional needs "
                "with home and family themes by sign. This does not establish a degree-exact conjunction."
            )
        else:
            contact_texts.append("No direct Parashari graha drishti links the Moon or 4th-house lord in this comparison.")

    if use_houses and fourth_sign:
        fourth_theme = _FAMILY_HOME_THEMES.get(fourth_sign, "the qualities associated with this sign")
        synthesis = f"The {fourth_sign} 4th house brings {fourth_theme} into the chart's home and belonging themes. "
        if moon:
            synthesis += f"The Moon's need for {moon_need} adds the emotional conditions that help private life feel supportive. "
        if fourth_ruler:
            ruler_house = body_house(fourth_ruler)
            synthesis += f"The 4th-house {'lord' if system == 'vedic' else 'ruler'}, {placement(ruler_key)},"
            if ruler_house:
                synthesis += f" links family foundations with {_HOUSE_THEMES.get(ruler_house, 'the life area shown by the ruler')}"
            else:
                synthesis += " adds its sign and planetary themes to this picture"
            synthesis += ". "
        if contact_texts:
            synthesis += " ".join(contact_texts)
        else:
            if ruler_key == "moon":
                synthesis += "The Moon itself is the 4th-house ruler, so its placement serves both roles; a separate aspect is not required to establish that link."
            else:
                synthesis += "No selected natal contact directly links the Moon and 4th-house ruler; their signs and placements remain the basis of this reading."
    else:
        synthesis = (
            f"{placement('moon')} describes emotional needs around {moon_need}. "
            "Without a reliable birth time, the report cannot connect those needs to the 4th house, its ruler or the IC."
            if moon else "House-based home themes and the Moon's placement are unavailable in the calculated chart."
        )

    practical = (
        f"Notice which routines and agreements help meet the Moon's need for {moon_need}. "
        "For a family or housing decision, clarify privacy, responsibilities and the kind of support each person can realistically offer."
        if moon else
        "For a family or housing decision, clarify privacy, responsibilities and the kind of support each person can realistically offer."
    )
    note_parts = []
    if not use_houses:
        note_parts.append("The birth time is not treated as reliable, so the 4th house, its ruler, IC and house placements are omitted.")
    elif str(header.get("birth_time_precision") or "").casefold() == "approximate":
        note_parts.append("House and angle details use the supplied approximate birth time and may shift if the actual time differs.")
    note_parts.append("These are symbolic reflections on home and belonging, not claims about family members or predictions of domestic events.")
    return {
        "use_houses": use_houses,
        "fourth": fourth,
        "ic": ic_text,
        "moon": moon_text,
        "synthesis": synthesis,
        "practical": practical,
        "note": " ".join(note_parts),
        "untimed": note_parts[0] if not use_houses else "",
    }


def _natal_friendship_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret friendship and networks through Venus, Uranus and the 11th house."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    precision = str(header.get("birth_time_precision") or "").casefold()
    use_houses = timed_chart and header.get("time_known", True) is not False and precision != "unknown"
    meta = core.get("meta") or {}
    house_system = str(meta.get("house_system") or header.get("house_system") or "").casefold()
    house_system = house_system.replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    angles = core.get("angles") or {}
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not use_houses or not body or body.get("house") is None:
            return None
        try:
            return int(float(body["house"]))
        except (TypeError, ValueError, OverflowError):
            return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()} placement unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        number = body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(number)} house" if number else "")

    def house_sign(number: int) -> str | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                item_number = int(float(item.get("num") or item.get("house") or 0))
                if item_number == number and item.get("cusp_lon") is not None:
                    return sign_name_from_lon(float(item["cusp_lon"]))
            except (TypeError, ValueError, OverflowError):
                continue
        if house_system == "whole_sign" and angles.get("ascendant") is not None:
            asc_sign = sign_name_from_lon(float(angles["ascendant"]))
            return signs[(signs.index(asc_sign) + number - 1) % 12]
        return None

    venus = bodies.get("venus")
    uranus = bodies.get("uranus")
    venus_sign = str((venus or {}).get("sign") or "")
    venus_house = body_house(venus)
    uranus_sign = str((uranus or {}).get("sign") or "")
    uranus_house = body_house(uranus)
    eleventh_sign = house_sign(11)
    ruler_name = _TRADITIONAL_RULERS.get(eleventh_sign or "")
    ruler_key = _planet_key(ruler_name)
    ruler = bodies.get(ruler_key) if ruler_key else None
    ruler_house = body_house(ruler)

    # Venus describes social values and reciprocity. Mention a direct 11th-house
    # link only when the calculated house placement supports it.
    venus_title = "Venus and the way you connect"
    if venus and uranus and venus_sign and venus_sign == uranus_sign and (
        not use_houses or (venus_house == 11 and uranus_house == 11)
    ):
        venus_title = f"Venus and Uranus in {venus_sign}"
    if venus:
        venus_style = _RELATIONSHIP_SIGN_THEMES.get(
            venus_sign, "the values and ways of relating shown by Venus"
        )
        venus_body = f"With {placement('venus')}, you may value {venus_style} in friendship and mutual support."
        if venus_house == 11:
            venus_body += (
                " With Venus in the 11th house, shared values and reciprocity become especially relevant "
                "when choosing communities and longer-term group commitments."
            )
        elif venus_house:
            venus_body += (
                f" Its {_ordinal(venus_house)}-house placement connects these values with "
                f"{_HOUSE_THEMES.get(venus_house, 'that area of life')}; it does not by itself place friendship themes there."
            )
        if venus and uranus and venus_house == 11 and uranus_house == 11:
            venus_body += (
                " Uranus is also in this house, adding a modern theme of independence and experimentation "
                "to how groups are approached."
            )
        venus_evidence = f"{placement('venus')}."
        if venus and uranus and venus_house == 11 and uranus_house == 11:
            venus_evidence += f" {placement('uranus')}."
        venus_integration = "Choose groups where shared values and reciprocity show up in how people act."
    else:
        venus_body = "Venus's placement is not available, so a Venus-based reading of social values is not inferred."
        venus_evidence = "Venus placement unavailable."
        venus_integration = "In a group commitment, make your own expectations and boundaries explicit."

    # The 11th house and its traditional ruler establish the core social pattern.
    if not use_houses:
        house_title = "The 11th house and its ruler"
        house_body = (
            "The birth time is not treated as reliable, so the 11th-house sign, ruler and house placements "
            "are omitted. The sign-based Venus reading remains available, but no timed claim about networks is made."
        )
        house_evidence = "The 11th-house sign and ruler are omitted because the birth time is unknown or not used."
        house_integration = "Before committing to a group project, clarify the role you are agreeing to take."
    elif not eleventh_sign:
        house_title = "The 11th house and its ruler"
        house_body = (
            "The 11th-house cusp or Whole Sign starting sign is unavailable, so its ruler cannot be confirmed. "
            "No house-ruler conclusion is inferred."
        )
        house_evidence = "11th-house sign and ruler unavailable."
        house_integration = "Use the Venus and Uranus placements as separate reflections, without assigning them to the 11th house."
    else:
        house_title = f"The 11th house in {eleventh_sign}"
        house_theme = _SIGN_THEMES.get(eleventh_sign, "the qualities associated with this sign")
        house_body = (
            f"The 11th house describes friendships, communities, networks and future aims. "
            f"In {eleventh_sign}, these connections are colored by {house_theme}."
        )
        if ruler_name and ruler:
            ruler_topic = (
                _HOUSE_THEMES.get(ruler_house, "the ruler's sign themes")
                if ruler_house else _SIGN_THEMES.get(str(ruler.get("sign") or ""), "its sign themes")
            )
            house_body += (
                f" Its {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(ruler_key)}, "
                f"links group participation with {ruler_topic}."
            )
            house_evidence = f"11th house: {eleventh_sign}; ruler: {placement(ruler_key)}."
        elif ruler_name:
            house_body += f" Its ruler is {ruler_name}, but that planet's placement is unavailable."
            house_evidence = f"11th house: {eleventh_sign}; ruler: {ruler_name}, placement unavailable."
        else:
            house_body += " The house ruler could not be confirmed from the calculated sign."
            house_evidence = f"11th house begins in {eleventh_sign}."
        classical_vedic_keys = {
            "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
            "northnode", "truenode", "meannode", "rahu", "southnode", "ketu",
        }
        occupants = [
            placement(key) for key, body in bodies.items()
            if body_house(body) == 11
            and key not in {"southnode", "ketu", "chiron"}
            and (system != "vedic" or key in classical_vedic_keys)
        ]
        if occupants:
            house_body += " Listed placements here include " + _join_names(occupants[:3]) + "."
            house_evidence += " Occupants: " + _join_names(occupants[:3]) + "."
        house_integration = (
            "For a shared project, ask how decisions will be made and what each person expects to contribute."
        )

    # Western aspects are read only from the calculated natal aspect list.
    # In Vedic charts, use classical sign-based graha drishti and keep Uranus
    # explicitly supplemental rather than importing Western aspect labels.
    social_link_texts: list[str] = []
    social_evidence: list[str] = []
    focus_keys = {key for key in (ruler_key, "venus", "moon", "uranus") if key and key in bodies}
    if system != "vedic" and uranus:
        candidates: list[tuple[float, int, str, str]] = []
        node_keys = {"northnode", "truenode", "meannode", "southnode"}
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if p1 == p2 or "uranus" not in {p1, p2}:
                continue
            other = p2 if p1 == "uranus" else p1
            if other not in focus_keys - {"uranus"} and other not in node_keys:
                continue
            kind = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in {"conjunction", "sextile", "trine", "square", "opposition", "quincunx"}:
                continue
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not 0 <= orb <= 6 or not _valid_natal_aspect_measurement(
                "uranus", other, kind, orb, bodies
            ):
                continue
            priority = 0 if other in {ruler_key, "venus"} else 1 if other in node_keys else 2
            candidates.append((orb, priority, other, kind))
        candidates.sort()
        effects = {
            "conjunction": "This brings the two themes close together; make room for both freedom and mutual expectations.",
            "sextile": "Experimentation can work alongside shared values when people agree on the purpose.",
            "trine": "The exchange may feel easier; keep participation voluntary rather than assuming constant availability.",
            "square": "A pull between independence and group expectations may need explicit negotiation.",
            "opposition": "Balance personal freedom with the needs of a group or shared future plan.",
            "quincunx": "Small adjustments may help individual needs and shared commitments coexist.",
        }
        other_themes = {
            "northnode": "growth and a developing sense of direction",
            "truenode": "growth and a developing sense of direction",
            "meannode": "growth and a developing sense of direction",
            "southnode": "familiar habits and established group patterns",
        }
        for orb, _, other, kind in candidates[:2]:
            other_name = _body_name((bodies.get(other) or {}).get("name") or other, system)
            other_theme = other_themes.get(other, _PLANET_THEMES.get(other, "the other chart theme"))
            social_link_texts.append(
                f"Uranus {kind} {other_name} links social independence with "
                f"{other_theme}. {effects[kind]}"
            )
            social_evidence.append(
                f"Uranus {kind} {other_name}, orb {orb:.2f} degrees"
                + (
                    f" across the {_ordinal(uranus_house)}/{_ordinal(body_house(bodies.get(other)))} houses"
                    if uranus_house and body_house(bodies.get(other)) else ""
                )
                + "."
            )
    elif system == "vedic":
        sign_index = {sign: index for index, sign in enumerate(signs)}
        target_keys = {key for key in (ruler_key, "venus") if key and key in bodies}
        offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        drishti: list[tuple[int, float, str, str, int]] = []
        for source_key, source in bodies.items():
            source_sign = str(source.get("sign") or "")
            if source_key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"} or source_sign not in sign_index:
                continue
            for target_key in target_keys:
                target = bodies.get(target_key)
                target_sign = str((target or {}).get("sign") or "")
                if source_key == target_key or target_sign not in sign_index:
                    continue
                count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
                if count in offsets.get(source_key, {7}):
                    special = int(count != 7)
                    priority = _ASPECT_PLANET_PRIORITY.get(source_key, 0.0)
                    drishti.append((-special, -priority, source_key, target_key, count))
        if drishti:
            _, _, source_key, target_key, count = min(drishti)
            source_name = _body_name(bodies[source_key].get("name") or source_key, system)
            target_name = _body_name(bodies[target_key].get("name") or target_key, system)
            target_role = "the 11th-house lord" if target_key == ruler_key else "Venus's social values"
            social_link_texts.append(
                f"{source_name}'s {_ordinal(count)}-sign graha drishti reaches {target_name}, "
                f"linking {target_role} with {_PLANET_THEMES.get(source_key, 'its planetary themes')}. "
                "Keep shared expectations clear as a group's aims develop."
            )
            social_evidence.append(
                f"{source_name} in {bodies[source_key].get('sign')} casts a {_ordinal(count)}-sign graha drishti "
                f"to {target_name} in {bodies[target_key].get('sign')}; this is sign-based, not degree-exact."
            )
        elif ruler_key == "venus" and ruler:
            social_link_texts.append(
                "Venus itself rules the 11th house, so its placement carries both social-values and network themes; "
                "this is a rulership link, not a separate conjunction."
            )
            social_evidence.append(
                f"Venus is the 11th-house lord and is placed in {ruler.get('sign') or 'an unavailable sign'}."
            )
        elif ruler and venus and ruler_key != "venus" and ruler.get("sign") == venus.get("sign"):
            social_link_texts.append(
                f"Venus and the 11th-house lord share {venus.get('sign')}, associating social values "
                "with the chart's network ruler by sign. This is not a degree-exact conjunction."
            )
            social_evidence.append(
                f"Venus and 11th-house lord {ruler_name} are both in {venus.get('sign')}."
            )

        # Keep classical Vedic relationships with Venus or the 11th-house
        # lord in that interpretation, not beneath supplemental Uranus.
        if social_link_texts:
            house_body += " " + " ".join(social_link_texts)
            house_evidence += " " + " ".join(social_evidence)

    if uranus:
        uranus_topic = (
            _HOUSE_THEMES.get(uranus_house, "the themes shown by its sign")
            if uranus_house else _SIGN_THEMES.get(uranus_sign, "its sign themes")
        )
        uranus_style = {
            "Aries": "initiative and room to act",
            "Taurus": "experimentation with established values",
            "Gemini": "unconventional ideas and lively exchange",
            "Cancer": "new ways of belonging and emotional boundaries",
            "Leo": "individuality within creative groups",
            "Virgo": "improving systems within communities",
            "Libra": "independence within cooperation",
            "Scorpio": "change in trust and shared commitments",
            "Sagittarius": "openness, exploration and future-focused groups",
            "Capricorn": "revising structures and responsibilities",
            "Aquarius": "nontraditional networks and collective ideals",
            "Pisces": "fluid affiliations and imaginative shared causes",
        }.get(uranus_sign, "experimentation and independence")
        if system == "vedic":
            uranus_body = (
                f"Uranus in {uranus_sign or 'an unavailable sign'}"
                + (f", {_ordinal(uranus_house)} house" if uranus_house else "")
                + f" can be used as a modern supplemental symbol for {uranus_style}. "
                "It is not a classical Jyotisha graha; the traditional reading rests on the 11th-house lord and Venus."
            )
        else:
            uranus_body = (
                f"Uranus in {uranus_sign or 'an unavailable sign'}"
                + (f", {_ordinal(uranus_house)} house" if uranus_house else "")
                + f" adds a modern symbolic theme of {uranus_style}. Its placement in {uranus_topic} shows where a need for change or independence may be most direct."
            )
        if social_link_texts and system != "vedic":
            uranus_body += " " + " ".join(social_link_texts)
        elif not social_link_texts:
            uranus_body += (
                " No close measured Uranus contact to Venus, the 11th-house ruler, the Moon or a node is available here, "
                "so read its placement as a separate influence rather than a combined pattern."
                if system != "vedic" else
                " No direct classical graha drishti to Venus or the 11th-house lord was identified; read Uranus as a separate modern supplement."
            )
        uranus_evidence = f"{placement('uranus')}."
        if social_evidence:
            uranus_evidence += " " + " ".join(social_evidence)
        uranus_integration = (
            "In a group commitment, clarify what freedom each person needs, what is shared, and how decisions will be made."
        )
    else:
        uranus_body = (
            "Uranus is not included in the available placements, so no Uranus-based social pattern is inferred. "
            "The reading rests on Venus and the 11th-house sign and ruler where available."
        )
        uranus_evidence = "Uranus placement unavailable."
        uranus_integration = "Choose communities by their actual behavior and shared expectations, not by promise alone."

    sections = [
        {"title": venus_title, "body": venus_body, "evidence": venus_evidence, "integration": venus_integration},
        {"title": house_title, "body": house_body, "evidence": house_evidence, "integration": house_integration},
        {"title": "Uranus and social independence", "body": uranus_body, "evidence": uranus_evidence, "integration": uranus_integration},
    ]
    note = (
        "These placements describe symbolic patterns of friendship and community, not popularity or a guarantee of support from groups."
    )
    if precision == "approximate" and use_houses:
        note += " House references use the supplied approximate birth time and may change if the actual time differs."
    return {"sections": sections, "note": note, "use_houses": use_houses}


def _natal_house_context(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expose calculated houses, rulers and placements with birth-time safeguards."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    precision = str(header.get("birth_time_precision") or "").casefold()
    use_houses = timed_chart and header.get("time_known", True) is not False and precision != "unknown"
    meta = core.get("meta") or {}
    house_system = str(meta.get("house_system") or header.get("house_system") or "").casefold()
    house_system = house_system.replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    angles = core.get("angles") or {}
    bodies_list = _natal_section02_bodies(core, system=system, timed_chart=use_houses)
    bodies = {_planet_key(item.get("name")): item for item in bodies_list}
    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )

    def house_sign(number: int) -> str | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                item_number = int(float(item.get("num") or item.get("house") or 0))
                if item_number == number and item.get("cusp_lon") is not None:
                    return sign_name_from_lon(float(item["cusp_lon"]))
            except (TypeError, ValueError, OverflowError):
                continue
        if house_system == "whole_sign" and angles.get("ascendant") is not None:
            asc_sign = sign_name_from_lon(float(angles["ascendant"]))
            return signs[(signs.index(asc_sign) + number - 1) % 12]
        return None

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not use_houses or not body or body.get("house") is None:
            return None
        try:
            return int(float(body["house"]))
        except (TypeError, ValueError, OverflowError):
            return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()} placement unavailable"
        name = _body_name(body.get("name") or key, system)
        sign = str(body.get("sign") or "an unavailable sign")
        house = body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(house)} house" if house else "")

    return {
        "system": system,
        "precision": precision,
        "use_houses": use_houses,
        "house_system": house_system,
        "houses": houses,
        "angles": angles,
        "bodies": bodies,
        "house_sign": house_sign,
        "body_house": body_house,
        "placement": placement,
    }


def _natal_house_occupant_keys(system: str) -> set[str]:
    if str(system or "western").casefold() == "vedic":
        return {
            "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
            "northnode", "truenode", "meannode", "southnode", "rahu", "ketu",
        }
    return set(_PLANET_THEMES) | {"northnode", "truenode", "meannode", "southnode", "chiron"}


def _natal_close_links(
    core: dict[str, Any], system: str, bodies: dict[str, dict[str, Any]],
    focus_keys: set[str], limit: int = 2,
) -> list[dict[str, str]]:
    """Describe measured Western aspects or selected classical Vedic drishti links."""
    system = str(system or "western").casefold()
    results: list[dict[str, str]] = []
    if system == "vedic":
        signs = (
            "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
            "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
        )
        sign_index = {sign: index for index, sign in enumerate(signs)}
        offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        links = []
        classical = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
        for source_key in focus_keys:
            source = bodies.get(source_key)
            source_sign = str((source or {}).get("sign") or "")
            if source_key not in classical or source_sign not in sign_index:
                continue
            for target_key in focus_keys:
                target = bodies.get(target_key)
                target_sign = str((target or {}).get("sign") or "")
                if source_key == target_key or target_key not in classical or target_sign not in sign_index:
                    continue
                if source_sign == target_sign:
                    links.append((-1, -_ASPECT_PLANET_PRIORITY.get(source_key, 0.0), source_key, target_key, 0))
                    continue
                count = ((sign_index[target_sign] - sign_index[source_sign]) % 12) + 1
                allowed = offsets.get(source_key, {7})
                if count not in allowed:
                    continue
                links.append((int(count not in {7}), -_ASPECT_PLANET_PRIORITY.get(source_key, 0.0), source_key, target_key, count))
        seen_pairs: set[tuple[str, str]] = set()
        for _, _, source_key, target_key, count in sorted(links):
            pair = tuple(sorted((source_key, target_key)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            source, target = bodies[source_key], bodies[target_key]
            source_name = _body_name(source.get("name") or source_key, system)
            target_name = _body_name(target.get("name") or target_key, system)
            if count == 0:
                results.append({
                    "body": (
                        f"{source_name} and {target_name} share {source.get('sign')}, associating their themes "
                        "by sign. This does not establish a degree-exact conjunction."
                    ),
                    "evidence": (
                        f"{source_name} and {target_name} are both in {source.get('sign')}; "
                        "sign-based association, not a degree-exact conjunction."
                    ),
                })
            else:
                results.append({
                    "body": (
                        f"{source_name}'s {_ordinal(count)}-sign graha drishti connects {source_name}'s "
                        f"themes with {target_name}'s. This is a sign-based relationship, not a degree-exact aspect."
                    ),
                    "evidence": (
                        f"{source_name} in {source.get('sign')} casts a {_ordinal(count)}-sign graha drishti "
                        f"to {target_name} in {target.get('sign')}."
                    ),
                })
            if len(results) >= limit:
                break
        return results

    descriptions = {
        "conjunction": "brings the two functions close together, so their needs may be experienced at once",
        "sextile": "offers a cooperative connection that can be developed deliberately",
        "square": "can create competing demands that benefit from conscious adjustment",
        "trine": "can make cooperation between the two functions easier",
        "opposition": "asks for balance between the two functions",
        "quincunx": "may require small adjustments between needs that do not readily fit",
    }
    links = []
    for raw in core.get("aspects") or []:
        p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
        p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
        if p1 == p2 or p1 not in focus_keys or p2 not in focus_keys or p1 not in bodies or p2 not in bodies:
            continue
        kind = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
        if kind == "inconjunct":
            kind = "quincunx"
        if kind not in descriptions:
            continue
        try:
            orb = float(raw.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
            continue
        links.append((orb, p1, p2, kind))
    for orb, p1, p2, kind in sorted(links)[:limit]:
        left = _body_name(bodies[p1].get("name") or p1, system)
        right = _body_name(bodies[p2].get("name") or p2, system)
        results.append({
            "body": f"{left} {kind} {right} connects their chart themes. This contact {descriptions[kind]}.",
            "evidence": f"{left} {kind} {right}, orb {orb:.2f} degrees.",
        })
    return results


def _natal_creativity_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret creative interests using the 5th house, its ruler and the Sun."""
    ctx = _natal_house_context(core, system, timed_chart, header)
    bodies, use_houses = ctx["bodies"], ctx["use_houses"]
    house_sign, body_house, placement = ctx["house_sign"], ctx["body_house"], ctx["placement"]
    system = ctx["system"]
    fifth_sign = house_sign(5)
    ruler_name = _TRADITIONAL_RULERS.get(fifth_sign or "")
    ruler_key = _planet_key(ruler_name) if ruler_name else None
    ruler = bodies.get(ruler_key) if ruler_key else None

    if not use_houses:
        fifth_body = (
            "The birth time is not treated as reliable, so the 5th-house sign, ruler and house occupants are omitted. "
            "This reading cannot make a personalized house-based claim about creative interests."
        )
        fifth_evidence = "5th-house sign and ruler omitted because the birth time is unknown or not used."
    elif not fifth_sign:
        fifth_body = "The calculated 5th-house cusp or Whole Sign starting sign is unavailable, so its ruler cannot be confirmed."
        fifth_evidence = "5th-house cusp unavailable."
    else:
        fifth_body = (
            f"The 5th house in {fifth_sign} describes creative interests, play and self-expression. "
            f"Its sign emphasizes {_SIGN_THEMES.get(fifth_sign, 'its sign themes')} in how enjoyment or creative work may be approached."
        )
        fifth_evidence = f"5th house in {fifth_sign}."
        if ruler_name and ruler:
            ruler_house = body_house(ruler)
            fifth_body += f" Its {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(ruler_key)}, links these interests with "
            fifth_body += _HOUSE_THEMES.get(ruler_house, "the themes of its sign") + "."
            fifth_evidence += f" Ruler: {placement(ruler_key)}."
        elif ruler_name:
            fifth_body += f" Its ruler is {ruler_name}, but that planet's placement is unavailable."
            fifth_evidence += f" Ruler: {ruler_name}; placement unavailable."
        allowed_occupants = _natal_house_occupant_keys(system)
        occupants = [
            (key, body) for key, body in bodies.items()
            if body_house(body) == 5 and key in allowed_occupants
        ]
        if occupants:
            placed = [placement(key) for key, _ in occupants[:3]]
            fifth_body += " Listed placements here include " + _join_names(placed) + "."
            fifth_evidence += " Occupants: " + _join_names(placed) + "."

    sun = bodies.get("sun")
    if sun:
        sun_sign = str(sun.get("sign") or "")
        sun_house = body_house(sun)
        sun_focus = _SUN_SIGN_FOCUS.get(sun_sign, "the Sun's sign-based style")
        sun_body = f"With {placement('sun')}, personal expression may draw on {sun_focus}."
        if sun_house:
            sun_body += f" The {_ordinal(sun_house)} house connects this emphasis with {_HOUSE_THEMES.get(sun_house, 'that area of life')}."
        sun_body += " This describes a symbolic theme to explore, not a judgment of talent or achievement."
        sun_evidence = f"{placement('sun')}."
    else:
        sun_body = "The Sun's placement is unavailable, so its contribution to creative self-expression cannot be described."
        sun_evidence = "Sun placement unavailable."
    sun_integration = "Notice which activities let you express a point of view, then make room for one that feels personally meaningful."

    focus_keys = {key for key in ("sun", ruler_key) if key and key in bodies}
    if use_houses:
        focus_keys.update(key for key, body in bodies.items() if body_house(body) == 5 and key in _natal_house_occupant_keys(system))
    focus_keys.update(key for key in ("venus", "mars") if key in bodies)
    links = _natal_close_links(core, system, bodies, focus_keys, limit=2)
    if links:
        link_body = " ".join(item["body"] for item in links)
        link_evidence = " ".join(item["evidence"] for item in links)
    else:
        link_body = "No close direct connection among the Sun, 5th-house ruler and listed creative indicators appears in the available aspect evidence. Read each placement as a separate clue rather than forcing a single creative verdict."
        link_evidence = "No selected direct natal link among the identified creative indicators."
    link_body += " Creative interests are personal; the chart can suggest themes for exploration, not skill or public recognition."
    note = "These are symbolic reflections on enjoyment and self-expression, not a measure of creative ability or a prediction of recognition."
    if ctx["precision"] == "approximate" and use_houses:
        note += " House references use the supplied approximate birth time and may shift if it differs from the recorded time."
    elif not use_houses:
        note += " House-based creative themes are omitted because a reliable birth time is unavailable."

    return {
        "sections": [
            {"title": "The 5th house and creative interests", "body": fifth_body, "evidence": fifth_evidence, "integration": "Choose one creative activity to try or continue, and define a small, enjoyable next step."},
            {"title": "The Sun and personal expression", "body": sun_body, "evidence": sun_evidence, "integration": sun_integration},
            {"title": "How the creative indicators connect", "body": link_body, "evidence": link_evidence, "integration": "Give the interest regular time without making its value depend on praise, income or a finished result."},
        ],
        "note": note,
    }


def _natal_wellbeing_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Connect daily routines and restorative space without making medical claims."""
    ctx = _natal_house_context(core, system, timed_chart, header)
    bodies, use_houses = ctx["bodies"], ctx["use_houses"]
    house_sign, body_house, placement = ctx["house_sign"], ctx["body_house"], ctx["placement"]
    system = ctx["system"]

    def house_reading(number: int) -> tuple[str, str, str]:
        label = "daily routines and service" if number == 6 else "rest, retreat and private restoration"
        sign = house_sign(number)
        if not use_houses:
            return (
                f"The birth time is not treated as reliable, so the {number}th-house sign, ruler and occupants are omitted. "
                f"No personalized house-based claim about {label} is inferred.",
                f"{number}th-house sign and ruler omitted because the birth time is unknown or not used.",
                _HOUSE_QUESTIONS[number],
            )
        if not sign:
            return (
                f"The {number}th-house cusp or Whole Sign starting sign is unavailable, so its ruler cannot be confirmed.",
                f"{number}th-house cusp unavailable.",
                _HOUSE_QUESTIONS[number],
            )
        ruler_name = _TRADITIONAL_RULERS.get(sign)
        ruler_key = _planet_key(ruler_name) if ruler_name else None
        ruler = bodies.get(ruler_key) if ruler_key else None
        text = f"The {number}th house in {sign} concerns {label}. Its sign adds {_SIGN_THEMES.get(sign, 'its sign themes')} to this area."
        evidence = f"{number}th house in {sign}."
        if ruler_name and ruler:
            ruler_house = body_house(ruler)
            text += f" Its {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(ruler_key)}, links it with "
            text += _HOUSE_THEMES.get(ruler_house, "the themes of its sign") + "."
            evidence += f" Ruler: {placement(ruler_key)}."
        elif ruler_name:
            text += f" Its ruler is {ruler_name}, but its calculated placement is unavailable."
            evidence += f" Ruler: {ruler_name}; placement unavailable."
        occupants = [(key, body) for key, body in bodies.items() if body_house(body) == number and key in _natal_house_occupant_keys(system)]
        if occupants:
            listed = [placement(key) for key, _ in occupants[:3]]
            text += " Listed placements here include " + _join_names(listed) + "."
            evidence += " Occupants: " + _join_names(listed) + "."
        return text, evidence, _HOUSE_QUESTIONS[number]

    sixth_body, sixth_evidence, sixth_action = house_reading(6)
    twelfth_body, twelfth_evidence, twelfth_action = house_reading(12)
    if use_houses:
        sixth_sign, twelfth_sign = house_sign(6), house_sign(12)
        sixth_ruler = _planet_key(_TRADITIONAL_RULERS.get(sixth_sign or "")) if sixth_sign else None
        twelfth_ruler = _planet_key(_TRADITIONAL_RULERS.get(twelfth_sign or "")) if twelfth_sign else None
    else:
        sixth_ruler = twelfth_ruler = None
    focus_keys = {key for key in (sixth_ruler, twelfth_ruler, "moon", "saturn", "mars") if key and key in bodies}
    links = _natal_close_links(core, system, bodies, focus_keys, limit=2)
    if links:
        balance_body = " ".join(item["body"] for item in links)
        balance_evidence = " ".join(item["evidence"] for item in links)
        balance_body += " Read these as prompts to balance effort with recovery, not as health predictions."
    elif not use_houses:
        balance_body = "Without reliable house placements, the chart cannot connect daily routine and retreat through their rulers. Keep ordinary routines and restorative time in view as practical priorities."
        balance_evidence = "House rulers and house-based contacts omitted because the birth time is unknown or not used."
    else:
        balance_body = "The available chart evidence does not show a close selected relationship between the 6th- and 12th-house rulers or the Moon and Saturn. Their separate placements still describe routine and rest themes; a direct link is not assumed."
        balance_evidence = "No close selected natal link among the 6th/12th-house rulers, Moon and Saturn."
    balance_action = "Choose a routine that is repeatable on an ordinary day, and schedule a realistic stopping point as deliberately as the work itself."
    note = "This section offers reflective themes for sustainable habits and personal balance; it is not a medical assessment or treatment advice."
    if ctx["precision"] == "approximate" and use_houses:
        note += " House references use the supplied approximate birth time and may shift if it differs from the recorded time."
    return {
        "sections": [
            {"title": "Daily rhythm and sustainable habits", "body": sixth_body, "evidence": sixth_evidence, "integration": sixth_action},
            {"title": "Rest, retreat and restoration", "body": twelfth_body, "evidence": twelfth_evidence, "integration": twelfth_action},
            {"title": "Balancing effort with recovery", "body": balance_body, "evidence": balance_evidence, "integration": balance_action},
        ],
        "note": note,
    }


def _natal_nodal_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Describe the calculated North/South Node axis as a developmental theme."""
    from .constants import sign_name_from_lon

    ctx = _natal_house_context(core, system, timed_chart, header)
    bodies, use_houses = ctx["bodies"], ctx["use_houses"]
    body_house, placement = ctx["body_house"], ctx["placement"]
    system = ctx["system"]
    north_key = next((key for key in ("northnode", "truenode", "meannode", "rahu") if key in bodies), None)
    south_key = next((key for key in ("southnode", "ketu") if key in bodies), None)
    north = bodies.get(north_key) if north_key else None
    south = bodies.get(south_key) if south_key else None
    derived_south = bool(south and south.get("derived_from_north_node"))
    derived_north = False
    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )

    def opposite_node(source: dict[str, Any], name: str) -> dict[str, Any] | None:
        longitude = source.get("lon")
        source_sign = str(source.get("sign") or "")
        opposite: dict[str, Any] = {"name": name, "derived_from_opposite_node": True}
        if longitude is not None:
            try:
                source_longitude = float(longitude)
                if not isfinite(source_longitude):
                    return None
                opposite_longitude = (source_longitude + 180.0) % 360.0
            except (TypeError, ValueError, OverflowError):
                return None
            opposite["lon"] = opposite_longitude
            opposite["sign"] = sign_name_from_lon(opposite_longitude)
        elif source_sign in signs:
            opposite["sign"] = signs[(signs.index(source_sign) + 6) % 12]
        else:
            return None
        source_house = body_house(source)
        if source_house and 1 <= source_house <= 12:
            opposite["house"] = ((source_house - 1 + 6) % 12) + 1
        return opposite

    if north and not south:
        south = opposite_node(north, "SouthNode")
        derived_south = south is not None
    elif south and not north:
        north = opposite_node(south, "NorthNode")
        derived_north = north is not None

    def node_sign(body: dict[str, Any] | None) -> str | None:
        if not body:
            return None
        if body.get("lon") is not None:
            try:
                longitude = float(body["lon"])
                if isfinite(longitude):
                    return sign_name_from_lon(longitude)
            except (TypeError, ValueError, OverflowError):
                pass
        if body.get("sign") in signs:
            return str(body["sign"])
        return None

    def node_location(body: dict[str, Any] | None) -> str:
        if not body:
            return "placement unavailable"
        name = _body_name(body.get("name"), system)
        sign = node_sign(body) or "an unavailable sign"
        is_derived = body.get("derived_from_opposite_node") or body.get("derived_from_north_node")
        number = body.get("house") if is_derived and use_houses else body_house(body)
        return f"{name} in {sign}" + (f", {_ordinal(int(number))} house" if number else "")

    north_sign, south_sign = node_sign(north), node_sign(south)
    north_name = _body_name(north.get("name") if north else "NorthNode", system)
    south_name = _body_name(south.get("name") if south else "SouthNode", system)
    north_house = body_house(north)
    south_house = body_house(south) if not derived_south else int(south["house"]) if use_houses and south.get("house") else None
    if derived_north and north and use_houses and north.get("house"):
        north_house = int(north["house"])
    north_ruler_name = _TRADITIONAL_RULERS.get(north_sign or "")
    south_ruler_name = _TRADITIONAL_RULERS.get(south_sign or "")
    north_ruler_key = _planet_key(north_ruler_name) if north_ruler_name else None
    south_ruler_key = _planet_key(south_ruler_name) if south_ruler_name else None
    north_ruler = bodies.get(north_ruler_key) if north_ruler_key else None
    south_ruler = bodies.get(south_ruler_key) if south_ruler_key else None

    if north:
        north_body = f"{node_location(north)} frames a developing direction through {_SIGN_THEMES.get(north_sign or '', 'the sign themes shown by this node')}."
        if north_house:
            north_body += f" In the {_ordinal(north_house)} house, this direction involves {_HOUSE_THEMES.get(north_house, 'that area of life')}."
        if north_ruler_name and north_ruler:
            north_body += f" The sign's {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(north_ruler_key)}, links that development with {_HOUSE_THEMES.get(ctx['body_house'](north_ruler), 'its sign themes')}."
        elif north_ruler_name:
            north_body += f" Its sign ruler is {north_ruler_name}, whose placement is unavailable."
        if derived_north:
            north_body += " This opposing node position is calculated from the supplied South Node longitude or sign (Ketu)."
        north_evidence = node_location(north) + (f"; ruler: {placement(north_ruler_key)}." if north_ruler_name and north_ruler else ".")
        if derived_north:
            north_evidence += " North Node/Rahu is the calculated opposite point."
    else:
        north_body = "A North Node or Rahu placement is unavailable, so a directional theme cannot be assessed."
        north_evidence = "North Node/Rahu placement unavailable."

    if south:
        south_name = _body_name(south.get("name") or "SouthNode", system)
        south_body = f"{node_location(south)} describes familiar patterns or qualities that may feel easier to rely on: {_SIGN_THEMES.get(south_sign or '', 'the sign themes shown by this node')}."
        if south_house:
            south_body += f" The {_ordinal(south_house)} house places this familiarity in {_HOUSE_THEMES.get(south_house, 'that area of life')}."
        if south_ruler_name and south_ruler:
            south_body += f" Its sign {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(south_ruler_key)}, connects that pattern with {_HOUSE_THEMES.get(ctx['body_house'](south_ruler), 'its sign themes')}."
        if derived_south:
            south_body += " This opposing node position is calculated from the supplied North Node longitude or sign (Rahu)."
        south_evidence = node_location(south) + (f"; ruler: {placement(south_ruler_key)}." if south_ruler_name and south_ruler else ".")
        if derived_south:
            south_evidence += " South Node/Ketu is the calculated opposite point."
    else:
        south_name = _body_name("SouthNode", system)
        south_body = f"{south_name} placement is unavailable, so the complementary side of the nodal axis cannot be interpreted."
        south_evidence = f"{south_name} placement unavailable."

    axis_consistent: bool | None = None
    if north and south:
        try:
            if north.get("lon") is not None and south.get("lon") is not None:
                north_lon, south_lon = float(north["lon"]), float(south["lon"])
                if isfinite(north_lon) and isfinite(south_lon):
                    separation = abs((north_lon - south_lon + 180.0) % 360.0 - 180.0)
                    axis_consistent = abs(separation - 180.0) <= 0.05
            elif north_sign and south_sign and north_sign in signs and south_sign in signs:
                axis_consistent = (signs.index(south_sign) - signs.index(north_sign)) % 12 == 6
            if axis_consistent is True and north_house and south_house:
                axis_consistent = ((north_house - 1 + 6) % 12) + 1 == south_house
        except (TypeError, ValueError, OverflowError):
            axis_consistent = None

    axis_body = (
        f"The {north_name if north else 'North Node'} and {south_name if south else 'South Node'} describe opposing signs and houses along one axis. "
        "The developmental reading is about balancing what is familiar with what asks for practice; it does not require rejecting familiar strengths or treating a life path as fixed."
    )
    if north_sign and south_sign:
        axis_body += f" Here, {_SIGN_THEMES.get(north_sign, north_sign)} meets {_SIGN_THEMES.get(south_sign, south_sign)}."
    if north_house and south_house:
        axis_body += f" The {_ordinal(north_house)} and {_ordinal(south_house)} houses show the life areas where that balance is most visible."

    axis_evidence = f"North/South signs: {north_sign or 'unavailable'} / {south_sign or 'unavailable'}"
    if north_house and south_house:
        axis_evidence += f"; houses: {north_house} / {south_house}"
    axis_evidence += "."
    if axis_consistent is False:
        axis_body = (
            "The supplied North and South Node placements do not form an opposing axis, so a combined developmental interpretation is omitted. "
            "The individual placements above are retained as supplied chart references."
        )
        axis_evidence += " The supplied node longitudes or signs are not opposite; no combined axis inference is made."
    elif system == "vedic":
        axis_evidence += " Interpretation uses the Rahu-Ketu sign/house axis and its sign lords."
        axis_body += " Nodal aspects are not used as a separate classical graha-drishti rule in this reading."
    else:
        node_keys = {key for key in (north_key, "northnode", "truenode", "meannode", "southnode") if key}
        aspects = []
        for raw in core.get("aspects") or []:
            if not isinstance(raw, dict):
                continue
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if not ({p1, p2} & node_keys):
                continue
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not 0 <= orb <= 6:
                continue
            kind = str(raw.get("type") or raw.get("aspect") or "contact").replace("_", " ").casefold()
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in _NATAL_ASPECT_ANGLES or not _valid_natal_aspect_measurement(p1, p2, kind, orb, bodies):
                continue
            other_key = p2 if p1 in node_keys else p1
            other = bodies.get(other_key)
            other_name = _body_name((other or {}).get("name") or other_key, system)
            aspects.append((orb, kind, other_name))
        aspects.sort()
        if aspects:
            orb, kind, other_name = aspects[0]
            axis_body += f" A measured {kind} from the nodal axis to {other_name} adds another chart theme to consider."
            axis_evidence += f" Closest selected node contact: {kind} {other_name}, orb {orb:.2f} degrees."
        else:
            axis_body += " No close measured natal aspect to the nodes is selected here; the signs, houses and their rulers carry the reading."
            axis_evidence += " No selected close measured natal node aspect."
    note = "The nodal axis is presented as a symbolic developmental framework, not a fixed destiny or a prediction of events."
    if not use_houses:
        note += " Sign-based themes are retained; house placements and house-ruler conclusions are omitted because a reliable birth time is unavailable."
    elif ctx["precision"] == "approximate":
        note += " House references use the supplied approximate birth time and may change if it differs from the recorded time."
    return {
        "sections": [
            {"title": "The North Node and developmental direction", "body": north_body, "evidence": north_evidence, "integration": "Choose one unfamiliar but constructive practice that helps you build the qualities named here."},
            {"title": "The South Node and familiar strengths", "body": south_body, "evidence": south_evidence, "integration": "Keep the skills that serve you, while noticing when a familiar response closes off another useful option."},
            {"title": "Working with the whole nodal axis", "body": axis_body, "evidence": axis_evidence, "integration": "When old and new priorities compete, ask what each protects and choose a small step that honors both where possible."},
        ],
        "note": note,
    }


def _natal_twelve_houses_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Explain all calculable house rulers and the life areas their placements connect."""
    ctx = _natal_house_context(core, system, timed_chart, header)
    bodies, use_houses = ctx["bodies"], ctx["use_houses"]
    house_sign, body_house, placement = ctx["house_sign"], ctx["body_house"], ctx["placement"]
    system = ctx["system"]
    if not use_houses:
        rows = [[_ordinal(number), _HOUSE_THEMES[number], "Not assessed without a reliable birth time"] for number in range(1, 13)]
        return {
            "sections": [{
                "title": "Birth-time limitation for house rulers",
                "body": "All twelve house topics are listed for reference, but house signs, rulers and planet-to-house links depend on an accurate birth time. This report therefore does not assign personal rulers or house placements.",
                "evidence": "House cusps and house placements omitted because the birth time is unknown or not used.",
                "integration": "Use the house topics as general reflection prompts until a reliable birth time is available.",
            }],
            "reference_rows": rows,
            "use_houses": False,
            "note": "General house meanings are shown for orientation; no personalized house-based conclusions are made.",
        }

    allowed = _natal_house_occupant_keys(system)
    house_rows = []
    ownership: dict[str, list[int]] = {}
    ruler_for_house: dict[int, str] = {}
    for number in range(1, 13):
        sign = house_sign(number)
        ruler_name = _TRADITIONAL_RULERS.get(sign or "")
        ruler_key = _planet_key(ruler_name) if ruler_name else None
        if ruler_key:
            ownership.setdefault(ruler_key, []).append(number)
            ruler_for_house[number] = ruler_key
        ruler = bodies.get(ruler_key) if ruler_key else None
        title = f"{_ordinal(number)} house" + (f" in {sign}" if sign else "")
        if not sign:
            body = f"The calculated {_ordinal(number)}-house cusp or Whole Sign starting sign is unavailable. Its general area is {_HOUSE_THEMES[number]}, but the sign and ruler cannot be confirmed."
            evidence = f"House {number} sign and ruler unavailable."
        else:
            house_phrase = f"The {_ordinal(number)} Whole Sign house is {sign}" if ctx["house_system"] == "whole_sign" else f"The {_ordinal(number)} house begins in {sign}"
            body = f"{house_phrase} and concerns {_HOUSE_THEMES[number]}. Its sign brings {_SIGN_THEMES.get(sign, 'its sign themes')} into this area."
            evidence = f"House {number} sign: {sign}."
            if ruler_name and ruler:
                ruler_house = body_house(ruler)
                body += f" Its {'lord' if system == 'vedic' else 'traditional ruler'}, {placement(ruler_key)}, connects this house with "
                body += _HOUSE_THEMES.get(ruler_house, "the themes of its sign") + "."
                evidence += f" Ruler {ruler_name}: {placement(ruler_key)}."
            elif ruler_name:
                body += f" Its ruler is {ruler_name}, but the ruler's calculated placement is unavailable."
                evidence += f" Ruler: {ruler_name}; placement unavailable."
            occupants = [
                (key, item) for key, item in bodies.items()
                if body_house(item) == number and key in allowed
            ]
            if occupants:
                listed = [placement(key) for key, _ in occupants[:4]]
                body += " Listed placements in this house include " + _join_names(listed) + "."
                evidence += " Occupants: " + _join_names(listed) + "."
        house_rows.append({
            "title": title,
            "body": body,
            "evidence": evidence,
            "integration": _HOUSE_QUESTIONS[number],
        })

    repeated = [(key, numbers) for key, numbers in ownership.items() if len(numbers) > 1 and key in bodies]
    sections = []
    if repeated:
        repeated.sort(key=lambda item: (-len(item[1]), item[0]))
        summaries, evidence_bits = [], []
        repeated_to_show = (
            repeated
            if _is_western_placidus(core, system, header)
            else repeated[:4]
        )
        for key, numbers in repeated_to_show:
            label = _body_name(bodies[key].get("name") or key, system)
            ruled = _join_names([f"{_ordinal(number)} house ({_HOUSE_THEMES[number]})" for number in numbers])
            ruler_house = body_house(bodies[key])
            ruler_location = str(bodies[key].get("sign") or "an unavailable sign")
            if ruler_house:
                ruler_location += f", {_ordinal(ruler_house)} house"
            destination = _HOUSE_THEMES.get(ruler_house, "the ruler's sign themes")
            summaries.append(
                f"{label} rules {ruled}; its placement in {ruler_location} "
                f"links these topics with {destination}"
            )
            evidence_bits.append(f"{label} rules houses {', '.join(str(number) for number in numbers)} and is placed at {placement(key)}")
        sections.append({
            "title": "Where several life areas share a ruler",
            "body": ". ".join(summaries) + ". These are chart links between topics, not fixed outcomes.",
            "evidence": ". ".join(evidence_bits) + ".",
            "integration": "When two areas compete for attention, look for the shared planet's placement to identify where the chart links them.",
        })
    sections.extend(house_rows)
    note = "House rulers show symbolic connections between life areas; they do not establish that an event will occur."
    if ctx["precision"] == "approximate":
        note += " House references use the supplied approximate birth time and may change if it differs from the recorded time."
    return {"sections": sections, "reference_rows": [], "use_houses": True, "note": note}


def _natal_communication_reading(
    core: dict[str, Any], system: str, timed_chart: bool,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret Mercury and the learning axis from calculated placements."""
    from .constants import sign_name_from_lon

    header = header or {}
    system = str(system or "western").casefold()
    precision = str(header.get("birth_time_precision") or "").casefold()
    use_houses = timed_chart and header.get("time_known", True) is not False and precision != "unknown"
    meta = core.get("meta") or {}
    house_system = str(meta.get("house_system") or header.get("house_system") or "").casefold()
    house_system = house_system.replace("-", "_").replace(" ", "_")
    houses = list(core.get("houses") or [])
    angles = core.get("angles") or {}
    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
        "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}

    def body_house(body: dict[str, Any] | None) -> int | None:
        if not use_houses or not body or body.get("house") is None:
            return None
        try:
            return int(float(body["house"]))
        except (TypeError, ValueError, OverflowError):
            return None

    def placement(key: str) -> str:
        body = bodies.get(key)
        if not body:
            return f"{key.title()} placement unavailable"
        name = _body_name(body.get("name") or key, system)
        text = f"{name} in {body.get('sign') or 'an unavailable sign'}"
        number = body_house(body)
        return text + (f", {_ordinal(number)} house" if number else "")

    def house_sign(number: int) -> str | None:
        if not use_houses:
            return None
        for item in houses:
            try:
                item_number = int(float(item.get("num") or item.get("house") or 0))
                if item_number == number and item.get("cusp_lon") is not None:
                    return sign_name_from_lon(float(item["cusp_lon"]))
            except (TypeError, ValueError, OverflowError):
                continue
        if house_system == "whole_sign" and angles.get("ascendant") is not None:
            asc_sign = sign_name_from_lon(float(angles["ascendant"]))
            return signs[(signs.index(asc_sign) + number - 1) % 12]
        return None

    mercury = bodies.get("mercury")
    mercury_sign = str((mercury or {}).get("sign") or "")
    mercury_house = body_house(mercury)
    mercury_title = "Mercury's sign, house and condition"
    if mercury:
        sign_style = {
            "Aries": "direct questions and quick decisions",
            "Taurus": "steady learning through practical examples",
            "Gemini": "curiosity, comparison and active exchange",
            "Cancer": "context, memory and personal meaning",
            "Leo": "expressive explanation and clear presentation",
            "Virgo": "careful distinctions, detail and revision",
            "Libra": "dialogue, comparison and weighing perspectives",
            "Scorpio": "focused inquiry and reading beneath the surface",
            "Sagittarius": "big-picture understanding and connecting ideas",
            "Capricorn": "structured thought and stepwise learning",
            "Aquarius": "systems thinking and independent viewpoints",
            "Pisces": "association, imagination and intuitive links",
        }.get(mercury_sign, "the sign-based style of processing information")
        motion = mercury.get("retro")
        motion_text = "retrograde" if motion is True else "direct" if motion is False else "motion not specified"
        mercury_body = (
            f"With {placement('mercury')}, your thinking and communication style may be shaped by {sign_style}. "
            f"Mercury is {motion_text}; this describes its calculated motion and does not by itself determine ability."
        )
        if mercury_house:
            mercury_body += (
                f" Its {_ordinal(mercury_house)}-house placement connects these skills with "
                f"{_HOUSE_THEMES.get(mercury_house, 'that area of life')}."
            )
        mercury_evidence = f"{placement('mercury')}; motion: {motion_text}."
        mercury_integration = "For an important decision, write down the key facts, the assumptions and the question that still needs an answer."
    else:
        mercury_body = "Mercury's placement is unavailable, so no chart-specific thinking style is inferred."
        mercury_evidence = "Mercury placement unavailable."
        mercury_integration = "Separate confirmed information from assumptions before making an important decision."

    # Mercury's natal contacts must come from the selected system's own evidence.
    contact_body = "No qualifying connection to Mercury is available in the supplied chart evidence."
    contact_evidence = "No measured Mercury aspect or applicable Vedic graha drishti was supplied."
    contact_integration = "When views differ, restate what was agreed and what still needs clarification."
    contact_title = "Mercury and its measured connections"
    if system == "vedic" and mercury:
        sign_index = {sign: index for index, sign in enumerate(signs)}
        special_offsets = {"mars": {4, 7, 8}, "jupiter": {5, 7, 9}, "saturn": {3, 7, 10}}
        drishti = []
        for source_key, source in bodies.items():
            source_sign = str(source.get("sign") or "")
            if source_key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}:
                continue
            if source_key == "mercury" or source_sign not in sign_index or mercury_sign not in sign_index:
                continue
            count = ((sign_index[mercury_sign] - sign_index[source_sign]) % 12) + 1
            if count in special_offsets.get(source_key, {7}):
                drishti.append((count not in special_offsets.get(source_key, set()), -_ASPECT_PLANET_PRIORITY.get(source_key, 0.0), source_key, count))
        if drishti:
            _, _, source_key, count = min(drishti)
            source_name = _body_name(bodies[source_key].get("name") or source_key, system)
            contact_title = f"Mercury and {source_name}"
            contact_body = (
                f"{source_name}'s {_ordinal(count)}-sign graha drishti reaches Mercury, linking "
                f"{_PLANET_THEMES.get(source_key, 'its planetary themes')} with communication and learning. "
                "In Jyotisha this is a sign-based relationship, not a degree-exact Western aspect."
            )
            contact_evidence = (
                f"{source_name} in {bodies[source_key].get('sign')} casts a {_ordinal(count)}-sign graha drishti "
                f"to Mercury in {mercury_sign}; sign-based, not degree-exact."
            )
            contact_integration = "Use the exchange to test an idea against evidence and make the next step explicit."
        else:
            same_sign = [
                key for key, body in bodies.items()
                if key in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
                and key != "mercury"
                and body.get("sign")
                and body.get("sign") == mercury_sign
            ]
            if same_sign:
                source_key = max(same_sign, key=lambda key: _ASPECT_PLANET_PRIORITY.get(key, 0.0))
                source_name = _body_name(bodies[source_key].get("name") or source_key, system)
                contact_title = f"Mercury and {source_name}"
                contact_body = (
                    f"Mercury and {source_name} share {mercury_sign}, associating communication and learning "
                    "with that planet's themes by sign. This is not a degree-exact conjunction."
                )
                contact_evidence = (
                    f"Mercury and {source_name} are both in {mercury_sign}; "
                    "sign-based association, not a degree-exact conjunction."
                )
                contact_integration = "Use the shared emphasis to check what you know, what you infer and what still needs clarification."
    elif mercury:
        contacts = []
        for raw in core.get("aspects") or []:
            p1 = _planet_key(raw.get("p1") or raw.get("planet1") or raw.get("body1"))
            p2 = _planet_key(raw.get("p2") or raw.get("planet2") or raw.get("body2"))
            if "mercury" not in {p1, p2} or p1 == p2:
                continue
            other = p2 if p1 == "mercury" else p1
            kind = str(raw.get("type") or raw.get("aspect") or "").casefold().replace("_", " ")
            if kind == "inconjunct":
                kind = "quincunx"
            if kind not in {"conjunction", "sextile", "square", "trine", "opposition", "quincunx"}:
                continue
            try:
                orb = float(raw.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if (
                not 0 <= orb <= 6
                or other not in bodies
                or not _valid_natal_aspect_measurement("mercury", other, kind, orb, bodies)
            ):
                continue
            rank = {"saturn": 0, "mars": 1, "jupiter": 2, "moon": 3, "sun": 4}.get(other, 5)
            contacts.append((rank, orb, other, kind))
        contacts.sort()
        if contacts:
            _, orb, other, kind = contacts[0]
            other_name = _body_name(bodies[other].get("name") or other, system)
            contact_title = f"Mercury and {other_name}"
            aspect_styles = {
                "conjunction": "their themes operate closely together, so clear definitions help ideas become usable",
                "sextile": "their themes can cooperate when you make room for discussion and practice",
                "square": "their different demands can sharpen thinking, though it helps to slow down and check assumptions",
                "trine": "their themes can support fluent exchange, while accuracy still benefits from review",
                "opposition": "their differing viewpoints call for listening and a deliberate exchange of information",
                "quincunx": "their different rhythms may require adjustments in how information is gathered and shared",
            }
            title_name = "Saturn" if other == "saturn" else other_name
            contact_body = (
                f"Mercury {kind} {other_name} connects communication and learning with "
                f"{_PLANET_THEMES.get(other, 'the other planet’s themes')}; {aspect_styles[kind]}."
            )
            contact_evidence = f"Mercury {kind} {title_name}, orb {orb:.2f} degrees."
            contact_integration = "Before drawing a conclusion, state the evidence, the concern it raises and what would resolve the question."

    # House rulers add the setting for formal learning, everyday exchange and wider study.
    if not use_houses:
        axis_body = (
            "The birth time is not treated as reliable, so the 3rd and 9th houses, their signs and their rulers are omitted. "
            "The sign-based Mercury reading remains available without house claims."
        )
        axis_evidence = "3rd- and 9th-house references omitted because the birth time is unknown or not used."
        axis_integration = "Choose a learning method that suits the question: short practice for a concrete skill, broader reading for context."
    else:
        third_sign, ninth_sign = house_sign(3), house_sign(9)
        third_ruler_name = _TRADITIONAL_RULERS.get(third_sign or "")
        ninth_ruler_name = _TRADITIONAL_RULERS.get(ninth_sign or "")
        third_ruler_key = _planet_key(third_ruler_name) if third_ruler_name else None
        ninth_ruler_key = _planet_key(ninth_ruler_name) if ninth_ruler_name else None
        third_ruler = bodies.get(third_ruler_key) if third_ruler_key else None
        ninth_ruler = bodies.get(ninth_ruler_key) if ninth_ruler_key else None
        if third_sign and ninth_sign:
            third_sentence = f"The 3rd house in {third_sign} concerns communication, everyday learning and practical exchange"
            if third_ruler_name and third_ruler:
                third_sentence += f"; its ruler, {placement(third_ruler_key)}, links these themes with {_HOUSE_THEMES.get(body_house(third_ruler), 'its sign themes')}"
            ninth_sentence = f"The 9th house in {ninth_sign} concerns advanced learning, teaching and wider perspectives"
            if ninth_ruler_name and ninth_ruler:
                ninth_sentence += f"; its ruler, {placement(ninth_ruler_key)}, connects those aims with {_HOUSE_THEMES.get(body_house(ninth_ruler), 'its sign themes')}"
            axis_body = f"{third_sentence}. {ninth_sentence}. These house links describe learning contexts; they do not measure intelligence or qualifications."
            axis_evidence = (
                f"3rd house in {third_sign}"
                + (f"; ruler: {placement(third_ruler_key)}" if third_ruler_name and third_ruler else "")
                + f". 9th house in {ninth_sign}"
                + (f"; ruler: {placement(ninth_ruler_key)}" if ninth_ruler_name and ninth_ruler else "")
                + "."
            )
        else:
            axis_body = "One or both learning-house cusps are unavailable, so their signs and rulers cannot be confirmed."
            axis_evidence = "3rd- or 9th-house cusp unavailable."
        axis_integration = "Pair close reading or practice with periodic review of the wider goal and the sources you rely on."

    sections = [
        {"title": mercury_title, "body": mercury_body, "evidence": mercury_evidence, "integration": mercury_integration},
        {"title": contact_title, "body": contact_body, "evidence": contact_evidence, "integration": contact_integration},
        {"title": "The 3rd and 9th houses as a learning axis", "body": axis_body, "evidence": axis_evidence, "integration": axis_integration},
    ]
    note = "Mercury and the learning houses describe symbolic approaches to communication and study, not a measure of intelligence or a substitute for training."
    if precision == "approximate" and use_houses:
        note += " House references use the supplied approximate birth time and may change if the actual time differs."
    return {"sections": sections, "note": note, "use_houses": use_houses}


def _natal_big_three(viewmodel: dict[str, Any], timed_chart: bool) -> dict[str, Any]:
    """Create a concise Big Three reading from supplied natal positions and aspects."""
    from .constants import sign_name_from_lon

    core = viewmodel.get("core_chart") or {}
    header = viewmodel.get("header") or {}
    timed_chart = _uses_timed_chart(header, timed_chart)
    system = str(header.get("system") or "western").casefold()
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    sun = bodies.get("sun")
    moon = bodies.get("moon")
    asc_longitude = (core.get("angles") or {}).get("ascendant") if timed_chart else None
    asc_sign = sign_name_from_lon(float(asc_longitude)) if asc_longitude is not None else None
    chart_ruler = _TRADITIONAL_RULERS.get(asc_sign) if asc_sign else None
    ruler_body = bodies.get(_planet_key(chart_ruler)) if chart_ruler else None

    def house_phrase(body: dict[str, Any] | None) -> tuple[str, str]:
        if not timed_chart or not body or body.get("house") is None:
            return "", ""
        try:
            number = int(body["house"])
        except (TypeError, ValueError):
            return "", ""
        return f", {_ordinal(number)} house", f"In the {_ordinal(number)} house, this focus is lived through {_HOUSE_THEMES.get(number, 'that area of life')}"

    components: list[tuple[str, str]] = []
    sun_sign = str((sun or {}).get("sign") or "")
    moon_sign = str((moon or {}).get("sign") or "")
    sun_house_title, sun_house_clause = house_phrase(sun)
    moon_house_title, moon_house_clause = house_phrase(moon)
    if sun and sun_sign:
        ruled = _natal_house_rulerships(core, "Sun", timed_chart)
        rulership_clause = ""
        if ruled:
            house_list = f"the {_ordinal(ruled[0])} house" if len(ruled) == 1 else f"houses {_join_names([str(number) for number in ruled])}"
            themes = ", ".join(_HOUSE_RULERSHIP_THEMES.get(number, "related topics") for number in ruled)
            rulership_clause = f" The Sun also rules {house_list}, linking this direction with {themes}."
        body = (
            f"The Sun describes conscious direction and agency. In {sun_sign}, it emphasizes "
            f"{_SUN_SIGN_FOCUS.get(sun_sign, 'the qualities of this sign')}."
        )
        if sun_house_clause:
            body += f" {sun_house_clause}."
        body += rulership_clause
        components.append((f"Sun in {sun_sign}{sun_house_title}", body))
    else:
        components.append(("Sun", "A Sun placement was not available in the calculated chart."))

    if moon and moon_sign:
        ruled = _natal_house_rulerships(core, "Moon", timed_chart)
        rulership_clause = ""
        if ruled:
            house_list = f"the {_ordinal(ruled[0])} house" if len(ruled) == 1 else f"houses {_join_names([str(number) for number in ruled])}"
            themes = ", ".join(_HOUSE_RULERSHIP_THEMES.get(number, "related topics") for number in ruled)
            rulership_clause = f" The Moon also rules {house_list}, linking emotional needs with {themes}."
        body = (
            "The Moon describes habitual responses and what can support emotional steadiness. "
            f"In {moon_sign}, that steadiness may be supported by {_MOON_NEEDS.get(moon_sign, 'the needs associated with this sign')}."
        )
        if moon_house_clause:
            body += f" {moon_house_clause}."
        body += rulership_clause
        components.append((f"Moon in {moon_sign}{moon_house_title}", body))
    else:
        components.append(("Moon", "A Moon placement was not available in the calculated chart."))

    if asc_sign:
        approach = f"{asc_sign} rising may approach unfamiliar situations by {_ASC_APPROACH.get(asc_sign, 'using the style associated with this sign')}."
        ruler_text = ""
        if ruler_body:
            ruler_sign = str(ruler_body.get("sign") or "")
            ruler_house_title, ruler_house_clause = house_phrase(ruler_body)
            ruler_text = f" Its traditional ruler, {chart_ruler}, is in {ruler_sign}{ruler_house_title}"
            if ruler_house_clause:
                ruler_text += f", connecting this approach with {_HOUSE_THEMES.get(int(ruler_body['house']), 'that area of life')}"
            ruler_text += "."
        components.append((f"{asc_sign} Ascendant", "The Ascendant describes the first approach to new situations and the style of meeting the world. " + approach + ruler_text))
    else:
        limitation = _birth_time_limitation_text(header) or "The birth time is unknown; the Ascendant and outward approach cannot be assessed reliably."
        components.append(("Ascendant", limitation))

    if sun and moon and sun_sign and moon_sign and asc_sign:
        if sun_sign == asc_sign:
            opening = f"The Sun and Ascendant are both in {sun_sign}, so conscious identity and first approach share an emphasis on {_SUN_SIGN_FOCUS.get(sun_sign, 'this sign’s qualities')}."
        else:
            opening = f"The Sun in {sun_sign} and {asc_sign} Ascendant bring different sign qualities to conscious identity and first approach: {_SUN_SIGN_FOCUS.get(sun_sign, 'the Sun’s sign themes')} alongside {_ASC_APPROACH.get(asc_sign, 'the Ascendant’s sign themes')}."
        integration = (
            f"{opening} The Moon in {moon_sign} shows what may support emotional steadiness, "
            f"including {_MOON_NEEDS.get(moon_sign, 'the needs associated with this sign')}"
        )
        if timed_chart and moon.get("house"):
            number = int(moon["house"])
            integration += f" in areas connected with {_HOUSE_THEMES.get(number, 'that house')}"
        integration += "."
        if ruler_body:
            ruler_house = ruler_body.get("house") if timed_chart else None
            if ruler_house:
                integration += f" The Ascendant's ruler, {chart_ruler}, places an additional emphasis on {_HOUSE_THEMES.get(int(ruler_house), 'its house themes')}"
                if ruler_body.get("sign"):
                    integration += f" through {ruler_body['sign']}"
                integration += "."
        integration += " Taken together, these placements describe how direction, emotional response and outward approach may work together; they are reflective themes, not fixed traits."
    elif sun and moon and sun_sign and moon_sign:
        integration = (
            f"The Sun in {sun_sign} describes a direction shaped by {_SUN_SIGN_FOCUS.get(sun_sign, 'this sign’s qualities')}; "
            f"the Moon in {moon_sign} describes emotional needs around {_MOON_NEEDS.get(moon_sign, 'this sign’s qualities')}. "
            "Without a reliable birth time, no Ascendant or house-based interaction is included."
        )
    else:
        integration = "Only the calculated placements available for this chart are described; missing points are not inferred."

    anchor_aspects = _natal_anchor_aspects(core, system)
    if anchor_aspects:
        integration += " " + " ".join(anchor_aspects)
    if asc_sign and ruler_body and sun_sign and moon_sign:
        question = f"How can you express {_SUN_SIGN_FOCUS.get(sun_sign, 'your chosen direction')}, respect the Moon's need for {_MOON_NEEDS.get(moon_sign, 'emotional steadiness')}, and make room for responsibilities linked with {chart_ruler}'s placement?"
    elif sun and moon and sun_sign and moon_sign:
        question = f"What helps your Sun's direction in {sun_sign} and Moon's need for {_MOON_NEEDS.get(moon_sign, 'emotional steadiness')} support one another?"
    else:
        question = "Which parts of this chart description feel useful to reflect on in your own experience?"
    return {"components": components, "integration": integration, "question": question}


_CLASSICAL_PLANETS = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
_WESTERN_TEN_PLANETS = (*_CLASSICAL_PLANETS, "Uranus", "Neptune", "Pluto")
_ELEMENT_WORDS = {
    "fire": "initiative and energy", "earth": "practicality and tangible results",
    "air": "ideas, exchange and perspective", "water": "feeling, sensitivity and connection",
}
_MODALITY_WORDS = {
    "cardinal": "starting and initiating", "fixed": "sustaining and consolidating",
    "mutable": "adapting and transitioning",
}


def _sun_altitude_degrees(
    sun_longitude: float, sun_latitude: float, moment_utc: datetime,
    latitude: float, longitude: float,
) -> float:
    """Estimate geometric solar altitude from the calculated natal Sun position."""
    jd = moment_utc.timestamp() / 86400.0 + 2440587.5
    centuries = (jd - 2451545.0) / 36525.0
    gmst = (
        280.46061837 + 360.98564736629 * (jd - 2451545.0)
        + 0.000387933 * centuries**2 - centuries**3 / 38710000.0
    ) % 360.0
    local_sidereal = (gmst + longitude) % 360.0
    obliquity = radians(23.439291 - 0.0130042 * centuries)
    lam, beta = radians(sun_longitude % 360.0), radians(sun_latitude)
    x = cos(beta) * cos(lam)
    y = cos(beta) * sin(lam) * cos(obliquity) - sin(beta) * sin(obliquity)
    z = cos(beta) * sin(lam) * sin(obliquity) + sin(beta) * cos(obliquity)
    right_ascension = (degrees(atan2(y, x)) + 360.0) % 360.0
    declination = degrees(asin(max(-1.0, min(1.0, z))))
    hour_angle = radians((local_sidereal - right_ascension + 180.0) % 360.0 - 180.0)
    lat, dec = radians(max(-90.0, min(90.0, latitude))), radians(declination)
    sine_altitude = sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(hour_angle)
    return degrees(asin(max(-1.0, min(1.0, sine_altitude))))


def _natal_sect_summary(core: dict[str, Any], header: dict[str, Any]) -> dict[str, Any]:
    """Determine Western day/night sect only when time and location are usable."""
    if str(header.get("system") or "western").casefold() == "vedic":
        return {
            "available": True, "title": "Sect",
            "text": "Day/night sect is a Hellenistic Western technique, so it is not used here as a Vedic strength score. Vedic conditions are summarized through sign status, house placement and motion.",
        }
    if not _uses_timed_chart(header):
        return {
            "available": False, "title": "Day or night chart",
            "text": "Not assessed because the birth time is unknown or its accuracy was not specified. This distinction depends on whether the Sun was above or below the local horizon.",
        }
    sun = next((b for b in core.get("bodies") or [] if _planet_key(b.get("name")) == "sun"), None)
    meta = core.get("meta") or {}
    try:
        if not sun or sun.get("lon") is None:
            raise ValueError("Sun position unavailable")
        local_naive = datetime.combine(
            date_type.fromisoformat(str(header["birth_date"])),
            time_type.fromisoformat(str(header["birth_time"])),
        )
        moment_utc = local_naive.replace(tzinfo=ZoneInfo(str(header["timezone"]))).astimezone(timezone.utc)
        latitude, longitude = float(meta["latitude"]), float(meta["longitude"])
        altitude = _sun_altitude_degrees(
            float(sun["lon"]), float(sun.get("lat") or 0.0), moment_utc,
            latitude, longitude,
        )
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        return {
            "available": False, "title": "Day or night chart",
            "text": "Not assessed because a usable birth time, location or calculated Sun position is unavailable.",
        }

    precision = str(header.get("birth_time_precision") or "").casefold()
    uncertainty = header.get("birth_time_uncertainty_minutes")
    try:
        uncertainty = max(0.0, float(uncertainty)) if uncertainty is not None else None
    except (TypeError, ValueError):
        uncertainty = None
    if precision == "approximate" and uncertainty:
        before = _sun_altitude_degrees(
            float(sun["lon"]), float(sun.get("lat") or 0.0),
            moment_utc - timedelta(minutes=uncertainty), latitude, longitude,
        )
        after = _sun_altitude_degrees(
            float(sun["lon"]), float(sun.get("lat") or 0.0),
            moment_utc + timedelta(minutes=uncertainty), latitude, longitude,
        )
        if min(before, after) <= 0.0 <= max(before, after):
            return {
                "available": True, "title": "Day or night chart",
                "text": f"Birth-time sensitive: the stated uncertainty spans the horizon, so day/night sect cannot be assigned confidently (Sun altitude at the stated time: {altitude:+.1f}°).",
            }
    if abs(altitude) <= 0.25:
        return {
            "available": True, "title": "Day or night chart",
            "text": f"The Sun is very close to the horizon (about {altitude:+.1f}°), so the chart's day/night classification is sensitive to small birth-time or location errors.",
        }
    sect = "day" if altitude > 0 else "night"
    sect_context = (
        "The Sun is the sect light; Jupiter and Saturn belong to the day group, while Venus and Mars belong to the contrary night group."
        if sect == "day" else
        "The Moon is the sect light; Venus and Mars belong to the night group, while Jupiter and Saturn belong to the contrary day group."
    )
    text = (
        f"This is a {sect} chart: the calculated Sun is {abs(altitude):.1f}° "
        f"{'above' if altitude > 0 else 'below'} the local horizon. {sect_context} "
        "Mercury's group depends on its relation to the Sun. This describes the traditional planetary groups; it is not a stand-alone strength rating or a complete sect assessment."
    )
    if precision == "approximate":
        text += " The supplied time is approximate, so treat this classification cautiously if the actual time may differ materially."
    return {"available": True, "title": "Day or night chart", "text": text}


def _natal_strength_condition_data(
    core: dict[str, Any], header: dict[str, Any], timed_chart: bool,
    natal_assessments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build traceable, system-specific dignity, condition and balance summaries."""
    system = str(header.get("system") or "western").casefold()
    precision = str(header.get("birth_time_precision") or "").casefold()
    use_timed_houses = _uses_timed_chart(header, timed_chart)
    natal_assessments = natal_assessments or {}
    combustion_assessments = natal_assessments.get("combustion") or {}
    allowed = {name.casefold() for name in _CLASSICAL_PLANETS}
    bodies = {_planet_key(b.get("name")): b for b in core.get("bodies") or [] if _planet_key(b.get("name")) in allowed}
    rows, dignified, qualified, retrograde, angular = [], [], [], [], []
    for planet in _CLASSICAL_PLANETS:
        body = bodies.get(planet.casefold())
        if not body:
            continue
        sign = str(body.get("sign") or "Unknown sign")
        house = body.get("house") if use_timed_houses else None
        placement = sign + (f", {_ordinal(int(house))} house" if house is not None else "")
        if system == "vedic":
            if _RULERS.get(sign) == planet:
                status = "Own sign"
                dignified.append(f"{planet} in {sign}")
            elif _EXALT.get(planet) == sign:
                status = "Exalted"
                dignified.append(f"{planet} in {sign}")
            elif _FALL.get(planet) == sign:
                status = "Debilitated"
                qualified.append(f"{planet} in {sign}")
            else:
                status = "No special sign status"
        else:
            dignity = _western_dignity_for(planet, sign)
            status = {
                "domicile": "Domicile (own sign)", "exaltation": "Exaltation",
                "detriment": "Detriment", "fall": "Fall",
                "neutral": "No major essential dignity",
            }.get(dignity, "No major essential dignity")
            if dignity in {"domicile", "exaltation"}:
                dignified.append(f"{planet} in {sign}")
            elif dignity in {"detriment", "fall"}:
                qualified.append(f"{planet} in {sign}")
        conditions = []
        if body.get("retro") is True:
            conditions.append("retrograde")
            retrograde.append(planet)
        elif body.get("retro") is False:
            conditions.append("direct")
        combustion = combustion_assessments.get(planet) or {}
        if system == "vedic":
            classification = str(combustion.get("classification") or "").casefold()
            separation = combustion.get("solar_separation_degrees")
            if classification == "combust":
                condition_label = "combust"
                if isinstance(separation, (int, float)):
                    condition_label += f" ({float(separation):.2f}° from Sun)"
                threshold = combustion.get("threshold_degrees")
                if isinstance(threshold, (int, float)):
                    motion_class = str(combustion.get("motion_class") or "").casefold()
                    motion_label = f" {motion_class}-motion" if motion_class in {"direct", "retrograde"} else ""
                    condition_label += f"; {float(threshold):g}°{motion_label} threshold"
                conditions.append(condition_label)
            elif classification == "not_combust":
                conditions.append("not combust under selected rule")
            elif combustion.get("status") not in {None, "not_applicable", "not_configured"}:
                conditions.append("combustion unavailable")
        if house is not None:
            if int(house) in (1, 4, 7, 10):
                conditions.append("kendra house" if system == "vedic" else "angular house")
                angular.append(planet)
            else:
                conditions.append("not angular")
        elif not use_timed_houses:
            conditions.append("house condition omitted; birth time not used")
        rows.append([planet, placement, status, ", ".join(conditions) or "Motion/house condition unavailable"])

    if system == "vedic":
        scheme = (
            "Own sign and exaltation are traditional supportive sign conditions; debilitation can qualify how a planet expresses, "
            "but does not decide its overall strength. House placement and retrograde motion are separate considerations. "
            "Combustion uses the report's configured solar-distance thresholds; traditions vary, and this condition alone does not "
            "determine a planet's overall strength."
        )
        summary = ("Sign-based dignity: " + "; ".join(dignified) + ".") if dignified else "No own-sign or exaltation status was identified among the listed classical grahas. This is one observation, not a negative verdict on the chart."
        if qualified:
            summary += " Debilitation noted for " + "; ".join(qualified) + "."
    else:
        scheme = "Domicile means a planet is in a sign it rules; exaltation is another traditionally supportive sign condition. Detriment and fall describe signs opposite domicile and exaltation, and can make expression less straightforward, not predict failure. Retrograde motion and angular houses are separate considerations."
        summary = ("Traditional sign dignity is present for " + "; ".join(dignified) + ".") if dignified else "No domicile or exaltation appears among the listed traditional planets. That is a neutral finding, not a negative verdict on the chart."
        if qualified:
            summary += " Detriment or fall qualifies " + "; ".join(qualified) + "."
    if retrograde:
        summary += " Retrograde among these planets: " + ", ".join(retrograde) + "."
    combust_planets = [
        planet for planet, item in combustion_assessments.items()
        if str(item.get("classification") or "").casefold() == "combust"
    ] if system == "vedic" else []
    if combust_planets:
        summary += " Combustion is noted for " + ", ".join(combust_planets) + " under the selected solar-distance rule."
    if angular:
        summary += (" Kendra placements: " if system == "vedic" else " Angular placements: ") + ", ".join(angular) + "."
    elif use_timed_houses:
        summary += " No listed classical planet occupies a kendra house." if system == "vedic" else " No listed traditional planet occupies an angular house."
    else:
        summary += " House-based condition is omitted because birth time is not treated as reliable."
    if precision == "approximate" and use_timed_houses:
        summary += " House placements use the stated approximate time and may shift if the actual time differs."

    if system == "vedic" and use_timed_houses:
        from .constants import sign_name_from_lon

        asc_value = (core.get("angles") or {}).get("ascendant")
        asc_longitude = float(asc_value) if asc_value is not None else None
        if asc_longitude is not None:
            asc_sign = sign_name_from_lon(asc_longitude)
            sign_order = list(_RULERS)
            asc_index = sign_order.index(asc_sign)
            condition_planets = list(dict.fromkeys(
                dignified + qualified + combust_planets + retrograde + angular
            ))
            functional_links: list[str] = []
            for planet in condition_planets:
                owned = [
                    house_number for house_number in range(1, 13)
                    if _RULERS.get(sign_order[(asc_index + house_number - 1) % 12]) == planet
                ]
                body = bodies.get(planet.casefold()) or {}
                house = body.get("house")
                if not owned or house is None:
                    continue
                ruled = _join_names([_ordinal(value) + " house" for value in owned])
                functional_links.append(
                    f"{planet} rules the {ruled} and occupies the {_ordinal(int(house))} house"
                )
                if len(functional_links) == 3:
                    break
            if functional_links:
                summary += " Functional rulership adds house context: " + "; ".join(functional_links) + "."

    balance_planets = _WESTERN_TEN_PLANETS if system != "vedic" else _CLASSICAL_PLANETS
    balance_set = {name.casefold() for name in balance_planets}
    balance_bodies = [b for b in core.get("bodies") or [] if _planet_key(b.get("name")) in balance_set and b.get("sign") in _ELEMENT]
    element_counts = {key: 0 for key in ("fire", "earth", "air", "water")}
    mode_counts = {key: 0 for key in ("cardinal", "fixed", "mutable")}
    for body in balance_bodies:
        element_counts[_ELEMENT[body["sign"]]] += 1
        mode_counts[_MODALITY[body["sign"]]] += 1
    total = len(balance_bodies)
    count_name = "classical grahas" if system == "vedic" else "standard planets"
    count_basis = "seven classical grahas" if system == "vedic" else "ten standard planets"

    def lead_text(counts: dict[str, int], vocabulary: dict[str, str]) -> str:
        if not total:
            return "No pattern can be summarized from the available planetary signs."
        maximum = max(counts.values())
        leaders = [key for key, value in counts.items() if value == maximum]
        if maximum == 0:
            return "No pattern can be summarized from the available planetary signs."
        if len(leaders) == 1:
            key = leaders[0]
            return f"{key.title()} leads with {maximum} of {total} {count_name}, emphasizing {vocabulary[key]}."
        names = " and ".join(key.title() for key in leaders)
        meanings = " and ".join(vocabulary[key] for key in leaders)
        return f"{names} tie for the largest share ({maximum} each among {total} {count_name}), combining themes of {meanings}."

    return {
        "rows": rows,
        "scheme": scheme,
        "summary": summary,
        "elements": element_counts,
        "modalities": mode_counts,
        "balance_note": f"Counts use the {count_basis}; nodes and other points are excluded. They describe sign distribution, not ability or a personality score.",
        "element_text": lead_text(element_counts, _ELEMENT_WORDS),
        "modality_text": lead_text(mode_counts, _MODALITY_WORDS),
        "sect": _natal_sect_summary(core, header),
    }


def _natal_chart_ruler_reading(
    core: dict[str, Any],
    system: str,
    timed_chart: bool,
    analysis: dict[str, Any] | None = None,
    *,
    header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interpret the rising-sign ruler from calculated placement and natal links."""
    from .constants import sign_name_from_lon

    header = header or {}
    timed_chart = _uses_timed_chart(header, timed_chart)

    if not timed_chart or (core.get("angles") or {}).get("ascendant") is None:
        limitation = _birth_time_limitation_text(header) or "The birth time is unknown; the Ascendant and its chart ruler cannot be established reliably."
        return {
            "available": False,
            "overview": limitation + " A chart-ruler interpretation and house rulerships are therefore omitted.",
            "condition": "The sign and house conditions of a chart ruler are not assessed without a usable Ascendant.",
            "rulerships": "House rulerships depend on the Ascendant and house cusps, so they are not included here.",
            "aspects": [],
            "influence": "The planetary signs remain available as chart references without relying on a birth-time-specific Ascendant.",
            "question": "If you later confirm the birth time, how might knowing the rising sign add context to the rest of the chart?",
        }
    angles = core.get("angles") or {}
    asc_sign = sign_name_from_lon(float(angles["ascendant"]))
    asc_ruler = _TRADITIONAL_RULERS.get(asc_sign)
    bodies = {_planet_key(body.get("name")): body for body in core.get("bodies") or []}
    ruler_body = bodies.get(_planet_key(asc_ruler))
    ruler_label = "Lagna lord" if system == "vedic" else "chart ruler"
    if not ruler_body:
        unavailable = f"The Ascendant is in {asc_sign}, whose {ruler_label} is {asc_ruler}, but that planet's calculated placement is unavailable."
        return {
            "available": False,
            "overview": unavailable,
            "condition": "No sign, house, or motion condition is inferred for an unavailable placement.",
            "rulerships": "The chart ruler's house ownerships cannot be interpreted without its calculated placement.",
            "aspects": [],
            "influence": "Only the Ascendant's ruling planet can be identified; its role in this chart remains incomplete without the planet's position.",
            "question": "Which parts of this chart reading would you revisit once the missing placement is available?",
        }

    ruler_key = _planet_key(asc_ruler)
    ruler_sign = str(ruler_body.get("sign") or "")
    ruler_house = ruler_body.get("house")
    ruler_function = _PLANET_THEMES.get(ruler_key, "the planet's central themes")
    sign_theme = _SIGN_THEMES.get(ruler_sign, "the qualities associated with this sign")
    house_theme = (
        _HOUSE_THEMES.get(int(ruler_house), "that area of life")
        if ruler_house is not None
        else "a time-sensitive house area that cannot be confirmed"
    )
    overview = (
        f"{asc_sign} rising makes {asc_ruler} the {ruler_label}. In {ruler_sign}, "
        f"{asc_ruler} expresses {ruler_function} through {sign_theme}. "
    )
    if ruler_house is not None:
        overview += (
            f"Its placement in the {_ordinal(int(ruler_house))} house brings those themes into "
            f"{house_theme}. This makes {asc_ruler} a central link between the Ascendant's approach "
            "and that area of life."
        )
    else:
        overview += "Its house is unavailable, so the life area connected to the Ascendant cannot be specified."
    overview += " This is a symbolic pattern, not a prediction of status or outcome."

    condition_parts: list[str] = []
    dignity = next(
        (
            str(item.get("dignity") or "").casefold()
            for item in (analysis or {}).get("dignities") or []
            if _planet_key(item.get("planet")) == ruler_key
        ),
        "",
    )
    dignity_readings = {
        "domicile": f"{asc_ruler} is in its own sign, a traditional sign dignity that can support a more self-directed expression of its themes.",
        "exaltation": f"{asc_ruler} is traditionally exalted in {ruler_sign}, a sign condition associated with a more supported expression of its themes.",
        "detriment": f"{asc_ruler} is traditionally in detriment in {ruler_sign}; its themes may need more deliberate adjustment, rather than this being a verdict of weakness.",
        "fall": f"{asc_ruler} is traditionally in fall in {ruler_sign}; this can describe a less straightforward expression, not a prediction of failure.",
        "neutral": f"The sign-based dignity assessment assigns no major dignity to {asc_ruler} in {ruler_sign}. This is not a weakness verdict; its house, rulerships and aspects complete the picture.",
    }
    if system != "vedic" and dignity in dignity_readings:
        condition_parts.append(dignity_readings[dignity])
    elif system == "vedic":
        if _RULERS.get(ruler_sign) == asc_ruler:
            condition_parts.append(f"{asc_ruler} occupies its own sign, {ruler_sign}, a recognized Vedic sign condition; house placement and planetary relationships complete the assessment.")
        elif _EXALT.get(asc_ruler) == ruler_sign:
            condition_parts.append(f"{asc_ruler} is exalted in {ruler_sign} under the selected Vedic sign-condition scheme; this is one strength factor, not a guarantee of outcomes.")
        elif _FALL.get(asc_ruler) == ruler_sign:
            condition_parts.append(f"{asc_ruler} is debilitated in {ruler_sign} under the selected Vedic sign-condition scheme; this qualifies the reading but does not determine overall strength by itself.")
        else:
            condition_parts.append(f"{asc_ruler} has no own-sign, exaltation or debilitation status in {ruler_sign} under the selected Vedic sign-condition scheme; this is a neutral sign-status finding.")
    elif dignity:
        condition_parts.append(f"The chart's sign-condition label for {asc_ruler} is {dignity.replace('_', ' ')}.")

    retrograde = ruler_body.get("retro")
    if retrograde is True and system == "vedic":
        condition_parts.append(f"{asc_ruler} is retrograde in the calculated chart. This is a motion condition and is not treated here as a stand-alone strength verdict.")
    elif retrograde is True:
        condition_parts.append(
            f"{asc_ruler} is retrograde, adding a review-oriented or inwardly processed quality to its expression; retrograde motion alone does not determine strength."
        )
    elif retrograde is False and system == "vedic":
        condition_parts.append(f"{asc_ruler} is direct in the supplied chart.")

    dispositor = _TRADITIONAL_RULERS.get(ruler_sign)
    dispositor_body = bodies.get(_planet_key(dispositor)) if dispositor else None
    if dispositor and dispositor != asc_ruler:
        if dispositor_body:
            dispositor_location = str(dispositor_body.get("sign") or "")
            if dispositor_body.get("house") is not None:
                dispositor_location += f" in the {_ordinal(int(dispositor_body['house']))} house"
            condition_parts.append(
                f"{ruler_sign} is ruled by {dispositor}, so {dispositor} is the {ruler_label}'s dispositor. "
                f"{dispositor} is in {dispositor_location}, linking the ruler's expression with {_HOUSE_THEMES.get(int(dispositor_body['house']), 'that area of life') if dispositor_body.get('house') is not None else 'its own sign and planetary themes'}."
            )
        else:
            condition_parts.append(f"{dispositor} rules {ruler_sign}, the sign occupied by {asc_ruler}.")
    placidus_dispositor_note = ""
    if (
        _is_western_placidus(core, system, header)
        and dispositor_body
        and _natal_western_dignity(analysis, _planet_key(dispositor)) == "domicile"
    ):
        placidus_dispositor_note = (
            f"{dispositor} is in its own sign {dispositor_body.get('sign')}. This is a condition of the dispositor, "
            f"not a dignity of {asc_ruler} itself."
        )
    condition = " ".join(condition_parts) or f"The available chart data does not include a separate condition label for {asc_ruler}."

    ruled_houses = _natal_house_rulerships(core, asc_ruler, timed_chart)
    if ruled_houses:
        ruled_topics = [
            f"the {_ordinal(number)} house ({_HOUSE_THEMES.get(number, 'related life themes')})"
            for number in ruled_houses
        ]
        ruled_list = _join_names(ruled_topics)
        if ruler_house is not None:
            rulerships = (
                f"{asc_ruler} also rules {ruled_list}. Because it is placed in the {_ordinal(int(ruler_house))} house, "
                f"those areas connect with {house_theme}. This is a house-to-house link in the chart, not a promise about what will happen."
            )
        else:
            rulerships = f"{asc_ruler} rules {ruled_list}; its placement house is not available, so that link cannot be completed."
    else:
        rulerships = "House rulerships are not shown because a reliable birth time or complete house cusps were not available."

    aspect_descriptions = {
        "conjunction": "brings the two planetary functions close together, making them difficult to separate",
        "sextile": "offers a cooperative link that can be developed through deliberate choices",
        "trine": "can make cooperation between the two planetary functions easier",
        "square": "can create friction that benefits from conscious coordination",
        "opposition": "sets the two functions across from one another and asks for balance",
        "quincunx": "can call for adjustment between needs that do not naturally fit together",
    }
    planet_functions = {
        "sun": "purpose and self-direction", "moon": "emotional needs and habitual responses",
        "mercury": "thinking and communication", "venus": "values and relationships",
        "mars": "initiative and assertion", "jupiter": "growth and perspective",
        "saturn": "responsibility and sustained effort", "uranus": "independence and experimentation",
        "neptune": "imagination and ideals", "pluto": "power and deep change",
        "chiron": "learning through difficulty", "truenode": "development and direction",
        "northnode": "development and direction", "meannode": "development and direction",
    }
    ruler_aspects: list[str] = []
    if system == "vedic":
        classical_keys = {name.casefold() for name in _CLASSICAL_PLANETS}
        same_sign = [
            (key, body) for key, body in bodies.items()
            if key != ruler_key and key in classical_keys and str(body.get("sign") or "") == ruler_sign
        ]
        if same_sign:
            same_sign_names = [_body_name(body.get("name"), system) for _, body in same_sign[:4]]
            ruler_aspects.append(
                f"{asc_ruler} shares {ruler_sign} with {_join_names(same_sign_names)}. These are same-sign associations; they do not by themselves establish close degree conjunctions."
            )
        for link in _vedic_drishti_relationships(core, {ruler_key}):
            if len(ruler_aspects) >= 3:
                break
            source = link["source"]
            target = link["target"]
            ruler_aspects.append(
                f"{link['source_name']} in {source.get('sign')} casts its {_ordinal(link['count'])} graha drishti to "
                f"{link['target_name']} in {target.get('sign')}, linking their Vedic planetary themes by sign."
            )
    else:
        eligible_aspects = []
        for aspect in core.get("aspects") or []:
            p1 = _planet_key(aspect.get("p1") or aspect.get("planet1") or aspect.get("body1"))
            p2 = _planet_key(aspect.get("p2") or aspect.get("planet2") or aspect.get("body2"))
            if ruler_key not in {p1, p2}:
                continue
            other_key = p2 if p1 == ruler_key else p1
            try:
                orb = float(aspect.get("orb"))
            except (TypeError, ValueError):
                orb = 99.0
            eligible_aspects.append((orb, other_key, aspect))
        for orb, other_key, aspect in sorted(eligible_aspects, key=lambda item: (item[0], item[1]))[:3]:
            aspect_type = str(aspect.get("type") or aspect.get("aspect") or "").casefold().replace("_", " ")
            aspect_meaning = aspect_descriptions.get(aspect_type)
            if not aspect_meaning:
                continue
            other_body = bodies.get(other_key)
            other_name = _body_name(other_body.get("name"), system) if other_body else other_key.title()
            orb_text = f" (orb {orb:.2f} degrees)" if orb < 99 else ""
            sentence = (
                f"{asc_ruler}'s {aspect_type} with {other_name}{orb_text} links "
                f"{planet_functions.get(ruler_key, 'the chart ruler?s functions')} with "
                f"{planet_functions.get(other_key, 'the themes associated with ' + other_name)}. "
                f"This aspect {aspect_meaning}."
            )
            if other_body and other_body.get("house") is not None:
                other_house = int(other_body["house"])
                other_house_theme = _HOUSE_THEMES.get(other_house, "that area of life")
                if ruler_house is not None and other_house == int(ruler_house):
                    sentence += f" Both planets are in the {_ordinal(other_house)} house, emphasizing {other_house_theme}."
                elif ruler_house is not None:
                    sentence += (
                        f" It connects the {_ordinal(int(ruler_house))} house themes of {house_theme} "
                        f"with the {_ordinal(other_house)} house themes of {other_house_theme}."
                    )
                else:
                    sentence += f" {other_name}'s placement connects this contact with the {_ordinal(other_house)} house themes of {other_house_theme}."
            ruler_aspects.append(sentence)
    angle_contact = next((
        item for item in _placidus_midheaven_contacts(core, system, timed_chart, header)
        if item.get("planet_key") == ruler_key
    ), None)
    if ruler_aspects:
        aspects_text = ruler_aspects
    else:
        aspects_text = [
            (
                f"No same-sign association or classical graha drishti directly involves {asc_ruler}. Its sign, house placement and house rulerships remain the main links for this reading."
                if system == "vedic" else
                f"No major planet-to-planet natal aspect directly involves {asc_ruler}. Its sign, house placement and house rulerships remain the main links for this reading."
                if angle_contact else
                f"No major natal aspect in the chart directly involves {asc_ruler}. Its sign, house placement and house rulerships remain the main links for this reading."
            )
        ]

    cohabitants = []
    classical_only = system == "vedic"
    for key, body in bodies.items():
        if key == ruler_key or body.get("house") is None or ruler_house is None:
            continue
        if int(body["house"]) != int(ruler_house):
            continue
        if classical_only and key not in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}:
            continue
        cohabitants.append(_body_name(body.get("name"), system))
    cohabitants = cohabitants[:4]
    if ruler_house is not None:
        influence = (
            f"The chart ruler carries {ruler_function} into {house_theme}. Its house ownerships and the contacts above show which other parts of life feed into that focus."
        )
        if cohabitants:
            influence += (
                f" It shares the {_ordinal(int(ruler_house))} house with {_join_names(cohabitants)}, "
                "adding their planetary themes to the same life area; sharing a house does not by itself mean the planets are conjunct."
            )
        if ruler_house in {1, 4, 7, 10}:
            influence += " This is an angular house, so the chart ruler is placed in a prominent area of life, not a guarantee of status or success."
    else:
        influence = f"The chart ruler's sign links {ruler_function} with {sign_theme}; without a reliable house placement, the life area it emphasizes cannot be specified."

    question_house = int(ruler_house) if ruler_house is not None else None
    question = _HOUSE_QUESTIONS.get(question_house, "How can you use the chart ruler's themes in a way that suits your circumstances?")
    return {
        "available": True,
        "overview": overview,
        "condition": condition,
        "placidus_dispositor_note": placidus_dispositor_note,
        "rulerships": rulerships,
        "aspects": aspects_text,
        "angle_contact": angle_contact,
        "influence": influence,
        "question": question,
    }


def _natal_planet_reference(
    bodies: list[dict[str, Any]],
    *,
    timed_chart: bool,
    system: str,
    panel_width: float,
    styles: dict[str, ParagraphStyle],
    primary: str,
) -> Table:
    """Compact but complete body reference for the chart-wheel page."""
    compact_header = ParagraphStyle(
        "natalReferenceHeader", parent=styles["table_header"], fontSize=6.8, leading=7.6,
    )
    compact_body = ParagraphStyle(
        "natalReferenceBody", parent=styles["table_body"], fontSize=7.2, leading=8.2,
    )
    rows: list[list[Any]] = []
    seen_nodes: set[str] = set()
    for body in bodies:
        raw_name = str(body.get("name") or "")
        key = re.sub(r"[ _-]", "", raw_name).casefold()
        if key in {"truenode", "meannode", "northnode"}:
            if "northnode" in seen_nodes:
                continue
            seen_nodes.add("northnode")
        name = _body_name(raw_name, system)
        glyph = planet_glyph(raw_name)
        sign = str(body.get("sign") or "Not available")
        degree = _format_degree_in_sign(body.get("lon"), sign=sign)
        if body.get("retro"):
            degree += " Rx"
        row = [name, sign]
        if timed_chart:
            row.append(str(body.get("house") or "Not available"))
        row.append(degree)
        name_cell = (
            Paragraph(
                f'<font name="{symbol_font(glyph)}" size="8.2" color="{html.escape(primary)}">'
                f'{html.escape(glyph)}</font>&nbsp;{html.escape(name)}',
                compact_body,
            )
            if glyph else Paragraph(html.escape(name), compact_body)
        )
        rows.append([name_cell, *[Paragraph(_clean_text(value), compact_body) for value in row[1:]]])

    headers = ["Planet", "Sign"] + (["House"] if timed_chart else []) + ["Degree / motion"]
    if timed_chart:
        widths = [panel_width * 0.29, panel_width * 0.25, panel_width * 0.15, panel_width * 0.31]
    else:
        widths = [panel_width * 0.34, panel_width * 0.29, panel_width * 0.37]
    table = Table(
        [[Paragraph(html.escape(label), compact_header) for label in headers], *rows],
        colWidths=widths, hAlign="LEFT", repeatRows=1,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172A43")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#172A43")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.35, colors.HexColor("#D8DDE0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8F7F4")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2.1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.1),
    ]))
    return table


def _natal_angle_reference(
    angles: dict[str, Any], *, timed_chart: bool, house_system: str,
    width: float, styles: dict[str, ParagraphStyle], primary: str,
    time_limitation: str | None = None,
) -> Table:
    small = ParagraphStyle("natalAngleBody", parent=styles["small"], fontSize=7.5, leading=9)
    rows: list[list[Any]] = [[_p("CHART REFERENCE", styles["label"])]]
    if timed_chart:
        for key, label in (("ascendant", "Ascendant"), ("mc", "Midheaven")):
            if angles.get(key) is not None:
                rows.append([Paragraph(
                    f"<b>{label}</b>  {_format_sign_degree(angles[key])}", small,
                )])
        normalized_house = house_system.casefold().replace("-", "_").replace(" ", "_")
        if normalized_house == "whole_sign":
            note = "The Ascendant sets the 1st Whole Sign house. The Midheaven is an angle and may fall in a different house."
        elif normalized_house == "placidus":
            note = "In Placidus, the Midheaven also marks the 10th-house cusp."
        else:
            note = f"The Midheaven is an angle; house divisions follow the selected {normalized_house.replace('_', ' ').title()} system."
    else:
        rows.append([Paragraph(_clean_text(time_limitation or "Birth time unknown; time-sensitive angles are omitted."), small)])
        note = "The wheel shows zodiac positions only. House placements are not time-specific."
    rows.append([Paragraph(_clean_text(note), small)])
    panel = Table(rows, colWidths=[width], hAlign="LEFT")
    panel.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F2F3F4")),
        ("LINEBEFORE", (0, 0), (0, -1), 2, colors.HexColor(primary)),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return panel


def _natal_dasha_period_rows(dasha: dict[str, Any], timezone_name: str = "UTC") -> list[list[str]]:
    """Return each active Vimshottari level with its own local date boundaries."""
    def boundary(period_data: dict[str, Any], side: str) -> str:
        raw_utc = period_data.get(f"{side}_utc")
        if raw_utc:
            try:
                parsed = datetime.fromisoformat(str(raw_utc).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                try:
                    parsed = parsed.astimezone(ZoneInfo(timezone_name or "UTC"))
                except Exception:
                    parsed = parsed.astimezone(timezone.utc)
                return parsed.strftime("%d %b %Y").lstrip("0")
            except (TypeError, ValueError, OverflowError):
                pass
        raw_date = period_data.get(side)
        if raw_date:
            try:
                return date_type.fromisoformat(str(raw_date)[:10]).strftime("%d %b %Y").lstrip("0")
            except (TypeError, ValueError):
                return str(raw_date)
        return "Not available"

    rows = []
    for key, label, lord_key in (
        ("maha_period", "Mahadasha", "maha"),
        ("antar_period", "Antardasha", "antar"),
        ("pratyantar_period", "Pratyantardasha", "pratyantar"),
    ):
        period = dasha.get(key) or {}
        lord = period.get("lord") or dasha.get(lord_key)
        if lord:
            rows.append([label, _body_name(str(lord), "vedic"), boundary(period, "start"), boundary(period, "end")])
    return rows


def _vedic_period_interpretations(
    core: dict[str, Any], header: dict[str, Any], extras: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Create chart-grounded Vimshottari and Nakshatra interpretation drafts."""
    from .constants import sign_name_from_lon

    dasha = extras.get("current_dasha") or {}
    assessments = extras.get("natal_assessments") or {}
    bodies = {
        _planet_key(body.get("name")): body
        for body in core.get("bodies") or []
        if isinstance(body, dict) and body.get("name")
    }
    # The calculated natal chart can expose the nodes as TrueNode/SouthNode,
    # while Vimshottari period data names them Rahu/Ketu. Add canonical aliases
    # to this local lookup so Dasha prose uses the same calculated placements.
    for canonical, aliases in (
        ("rahu", ("northnode", "truenode", "meannode")),
        ("ketu", ("southnode",)),
    ):
        if canonical not in bodies:
            for alias in aliases:
                if alias in bodies:
                    bodies[canonical] = bodies[alias]
                    break
    timed_chart = _uses_timed_chart(header)
    asc_longitude = (core.get("angles") or {}).get("ascendant")
    asc_sign = sign_name_from_lon(float(asc_longitude)) if timed_chart and asc_longitude is not None else None

    def period_planet_context(planet: str) -> tuple[str, list[str]]:
        body = bodies.get(_planet_key(planet)) or {}
        if not body:
            return f"The calculated natal placement for {planet} is unavailable, so its period cannot be interpreted in house context.", []
        sign = str(body.get("sign") or "")
        house = body.get("house") if timed_chart else None
        placement = f"{planet} in {sign}" if sign else planet
        references = [placement] if sign else []
        placement_theme = ""
        if house is not None:
            try:
                house_num = int(house)
                placement += f", { _ordinal(house_num) } house"
                placement_theme = _HOUSE_THEMES.get(house_num, "that life area")
                references.append(f"{planet} in house {house_num}")
            except (TypeError, ValueError, OverflowError):
                house = None

        owned_houses: list[int] = []
        if asc_sign:
            sign_order = list(_RULERS)
            asc_index = sign_order.index(asc_sign)
            owned_houses = [
                house_num for house_num in range(1, 13)
                if _RULERS.get(sign_order[(asc_index + house_num - 1) % 12]) == planet
            ]
            references.extend(f"{planet} rules house {house_num}" for house_num in owned_houses)

        themes: list[str] = []
        if owned_houses:
            ruled_names = [_HOUSE_THEMES[value] for value in owned_houses]
            themes.append("its rulership of " + _join_names(ruled_names))
        if placement_theme:
            themes.append("its placement in " + placement_theme)
        if themes:
            context = f"{placement} connects " + " with ".join(themes) + "."
        else:
            context = f"{placement} supplies the available sign context; house rulerships are omitted because the birth time is not treated as reliable."

        dignity = (
            "its own sign" if _RULERS.get(sign) == planet else
            "exaltation" if _EXALT.get(planet) == sign else
            "debilitation" if _FALL.get(planet) == sign else
            None
        )
        if dignity:
            context += f" The sign condition is {dignity}."
            references.append(f"{planet} is in {dignity}")
        condition = ((assessments.get("combustion") or {}).get(planet) or {})
        if str(condition.get("classification") or "").casefold() == "combust":
            context += (
                " It is classified as combust under the selected Vedic rule. "
                "Thresholds differ across lineages; this is one qualifying condition, not a complete strength judgment."
            )
            references.append(f"{planet} is combust under the selected threshold")
        if body.get("retro") is True:
            context += " Its retrograde motion is another condition to consider."
            references.append(f"{planet} is retrograde")
        return context, list(dict.fromkeys(references))

    levels = (
        ("maha", "Mahadasha"),
        ("antar", "Antardasha"),
        ("pratyantar", "Pratyantardasha"),
    )
    readings: dict[str, dict[str, Any]] = {}
    lords = {key: str(dasha.get(key) or "") for key, _title in levels}
    for dasha_key, title in levels:
        lord = dasha.get(dasha_key)
        if not lord:
            continue
        lord = str(lord)
        context, references = period_planet_context(lord)
        if dasha_key == "maha":
            draft = (
                f"The {lord} Mahadasha sets the broad, long-term background. In this chart, {context} "
                "This describes themes that frame the full period, not a prediction of a particular event."
            )
        elif dasha_key == "antar":
            maha_lord = lords.get("maha")
            if maha_lord and _planet_key(maha_lord) == _planet_key(lord):
                # Same-lord periods are nested time levels. State that distinction
                # directly instead of repeating the planet's placement paragraph.
                draft = (
                    f"The {lord} Antardasha is a shorter subperiod within the {maha_lord} Mahadasha. "
                    f"Because {lord} rules both levels, this interval narrows the same {lord} themes into a more specific timeframe; "
                    "it does not introduce a second planetary influence or promise an event."
                )
            else:
                draft = (
                    f"The {lord} Antardasha is the shorter subperiod within the {maha_lord or 'current Mahadasha'}. "
                    f"In this chart, {context} Its natal condition refines the broader Mahadasha background; "
                    "it does not act as a separate prediction."
                )
        else:
            parent_key = "antar" if lords.get("antar") else "maha"
            parent_lord = lords.get(parent_key)
            parent_title = "Antardasha" if parent_key == "antar" else "Mahadasha"
            draft = (
                f"The {lord} Pratyantardasha is the brief, nested timing layer within the "
                f"{parent_lord + ' ' + parent_title if parent_lord else 'current Dasha period'}. "
                f"In this chart, {context} Read it as a shorter emphasis within the larger sequence, not as a promised event."
            )
        readings[dasha_key] = {
            "lord": lord,
            "context": context,
            "draft": draft,
            "references": references,
        }

    if readings:
        role_names = [
            f"{readings[key]['lord']} {title}"
            for key, title in levels if key in readings
        ]
        unique_contexts: list[str] = []
        seen_context_lords: set[str] = set()
        for key, _title in levels:
            item = readings.get(key) or {}
            normalized_lord = _planet_key(item.get("lord"))
            if item.get("context") and normalized_lord not in seen_context_lords:
                unique_contexts.append(str(item["context"]))
                seen_context_lords.add(normalized_lord)
        synthesis_parts = [
            "The Mahadasha provides the broad background",
            "the Antardasha narrows that emphasis to a shorter period",
            "and the Pratyantardasha adds the briefest layer",
        ]
        maha_lord, antar_lord = lords.get("maha"), lords.get("antar")
        if maha_lord and antar_lord and _planet_key(maha_lord) == _planet_key(antar_lord):
            synthesis_parts[1] = f"the same {maha_lord} Antardasha narrows that broader emphasis to a shorter period"
        synthesis_text = (
            "Read the active Vimshottari sequence as " + _join_names(role_names) + ". "
            + "; ".join(synthesis_parts) + ". "
            + ("Chart context: " + " ".join(unique_contexts) + " " if unique_contexts else "")
            + "This is a traditional symbolic timing framework, not a guarantee of events."
        )
        synthesis_references = list(dict.fromkeys(
            reference for key, *_ in levels if key in readings
            for reference in readings[key].get("references") or []
        ))
        active_keys = {_planet_key(readings[key]["lord"]) for key, _title in levels if key in readings}
        active_yutis = [
            item for item in assessments.get("d1_yutis") or []
            if _planet_key(item.get("first")) in active_keys
            and _planet_key(item.get("second")) in active_keys
        ]
        if active_yutis:
            yuti = active_yutis[0]
            first, second = str(yuti.get("first") or ""), str(yuti.get("second") or "")
            separation = yuti.get("separation_degrees")
            if first and second and yuti.get("sign"):
                relationship = (
                    f" Among the active period lords, {first} and {second} also share {yuti['sign']} in D1"
                )
                if isinstance(separation, (int, float)):
                    relationship += f", with a calculated separation of {float(separation):.2f} degrees"
                relationship += ". This links their period themes; it does not establish a specific event."
                synthesis_text += relationship
                synthesis_references.extend((
                    f"{first} in {yuti['sign']}", f"{second} in {yuti['sign']}",
                    f"{first} and {second} share {yuti['sign']} in D1",
                ))
                if isinstance(separation, (int, float)):
                    synthesis_references.append(
                        f"{first}-{second} separation is {float(separation):.2f} degrees"
                    )
        readings["synthesis"] = {
            "draft": synthesis_text,
            "references": list(dict.fromkeys(synthesis_references)),
        }

    moon_nak = extras.get("moon_nakshatra") or {}
    if moon_nak.get("name"):
        moon = bodies.get("moon") or {}
        moon_sign = str(moon.get("sign") or "")
        moon_house = moon.get("house") if timed_chart else None
        moon_placement = f"Moon in {moon_sign}" if moon_sign else "the natal Moon"
        nak_references = [f"Moon Nakshatra {moon_nak['name']}"]
        if moon_nak.get("pada"):
            nak_references.append(f"{moon_nak['name']} Pada {moon_nak['pada']}")
        lord = str(moon_nak.get("lord") or "")
        lord_body = bodies.get(_planet_key(lord)) or {}
        if moon_house is not None:
            moon_placement += f", { _ordinal(int(moon_house)) } house"
            nak_references.append(f"Moon in house {moon_house}")
        lord_placement = ""
        if lord and lord_body.get("sign"):
            lord_placement = f"{lord} in {lord_body.get('sign')}"
            nak_references.append(lord_placement)
            if timed_chart and lord_body.get("house") is not None:
                lord_placement += f", { _ordinal(int(lord_body['house'])) } house"
                nak_references.append(f"{lord} in house {lord_body['house']}")
            if lord_body.get("retro") is True:
                lord_placement += ", retrograde"
                nak_references.append(f"{lord} is retrograde")
        nak_text = (
            f"The Moon is in {moon_nak['name']}"
            + (f", Pada {moon_nak['pada']}" if moon_nak.get("pada") else "")
            + f" ({moon_placement}). In the selected Vimshottari method, this Nakshatra is ruled by {lord or 'an unavailable planet'}; "
            "the portion of this Nakshatra remaining at birth sets the balance of its ruler's Mahadasha and the sequence that follows. "
            + (f"Here, {lord_placement} gives that ruler a chart-specific context." if lord_placement else "The Nakshatra ruler's natal placement is unavailable.")
        )
        pada = moon_nak.get("pada")
        d9_moon = ((assessments.get("d9_navamsa") or {}).get("moon_d9") or {})
        if pada and d9_moon.get("sign"):
            nak_text += (
                f" Pada {pada} marks this Moon's quarter of the Nakshatra; the calculated D9 Moon in {d9_moon['sign']} "
                "provides its corresponding Navamsha reference, rather than a separate prediction."
            )
            nak_references.append(f"D9 Moon in {d9_moon['sign']}")
        if moon_nak.get("distance_to_nakshatra_boundary_degrees") is not None and float(moon_nak["distance_to_nakshatra_boundary_degrees"]) < 0.25:
            nak_text += " The Moon is close to a Nakshatra boundary, so a materially different birth time could change this reference and Dasha balance."
        elif (time_caveat := _birth_time_caveat(header)):
            nak_text += f" Because {time_caveat}, treat the precise Nakshatra Pada and Dasha balance cautiously."
        nak_text += " This is a traditional timing reference, not a fixed personality description."
        readings["nakshatra"] = {"draft": nak_text, "references": list(dict.fromkeys(nak_references))}
    return readings


def _vedic_relationship_reference_deck(reference_rows: list[list[str]]) -> str:
    """Describe only relationship types actually present in this chart's appendix."""
    text = "All calculated classical graha drishti links and same-sign associations among the seven grahas."
    has_close_sun_saturn_yuti = any(
        len(row) >= 2
        and str(row[0]).strip().casefold() == "sun and saturn"
        and str(row[1]).strip().casefold().startswith("close yuti;")
        for row in reference_rows
    )
    if has_close_sun_saturn_yuti:
        text += " The measured gap is shown for the calculated close Sun-Saturn yuti."
    return text


def _vedic_yoga_interpretations(assessments: dict[str, Any], header: dict[str, Any]) -> dict[str, str]:
    """Turn selected, calculated Vedic yoga and D9 checks into concise drafts."""
    malavya = assessments.get("malavya_yoga") or {}
    d9 = assessments.get("d9_navamsa") or {}
    status = str(malavya.get("status") or "unavailable")
    venus_sign = str(malavya.get("d1_sign") or "")
    venus_house = malavya.get("d1_rashi_house")
    asc_sign = str(malavya.get("d1_ascendant_sign") or "")
    time_caveat = _birth_time_caveat(header)
    if status == "formed":
        yoga = (
            f"Venus in {venus_sign}" + (f", house {venus_house}" if venus_house else "")
            + f" from {asc_sign} Lagna meets the selected Lagna-based Malavya Mahapurusha Yoga conditions: Venus is in its own or exaltation sign and a kendra from the Ascendant. "
        )
        owned = malavya.get("venus_owns_houses") or []
        if owned:
            yoga += "For this Lagna, Venus also rules " + _join_names([_ordinal(int(value)) + " house" for value in owned]) + ", linking those topics to the yoga's Venus emphasis. "
        yoga += "This is a traditional symbolic configuration, not a guarantee of prominence, wealth, or a particular outcome."
    elif status == "partial":
        yoga = (
            f"The selected Malavya Mahapurusha Yoga check finds Venus in {venus_sign or 'a calculated sign'}, "
            "but the Lagna-kendra condition is not met. The report therefore records a partial condition rather than a formed yoga."
        )
    elif status == "conditional":
        time_reason = time_caveat or "the birth-time reliability is not established"
        sign_basis = str(malavya.get("sign_condition") or "")
        sign_phrase = "its own sign" if sign_basis == "own_sign" else "its exaltation sign" if sign_basis == "exaltation" else "the required sign condition"
        if venus_house is None:
            yoga = (
                f"Venus is in {venus_sign or 'a calculated sign'}, meeting {sign_phrase}. Because {time_reason}, "
                "the Lagna-kendra condition cannot be assessed, so this is a conditional check rather than a confirmed Malavya yoga."
            )
        else:
            yoga = (
                f"Venus is in {venus_sign or 'a calculated sign'}, meeting {sign_phrase}; at the supplied time it is "
                f"{_ordinal(int(venus_house))} from the Lagna. Because {time_reason}, treat the house condition as provisional."
            )
    elif status == "not_formed":
        yoga = "The selected Malavya Mahapurusha Yoga check does not meet its required Venus sign condition in this chart; no formation is claimed."
    else:
        yoga = "The chart data does not support a complete assessment of the selected Malavya Mahapurusha Yoga conditions."

    venus_d9 = d9.get("venus_d9") or {}
    venus_d9_sign = str(venus_d9.get("sign") or "")
    if venus_d9_sign:
        d1_venus_sign = str(d9.get("venus_d1_sign") or "an unavailable sign")
        d1_venus_house = d9.get("venus_d1_house")
        venus_own_d1 = _RULERS.get(d1_venus_sign) == "Venus"
        venus_own_d9 = _RULERS.get(venus_d9_sign) == "Venus"
        d1_context = f"D1 Venus is in {d1_venus_sign}"
        if d1_venus_house:
            d1_context += f", {_ordinal(int(d1_venus_house))} house"
        d1_context += ", and " + (
            "is also in its own sign" if venus_own_d1 else "does not have own-sign dignity"
        )
        owned_houses = malavya.get("venus_owns_houses") or []
        if owned_houses:
            d1_context += "; Venus rules " + _join_names(
                [_ordinal(int(value)) + " house" for value in owned_houses]
            )
        d9_context = f"D9 Venus is in {venus_d9_sign}"
        if venus_d9.get("house"):
            d9_context += f", {_ordinal(int(venus_d9['house']))} house"
        d9_context += ", and " + (
            "has its own-sign dignity" if venus_own_d9
            else "does not have own-sign dignity"
        )
        if venus_own_d1 and venus_own_d9:
            dignity_comparison = "In this D1/D9 comparison, Venus's own-sign condition is present in both charts and repeats across them."
        elif venus_own_d9:
            dignity_comparison = "In this D1/D9 comparison, D9 adds an own-sign condition for Venus that is not present in D1."
        elif venus_own_d1:
            dignity_comparison = "In this D1/D9 comparison, D1 shows Venus in its own sign; D9 does not repeat that dignity and provides a different sign context."
        else:
            dignity_comparison = "In this D1/D9 comparison, neither chart shows Venus in its own sign, so D9 adds a different sign context."
        d1_place_topic = (
            _HOUSE_THEMES.get(int(d1_venus_house), "its occupied D1 house")
            if d1_venus_house else None
        )
        d1_link = ""
        if d1_venus_house and d1_place_topic:
            d1_link = (
                f" D1 ties Venus's house rulerships to its placement in the {_ordinal(int(d1_venus_house))} house, "
                f"associated with {d1_place_topic}."
            )
        elif d1_place_topic:
            d1_link = f" D1 Venus's house placement connects it with {d1_place_topic}."
        d9_house = venus_d9.get("house")
        d9_link = (
            f" In D9, its {_ordinal(int(d9_house))}-house placement adds a cross-check through "
            f"{_HOUSE_THEMES.get(int(d9_house), 'that house’s topics')}."
            if d9_house else ""
        )
        d9_text = (
            f"{d1_context}. {d9_context}. {dignity_comparison}"
            + d1_link + d9_link
            + " The D1 house, rulerships, and Lagna-based criteria determine the Malavya check; D9 is a supporting context, not a replacement or a promise of results."
        )
        yuti = assessments.get("sun_saturn_yuti") or {}
        separation = yuti.get("separation_degrees")
        d1_sun_saturn = ""
        if yuti.get("sign") and separation is not None:
            d1_sun_saturn = (
                f" In D1, Sun and Saturn form a close conjunction in {yuti['sign']}."
            )
        if d9.get("sun_saturn_yuti_d9"):
            d9_text += " This is a supplementary Navamsha cross-check." + d1_sun_saturn + (
                f" In D9, they also share {d9['sun_saturn_yuti_d9']}; this is a sign-level comparison, "
                "not the D1 degree separation or a separate close-yuti calculation."
            )
        if d9.get("ascendant_house_status") == "conditional_unknown_birth_time":
            d9_text += " Because the birth time is unknown, treat the D9 planetary divisions as provisional; D9 Ascendant and house comparisons are not assessed."
        elif d9.get("ascendant_house_status") == "conditional_approximate_birth_time":
            time_reason = time_caveat or "the birth-time reliability is not established"
            d9_text += f" D9 Ascendant and house-based comparisons are conditional because {time_reason}."
        if venus_d9.get("boundary_sensitive_at_0_1_degree"):
            d9_text += (
                " Venus is near a Navamsha division boundary, so a small change in its longitude "
                "could change the D9 sign."
            )
    else:
        d9_text = "The D9/Navamsha Venus position is unavailable, so no divisional cross-check is offered."
    return {"malavya_yoga": yoga, "d9_cross_check": d9_text}


def build_natal_llm_source_fields(viewmodel: dict[str, Any]) -> list[dict[str, Any]]:
    """Build a fixed, chart-derived inventory of narrative slots for LLM editing."""
    header = viewmodel.get("header") or {}
    core = viewmodel.get("core_chart") or {}
    analysis = viewmodel.get("analysis") or {}
    vedic_extras = viewmodel.get("vedic_extras") or {}
    system = str(header.get("system") or "western").casefold()
    timed_chart = _uses_timed_chart(header)
    fields: list[dict[str, Any]] = []
    # These fields share short, fixed-page layouts. Their prose must remain
    # concise enough to preserve those layouts across chart and LLM variation.
    layout_word_budgets = {
        (1, "synthesis"): 62,
        (1, "pattern_1"): 50,
        (1, "pattern_2"): 46,
        (1, "pattern_3"): 46,
        # The combined influence summary can need a little more room than its
        # deterministic seed when the chart has both a house cluster and a
        # close major-planet aspect. Keep its LLM budget explicitly high
        # enough for a concise two-sentence synthesis.
        (1, "influences"): 36,
        (1, "question"): 26,
        (1, "takeaway"): 38,
        (1, "time_note"): 34,
        (2, "chart_usage"): 44,
        (2, "primary_cluster"): 42,
        (2, "secondary_clusters"): 42,
    }
    if system == "vedic":
        # This prose closes the fixed Vedic conditions page. Bound its three
        # generated fragments together so no trailing sentence gets carried
        # to a mostly empty page.
        layout_word_budgets.update({
            (5, "element_text"): 18,
            (5, "modality_text"): 18,
            (5, "balance_note"): 24,
        })
    chart_ruler_name: str | None = None
    if timed_chart:
        from .constants import sign_name_from_lon

        ascendant = (core.get("angles") or {}).get("ascendant")
        if ascendant is not None:
            chart_ruler_name = _TRADITIONAL_RULERS.get(sign_name_from_lon(float(ascendant)))

    def calculated_placement_reference(planet: str) -> list[str]:
        """Return only this reading's relevant, calculated placement facts."""
        body = next(
            (item for item in core.get("bodies") or [] if _planet_key(item.get("name")) == _planet_key(planet)),
            None,
        )
        if not body or not body.get("sign"):
            return []
        name = str(body.get("name") or planet)
        sign = str(body["sign"])
        facts = [f"{name} in {sign}"]
        if timed_chart and body.get("house") is not None:
            facts.extend((f"{name} in {sign}, house {body['house']}", f"{name} in house {body['house']}"))
        return facts

    def calculated_house_sign_reference(number: int) -> str | None:
        """Describe a house cusp sign only when that house is calculated."""
        if not timed_chart:
            return None
        house = next(
            (item for item in core.get("houses") or [] if int(item.get("num") or 0) == number),
            None,
        )
        cusp = house.get("cusp_lon") if house else None
        if cusp is None:
            return None
        return f"{_ordinal(number)} house in {sign_name_from_lon(float(cusp))}"

    def body_is_named_in_source(text: str, body: dict[str, Any]) -> bool:
        raw_name = str(body.get("name") or "").strip()
        if not raw_name:
            return False
        aliases = {raw_name, _body_name(raw_name, system)}
        return any(
            re.search(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])", text, re.IGNORECASE)
            for alias in aliases if alias
        )

    def add(
        section: int, field_id: str, label: str, draft: Any, evidence: Any = None, *,
        kind: str = "interpretation", verified_chart_reference: list[str] | None = None,
    ) -> None:
        text = str(draft or "").strip()
        if not text:
            return
        reference = (f"{evidence} {text}" if evidence else text).strip()
        words = len(text.split())
        if kind == "deck":
            max_words = 24
        elif kind == "action":
            max_words = 34
        else:
            # Permit a modest explanation beyond the deterministic draft.
            # The old 90-word floor let short card copy expand several-fold,
            # which pushed otherwise single-page sections onto sparse pages.
            max_words = min(160, max(24, words + max(8, int(words * 0.22))))
        if (section, field_id) == (1, "influences"):
            # Do not let a short seed sentence collapse this summary's cap to
            # 30 words; chart-specific cluster + aspect synthesis commonly
            # needs a few additional words and still fits the paired card.
            max_words = layout_word_budgets[(section, field_id)]
        else:
            max_words = min(max_words, layout_word_budgets.get((section, field_id), max_words))
        field = {
            "section": f"{section:02d}",
            "id": field_id,
            "label": label,
            "kind": kind,
            "draft": text,
            "evidence": reference,
            "max_words": max_words,
        }
        supplemental_reference = list(verified_chart_reference or [])
        # When a field names a calculated body, provide its actual placement to
        # the validator. This lets prose use a sign/house fact already present
        # in the chart without borrowing unrelated facts from other fields.
        for body in core.get("bodies") or []:
            if body_is_named_in_source(reference, body):
                supplemental_reference.extend(
                    calculated_placement_reference(str(body.get("name") or ""))
                )
        if timed_chart:
            from .career_report_llm import _house_references

            for house_number in sorted(_house_references(reference), key=lambda value: int(value)):
                house_sign_reference = calculated_house_sign_reference(int(house_number))
                if house_sign_reference:
                    supplemental_reference.append(house_sign_reference)
        source_aspect_terms = {
            "conjunction": "conjunction" in reference.casefold() or "conjunct" in reference.casefold(),
            "sextile": "sextile" in reference.casefold(),
            "square": "square" in reference.casefold(),
            "trine": "trine" in reference.casefold(),
            "opposition": "opposition" in reference.casefold() or "opposite" in reference.casefold(),
            "quincunx": "quincunx" in reference.casefold(),
        }
        named_bodies = [
            body for body in core.get("bodies") or []
            if body_is_named_in_source(reference, body)
        ]
        named_planet_keys = {_planet_key(body.get("name")) for body in named_bodies}
        if system != "vedic":
            for aspect in core.get("aspects") or []:
                first = str(aspect.get("p1") or aspect.get("planet1") or "").strip()
                second = str(aspect.get("p2") or aspect.get("planet2") or "").strip()
                kind = str(aspect.get("type") or aspect.get("aspect") or "").casefold().replace("_", " ")
                if (
                    first and second and kind in source_aspect_terms and source_aspect_terms[kind]
                    and _planet_key(first) in named_planet_keys
                    and _planet_key(second) in named_planet_keys
                ):
                    supplemental_reference.append(f"{first} {kind} {second}")
        # Some source fields correctly identify the chart ruler by role without
        # repeating its name. Let the LLM name that calculated ruler in its
        # explanation and use its actual chart placement in that explanation.
        if chart_ruler_name and re.search(
            r"\b(?:chart ruler|rising sign(?:'s|’s) ruler|Ascendant(?:'s|’s) ruler)\b",
            reference,
            re.IGNORECASE,
        ):
            supplemental_reference.extend(calculated_placement_reference(chart_ruler_name))
        # This supplemental validator context is deliberately field-scoped. It
        # accounts for natural grouped wording in Section 03 without allowing
        # a prose field to borrow unrelated placements from elsewhere in the chart.
        if supplemental_reference:
            field["verified_chart_reference"] = list(dict.fromkeys(supplemental_reference))
        fields.append(field)

    section_decks = {
        1: "Three defining chart patterns, an overall synthesis, and the strongest influences.",
        2: (
            "A readable house map and complete planetary reference from the calculated chart."
            if timed_chart else
            "Calculated planetary positions remain available; the Ascendant, Midheaven and time-sensitive houses are omitted."
        ),
        3: (
            "Identity, emotional needs and outward approach, read as a connected pattern."
            if timed_chart else
            "The Sun and Moon describe direction and emotional needs; outward approach is not assessed without a usable birth time."
        ),
        4: (
            "The rising sign's ruler brings the chart's approach into a particular sign, house and set of relationships."
            if timed_chart else
            "A chart-ruler reading needs a usable birth time; this section explains which angle-based details are unavailable."
        ),
        5: "How sign condition, sect, motion and chart balance qualify the expression of the planets.",
        6: "A prioritized reading of the natal contacts, the planetary themes they connect, and where influences reinforce or qualify one another.",
        7: "How motivation, emotional needs and decision style interact, including tensions to integrate and ways to grow.",
        8: "The partnership ruler, affection, emotional security and desire form a symbolic relationship pattern to reflect on.",
        9: "Read the Midheaven with the 10th-house ruler and the chart's daily-work conditions. These are symbolic career themes, not a verdict on aptitude or status.",
        10: "A symbolic reading of personal resources, shared obligations and longer-term gains; it does not predict income or investment results.",
        11: "Read home, family roots and belonging through the 4th house, its ruler, the IC and the Moon's emotional needs.",
        12: "How Mercury and the learning houses shape thinking, exchange and study.",
        13: "How Venus, Uranus and the 11th house shape friendship, belonging and shared aims.",
        14: "How the 5th house, its ruler and the Sun describe creative interests and self-expression.",
        15: "How daily routines and restorative space can support a more sustainable personal rhythm.",
        16: "How the nodal axis frames developing qualities alongside familiar strengths.",
        17: "How house signs and their rulers connect the chart's twelve areas of life.",
        18: (
            "Strengths, chart relationships, actionable reflections and long-term development."
            if system == "vedic" else
            "Strengths, recurring tensions, actionable reflections and long-term development."
        ),
        19: "Chart evidence, aspect conventions, calculation settings and interpretation limits.",
    }
    for section, deck in section_decks.items():
        add(section, "deck", "Section introduction", deck, kind="deck")

    blueprint = _natal_blueprint(viewmodel, timed_chart)
    add(1, "synthesis", "Central chart pattern", blueprint.get("synthesis"))
    for index, pattern in enumerate(blueprint.get("patterns") or [], start=1):
        add(1, f"pattern_{index}", str(pattern.get("title") or f"Chart pattern {index}"), pattern.get("body"), pattern.get("evidence"))
    add(1, "influences", "Strongest influences", blueprint.get("influences"))
    add(1, "question", "Reflection question", blueprint.get("question"), kind="action")
    add(1, "takeaway", "Practical takeaway", blueprint.get("takeaway"))
    if blueprint.get("time_note"):
        add(1, "time_note", "Birth-time qualification", blueprint["time_note"])

    first_group, second_group = _natal_chart_concentrations(core, timed_chart, system, header)
    add(2, "primary_cluster", "Primary chart concentration", first_group)
    add(2, "secondary_clusters", "Other chart concentrations", second_group)
    if system == "vedic":
        chart_usage = (
            "This South Indian Rashi chart keeps each sign in a fixed position in the square grid. "
            "Read planet labels within their sign cells; house numbers are counted from the sidereal Lagna. "
            "The table gives exact planetary degrees and house placements."
            if timed_chart else
            "This South Indian Rashi chart keeps signs in fixed positions in a square grid. Read grahas within their sign cells. "
            "Lagna and house numbers are omitted without a reliable birth time; exact sidereal degrees are in the table."
        )
    else:
        chart_usage = (
            "Each outer wedge is one zodiac sign; house boundaries follow the selected house system. Crowded planet labels may be offset for readability. Exact sign degrees and houses are listed alongside the wheel."
            if timed_chart else
            "The wheel shows calculated zodiac positions only. " + (_birth_time_limitation_text(header) or "The birth time is unknown; the Ascendant, Midheaven and time-specific house placements are omitted.")
        )
    add(2, "chart_usage", "How to read the chart", chart_usage)

    big_three = _natal_big_three(viewmodel, timed_chart)
    for index, (title, body) in enumerate(big_three.get("components") or [], start=1):
        add(3, f"placement_{index}", str(title), body)
    integration_reference = calculated_placement_reference("Sun") + calculated_placement_reference("Moon")
    if timed_chart:
        ascendant = (core.get("angles") or {}).get("ascendant")
        if ascendant is not None:
            ascendant_sign = sign_name_from_lon(float(ascendant))
            integration_reference.append(f"Ascendant in {ascendant_sign}")
            if chart_ruler_name:
                integration_reference.extend(calculated_placement_reference(chart_ruler_name))
    add(
        3, "integration", "How the three placements work together", big_three.get("integration"),
        verified_chart_reference=integration_reference,
    )
    add(3, "question", "Reflection question", big_three.get("question"), kind="action")

    ruler = _natal_chart_ruler_reading(core, system, timed_chart, analysis, header=header)
    for key in ("overview", "condition", "rulerships", "influence", "question"):
        condition_reference: list[str] = []
        if key == "condition" and chart_ruler_name:
            ruler_body = next(
                (
                    item for item in core.get("bodies") or []
                    if _planet_key(item.get("name")) == _planet_key(chart_ruler_name)
                ),
                None,
            )
            if ruler_body and isinstance(ruler_body.get("retro"), bool):
                motion = "retrograde" if ruler_body["retro"] else "not retrograde"
                condition_reference.append(f"{chart_ruler_name} is {motion}")
        add(
            4,
            key,
            key.replace("_", " ").title(),
            ruler.get(key),
            kind="action" if key == "question" else "interpretation",
            verified_chart_reference=condition_reference,
        )
    if ruler.get("aspects"):
        add(4, "aspects", "Chart-ruler aspects", " ".join(str(value) for value in ruler["aspects"]))

    natal_assessments = vedic_extras.get("natal_assessments") or {}
    condition = _natal_strength_condition_data(core, header, timed_chart, natal_assessments)
    condition_references: list[str] = []
    for row in condition.get("rows") or []:
        if len(row) < 4:
            continue
        planet, _placement, dignity_status, other_status = map(str, row[:4])
        dignity = dignity_status.casefold()
        if "own sign" in dignity:
            condition_references.append(f"{planet} is in its own sign")
        elif "domicile" in dignity:
            condition_references.extend((f"{planet} is in domicile", f"{planet} is in its own sign"))
        elif "exaltation" in dignity:
            condition_references.append(f"{planet} is exalted")
        elif "detriment" in dignity:
            condition_references.append(f"{planet} is in detriment")
        elif dignity.strip() == "fall":
            condition_references.append(f"{planet} is in fall")
        elif "debilitat" in dignity:
            condition_references.append(f"{planet} is debilitated")

        for status in (part.strip().casefold() for part in other_status.split(",")):
            if status == "retrograde":
                condition_references.append(f"{planet} is retrograde")
            elif status == "direct":
                condition_references.extend((f"{planet} is direct", f"{planet} is not retrograde"))
            elif status == "angular house":
                condition_references.append(f"{planet} is in an angular house")
            elif status == "not angular":
                condition_references.append(f"{planet} is not in an angular house")
            elif status.startswith("combust"):
                condition_references.append(f"{planet} is combust under the selected Vedic threshold")
                combustion = ((natal_assessments.get("combustion") or {}).get(planet) or {})
                threshold = combustion.get("threshold_degrees")
                motion_class = str(combustion.get("motion_class") or "").casefold()
                if isinstance(threshold, (int, float)):
                    motion_label = f" {motion_class}-motion" if motion_class in {"direct", "retrograde"} else ""
                    condition_references.append(
                        f"{planet} combustion threshold is {float(threshold):g} degrees{motion_label}"
                    )

    if system == "vedic" and timed_chart:
        from .constants import sign_name_from_lon

        asc_value = (core.get("angles") or {}).get("ascendant")
        asc_longitude = float(asc_value) if asc_value is not None else None
        if asc_longitude is not None:
            sign_order = list(_RULERS)
            asc_sign = sign_name_from_lon(asc_longitude)
            asc_index = sign_order.index(asc_sign)
            for planet in _CLASSICAL_PLANETS:
                owned = [
                    house_number for house_number in range(1, 13)
                    if _RULERS.get(sign_order[(asc_index + house_number - 1) % 12]) == planet
                ]
                condition_references.extend(
                    f"{planet} rules house {house_number}" for house_number in owned
                )

    for key, label in (
        ("summary", "Planetary condition summary"), ("scheme", "How conditions are assessed"),
        ("element_text", "Element balance"), ("modality_text", "Modality balance"), ("balance_note", "Balance context"),
    ):
        add(
            5, key, label, condition.get(key),
            verified_chart_reference=condition_references if key == "summary" else None,
        )
    add(5, "sect", condition.get("sect", {}).get("title") or "Sect", condition.get("sect", {}).get("text"))

    if system == "vedic":
        yoga_readings = _vedic_yoga_interpretations(natal_assessments, header)
        malavya = natal_assessments.get("malavya_yoga") or {}
        malavya_references = [
            f"Malavya status: {malavya.get('status', 'unavailable')}",
            str(malavya.get("rule") or "Lagna-based Malavya conditions"),
        ]
        venus_reference = calculated_placement_reference("Venus")
        malavya_references.extend(venus_reference)
        for house_number in malavya.get("venus_owns_houses") or []:
            malavya_references.append(f"Venus rules house {house_number}")
        if malavya.get("d1_ascendant_sign"):
            malavya_references.append(f"Ascendant in {malavya['d1_ascendant_sign']}")
        add(
            5, "malavya_yoga", "Selected Malavya Mahapurusha Yoga check",
            yoga_readings["malavya_yoga"], verified_chart_reference=malavya_references,
        )
        d9 = natal_assessments.get("d9_navamsa") or {}
        d9_references = []
        if malavya.get("status"):
            d9_references.append(f"Malavya status: {malavya['status']}")
        if d9.get("venus_d1_sign"):
            d9_references.append(f"D1 Venus in {d9['venus_d1_sign']}")
            if _RULERS.get(str(d9["venus_d1_sign"])) == "Venus":
                d9_references.append("D1 Venus is in its own sign")
        if d9.get("venus_d1_house"):
            d9_references.append(f"D1 Venus in house {d9['venus_d1_house']}")
        for house_number in malavya.get("venus_owns_houses") or []:
            d9_references.append(f"Venus rules house {house_number}")
        venus_d9 = d9.get("venus_d9") or {}
        if venus_d9.get("sign"):
            d9_references.extend((f"D9 Venus in {venus_d9['sign']}", f"Venus in {venus_d9['sign']} in Navamsa"))
            if _RULERS.get(str(venus_d9["sign"])) == "Venus":
                d9_references.append("D9 Venus is in its own sign")
        if venus_d9.get("house"):
            d9_references.append(f"D9 Venus in house {venus_d9['house']}")
        if d9.get("ascendant_sign"):
            d9_references.append(f"D9 Ascendant in {d9['ascendant_sign']}")
        if d9.get("sun_saturn_yuti_d9"):
            d9_references.extend((
                f"D9 Sun in {d9['sun_saturn_yuti_d9']}",
                f"D9 Saturn in {d9['sun_saturn_yuti_d9']}",
                f"Sun and Saturn share {d9['sun_saturn_yuti_d9']} in D9",
            ))
        yuti = natal_assessments.get("sun_saturn_yuti") or {}
        if yuti.get("sign"):
            d9_references.extend((
                f"D1 Sun and Saturn share {yuti['sign']}",
                f"Sun and Saturn share {yuti['sign']} with a same-sign conjunction",
            ))
        if isinstance(yuti.get("separation_degrees"), (int, float)):
            d9_references.append("D1 Sun and Saturn form a close conjunction")
        saturn_combustion = yuti.get("saturn_combustion") or {}
        if str(saturn_combustion.get("classification") or "").casefold() == "combust":
            d9_references.append("Saturn is combust under the selected Vedic threshold")
        if venus_d9.get("boundary_sensitive_at_0_1_degree"):
            d9_references.append("D9 Venus is near a Navamsha division boundary")
        add(
            5, "d9_cross_check", "D9 Navamsha cross-check",
            yoga_readings["d9_cross_check"], verified_chart_reference=d9_references,
        )

    aspect_reading = _natal_aspect_synthesis(core, system, timed_chart, header)
    for index, row in enumerate(aspect_reading.get("rows") or [], start=1):
        if len(row) >= 3:
            reference = f"{row[0]}, basis {row[1]}" if aspect_reading.get("presentation_mode") == "vedic" else f"{row[0]}, orb {row[1]}"
            add(6, f"aspect_{index}", str(row[0]), row[2], reference)
    for key in ("connected", "flowing", "adjusting"):
        add(6, key, key.replace("_", " ").title(), aspect_reading.get(key))
    add(
        6,
        "conventions",
        "Aspect-reading qualification",
        aspect_reading.get("conventions"),
        kind="deck" if system == "vedic" else "interpretation",
    )

    personality = _natal_personality_reading(core, system, timed_chart, header)
    for key in ("motivation", "emotional", "decisions", "contradiction", "growth", "integration"):
        personality_references: list[str] = []
        if key == "contradiction":
            # The contrast is built from Sun and Moon sign themes. Give the
            # section-level validator and LLM those exact calculated anchors,
            # even though the draft describes them as solar/lunar qualities.
            personality_references.extend(calculated_placement_reference("Sun"))
            personality_references.extend(calculated_placement_reference("Moon"))
        add(
            7, key, key.replace("_", " ").title(), personality.get(key),
            verified_chart_reference=personality_references,
        )

    relationship = _natal_relationship_reading(core, system, timed_chart, header)
    for key in ("axis", "venus", "moon_mars", "integration", "strengths", "questions", "note"):
        add(8, key, key.replace("_", " ").title(), relationship.get(key), kind="action" if key == "questions" else "interpretation")

    career = _natal_career_reading(core, system, timed_chart, header, analysis)
    vedic_mc_reference: list[str] = []
    if system == "vedic" and timed_chart:
        from .constants import sign_name_from_lon

        angles = core.get("angles") or {}

        def finite_angle(value: Any) -> float | None:
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            return number if isfinite(number) else None

        mc_longitude = finite_angle(angles.get("mc"))
        asc_longitude = finite_angle(angles.get("ascendant"))
        if mc_longitude is not None and asc_longitude is not None:
            house_system = str(
                (core.get("meta") or {}).get("house_system") or header.get("house_system") or ""
            ).casefold().replace("-", "_").replace(" ", "_")
            signs = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces")
            if house_system == "whole_sign":
                mc_sign = sign_name_from_lon(mc_longitude)
                asc_sign = sign_name_from_lon(asc_longitude)
                mc_house = ((signs.index(mc_sign) - signs.index(asc_sign)) % 12) + 1
            else:
                mc_house = None
                houses = list(core.get("houses") or [])

                def cusp(number: int) -> float | None:
                    for item in houses:
                        try:
                            house_number = int(item.get("num") or 0)
                            cusp_longitude = finite_angle(item.get("cusp_lon"))
                        except (AttributeError, TypeError, ValueError):
                            continue
                        if house_number == number:
                            return cusp_longitude
                    return None

                for number in range(1, 13):
                    next_number = 1 if number == 12 else number + 1
                    start = cusp(number)
                    end = cusp(next_number)
                    if start is None or end is None:
                        continue
                    arc = (mc_longitude - float(start)) % 360.0
                    width = (float(end) - float(start)) % 360.0
                    if arc < width or abs(arc) < 1e-8:
                        mc_house = number
                        break
            if mc_house is not None:
                vedic_mc_reference.append(f"Midheaven in house {mc_house}")
    for key in ("midheaven", "tenth_house", "strengths", "work_environment", "challenges", "filter", "note"):
        add(
            9, key, key.replace("_", " ").title(), career.get(key),
            kind="action" if key == "filter" else "interpretation",
            verified_chart_reference=vedic_mc_reference if key == "midheaven" else None,
        )

    finance = _natal_financial_reading(core, system, timed_chart, header)
    finance_synthesis_evidence = " ".join(
        str(finance.get(key) or "")
        for key in ("personal", "shared", "networks", "decision_pattern", "synthesis")
    ).strip()
    for key in ("personal", "shared", "networks", "synthesis", "decision_pattern", "practical", "untimed", "note"):
        evidence = finance_synthesis_evidence if key in {"synthesis", "decision_pattern"} else None
        add(
            10,
            key,
            key.replace("_", " ").title(),
            finance.get(key),
            evidence,
            kind="action" if key == "practical" else "interpretation",
        )

    family = _natal_family_reading(core, system, timed_chart, header)
    for key in ("fourth", "ic", "moon", "synthesis", "practical", "untimed", "note"):
        add(11, key, key.replace("_", " ").title(), family.get(key), kind="action" if key == "practical" else "interpretation")

    reading_specs = (
        (12, _natal_communication_reading(core, system, timed_chart, header)),
        (13, _natal_friendship_reading(core, system, timed_chart, header)),
        (14, _natal_creativity_reading(core, system, timed_chart, header)),
        (15, _natal_wellbeing_reading(core, system, timed_chart, header)),
        (16, _natal_nodal_reading(core, system, timed_chart, header)),
    )
    for section, reading in reading_specs:
        for index, item in enumerate(reading.get("sections") or [], start=1):
            add(section, f"body_{index}", str(item.get("title") or f"Theme {index}"), item.get("body"), item.get("evidence"))
            add(section, f"integration_{index}", f"Reflection for {item.get('title') or f'theme {index}'}", item.get("integration"), item.get("evidence"), kind="action")
        add(section, "note", "Reading qualification", reading.get("note"))

    house_reading = _natal_twelve_houses_reading(core, system, timed_chart, header)
    if house_reading.get("use_houses"):
        for index, item in enumerate(house_reading.get("sections") or [], start=1):
            add(17, f"house_{index:02d}", str(item.get("title") or f"House {index}"), item.get("body"), item.get("evidence"))
            add(17, f"house_reflection_{index:02d}", f"Reflection for {item.get('title') or f'house {index}'}", item.get("integration"), item.get("evidence"), kind="action")
    else:
        item = (house_reading.get("sections") or [{}])[0]
        add(17, "untimed_overview", str(item.get("title") or "House-system limitation"), item.get("body"), item.get("evidence"))
        add(17, "untimed_reflection", "Reflection", item.get("integration"), item.get("evidence"), kind="action")
    add(17, "note", "House-reading qualification", house_reading.get("note"))

    add(18, "strengths", "Strengths to build on", big_three.get("integration"))
    integration_use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    integration_relationship = _natal_integration_relationship_reading(
        core, system, {_planet_key(body.get("name")): body for body in core.get("bodies") or []},
        aspect_reading, integration_use_houses,
    )
    add(
        18, "tensions", integration_relationship["label"],
        integration_relationship["text"], integration_relationship["evidence"],
    )
    nodal = reading_specs[-1][1]
    nodal_axis = (nodal.get("sections") or [{}])
    nodal_axis = nodal_axis[2] if len(nodal_axis) > 2 else (nodal_axis[0] if nodal_axis else {})
    add(18, "development", "Long-term development", nodal_axis.get("body"), nodal_axis.get("evidence"))
    sun_body = next((item for item in (core.get("bodies") or []) if _planet_key(item.get("name")) == "sun"), {})
    sun_sign = str(sun_body.get("sign") or "")
    sun_house = sun_body.get("house") if timed_chart and str(header.get("birth_time_precision") or "").casefold() != "unknown" else None
    sun_action_source = "Choose one activity that expresses a personal strength and schedule a manageable weekly step."
    if sun_sign:
        sun_action_source += f" Chart basis: Sun in {sun_sign}"
        if sun_house is not None:
            sun_action_source += f", {_ordinal(int(sun_house))} house"
        sun_action_source += "."
    add(18, "action_1", "First reflection practice", sun_action_source, kind="action")
    add(
        18, "action_2", "Second reflection practice", integration_relationship["action"],
        integration_relationship["evidence"], kind="action",
    )
    add(18, "action_3", "Third reflection practice", nodal_axis.get("integration") or "Develop one useful quality while preserving strengths that already serve you.", nodal_axis.get("evidence"), kind="action")
    add(18, "action_deck", "90-day plan introduction", "Practical steps drawn from the chart themes above, not astrologically timed predictions.", kind="deck")

    if system == "vedic":
        dasha_readings = _vedic_period_interpretations(core, header, vedic_extras)
        if header.get("include_dasha", True):
            for key, label in (
                ("maha", "Mahadasha interpretation"),
                ("antar", "Antardasha interpretation"),
                ("pratyantar", "Pratyantardasha interpretation"),
                ("synthesis", "How the active Dasha layers work together"),
            ):
                item = dasha_readings.get(key) or {}
                if item.get("draft"):
                    add(18, f"dasha_{key}", label, item["draft"], verified_chart_reference=item.get("references"))
        nakshatra_reading = dasha_readings.get("nakshatra") or {}
        if nakshatra_reading.get("draft"):
            nakshatra_references = list(nakshatra_reading.get("references") or [])
            lord = (vedic_extras.get("moon_nakshatra") or {}).get("lord")
            if lord:
                nakshatra_references.append(f"{(vedic_extras.get('moon_nakshatra') or {}).get('name')} is ruled by {lord}")
            add(
                18, "nakshatra_interpretation", "Moon Nakshatra interpretation",
                nakshatra_reading["draft"], verified_chart_reference=nakshatra_references,
            )

    # The technical appendix is evidence-led. Only its reader-facing explanation
    # is generated; settings, positions, rulers, orbs and limits remain fixed.
    add(19, "reader_guide", "How to use this appendix", "Read the settings and reference tables as the calculated basis for the interpretations. The listed conventions explain how to understand positions, houses, aspects, and any time-sensitive limits.")
    add(19, "interpretation_limits", "Interpretation limits", "Astrological descriptions are symbolic reflection, not scientific assessment, diagnosis, or a guarantee of traits or outcomes. House and angle interpretations depend on birth-time accuracy.")
    if system == "vedic":
        add(
            19, "aspect_deck", "Vedic relationship reference introduction",
            "How sign-counted graha drishti and same-sign associations are represented in this appendix.",
            kind="deck",
        )
        add(
            19, "condition_deck", "Vedic planetary reference introduction",
            "The calculated Vedic planetary conditions and relationship references used in the report.",
            kind="deck",
        )
        add(
            19,
            "relationship_deck",
            "Vedic relationship reference introduction",
            "The table distinguishes sign-based graha drishti from same-sign associations and reports measured degree proximity where available.",
            kind="deck",
        )
    else:
        add(19, "aspect_deck", "Aspect reference introduction", "How contact strength, house assignments and interpretation limits are represented.", kind="deck")
        add(19, "condition_deck", "Planetary reference introduction", "The chart conditions and selected aspect interpretations used in the report.", kind="deck")
        add(19, "complete_aspect_deck", "Complete aspect table introduction", "The full calculated aspect list, with orb and phase where available.", kind="deck")
    return fields


def render_natal_report_pdf(viewmodel: dict[str, Any], out_path: str | Path, *, branding: dict[str, Any] | None = None) -> str:
    """Render the existing natal viewmodel as a branded async PDF report."""
    register_reportlab_fonts()
    verify_symbol_fonts()
    for symbol_name, symbol_path in SYMBOL_FONT_FILES.items():
        if symbol_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(symbol_name, str(symbol_path)))

    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    brand = dict(branding or {})
    primary = _safe_primary_hex(brand)
    palette = report_palette(primary)
    profile = _profile(viewmodel)
    header = viewmodel.get("header") or {}
    core = viewmodel.get("core_chart") or {}
    timed_chart = _uses_timed_chart(header)
    analysis = viewmodel.get("analysis") or {}
    interp = viewmodel.get("interpretation") or {}
    extras = viewmodel.get("vedic_extras") or {}
    llm_enabled = bool(viewmodel.get("llm_enabled"))
    llm_narratives = viewmodel.get("llm_narratives") or {}

    def narrative(section: int, field_id: str, source: Any) -> str:
        fallback = " ".join(str(item) for item in source if item) if isinstance(source, (list, tuple)) else str(source or "")
        if not llm_enabled:
            return fallback
        value = (llm_narratives.get(f"{section:02d}") or {}).get(field_id)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"LLM natal report is missing section {section:02d} narrative field {field_id}")
        return _repair_letter_spaced_prose(value.strip()) or fallback

    page_width, page_height = A4
    frame_x, frame_y = PAGE_MARGIN, 1.72 * cm
    frame_width = page_width - 2 * PAGE_MARGIN
    frame_height = page_height - frame_y - 1.72 * cm
    selected_label = f"{profile['system'].title()}  ·  {profile['zodiac'].replace('_', ' ').title()}  ·  {profile['house_system'].replace('_', ' ').replace('-', ' ').title()}"
    if profile.get("ayanamsha"):
        selected_label = f"{profile['system'].title()}  ·  {str(profile['ayanamsha']).replace('_', ' ').title()}  ·  {profile['house_system'].replace('_', ' ').replace('-', ' ').title()}"

    def page_chrome(pdf: Any, doc: Any) -> None:
        draw_report_footer(
            pdf, width=page_width, height=page_height,
            prepared_date=profile["prepared_date"], page_number=doc.page,
            report_label="", primary_hex=primary,
            footer_font_size=8.5, label_font_size=8.5, page_number_font_size=8.5,
        )
        if doc.page > 1:
            pdf.saveState()
            pdf.setFillColor(colors.HexColor(palette["navy"]))
            pdf.setFont("Inter-Bold", 8.2)
            pdf.drawString(1.65 * cm, page_height - 1.0 * cm, "WHAT HOROSCOPE")
            pdf.setFillColor(colors.HexColor(palette["muted"]))
            pdf.setFont("Inter-Bold", 8.2)
            pdf.drawRightString(page_width - 1.65 * cm, page_height - 1.0 * cm, selected_label.upper())
            pdf.setStrokeColor(colors.HexColor(palette["line"]))
            pdf.setLineWidth(0.55)
            pdf.line(1.65 * cm, page_height - 1.48 * cm, page_width - 1.65 * cm, page_height - 1.48 * cm)
            pdf.restoreState()

    cover_frame = Frame(frame_x, frame_y, frame_width, frame_height, id="natal-cover", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    body_frame = Frame(frame_x, frame_y, frame_width, frame_height, id="natal-body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc = _NatalDocTemplate(
        str(output), pagesize=A4, title="Personalized Natal Birth Chart Report",
        author="WhatHoroscope.com", subject="Western and Vedic natal birth chart report",
        leftMargin=PAGE_MARGIN, rightMargin=PAGE_MARGIN,
        topMargin=1.72 * cm, bottomMargin=1.72 * cm,
    )
    doc.addPageTemplates([
        PageTemplate(id="natal-cover", frames=[cover_frame], onPage=page_chrome),
        PageTemplate(id="natal-body", frames=[body_frame], onPage=page_chrome),
    ])
    styles = _styles(primary)
    story: list[Any] = [
        _NatalCover(profile, brand, primary),
        NextPageTemplate("natal-body"),
        PageBreak(),
    ]

    # 01 / Your Natal Blueprint: an integrated synthesis grounded in the calculated chart.
    story.extend([
        Paragraph(f"01 / {profile['system'].upper()} NATAL", styles["eyebrow"]),
        Paragraph(html.escape(SECTION_NAMES[0]), styles["title"]),
        Paragraph(
            narrative(1, "deck", "Three defining chart patterns, an overall synthesis, and the strongest influences."),
            styles["deck"],
        ),
    ])
    bodies = list(core.get("bodies") or [])
    by_name = {str(item.get("name", "")).casefold(): item for item in bodies}
    angles = core.get("angles") or {}
    asc = angles.get("ascendant") if timed_chart else None
    blueprint = _natal_blueprint(viewmodel, timed_chart)
    blueprint["synthesis"] = narrative(1, "synthesis", blueprint.get("synthesis"))
    blueprint["influences"] = narrative(1, "influences", blueprint.get("influences"))
    blueprint["question"] = narrative(1, "question", blueprint.get("question"))
    blueprint["takeaway"] = narrative(1, "takeaway", blueprint.get("takeaway"))
    if blueprint.get("time_note"):
        blueprint["time_note"] = narrative(1, "time_note", blueprint["time_note"])
    for pattern_index, pattern in enumerate(blueprint.get("patterns") or [], start=1):
        pattern["body"] = narrative(1, f"pattern_{pattern_index}", pattern.get("body"))
    story.append(_card("Your central pattern", blueprint["synthesis"], frame_width, styles, primary))
    story.append(Spacer(1, 0.22 * cm))
    for pattern in blueprint["patterns"]:
        story.append(KeepTogether([
            Paragraph(html.escape(pattern["title"]), styles["pattern_title"]),
            _p(pattern["body"], styles["body"]),
            _p(pattern["evidence"], styles["small"]),
            Spacer(1, 0.12 * cm),
        ]))
    if blueprint.get("time_note"):
        story.append(_card("Birth-time qualification", blueprint["time_note"], frame_width, styles, primary))
        story.append(Spacer(1, 0.2 * cm))
    blueprint_cards = _card_pair(
        "Strongest influences", blueprint["influences"],
        "Useful questions", blueprint["question"],
        frame_width, styles, primary, gap=0.3 * cm,
    )
    story.append(blueprint_cards)
    story.append(Spacer(1, 0.2 * cm))
    story.append(_card("The most useful takeaway", blueprint["takeaway"], frame_width, styles, primary))

    # 02 / Birth Chart: actual calculated wheel; unknown-time charts are marked.
    story.append(PageBreak())
    story += _section(
        2, SECTION_NAMES[1],
        narrative(
            2, "deck",
            "A readable house map and complete planetary reference from the calculated chart."
            if timed_chart else
            "Calculated planetary positions remain available; the Ascendant, Midheaven and time-sensitive houses are omitted.",
        ),
        styles,
    )
    wheel_model = _wheel_model(viewmodel)
    system = profile["system"]
    section02_bodies = _natal_section02_bodies(
        core, system=system, timed_chart=timed_chart,
    )
    wheel_size = (8.0 if system == "vedic" else 9.5) * cm
    gap = (0.55 if system == "vedic" else 0.3) * cm
    reference_width = frame_width - wheel_size - gap
    angles = core.get("angles") or {}
    if system == "vedic":
        from .constants import sign_name_from_lon

        asc_longitude = angles.get("ascendant") if timed_chart else None
        ascendant_sign = sign_name_from_lon(float(asc_longitude)) if asc_longitude is not None else None
        wheel = _SouthIndianRashiChart(
            section02_bodies,
            size=wheel_size,
            label="D1 / RASHI",
            ascendant_sign=ascendant_sign,
            show_houses=timed_chart,
            primary=primary,
        )
    else:
        wheel = _NatalChartWheel(
            wheel_model,
            size=wheel_size,
            planet_labels=True,
            planet_glyphs=True,
            whole_sign_asc_at_left=True,
            planet_label_color=primary,
            outer_ring_color=palette["navy"],
        )
    angle_reference = _natal_angle_reference(
        angles,
        timed_chart=timed_chart,
        house_system=profile["house_system"],
        width=reference_width,
        styles=styles,
        primary=primary,
        time_limitation=_birth_time_limitation_text(header),
    )
    reference_heading = Paragraph("PLANETARY POSITIONS", styles["label"])
    positions = _natal_planet_reference(
        section02_bodies,
        timed_chart=timed_chart,
        system=system,
        panel_width=reference_width,
        styles=styles,
        primary=primary,
    )
    reference_panel = Table(
        [[angle_reference], [Spacer(1, 0.12 * cm)], [reference_heading], [positions]],
        colWidths=[reference_width],
        hAlign="LEFT",
    )
    reference_panel.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    chart_row = Table(
        [[wheel, reference_panel]],
        colWidths=[wheel_size + gap, reference_width],
        hAlign="LEFT",
    )
    chart_row.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), gap),
        ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(chart_row)
    story.append(Spacer(1, 0.16 * cm))

    if system == "vedic":
        if timed_chart:
            how_to = (
                "This South Indian Rashi chart uses a square grid with each sign in a fixed cell. "
                "Read planet abbreviations in their sign cells; count houses from the sidereal Lagna. "
                "Exact planetary degrees and house placements are in the table. "
                + (_birth_time_limitation_text(header) or "")
            )
        else:
            how_to = (
                "This South Indian Rashi chart uses a square grid with each sign in a fixed cell. Read grahas within their sign cells. "
                "Lagna and house labels are omitted because the birth time is unknown; exact sidereal degrees are in the table."
            )
    elif timed_chart:
        how_to = (
            "Each outer wedge is one zodiac sign; house boundaries follow the selected house system. "
            "Crowded planet labels may be offset and linked to their calculated points for readability. "
            "Exact sign degrees and houses are listed alongside the wheel."
        )
    else:
        how_to = (
            "The wheel shows calculated zodiac positions only. "
            + (_birth_time_limitation_text(header) or "The birth time is unknown; the Ascendant, Midheaven and time-specific house placements are omitted.")
        )
    # The chart key describes a particular diagram format. Keep it literal for
    # Vedic reports so prose generation cannot accidentally call the fixed-sign
    # South Indian grid a wheel of outer wedges.
    if system != "vedic":
        how_to = narrative(2, "chart_usage", how_to)
    story.append(_card("How to read this chart", how_to, frame_width, styles, primary))
    story.append(Spacer(1, 0.14 * cm))

    first_group, second_group = _natal_chart_concentrations(core, timed_chart, system)
    first_group = narrative(2, "primary_cluster", first_group)
    second_group = narrative(2, "secondary_clusters", second_group)
    first_title = "Most occupied house" if timed_chart else "Most occupied sign"
    concentration_cards = _card_pair(
        first_title, first_group, "Secondary clusters", second_group,
        frame_width, styles, primary, gap=0.28 * cm,
    )
    story.append(concentration_cards)
    if _is_western_placidus(core, system, header) and timed_chart:
        cusp_positions: dict[int, Any] = {}
        for house in core.get("houses") or []:
            try:
                number = int(house.get("num") or house.get("house") or 0)
                cusp_longitude = house.get("cusp_lon")
                if 1 <= number <= 12 and cusp_longitude is not None:
                    cusp_positions[number] = cusp_longitude
            except (TypeError, ValueError, OverflowError):
                continue
        if len(cusp_positions) == 12:
            cusp_rows = [
                [value for number in range(start, start + 3) for value in (
                    f"{number:02d}", _format_sign_degree(cusp_positions[number])
                )]
                for start in range(1, 13, 3)
            ]
            story.extend([
                Spacer(1, 0.12 * cm),
                Paragraph("PLACIDUS HOUSE CUSPS", styles["label"]),
                _table(
                    ["House", "Cusp", "House", "Cusp", "House", "Cusp"],
                    cusp_rows,
                    [
                        1.55 * cm,
                        (frame_width - 4.65 * cm) / 3,
                        1.55 * cm,
                        (frame_width - 4.65 * cm) / 3,
                        1.55 * cm,
                        (frame_width - 4.65 * cm) / 3,
                    ],
                    styles,
                ),
                _p(
                    "These are the calculated cusp positions. A planet's assigned house can differ from the sign on that house's cusp.",
                    styles["small"],
                ),
            ])
    if timed_chart and angles.get("ascendant") is not None:
        asc_longitude = float(angles["ascendant"]) % 360.0
        offset = asc_longitude % 30.0
        nearest_boundary = min(offset, 30.0 - offset)
        from .constants import sign_name_from_lon
        asc_text = (
            f"Calculated Ascendant: {asc_longitude:.3f}\u00b0 {profile['zodiac']} longitude "
            f"({sign_name_from_lon(asc_longitude)} {offset:.2f}\u00b0)."
        )
        if nearest_boundary < 1.0:
            asc_text += (
                " It is close to a sign boundary, so a small birth-time difference can change "
                "the rising sign and Whole Sign house assignments."
                if profile["house_system"].casefold().replace("-", "_").replace(" ", "_") == "whole_sign"
                else " It is close to a sign boundary, so a small birth-time difference can change the rising sign and house placements."
            )
        story.append(Spacer(1, 0.12 * cm))
        story.append(_p(asc_text, styles["small"]))

    # 03 / The Big Three: interpret identity, emotional needs and outward approach.
    story.append(PageBreak())
    story += _section(
        3,
        SECTION_NAMES[2],
        narrative(
            3, "deck",
            "Identity, emotional needs and outward approach, read as a connected pattern."
            if timed_chart else
            "The Sun and Moon describe direction and emotional needs; outward approach is not assessed without a usable birth time.",
        ),
        styles,
    )
    big_three = _natal_big_three(viewmodel, timed_chart)
    for component_index, (component_title, component_body) in enumerate(big_three.get("components") or [], start=1):
        big_three["components"][component_index - 1] = (
            component_title,
            narrative(3, f"placement_{component_index}", component_body),
        )
    big_three["integration"] = narrative(3, "integration", big_three.get("integration"))
    big_three["question"] = narrative(3, "question", big_three.get("question"))
    for title, body in big_three["components"]:
        story.append(KeepTogether([
            Paragraph(html.escape(title), styles["pattern_title"]),
            _p(body, styles["body"]),
            Spacer(1, 0.16 * cm),
        ]))
    story.append(_card(
        "How the three work together",
        big_three["integration"],
        frame_width,
        styles,
        primary,
    ))
    story.append(Spacer(1, 0.18 * cm))
    story.append(_card(
        "Integration question",
        big_three["question"],
        frame_width,
        styles,
        primary,
    ))

    # 04 / The chart ruler: condition, house placement, rulerships and contacts.
    story.append(PageBreak())
    section4_deck = narrative(
        4, "deck",
        "The rising sign's ruler brings the chart's approach into a particular sign, house and set of relationships."
        if timed_chart else
        "A chart-ruler reading needs a usable birth time; this section explains which angle-based details are unavailable.",
    )
    story += _section(4, SECTION_NAMES[3], section4_deck, styles)
    ruler_reading = _natal_chart_ruler_reading(core, system, timed_chart, analysis, header=header)
    for key in ("overview", "condition", "rulerships", "influence", "question"):
        if ruler_reading.get(key):
            ruler_reading[key] = narrative(4, key, ruler_reading[key])
    if ruler_reading.get("aspects"):
        ruler_reading["aspects"] = [narrative(4, "aspects", " ".join(ruler_reading["aspects"]))]
    if ruler_reading.get("placidus_dispositor_note") and not any(
        phrase in str(ruler_reading.get("condition") or "").casefold()
        for phrase in ("in its own sign", "domicile")
    ):
        ruler_reading["condition"] = (
            str(ruler_reading.get("condition") or "").rstrip()
            + " " + ruler_reading["placidus_dispositor_note"]
        ).strip()
    if ruler_reading.get("angle_contact"):
        angle_text = _placidus_midheaven_contact_text(ruler_reading["angle_contact"])
        rendered_aspects = " ".join(ruler_reading.get("aspects") or [])
        contact = ruler_reading["angle_contact"]
        exact_label = f"{contact['planet']} {contact['aspect_type']} Midheaven (angle)".casefold()
        if exact_label not in rendered_aspects.casefold():
            ruler_reading.setdefault("aspects", []).append(angle_text)
    ruler_title = "Lagna lord" if system == "vedic" else "Chart ruler"
    if ruler_reading["available"]:
        section4_cards = [
            (ruler_title, ruler_reading["overview"]),
            ("Condition and dispositor", ruler_reading["condition"]),
            ("House rulerships", ruler_reading["rulerships"]),
            (("Sign associations and graha drishti" if system == "vedic" else
              "Natal aspects and Midheaven contact" if ruler_reading.get("angle_contact") else
              "Calculated natal aspects"), "\n".join(ruler_reading["aspects"])),
            ("Overall influence", ruler_reading["influence"]),
            ("A question to reflect on", ruler_reading["question"]),
        ]
    else:
        section4_cards = [
            ("Birth-time limitation", ruler_reading["overview"]),
            ("What remains available", ruler_reading["influence"]),
            ("A question to reflect on", ruler_reading["question"]),
        ]
    for index, (title, body) in enumerate(section4_cards):
        story.append(_card(title, body, frame_width, styles, primary))
        if index < len(section4_cards) - 1:
            story.append(Spacer(1, 0.14 * cm))

    # 05 / Planetary Strengths and Conditions: chart-specific condition, sect,
    # and sign-distribution summaries. The balance counts exclude nodes/points.
    story.append(PageBreak())
    condition = _natal_strength_condition_data(
        core, header, timed_chart, extras.get("natal_assessments") or {},
    )
    for key in ("summary", "scheme", "element_text", "modality_text", "balance_note"):
        if condition.get(key):
            condition[key] = narrative(5, key, condition[key])
    if (condition.get("sect") or {}).get("text"):
        condition["sect"]["text"] = narrative(5, "sect", condition["sect"]["text"])
    dignity_heading = (
        "SIGN CONDITION, MOTION AND HOUSE PLACEMENT"
        if system == "vedic" else
        "ESSENTIAL DIGNITY AND PLANETARY CONDITION"
    )
    section5_items = _section(
        5,
        SECTION_NAMES[4],
        narrative(5, "deck", "How sign condition, sect, motion and chart balance qualify the expression of the planets."),
        styles,
    )
    section5_items.append(Paragraph(dignity_heading, styles["section"]))
    section5_items.append(_table(
        ["Planet", "Natal placement", "Sign condition", "Other condition"],
        condition["rows"],
        [2.0 * cm, 3.7 * cm, 4.2 * cm, frame_width - 9.9 * cm],
        styles,
    ))
    section5_items.extend([
        Spacer(1, (0.08 if system == "vedic" else 0.15) * cm),
        _card("What these conditions mean", condition["summary"] + " " + condition["scheme"], frame_width, styles, primary),
        Spacer(1, (0.08 if system == "vedic" else 0.15) * cm),
        _card(condition["sect"]["title"], condition["sect"]["text"], frame_width, styles, primary),
        Spacer(1, (0.10 if system == "vedic" else 0.18) * cm),
    ])
    balance_width = (frame_width - 0.25 * cm) / 2
    balance_panels = Table([[
        _BalanceBars("Elements", condition["elements"], balance_width - 18, primary),
        _BalanceBars("Modalities", condition["modalities"], balance_width - 18, primary),
    ]], colWidths=[balance_width, balance_width])
    balance_panels.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F2F3F4")),
        ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#F8F7F4")),
        ("BOX", (0, 0), (0, 0), 0.5, colors.HexColor("#D8DDE0")),
        ("BOX", (1, 0), (1, 0), 0.5, colors.HexColor("#D8DDE0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    balance_block = [
        Paragraph("ELEMENTS AND MODALITIES", styles["section"]),
        balance_panels,
        Spacer(1, 0.10 * cm if system == "vedic" else 0.12 * cm),
        _p(condition["element_text"] + " " + condition["modality_text"] + " " + condition["balance_note"], styles["small"]),
    ]
    if system == "vedic":
        section5_items.append(KeepTogether(balance_block))
    else:
        section5_items.extend(balance_block)
    story.extend(section5_items)
    if system == "vedic":
        vedic_assessments = extras.get("natal_assessments") or {}
        malavya = vedic_assessments.get("malavya_yoga") or {}
        yoga_readings = _vedic_yoga_interpretations(vedic_assessments, header)
        malavya_text = narrative(5, "malavya_yoga", yoga_readings["malavya_yoga"])
        d9_text = narrative(5, "d9_cross_check", yoga_readings["d9_cross_check"])
        sign_condition = str(malavya.get("sign_condition") or "unavailable")
        sign_condition_label = {
            "own_sign": "Own sign",
            "exaltation": "Exaltation sign",
            "not_met": "Required sign condition not met",
        }.get(sign_condition, "Not available")
        malavya_rows = [[
            "Venus sign condition",
            f"{sign_condition_label}: {malavya.get('d1_sign') or 'not available'}",
        ]]
        asc_sign = str(malavya.get("d1_ascendant_sign") or "")
        lagna_house = malavya.get("d1_rashi_house")
        if lagna_house is not None and asc_sign:
            lagna_text = f"{_ordinal(int(lagna_house))} house from {asc_sign} Lagna"
            lagna_text += " (kendra)" if int(lagna_house) in {1, 4, 7, 10} else " (not a kendra)"
            malavya_rows.append(["Lagna-kendra condition", lagna_text])
        elif malavya.get("status") == "conditional":
            time_reason = _birth_time_caveat(header) or "the Ascendant is unavailable"
            malavya_rows.append(["Lagna-kendra condition", f"Not assessed because {time_reason}."])
        moon_house = malavya.get("d1_rashi_house_from_moon")
        if moon_house is not None and malavya.get("birth_time_available", True):
            moon_text = f"{_ordinal(int(moon_house))} from the Moon"
            moon_text += " (kendra)" if int(moon_house) in {1, 4, 7, 10} else " (not a kendra)"
            moon_text += "; supplemental only, the selected Malavya test is Lagna-based"
            malavya_rows.append(["Supplemental Moon relation", moon_text])
        owned_houses = malavya.get("venus_owns_houses") or []
        if owned_houses:
            malavya_rows.append([
                "Venus house rulerships",
                _join_names([f"{_ordinal(int(house))} house" for house in owned_houses]),
            ])
        other_yoga_rows: list[list[str]] = []
        yoga_sign_requirements = {
            "Ruchaka": "Aries/Scorpio or exaltation in Capricorn",
            "Bhadra": "Gemini/Virgo or exaltation in Virgo",
            "Hamsa": "Sagittarius/Pisces or exaltation in Cancer",
            "Sasa": "Capricorn/Aquarius or exaltation in Libra",
        }
        time_caveat = _birth_time_caveat(header)
        for yoga in vedic_assessments.get("mahapurusha_yogas") or []:
            yoga_name = str(yoga.get("name") or "")
            if yoga_name == "Malavya":
                continue
            planet = str(yoga.get("planet") or "planet")
            sign = str(yoga.get("sign") or "calculated sign unavailable")
            house = yoga.get("house")
            status = str(yoga.get("status") or "unavailable")
            required_signs = yoga_sign_requirements.get(yoga_name, "the required own or exaltation sign")
            if status == "not_formed":
                result = (
                    f"Not formed under this check: {planet} is in {sign}; the rule requires {required_signs}."
                )
            elif status == "formed":
                result = (
                    f"Selected conditions met: {planet} in {sign}, {_ordinal(int(house))} house, "
                    "in its own or exaltation sign and a Lagna kendra."
                )
            elif status == "conditional" and house is not None:
                result = (
                    f"Conditions are met at the supplied time: {planet} in {sign}, {_ordinal(int(house))} house; "
                    f"the house test is provisional because {time_caveat or 'birth-time reliability is unverified'}."
                )
            elif status == "conditional":
                result = (
                    f"Sign condition met for {planet} in {sign}, but the Lagna-kendra test cannot be confirmed "
                    f"because {time_caveat or 'the Ascendant is unavailable'}."
                )
            elif status == "partial":
                result = (
                    f"Not formed under this Lagna-based check: {planet} in {sign}, "
                    f"{_ordinal(int(house))} house, is outside a kendra."
                )
                if time_caveat:
                    result += f" The house placement is provisional because {time_caveat}."
            else:
                result = f"Not assessed: required calculated data for {yoga_name} is unavailable."
            other_yoga_rows.append([f"{yoga_name} Mahapurusha Yoga", result])
        d9_assessment = vedic_assessments.get("d9_navamsa") or {}
        d9_chart_size = 10.2 * cm
        d9_chart = _SouthIndianRashiChart(
            [
                {"name": name, **placement}
                for name, placement in (d9_assessment.get("placements") or {}).items()
            ],
            size=d9_chart_size,
            label="D9 / NAVAMSHA",
            ascendant_sign=d9_assessment.get("ascendant_sign"),
            show_houses=d9_assessment.get("ascendant_house_status")
            not in {"conditional_unknown_birth_time", "unavailable"},
            primary=primary,
        )
        d9_caption = (
            "† marks a graha within 0.1 degrees of a Navamsha boundary. "
            + (
                "D9 houses use the supplied approximate time and are conditional."
                if d9_assessment.get("ascendant_house_status") == "conditional_approximate_birth_time"
                else "D9 houses are omitted because birth time is unknown."
                if d9_assessment.get("ascendant_house_status") == "conditional_unknown_birth_time"
                else "House labels use the calculated D9 Ascendant."
            )
        )
        venus_d1_sign = str(malavya.get("d1_sign") or "Not available")
        venus_d1_house = malavya.get("d1_rashi_house")
        venus_d9 = d9_assessment.get("venus_d9") or {}
        venus_d9_sign = str(venus_d9.get("sign") or "Not available")
        venus_d1_location = f"{venus_d1_sign}"
        if venus_d1_house is not None:
            venus_d1_location += f", {_ordinal(int(venus_d1_house))} house"
        venus_d9_location = venus_d9_sign
        if venus_d9.get("house") is not None:
            venus_d9_location += f", {_ordinal(int(venus_d9['house']))} house"
        venus_boundary_distance = venus_d9.get("distance_to_boundary_degrees")
        if isinstance(venus_boundary_distance, (int, float)) and venus_d9.get("boundary_sensitive_at_0_1_degree"):
            venus_boundary_note = (
                f" D9 Venus is {float(venus_boundary_distance):.3f} degrees from a Navamsha division boundary; "
                "a small longitude change could change its D9 sign."
            )
        else:
            venus_boundary_note = ""
        venus_owned = malavya.get("venus_owns_houses") or []
        venus_rule_text = (
            "; rules " + _join_names([_ordinal(int(value)) + " house" for value in venus_owned])
            if venus_owned else ""
        )
        if venus_d1_sign != "Not available" and venus_d9_sign != "Not available":
            venus_comparison = (
                f"D1 Venus: {venus_d1_location}{venus_rule_text}. D9 Venus: {venus_d9_location}. "
                + (
                    "Both are Venus's own signs. D9 repeats that sign condition; only D1 and the Lagna determine the selected Malavya kendra test."
                    if _RULERS.get(venus_d1_sign) == "Venus" and _RULERS.get(venus_d9_sign) == "Venus"
                    else "The sign conditions differ; D9 qualifies but does not replace the D1 Lagna-based yoga test."
                ) + venus_boundary_note
            )
        else:
            venus_comparison = "A complete D1/D9 Venus comparison is unavailable; no sign or yoga result is inferred."
        d1_yuti = vedic_assessments.get("sun_saturn_yuti") or {}
        d9_sun_saturn_sign = d9_assessment.get("sun_saturn_yuti_d9")
        yuti_comparison = ""
        if d1_yuti.get("sign") and d1_yuti.get("separation_degrees") is not None and d9_sun_saturn_sign:
            saturn_condition = d1_yuti.get("saturn_combustion") or {}
            sun_house = d1_yuti.get("first_house")
            if sun_house is None:
                sun_house = d1_yuti.get("second_house")
            d1_location = str(d1_yuti["sign"])
            if sun_house is not None:
                d1_location += f", house {sun_house}"
            rulership = ""
            if asc_sign:
                sign_order = list(_RULERS)
                asc_index = sign_order.index(asc_sign)
                sun_houses = [
                    house_number for house_number in range(1, 13)
                    if _RULERS.get(sign_order[(asc_index + house_number - 1) % 12]) == "Sun"
                ]
                saturn_houses = [
                    house_number for house_number in range(1, 13)
                    if _RULERS.get(sign_order[(asc_index + house_number - 1) % 12]) == "Saturn"
                ]
                if sun_houses or saturn_houses:
                    rulership_parts = []
                    if sun_houses:
                        rulership_parts.append(
                            "the Sun rules the " + _join_names([_ordinal(value) + " house" for value in sun_houses])
                        )
                    if saturn_houses:
                        rulership_parts.append(
                            "Saturn rules the " + _join_names([_ordinal(value) + " house" for value in saturn_houses])
                        )
                    rulership = f" For {asc_sign} Lagna, " + "; ".join(rulership_parts) + "."
            combustion_note = (
                " Saturn is combust under the selected rule."
                if str(saturn_condition.get("classification") or "").casefold() == "combust"
                else ""
            )
            yuti_comparison = (
                f"D1 Sun-Saturn: {d1_location}, {float(d1_yuti['separation_degrees']):.2f}° apart.{rulership}"
                f"{combustion_note} D9: both are in {d9_sun_saturn_sign}; sign-level only, not the D1 degree gap."
            )
        d9_comparison_table = _table(
            ["Chart link", "Calculated relationship"],
            [["Venus", venus_comparison]] + ([["Sun + Saturn", yuti_comparison]] if yuti_comparison else []),
            [3.0 * cm, frame_width - 3.0 * cm],
            styles,
        )
        story.extend([
            PageBreak(),
            Paragraph("05 / VEDIC DETAILS CONTINUED", styles["eyebrow"]),
            Paragraph("Yoga and Navamsha cross-check", styles["title"]),
            Paragraph(
                "Selected traditional conditions are checked against the calculated D1 and D9 placements.",
                styles["deck"],
            ),
            Paragraph("SELECTED CLASSICAL YOGA CHECK", styles["section"]),
            _card("Malavya Mahapurusha Yoga", malavya_text, frame_width, styles, primary),
            Spacer(1, 0.18 * cm),
            Paragraph("CONDITIONS CHECKED", styles["section"]),
            _table(
                ["Chart factor", "Calculated finding"],
                malavya_rows,
                [4.4 * cm, frame_width - 4.4 * cm],
                styles,
            ),
            Spacer(1, 0.16 * cm),
            Paragraph("OTHER PANCHAMAHAPURUSHA CHECKS", styles["section"]),
            _table(
                ["Selected Lagna-based check", "Calculated finding"],
                other_yoga_rows,
                [4.4 * cm, frame_width - 4.4 * cm],
                styles,
            ),
            Spacer(1, 0.18 * cm),
            Paragraph("NAVAMSHA CROSS-CHECK", styles["section"]),
            _card("How D1 and D9 qualify each other", d9_text, frame_width, styles, primary),
            PageBreak(),
            Paragraph("05 / VEDIC DETAILS CONTINUED", styles["eyebrow"]),
            Paragraph("D9 Navamsha and planetary cross-checks", styles["title"]),
            Paragraph(
                "The diagram shows calculated Navamsha sign divisions; the comparison table keeps D1 degree evidence separate from D9 sign relationships.",
                styles["deck"],
            ),
            Paragraph("D9 NAVAMSHA RASHI CHART", styles["section"]),
            Table([[d9_chart]], colWidths=[frame_width], style=TableStyle([
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ])),
            Spacer(1, 0.08 * cm),
            _p(d9_caption, styles["small"]),
            Spacer(1, 0.14 * cm),
            Paragraph("CALCULATED D1 / D9 COMPARISONS", styles["section"]),
            d9_comparison_table,
            Spacer(1, 0.12 * cm),
            _p(
                "The five classical Mahapurusha formations are checked under the stated Lagna-based rule; other yoga families are not assessed here. No combination guarantees an outcome.",
                styles["small"],
            ),
        ])
    story.append(PageBreak())

    # 06 / Your Natal Aspects and Patterns: rank calculated contacts and
    # synthesize the configurations they form without naming unverified patterns.
    aspect_reading = _natal_aspect_synthesis(core, system, timed_chart, header)
    for aspect_index, row in enumerate(aspect_reading.get("rows") or [], start=1):
        if len(row) >= 3:
            row[2] = narrative(6, f"aspect_{aspect_index}", row[2])
    for key in ("connected", "flowing", "adjusting"):
        if aspect_reading.get(key):
            aspect_reading[key] = narrative(6, key, aspect_reading[key])
    if aspect_reading.get("conventions"):
        if aspect_reading.get("presentation_mode") == "vedic":
            # This is a technical rule note, not interpretive prose. Keep it
            # concise so the last line cannot orphan onto a mostly blank page;
            # the appendix explains how this differs from degree-based aspects.
            aspect_reading["conventions"] = (
                "Vedic graha drishti is sign-based, distinct from the degree-based aspect reference."
            )
        else:
            aspect_reading["conventions"] = narrative(6, "conventions", aspect_reading["conventions"])
    if aspect_reading.get("angle_rows"):
        rows = list(aspect_reading.get("rows") or [])
        if len(rows) >= 10:
            rows = rows[:9]
        rows.extend(aspect_reading["angle_rows"][:1])
        aspect_reading["rows"] = rows
        aspect_reading["count"] = len(rows)
        aspect_reading["conventions"] = (
            str(aspect_reading.get("conventions") or "").rstrip()
            + " Applying or separating phase is not assigned to angle contacts."
        ).strip()
    natal_bodies_by_key = {
        _planet_key(body.get("name")): body
        for body in core.get("bodies") or []
        if isinstance(body, dict) and body.get("name")
    }
    aspects_sorted = _validated_calculated_natal_aspects(core)
    aspect_col_widths = [frame_width - 4.4 * cm, 1.6 * cm, 2.8 * cm]
    section6_items = _section(
        6,
        SECTION_NAMES[5],
        narrative(6, "deck", "A prioritized reading of the natal contacts, the planetary themes they connect, and where influences reinforce or qualify one another."),
        styles,
    )
    if aspect_reading["rows"]:
        section6_items.append(Paragraph(
            (
                f"{len(aspect_reading['rows']) - 1} planetary aspects and 1 Midheaven contact"
                if aspect_reading.get("angle_rows") else
                f"{aspect_reading['count']} calculated relationships worth understanding"
                if aspect_reading.get("presentation_mode") == "vedic" else
                f"{aspect_reading['count']} calculated aspects worth understanding"
            ),
            styles["section"],
        ))
        section6_items.append(_table(
            aspect_reading.get("table_headers") or ["Natal contact", "Orb", "Interpretive thread"],
            aspect_reading["rows"],
            [4.0 * cm, 2.55 * cm, frame_width - 6.55 * cm]
            if aspect_reading.get("presentation_mode") == "vedic"
            else [4.0 * cm, 1.45 * cm, frame_width - 5.45 * cm],
            styles,
        ))
        section6_items.extend([
            Spacer(1, 0.16 * cm),
            Paragraph("THE PATTERN, RATHER THAN ANY ISOLATED CONTACT", styles["section"]),
            _card(
                "Connected aspect groups",
                (
                    (" ".join(aspect_reading["connected"])
                     if isinstance(aspect_reading["connected"], (list, tuple))
                     else aspect_reading["connected"])
                    + (
                        " The links here are sign-based graha drishti or same-sign associations; degree proximity is stated only where calculated."
                        if aspect_reading.get("presentation_mode") == "vedic" else ""
                    )
                ),
                frame_width, styles, primary,
            ),
            Spacer(1, 0.14 * cm),
        ])
        if aspect_reading.get("presentation_mode") != "vedic":
            influence_cards = _card_pair(
                "More cooperative links", aspect_reading["flowing"],
                "Tensions and adjustments", aspect_reading["adjusting"],
                frame_width, styles, primary, gap=0.28 * cm,
            )
            section6_items.extend([influence_cards, Spacer(1, 0.14 * cm)])
    else:
        section6_items.append(_card(
            "Vedic planetary relationships" if aspect_reading.get("presentation_mode") == "vedic" else "Natal aspects",
            "No classical sign-based graha drishti or same-sign association was available for interpretation. Planetary placements remain readable without inferring unlisted relationships."
            if aspect_reading.get("presentation_mode") == "vedic"
            else "No calculated natal aspects were available for interpretation. Planetary placements remain readable without inferring unlisted contacts.",
            frame_width, styles, primary,
        ))
    if aspect_reading.get("presentation_mode") != "vedic":
        section6_items.append(_p(aspect_reading["conventions"], styles["small"]))
    story.extend(section6_items)
    story.append(PageBreak())

    # 07 / Personality and Inner Psychology: synthesize motives, emotional
    # needs, decision style, tensions and growth from natal placements.
    personality = _natal_personality_reading(core, system, timed_chart, header)
    for key in ("motivation", "emotional", "decisions", "contradiction", "growth", "integration"):
        if personality.get(key):
            personality[key] = narrative(7, key, personality[key])
    section7_items = _section(
        7,
        SECTION_NAMES[6],
        narrative(7, "deck", "How motivation, emotional needs and decision style interact, including tensions to integrate and ways to grow."),
        styles,
    )
    def _personality_pair(left_title: str, left_text: str, right_title: str, right_text: str) -> Table:
        return _card_pair(
            left_title, left_text, right_title, right_text,
            frame_width, styles, primary, gap=0.28 * cm,
        )

    section7_items.extend([
        _personality_pair("Motivations", personality["motivation"], "Emotional patterns", personality["emotional"]),
        Spacer(1, 0.16 * cm),
        _personality_pair("Decision-making", personality["decisions"], "Internal contradictions", personality["contradiction"]),
        Spacer(1, 0.16 * cm),
        _card("Growth and integration", personality["growth"], frame_width, styles, primary),
        Spacer(1, 0.14 * cm),
        _card("A way to use this insight", personality["integration"], frame_width, styles, primary),
    ])
    story.extend(section7_items)
    story.append(PageBreak())

    # 08 / Love, Relationships and Partnership: read the relationship axis,
    # Venus, Moon and Mars together using only system-appropriate evidence.
    relationship = _natal_relationship_reading(core, system, timed_chart, header)
    for key in ("axis", "venus", "moon_mars", "integration", "strengths", "questions", "note"):
        if relationship.get(key):
            relationship[key] = narrative(8, key, relationship[key])
    section8_items = _section(
        8,
        SECTION_NAMES[7],
        narrative(8, "deck", "The partnership ruler, affection, emotional security and desire form a symbolic relationship pattern to reflect on."),
        styles,
    )
    for title, body in (
        ("The seventh-house ruler", relationship["axis"]),
        ("Venus, affection and reciprocity", relationship["venus"]),
        ("Moon, Mars and relationship responses", relationship["moon_mars"]),
        ("How the factors work together", relationship["integration"]),
    ):
        section8_items.extend([
            Paragraph(html.escape(title), styles["pattern_title"]),
            _p(body, styles["body"]),
            Spacer(1, 0.12 * cm),
        ])
    relationship_cards = _card_pair(
        "Relationship strengths to cultivate", relationship["strengths"],
        "Questions worth asking", relationship["questions"],
        frame_width, styles, primary, gap=0.3 * cm,
    )
    section8_items.extend([
        relationship_cards,
        Spacer(1, 0.12 * cm),
        _p(relationship["note"], styles["small"]),
    ])
    story.extend(section8_items)
    story.append(PageBreak())

    # 09 / Career, Ambition and Vocation: connect public direction, the 10th
    # house and its ruler with strengths, daily work conditions and qualifications.
    dignity_rows = []
    for row in condition["rows"]:
        details = [str(row[2])]
        other_conditions = [
            value.strip() for value in str(row[3] or "").split(",")
            if value.strip()
        ]
        non_neutral = [
            value for value in other_conditions
            if value.casefold() not in {
                "direct", "not angular", "not combust under selected rule",
                "house condition omitted; birth time not used",
            }
        ]
        if non_neutral:
            details.extend(non_neutral)
        dignity_rows.append([row[0], row[1], "; ".join(details)])
    career = _natal_career_reading(core, system, timed_chart, header, analysis)
    for key in ("midheaven", "tenth_house", "strengths", "work_environment", "challenges", "filter", "note"):
        if career.get(key):
            career[key] = narrative(9, key, career[key])
    ruler_condition_note = str(career.get("placidus_ruler_condition_note") or "")
    if ruler_condition_note and not any(
        phrase in str(career.get("tenth_house") or "").casefold()
        for phrase in ("in its own sign", "domicile")
    ):
        career["tenth_house"] = str(career.get("tenth_house") or "").rstrip() + " " + ruler_condition_note
    placidus_mc_contacts = _placidus_midheaven_contacts(core, system, timed_chart, header)
    if placidus_mc_contacts:
        mc_contact_text = _placidus_midheaven_contact_text(
            placidus_mc_contacts[0], explain_cusp_convention=False
        )
        if mc_contact_text.casefold() not in str(career.get("midheaven") or "").casefold():
            career["midheaven"] = str(career.get("midheaven") or "").rstrip() + " " + mc_contact_text
    section9_items = _section(
        9,
        SECTION_NAMES[8],
        narrative(9, "deck", "The public direction, its ruler and related work themes offer a framework for vocational reflection."),
        styles,
    )
    for title, body in (
        ("Public direction", career["midheaven"]),
        ("The 10th house and its ruler", career["tenth_house"]),
        ("Professional strengths", career["strengths"]),
        ("Work environment", career["work_environment"]),
        ("Challenges and qualifications", career["challenges"]),
    ):
        section9_items.extend([
            Paragraph(html.escape(title), styles["pattern_title"]),
            _p(body, styles["body"]),
            Spacer(1, 0.08 * cm),
        ])
    section9_items.extend([
        Spacer(1, 0.05 * cm),
        _card("A practical career filter", career["filter"], frame_width, styles, primary),
    ])
    if career["note"]:
        section9_items.extend([Spacer(1, 0.1 * cm), _p(career["note"], styles["small"])])
    story.append(KeepTogether(section9_items))
    story.append(PageBreak())

    # 10 / Money, Resources and Financial Behaviour: read personal resources,
    # shared commitments and longer-term aims through their calculated houses.
    finance = _natal_financial_reading(core, system, timed_chart, header)
    for key in ("personal", "shared", "networks", "synthesis", "decision_pattern", "practical", "untimed", "note"):
        if finance.get(key):
            finance[key] = narrative(10, key, finance[key])
    section10_items = _section(
        10,
        SECTION_NAMES[9],
        narrative(10, "deck", "A symbolic reading of personal resources, shared obligations and longer-term gains; it does not predict income or investment results."),
        styles,
    )
    if finance["use_houses"]:
        for title, body in (
            ("Personal resources and values · 2nd house", finance["personal"]),
            ("Shared resources and obligations · 8th house", finance["shared"]),
            ("Networks and longer-term aims · 11th house", finance["networks"]),
            ("How the resource themes connect", finance["synthesis"]),
            ("Resource habits and decision patterns", finance["decision_pattern"]),
        ):
            section10_items.extend([
                Paragraph(html.escape(title), styles["pattern_title"]),
                _p(body, styles["body"]),
                Spacer(1, 0.07 * cm),
            ])
    else:
        section10_items.append(_card("Birth-time limitation", finance["untimed"], frame_width, styles, primary))
    section10_items.extend([
        Spacer(1, 0.05 * cm),
        _card("A practical resource check", finance["practical"], frame_width, styles, primary),
    ])
    if finance["note"]:
        section10_items.extend([Spacer(1, 0.1 * cm), _p(finance["note"], styles["small"])])
    story.append(KeepTogether(section10_items))
    story.append(PageBreak())

    # 11 / Family, Home and Emotional Foundations: connect the 4th house,
    # its ruler, the IC and Moon using the selected system's house conventions.
    family = _natal_family_reading(core, system, timed_chart, header)
    for key in ("fourth", "ic", "moon", "synthesis", "practical", "untimed", "note"):
        if family.get(key):
            family[key] = narrative(11, key, family[key])
    section11_items = _section(
        11,
        SECTION_NAMES[10],
        narrative(11, "deck", "Read home, family roots and belonging through the 4th house, its ruler, the IC and the Moon's emotional needs."),
        styles,
    )
    for title, body in (
        ("The 4th house and its ruler", family["fourth"]),
        ("The IC and private-life angle", family["ic"]),
        ("The Moon and emotional needs", family["moon"]),
        ("Belonging and private life", family["synthesis"]),
    ):
        section11_items.extend([
            Paragraph(html.escape(title), styles["pattern_title"]),
            _p(body, styles["body"]),
            Spacer(1, 0.09 * cm),
        ])
    section11_items.extend([
        Spacer(1, 0.03 * cm),
        _card("A private-life reflection", family["practical"], frame_width, styles, primary),
    ])
    if family["note"]:
        section11_items.extend([Spacer(1, 0.1 * cm), _p(family["note"], styles["small"])])
    story.append(KeepTogether(section11_items))
    story.append(PageBreak())

    def apply_pattern_narratives(number: int, reading: dict[str, Any]) -> dict[str, Any]:
        for index, item in enumerate(reading.get("sections") or [], start=1):
            if item.get("body"):
                if number == 17:
                    body_field = f"house_{index:02d}" if reading.get("use_houses") else "untimed_overview"
                else:
                    body_field = f"body_{index}"
                item["body"] = narrative(number, body_field, item["body"])
            if item.get("integration"):
                if number == 17:
                    integration_field = f"house_reflection_{index:02d}" if reading.get("use_houses") else "untimed_reflection"
                else:
                    integration_field = f"integration_{index}"
                item["integration"] = narrative(number, integration_field, item["integration"])
        if reading.get("note"):
            reading["note"] = narrative(number, "note", reading["note"])
        return reading

    def append_pattern_reading(number: int, title: str, eyebrow: str, deck: str, reading: dict[str, Any]) -> None:
        heading = _section(number, title, deck, styles, eyebrow=eyebrow)
        # Give long chapter titles a little more breathing room before the deck.
        heading.insert(2, Spacer(1, 3))
        story.extend(heading)
        for item in reading["sections"]:
            evidence_panel = Table(
                [[_p("CHART EVIDENCE", styles["label"])], [_p(item["evidence"], styles["small"])]],
                colWidths=[frame_width - 16],
            )
            evidence_panel.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F3F4")),
                ("LINEBEFORE", (0, 0), (0, -1), 2.0, colors.HexColor(primary)),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            integration = Paragraph(
                f"<font color='{primary}'><b>Integration:</b></font> {html.escape(item['integration'])}",
                styles["body"],
            )
            story.append(KeepTogether([
                Paragraph(html.escape(item["title"]), styles["pattern_title"]),
                _p(item["body"], styles["body"]),
                evidence_panel,
                Spacer(1, 0.07 * cm),
                integration,
                Spacer(1, 0.16 * cm),
            ]))
        story.append(_p(reading["note"], styles["small"]))

    # 12 / Communication, Learning and Thinking: retain the original chapter.
    communication = apply_pattern_narratives(12, _natal_communication_reading(core, system, timed_chart, header))
    append_pattern_reading(
        12, SECTION_NAMES[11], "COMMUNICATION",
        narrative(12, "deck", "How Mercury and the learning houses shape thinking, exchange and study."), communication,
    )
    story.append(PageBreak())

    # 13 / Friendships, Community and Networks: use the sample's three-part
    # pattern, with evidence from Venus, Uranus and the 11th house.
    friendship = apply_pattern_narratives(13, _natal_friendship_reading(core, system, timed_chart, header))
    append_pattern_reading(
        13, SECTION_NAMES[12], "COMMUNITY",
        narrative(13, "deck", "How Venus, Uranus and the 11th house shape friendship, belonging and shared aims."), friendship,
    )
    story.append(PageBreak())

    # 14 / Creativity, Joy and Self-expression.
    creativity = apply_pattern_narratives(14, _natal_creativity_reading(core, system, timed_chart, header))
    append_pattern_reading(
        14, SECTION_NAMES[13], "CREATIVITY",
        narrative(14, "deck", "How the 5th house, its ruler and the Sun describe creative interests and self-expression."), creativity,
    )
    story.append(PageBreak())

    # 15 / Wellbeing, Habits and Personal Balance.
    wellbeing = apply_pattern_narratives(15, _natal_wellbeing_reading(core, system, timed_chart, header))
    append_pattern_reading(
        15, SECTION_NAMES[14], "WELLBEING",
        narrative(15, "deck", "How daily routines and restorative space can support a more sustainable personal rhythm."), wellbeing,
    )
    story.append(PageBreak())

    # 16 / North Node and Developmental Direction.
    nodal = apply_pattern_narratives(16, _natal_nodal_reading(core, system, timed_chart, header))
    append_pattern_reading(
        16, SECTION_NAMES[15], "DIRECTION",
        narrative(16, "deck", "How the nodal axis frames developing qualities alongside familiar strengths."), nodal,
    )
    story.append(PageBreak())

    # 17 / Your Twelve Houses Explained.
    house_reading = apply_pattern_narratives(17, _natal_twelve_houses_reading(core, system, timed_chart, header))
    story.extend(_section(
        17, SECTION_NAMES[16],
        narrative(17, "deck", "How house signs and their rulers connect the chart's twelve areas of life."), styles,
        eyebrow="HOUSE MAP",
    ))
    if house_reading["use_houses"]:
        for item in house_reading["sections"]:
            evidence_panel = Table(
                [[_p("CHART EVIDENCE", styles["label"])], [_p(item["evidence"], styles["small"])]],
                colWidths=[frame_width - 16],
            )
            evidence_panel.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F3F4")),
                ("LINEBEFORE", (0, 0), (0, -1), 2.0, colors.HexColor(primary)),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            integration = Paragraph(
                f"<font color='{primary}'><b>Reflection:</b></font> {html.escape(item['integration'])}",
                styles["body"],
            )
            story.append(KeepTogether([
                Paragraph(html.escape(item["title"]), styles["pattern_title"]),
                _p(item["body"], styles["body"]),
                evidence_panel,
                Spacer(1, 0.07 * cm),
                integration,
                Spacer(1, 0.13 * cm),
            ]))
    else:
        item = house_reading["sections"][0]
        story.append(KeepTogether([
            Paragraph(html.escape(item["title"]), styles["pattern_title"]),
            _p(item["body"], styles["body"]),
            _card("Chart evidence", item["evidence"], frame_width, styles, primary),
            Spacer(1, 0.08 * cm),
            _p(f"Reflection: {item['integration']}", styles["body"]),
        ]))
        story.append(Spacer(1, 0.2 * cm))
        story.append(Paragraph("TWELVE HOUSE AREAS", styles["section"]))
        story.append(_table(
            ["House", "General life area", "Chart link"],
            house_reading["reference_rows"],
            [2.1 * cm, frame_width * 0.45, frame_width * 0.55 - 2.1 * cm],
            styles,
        ))
    # Timed house readings already qualify each calculated house relationship,
    # while the birth-time caveat is stated in the methodology section. Avoid
    # letting this repeated closing note orphan onto a nearly empty page.
    if not house_reading["use_houses"]:
        story.append(_p(house_reading["note"], styles["small"]))
    story.append(PageBreak())

    # 18 / Personal integration: bring chart strengths, tensions and development
    # into a practical reflection plan grounded in the calculated evidence.
    section18_items = _section(
        18,
        SECTION_NAMES[17],
        narrative(
            18, "deck",
            "Strengths, chart relationships, actionable reflections and long-term development."
            if system == "vedic" else
            "Strengths, recurring tensions, actionable reflections and long-term development.",
        ),
        styles,
        eyebrow="INTEGRATION",
    )
    sun = by_name.get("sun")
    sun_sign = str((sun or {}).get("sign") or "")
    integration_use_houses = (
        timed_chart
        and header.get("time_known", True) is not False
        and str(header.get("birth_time_precision") or "").casefold() != "unknown"
    )
    sun_house = sun.get("house") if sun and integration_use_houses else None
    if sun_sign:
        sun_focus = _SUN_SIGN_FOCUS.get(sun_sign, _SIGN_THEMES.get(sun_sign, "your Sun's sign themes"))
        sun_evidence = f"Sun in {sun_sign}"
        if sun_house is not None:
            sun_evidence += f", {_ordinal(int(sun_house))} house"
        strengths_text = big_three.get("integration") or (
            f"The Sun in {sun_sign} emphasizes {sun_focus}; read it together with the other personal placements in this report."
        )
        strengths_evidence = sun_evidence + ". " + (
            blueprint["patterns"][0].get("evidence", "") if blueprint.get("patterns") else blueprint["influences"]
        )
    else:
        strengths_text = blueprint.get("patterns", [{}])[0].get("body") or blueprint["synthesis"]
        strengths_evidence = blueprint.get("patterns", [{}])[0].get("evidence") or blueprint["influences"]
    strengths_text = narrative(18, "strengths", strengths_text)

    integration_relationship = _natal_integration_relationship_reading(
        core, system, natal_bodies_by_key, aspect_reading, integration_use_houses,
    )
    tension_text = narrative(18, "tensions", integration_relationship["text"])
    tension_evidence = integration_relationship["evidence"]
    tension_action = narrative(18, "action_2", integration_relationship["action"])

    nodal_sections = nodal.get("sections") or []
    nodal_axis = nodal_sections[2] if len(nodal_sections) > 2 else {}
    development_text = nodal_axis.get("body") or "The available chart data does not establish a nodal developmental theme. Use the chart's recurring patterns as reflection points rather than treating a life direction as fixed."
    development_evidence = nodal_axis.get("evidence") or "North Node/South Node evidence is unavailable."
    development_action = nodal_axis.get("integration") or "Choose one constructive practice that develops a useful quality while preserving strengths that already serve you."
    development_text = narrative(18, "development", development_text)
    sun_action = (
        f"Choose one activity that gives {sun_focus} a practical outlet, then schedule a manageable weekly step."
        if sun_sign else
        "Choose one personal priority and schedule a manageable weekly step toward it."
    )
    sun_evidence_for_plan = sun_evidence if sun_sign else strengths_evidence
    sun_action = narrative(18, "action_1", sun_action)
    tension_action = narrative(18, "action_2", tension_action)
    development_action = narrative(18, "action_3", development_action)

    integration_pair = _card_pair(
        "Strengths to build on", strengths_text,
        integration_relationship["label"], tension_text,
        frame_width, styles, primary, gap=0.28 * cm,
    )
    section18_items.extend([
        integration_pair,
        Spacer(1, 0.14 * cm),
        _card("Long-term development", development_text, frame_width, styles, primary),
        Spacer(1, 0.08 * cm),
        _p(
            "Chart evidence: Strengths, " + strengths_evidence
            + " " + integration_relationship["evidence_label"] + ", " + tension_evidence
            + " Development, " + development_evidence,
            styles["small"],
        ),
    ])
    story.extend(section18_items)
    story.append(PageBreak())
    story.extend([
        Paragraph("18 / CONTINUED", styles["eyebrow"]),
        Paragraph("A reflective 90-day integration plan", styles["title"]),
        Paragraph(narrative(18, "action_deck", "Practical steps drawn from the chart themes above, not astrologically timed predictions."), styles["deck"]),
    ])

    integration_rows = [
        ["Days 1-30", sun_action, sun_evidence_for_plan],
        ["Days 31-60", tension_action, tension_evidence],
        ["Days 61-90", development_action, development_evidence],
    ]
    section18_followup = [
        _table(
            ["Period", "Reflection practice", "Chart connection"],
            integration_rows,
            [2.25 * cm, frame_width * 0.48, frame_width * 0.52 - 2.25 * cm],
            styles,
        ),
        Spacer(1, 0.08 * cm),
        _p("This is a suggested reflection exercise, not an astrologically timed forecast. Adapt the sequence to your responsibilities and circumstances.", styles["small"]),
        Spacer(1, 0.14 * cm),
        Paragraph("LIFE-CYCLE REFERENCE", styles["section"]),
    ]
    dasha = extras.get("current_dasha") or {}
    if system == "vedic" and dasha.get("maha"):
        period_rows = _natal_dasha_period_rows(dasha, str(header.get("timezone") or "UTC"))
        if period_rows:
            dasha_boundary_note = (
                "Each row shows that level's own local calendar boundaries. An end date marks the transition to the next period at that level."
            )
            if time_caveat := _birth_time_caveat(header):
                dasha_boundary_note += f" These dates depend on the Moon's sidereal position at the supplied birth time; because {time_caveat}, treat the transition dates and Dasha balance as provisional."
            section18_followup.extend([
                Paragraph("CURRENT VIMSHOTTARI PERIODS", styles["section"]),
                _table(
                    ["Period level", "Ruler", "Start", "End"],
                    period_rows,
                    [3.0 * cm, 2.8 * cm, 4.2 * cm, frame_width - 10.0 * cm],
                    styles,
                ),
                Spacer(1, 0.08 * cm),
                _p(dasha_boundary_note, styles["small"]),
            ])
        dasha_readings = _vedic_period_interpretations(core, header, extras)
        for key, label in (
            ("maha", "Mahadasha context"),
            ("antar", "Antardasha context"),
            ("pratyantar", "Pratyantardasha context"),
            ("synthesis", "Reading the active Dasha layers together"),
        ):
            item = dasha_readings.get(key) or {}
            if item.get("draft"):
                section18_followup.append(KeepTogether([
                    Spacer(1, 0.1 * cm),
                    _card(label, narrative(18, f"dasha_{key}", item["draft"]), frame_width, styles, primary),
                ]))
    else:
        message = "No timing cycle is included in this natal chart report."
        if system == "western":
            message = "This report describes the natal chart; it does not include a separate transit or progression forecast."
        elif not header.get("include_dasha", True):
            message = "Vimshottari Dasha was not requested for this report."
        section18_followup.append(_card("Timing scope", message, frame_width, styles, primary))
    moon_nak = extras.get("moon_nakshatra") or {}
    if system == "vedic" and moon_nak:
        pada = f"; Pada {moon_nak['pada']}" if moon_nak.get("pada") else ""
        dasha_readings = _vedic_period_interpretations(core, header, extras)
        nakshatra_reading = (dasha_readings.get("nakshatra") or {}).get("draft")
        section18_followup.extend([
            Spacer(1, 0.14 * cm),
            _card(
                f"Moon Nakshatra: {moon_nak.get('name', 'Not available')}{pada}",
                narrative(18, "nakshatra_interpretation", nakshatra_reading) if nakshatra_reading else f"{moon_nak.get('name', 'Not available')}{pada}",
                frame_width, styles, primary,
            ),
        ])
    remedies = list(viewmodel.get("remedies") or [])
    if remedies:
        remedy_rows = []
        for item in remedies:
            basis = " ".join(str(value) for value in item.get("selection_basis") or [] if value)
            reflection = str(item.get("recommendation") or "")
            explanation = " ".join(part for part in (basis, reflection) if part)
            gemstone = item.get("gemstone")
            if gemstone and item.get("gemstone_rationale"):
                stone_reference = f"{gemstone}. {item.get('gemstone_rationale')}"
            elif gemstone:
                stone_reference = str(gemstone)
            elif system == "vedic":
                functional_status = str(item.get("functional_beneficence") or "")
                selection_basis = [str(value) for value in item.get("selection_basis") or []]
                if str(item.get("planet") or "").casefold() == "overall":
                    stone_reference = "None selected: no planet met the report's Vedic selection criteria."
                elif functional_status.startswith("mixed"):
                    house_basis = next((value for value in selection_basis if value.casefold().startswith("from ") and "rules the" in value.casefold()), "")
                    house_match = re.search(r"rules the (.+?) houses?\.?$", house_basis, re.IGNORECASE)
                    house_detail = "the planet's functional rulership"
                    if house_match:
                        house_labels = house_match.group(1)
                        house_noun = "houses" if " and " in house_labels else "house"
                        house_detail = f"rulership of the {house_labels} {house_noun}"
                    stone_reference = (
                        f"None selected: {house_detail} gives a mixed result under the report's conservative rule."
                    )
                elif functional_status.startswith("unassessed"):
                    stone_reference = "None selected: reliable Lagna-based functional rulership is unavailable."
                else:
                    stone_reference = "None selected under the report's conservative Vedic criteria."
            else:
                stone_reference = "No gemstone selected."
            remedy_rows.append([
                _body_name(item.get("planet"), system),
                explanation,
                stone_reference,
            ])
        western_remedies = system == "western"
        remedy_title = "OPTIONAL PLANETARY SYMBOLS & PRACTICES" if western_remedies else "OPTIONAL JYOTISH PRACTICES"
        remedy_note = (
            "Planet selection is based on the chart factors shown. Stone associations are optional historical Western symbols; sources differ. They are not necessary purchases or proven ways to change traits or outcomes."
            if western_remedies else
            "A Jyotish gemstone appears only when the D1 sign condition and a conservative Lagna-based functional-lordship assessment support listing it. Traditions differ; no stone is a required purchase or a scientifically established remedy."
        )
        section18_followup.extend([
            Spacer(1, 0.14 * cm),
            Paragraph(remedy_title, styles["section"]),
            _table(
                [
                    "Planet",
                    "Selection basis and optional reflection" if western_remedies else "D1 condition and functional lordship",
                    "Historical stone association" if western_remedies else "Optional Jyotish stone reference",
                ],
                remedy_rows,
                [2.5 * cm, frame_width - 8.0 * cm, 5.5 * cm],
                styles,
            ),
            Spacer(1, 0.1 * cm),
            _p(remedy_note, styles["small"]),
        ])
    else:
        section18_followup.extend([
            Spacer(1, 0.14 * cm),
            _card(
                "Optional planetary symbols and practices" if system == "western" else "Optional Jyotish practices",
                "No optional practices were included in this report.", frame_width, styles, primary,
            ),
        ])
    story.extend(section18_followup)

    # 19 / Technical Appendix and Methodology: retain traceable chart evidence,
    # system settings, aspect conventions and limits without exposing software details.
    story.append(PageBreak())
    story += _section(
        19,
        SECTION_NAMES[18],
        (
            "Chart evidence, Vedic relationship conventions, calculation settings and interpretation limits."
            if system == "vedic" else
            narrative(19, "deck", "Chart evidence, aspect conventions, calculation settings and interpretation limits.")
        ),
        styles,
        eyebrow="METHODOLOGY",
    )
    from .aspects import DEFAULT_ORB as NATAL_DEFAULT_ORB, MAJOR as NATAL_ASPECT_ANGLES

    meta = core.get("meta") or {}
    house_context = _natal_house_context(core, system, timed_chart, header)
    use_reliable_houses = house_context["use_houses"]
    precision = str(header.get("birth_time_precision") or "").casefold()
    uncertainty = header.get("birth_time_uncertainty_minutes")
    if not timed_chart or precision == "unknown":
        precision_text = "Unknown; time-sensitive angles and house assignments are omitted from personal interpretation."
    elif precision == "approximate":
        precision_text = "Approximate; house and angle interpretations may shift if the recorded time differs."
        if uncertainty is not None:
            precision_text += f" Stated uncertainty: plus or minus {uncertainty} minutes."
    elif precision == "verified":
        precision_text = "Caller-declared verified; the report does not independently validate the birth record."
    else:
        precision_text = "Not specified; supplied time is used where available, but its historical accuracy is not independently verified."

    birth_reference_parts = [profile["birth_date"]]
    if integration_use_houses and profile["birth_time"] != "Birth time not provided":
        birth_reference_parts.append(profile["birth_time"])
    else:
        birth_reference_parts.append("time unknown")
    birth_reference_parts.append(profile["place"])
    method_rows = [
        ["Birth reference", " · ".join(part for part in birth_reference_parts if part)],
    ]
    if meta.get("latitude") is not None and meta.get("longitude") is not None:
        method_rows.append(["Coordinates", f"{float(meta['latitude']):.6f}° latitude, {float(meta['longitude']):.6f}° longitude"])
    method_rows.extend([
        ["Civil time zone", profile.get("timezone") or "Not supplied"],
        ["Astrology system", profile["system"].title()],
        ["Zodiac convention", profile["zodiac"].replace("_", " ").title()],
        ["House system", profile["house_system"].replace("_", " ").replace("-", " ").title()],
        ["Ayanamsha", str(profile.get("ayanamsha") or "Not applicable").replace("_", " ").title() if profile.get("ayanamsha") else "Not applicable"],
        ["Birth-time precision", precision_text],
    ])
    asc_longitude = (core.get("angles") or {}).get("ascendant")
    mc_longitude = (core.get("angles") or {}).get("mc")
    if use_reliable_houses and asc_longitude is not None:
        method_rows.append(["Ascendant", f"{float(asc_longitude) % 360:.2f}° ecliptic longitude · {_format_sign_degree(asc_longitude)}"])
    if use_reliable_houses and mc_longitude is not None:
        method_rows.append(["Midheaven", f"{float(mc_longitude) % 360:.2f}° ecliptic longitude · {_format_sign_degree(mc_longitude)}"])
    node_value = meta.get("lunar_node")
    if isinstance(node_value, str) and node_value.casefold() in {"true", "mean", "true_node", "mean_node"}:
        node_convention = "True Node" if node_value.casefold().startswith("true") else "Mean Node"
        method_rows.append(["Lunar-node convention", f"{node_convention}; South Node is the opposite point"])
    story.extend([
        Paragraph("BIRTH AND CHART SETTINGS", styles["section"]),
        _table(["Setting", "Value"], method_rows, [4.6 * cm, frame_width - 4.6 * cm], styles),
        Spacer(1, 0.16 * cm),
        Paragraph("CALCULATED NATAL PLANETARY POSITIONS", styles["section"]),
    ])

    reference_bodies = _natal_section02_bodies(core, system=system, timed_chart=use_reliable_houses)
    position_rows = []
    for body in reference_bodies:
        name = _body_name(body.get("name"), system)
        longitude = body.get("lon")
        position = _format_sign_degree(longitude) if longitude is not None else str(body.get("sign") or "Not available")
        house_value = body.get("house") if use_reliable_houses else None
        house_text = str(house_value) if house_value is not None else "Omitted"
        motion_text = "Retrograde" if body.get("retro") is True else "Direct" if body.get("retro") is False else "Not supplied"
        position_rows.append([name, position, house_text, motion_text])
    if position_rows:
        story.append(_table(
            ["Body", "Zodiac position", "House", "Motion"],
            position_rows,
            [3.25 * cm, 5.0 * cm, 1.8 * cm, frame_width - 10.05 * cm],
            styles,
        ))
    else:
        story.append(_card("Planetary positions", "No planetary positions were supplied in the calculated chart data.", frame_width, styles, primary))
    if system == "vedic":
        aspect_method_title = "Vedic relationship conventions"
        aspect_method_card_title = "How to read the Vedic relationship tables"
        aspect_method_text = (
            "The classical Vedic reference uses sign-counted graha drishti and same-sign associations among the seven grahas. "
            "A measured degree separation is shown only for a specifically identified close yuti. "
            "The Vedic tables do not use Western degree-aspect families or modern points."
        )
    else:
        aspect_method_title = "Aspect and house reference"
        aspect_method_card_title = "How to read the aspect table"
        aspect_names = sorted(NATAL_ASPECT_ANGLES, key=lambda name: NATAL_ASPECT_ANGLES[name])
        aspect_angle_text = ", ".join(
            f"{name.title()} ({NATAL_ASPECT_ANGLES[name]:g}°)" for name in aspect_names
        )
        default_orb = float(NATAL_DEFAULT_ORB.get("default", 5.0))
        luminary_orb = max(float(NATAL_DEFAULT_ORB.get("Sun", default_orb)), float(NATAL_DEFAULT_ORB.get("Moon", default_orb)))
        aspect_method_text = (
            f"The degree-based natal aspect reference checks {aspect_angle_text}. "
            f"The standard orb is up to {default_orb:g}° for most pairs and up to {luminary_orb:g}° when the Sun or Moon is involved. "
            "An orb is the angular distance from the exact aspect. Applying or separating is shown only when relative motion supports that distinction; otherwise phase is marked not set."
        )
    story.append(PageBreak())
    story.extend([
        Paragraph("19 / METHODOLOGY CONTINUED", styles["eyebrow"]),
        Paragraph(aspect_method_title, styles["title"]),
        Paragraph(
            "These notes explain the Vedic sign-based relationship tables and house references."
            if system == "vedic" else
            narrative(19, "aspect_deck", "How contact strength, house assignments and interpretation limits are represented."),
            styles["deck"],
        ),
        Paragraph("ASPECT CONVENTIONS", styles["section"]),
        _card(aspect_method_card_title, aspect_method_text, frame_width, styles, primary),
        Spacer(1, 0.12 * cm),
        _card("Interpretation limits", narrative(
            19,
            "interpretation_limits",
            "The chart is calculated from the birth details and settings shown above; this report does not independently verify the source record. House and angle interpretations depend on birth-time accuracy. Astrological descriptions are symbolic reflection, not scientific assessment, diagnosis, or a guarantee of traits or outcomes.",
        ), frame_width, styles, primary),
    ])

    # House-reference material follows the conventions on the same appendix page.
    story.append(Paragraph("HOUSE SIGNS AND TRADITIONAL RULERS", styles["section"]))
    if use_reliable_houses:
        house_reference_rows = []
        for house_number in range(1, 13):
            sign = house_context["house_sign"](house_number)
            if not sign:
                house_reference_rows.append([f"{house_number:02d}", "Unavailable", "Unavailable"])
                continue
            ruler_name = _TRADITIONAL_RULERS.get(sign)
            ruler_body = house_context["bodies"].get(_planet_key(ruler_name)) if ruler_name else None
            ruler_place = house_context["placement"](_planet_key(ruler_name)) if ruler_body and ruler_name else "Placement unavailable"
            house_row = next((item for item in core.get("houses") or [] if int(item.get("num") or 0) == house_number), None)
            cusp = house_row.get("cusp_lon") if house_row else None
            if profile["house_system"].casefold().replace("-", "_").replace(" ", "_") == "whole_sign":
                sign_ref = sign
            else:
                sign_ref = _format_sign_degree(cusp) if cusp is not None else sign
            if ruler_body and ruler_name:
                ruler_location = str(ruler_body.get("sign") or "placement unavailable")
                if use_reliable_houses and ruler_body.get("house") is not None:
                    ruler_location += f" / {_ordinal(int(ruler_body['house']))}"
                ruler_reference = f"{ruler_name} · {ruler_location}"
            else:
                ruler_reference = f"{ruler_name or 'Not assigned'} · Placement unavailable"
            house_reference_rows.append([f"{house_number:02d}", sign_ref, ruler_reference])
        story.append(_table(["House", "Sign / cusp", "Traditional ruler and natal placement"], house_reference_rows, [1.65 * cm, 4.2 * cm, frame_width - 5.85 * cm], styles))
    else:
        story.append(_card("House reference", "House cusps, personal house rulers, and planet-to-house assignments are omitted because the birth time is unknown or not treated as reliable. The sign and degree positions remain available above.", frame_width, styles, primary))

    story.append(PageBreak())
    story.extend([
        Paragraph("19 / CHART REFERENCE CONTINUED", styles["eyebrow"]),
        Paragraph(
            "Planetary condition and Vedic relationship references"
            if system == "vedic" else
            "Planetary condition and aspect references",
            styles["title"],
        ),
        Paragraph(
            "The Vedic conditions and sign-based relationships included in this report."
            if system == "vedic" else
            narrative(19, "condition_deck", "The chart conditions and selected aspect interpretations used in the report."),
            styles["deck"],
        ),
    ])
    if dignity_rows:
        story.extend([
            Paragraph("PLANETARY CONDITIONS REFERENCE", styles["section"]),
            _table(["Planet", "Natal placement", "Condition"], dignity_rows, [3.0 * cm, 4.0 * cm, frame_width - 7.0 * cm], styles),
        ])
    story.extend([
        Spacer(1, 0.15 * cm),
    ])
    # The Vedic relationship table has long explanatory rows. Start it on a
    # fresh body page so its final row cannot spill onto an unheaded orphan page.
    if system == "vedic" and aspect_reading.get("rows"):
        story.append(PageBreak())
        story.extend([
            Paragraph("19 / CHART REFERENCE CONTINUED", styles["eyebrow"]),
            Paragraph("Prioritized Vedic planetary relationships", styles["title"]),
            Paragraph(
                narrative(
                    19,
                    "relationship_deck",
                    "The table distinguishes sign-based graha drishti from same-sign associations and reports measured degree proximity where available.",
                ),
                styles["deck"],
            ),
        ])
    else:
        story.append(Paragraph(
            "PRIORITIZED NATAL ASPECTS",
            styles["section"],
        ))
    story.append(_table(
            aspect_reading.get("table_headers") or ["Natal contact", "Orb", "Interpretive thread"],
            aspect_reading["rows"][:6],
            [4.0 * cm, 2.55 * cm, frame_width - 6.55 * cm]
            if system == "vedic" else [4.0 * cm, 1.45 * cm, frame_width - 5.45 * cm],
            styles,
        ) if aspect_reading.get("rows") else _card("Natal aspects", "No calculated aspects were available for this reference.", frame_width, styles, primary))

    if system == "vedic":
        complete_vedic_rows = aspect_reading.get("reference_rows") or []
        story.append(PageBreak())
        story.extend([
            Paragraph("19 / CHART REFERENCE CONTINUED", styles["eyebrow"]),
            Paragraph("Complete Vedic Relationship Reference", styles["title"]),
            Paragraph(
                _vedic_relationship_reference_deck(complete_vedic_rows),
                styles["deck"],
            ),
            Paragraph("CLASSICAL VEDIC RELATIONSHIPS", styles["section"]),
            _table(
                ["Relationship", "Basis", "Calculated chart context"],
                complete_vedic_rows,
                [3.1 * cm, 3.2 * cm, frame_width - 6.3 * cm],
                styles,
            ) if complete_vedic_rows else _card(
                "No selected classical relationship",
                "No classical graha drishti or same-sign association was calculated for this chart reference.",
                frame_width, styles, primary,
            ),
        ])
    else:
        all_aspect_rows = [
            [
                f"{_body_name((natal_bodies_by_key.get(item.get('p1')) or {}).get('name') or item.get('p1'), system)} "
                f"{str(item.get('type') or 'contact').title()} "
                f"{_body_name((natal_bodies_by_key.get(item.get('p2')) or {}).get('name') or item.get('p2'), system)}",
                f"{float(item.get('orb')):.2f}°" if item.get("orb") is not None else "Not supplied",
                "Applying" if item.get("applying") is True else "Separating" if item.get("applying") is False else "Not set",
            ]
            for item in aspects_sorted
        ]
        if all_aspect_rows:
            story.append(PageBreak())
            story.extend([
                Paragraph("19 / CHART REFERENCE CONTINUED", styles["eyebrow"]),
                Paragraph("Complete Natal Aspect Reference", styles["title"]),
                Paragraph(narrative(19, "complete_aspect_deck", "The full calculated aspect list, with orb and phase where available."), styles["deck"]),
                Paragraph("COMPLETE NATAL ASPECT REFERENCE", styles["section"]),
                _table(["Aspect", "Orb", "Phase"], all_aspect_rows, aspect_col_widths, styles),
            ])
    if core.get("warnings"):
        warnings = [str(item) for item in core["warnings"] if item]
        if system == "vedic":
            # The classical Vedic appendix does not publish modern-point aspect
            # diagnostics such as a missing Chiron aspect position.
            warnings = [item for item in warnings if not re.search(r"\bchiron\b", item, re.IGNORECASE)]
        warning_text = "; ".join(warnings)
        if warning_text:
            story.extend([
                Spacer(1, 0.2 * cm),
                _card("Chart calculation note", warning_text, frame_width, styles, primary),
            ])
    doc.build(story)
    audit_rendered_pdf_advisory(output, "natal_full_report")
    return str(output)
