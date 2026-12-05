"""Enhanced PDF renderer for interpreted yearly horoscope reports."""

from __future__ import annotations

import io
import inspect
import logging
import math
import re
import textwrap
import calendar
from dataclasses import dataclass, field
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .report_editorial_quality import (
    audit_rendered_pdf_advisory,
    collapse_adjacent_duplicate_phrases,
)
from .reportlab_branding import (
    active_report_primary_color,
    draw_brand_logo,
    draw_report_footer,
    register_reportlab_fonts,
    reset_report_primary_color,
    report_palette_rgb,
    set_report_primary_color,
)
from .career_symbols import (
    FONT_FILES as SYMBOL_FONT_FILES,
    planet_glyph,
    symbol_font,
    verify_symbol_fonts,
)
from .yearly_natal_interpretation import build_natal_interpretation_profile
from .yearly_interpretation_layer import (
    SECTION02_MAX_TRANSITS_PER_MONTH,
    SECTION02_TOP_TRANSIT_LIMIT,
    SECTION04_MAX_TRANSIT_CONTACTS,
    SECTION04_MAX_TRANSITS_PER_MONTH,
    is_contextual_calendar_event,
    select_monthly_event_cards,
    strip_internal_generator_language,
    strip_internal_event_metadata_recursive,
    strip_internal_ids,
    strip_internal_ids_recursive,
)
from .yearly_pdf_design import load_yearly_pdf_design

logger = logging.getLogger(__name__)
YEARLY_PDF_DESIGN, _YEARLY_PDF_DESIGN_DIAGNOSTICS = load_yearly_pdf_design()
for _design_diagnostic in _YEARLY_PDF_DESIGN_DIAGNOSTICS:
    logger.warning("YEARLY_PDF_DESIGN %s", _design_diagnostic)

# --------------------------------------------------------------------------------------
# Branding constants & typography guidance
# --------------------------------------------------------------------------------------
_SHARED_RGB = report_palette_rgb()
try:
    _REPORTLAB_DRAW_STRING_SUPPORTS_SHAPING = (
        "shaping" in inspect.signature(canvas.Canvas.drawString).parameters
    )
except (TypeError, ValueError):  # pragma: no cover - unusual wrapped implementations
    _REPORTLAB_DRAW_STRING_SUPPORTS_SHAPING = False


def _hex_rgb(value: str) -> Tuple[float, float, float]:
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5))


def _yearly_month_area_card_body(interpretation: str, action: str) -> str:
    """Avoid printing a practical step twice when the reading already names it."""
    area_text = str(interpretation or "").strip()
    action_text = str(action or "").strip()
    if not action_text:
        return area_text

    def normalized(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()

    action_key = normalized(action_text)
    area_key = normalized(area_text)
    if action_key and action_key in area_key:
        return area_text

    # Generators sometimes place a practical check inside the interpretation,
    # then return the same step again in practical_action. Compare that labeled
    # sentence with the action after removing the label and any action lead-in.
    for match in re.finditer(
        r"\bpractical\s+(?:check|step|focus|action)\s*:\s*(.+?)(?:[.!?]|$)",
        area_text, re.IGNORECASE | re.DOTALL,
    ):
        tail = normalized(match.group(1))
        if tail and (tail in action_key or action_key in tail):
            return area_text
    return f"{area_text}\nPractical focus: {action_text}" if area_text else action_text


class _YearlyBrandColors(dict):
    """Expose the caller's render-local accent to all legacy drawing helpers."""

    def __getitem__(self, key: str):
        primary_hex = active_report_primary_color()
        if primary_hex and key in {"crimson", "crimson_dark", "crimson_light"}:
            primary = report_palette_rgb(primary_hex)["primary"]
            if key == "crimson":
                return primary
            if key == "crimson_dark":
                return tuple(channel * 0.66 for channel in primary)
            return tuple(channel * 0.93 + 0.07 for channel in primary)
        return super().__getitem__(key)


BRAND_COLORS = _YearlyBrandColors({
    "crimson": _SHARED_RGB["primary"],
    "crimson_dark": _hex_rgb("#8E2525"),
    "crimson_light": _hex_rgb("#FBEAEA"),
    "energy_green": (0.82, 0.94, 0.86),
    "care_amber": (0.99, 0.9, 0.8),
    "text_dark": _SHARED_RGB["ink"],
    "text_light": _SHARED_RGB["muted"],
    "divider": _SHARED_RGB["line"],
    "navy": _SHARED_RGB["navy"],
    "paper": _SHARED_RGB["paper"],
    "pale_blue": _SHARED_RGB["pale_blue"],
    "white": (1, 1, 1),
})

HOUSE_KEYWORDS = {
    1: "Identity, vitality, first impressions",
    2: "Resources, income, values",
    3: "Learning, siblings, daily logistics",
    4: "Home, roots, family systems",
    5: "Creativity, dating, children",
    6: "Routines, health, service",
    7: "Partnerships, contracts, collaboration",
    8: "Shared assets, transformation, intimacy",
    9: "Travel, study, publishing, belief",
    10: "Career, reputation, public standing",
    11: "Allies, networks, future goals",
    12: "Rest, subconscious, spiritual reset",
}

PAGE_LAYOUT = {
    "margin": 2 * cm,
    "header_height": 1.4 * cm,
    "footer_height": 1.6 * cm,
}


class YearlyBrandCanvas(canvas.Canvas):
    """Keep legacy drawing calls while using the career report's font family."""

    _FONT_MAP = {"Helvetica": "Inter", "Helvetica-Bold": "Inter-Bold"}
    _CARD_TOP_CLEARANCE = 0.07 * cm
    _CARD_TEXT_INSET = 3.0
    _MIN_CARD_TEXT_PANEL_WIDTH = 90.0
    _MIN_CARD_TEXT_PANEL_HEIGHT = 18.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._active_text_panel: tuple[float, float, float, float] | None = None

    def setFont(self, fontName: str, fontSize: float, leading: float | None = None) -> None:
        super().setFont(self._FONT_MAP.get(fontName, fontName), fontSize, leading)

    def stringWidth(self, text: str, fontName: str | None = None, fontSize: float | None = None) -> float:
        mapped_name = self._FONT_MAP.get(fontName or self._fontname, fontName or self._fontname)
        return super().stringWidth(text, mapped_name, fontSize or self._fontsize)

    def roundRect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        radius: float,
        stroke: int = 1,
        fill: int = 0,
    ) -> None:
        """Draw the panel and remember its bounds for text inset correction."""
        drawn_height = height + self._CARD_TOP_CLEARANCE
        if (
            width >= self._MIN_CARD_TEXT_PANEL_WIDTH
            and drawn_height >= self._MIN_CARD_TEXT_PANEL_HEIGHT
        ):
            self._active_text_panel = (x, y, x + width, y + drawn_height)
        return super().roundRect(
            x, y, width, drawn_height, radius,
            stroke=stroke, fill=fill,
        )

    def drawString(
        self,
        x: float,
        y: float,
        text: str,
        mode: int | None = None,
        charSpace: float = 0,
        direction: str | None = None,
        wordSpace: float | None = None,
        shaping: bool = False,
    ) -> None:
        """Inset text drawn inside rounded cards without moving page copy."""
        bounds = self._active_text_panel
        if bounds is not None:
            left, bottom, right, top = bounds
            if left <= x <= right and bottom <= y <= top:
                y -= self._CARD_TEXT_INSET
        draw_options = {
            "mode": mode,
            "charSpace": charSpace,
            "direction": direction,
            "wordSpace": wordSpace,
        }
        if _REPORTLAB_DRAW_STRING_SUPPORTS_SHAPING:
            draw_options["shaping"] = shaping
        return super().drawString(x, y, text, **draw_options)

    def showPage(self) -> None:
        self._active_text_panel = None
        return super().showPage()

FILLER_PREFIXES = (
    "absolutely",
    "here are some",
    "here's",
    "as we step into",
    "as you step into",
    "let's",
    "remember",
    "in summary",
)

GENERIC_BULLET_STRINGS = (
    "communicate openly",
    "reflect on your goals",
    "prioritize self care",
)

LIFE_AREA_KEYWORDS = {
    "career": {"career", "ambition", "mission", "work", "profession", "midheaven", "mc"},
    "money": {"finance", "money", "income", "earnings", "resources"},
    "home": {"home", "family", "roots", "domestic", "foundation"},
    "love": {"relationship", "love", "venus", "partnership", "marriage"},
    "health": {"health", "wellbeing", "energy", "body", "vitality"},
    "inner": {"spiritual", "healing", "inner", "emotional", "intuition"},
    "learning": {"learning", "study", "education", "communication", "writing", "travel"},
    "community": {"community", "network", "friends", "groups", "long-term goals"},
    "creativity": {"creativity", "creative", "self-expression", "arts", "children"},
}


def _sanitize_bullet_artifacts(text: str) -> str:
    if not text:
        return ""
    cleaned = text.strip()
    cleaned = re.sub(r"^[\s•\-*]+", "", cleaned)
    return cleaned.strip()


def _clean_reader_phrase_artifacts(text: str) -> str:
    """Normalize known legacy phrases that read as broken or machine-built prose."""
    cleaned = str(text or "")
    cleaned = re.sub(
        r"\bThe Sun['’\uFFFD]s\s+\*{0,2}([A-Z][a-z]+\s+\d{1,2})\s+eclipse\b\*{0,2}",
        r"The \1 solar eclipse",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\bThe Moon['’\uFFFD]s\s+\*{0,2}([A-Z][a-z]+\s+\d{1,2})\s+eclipse\b\*{0,2}",
        r"The \1 lunar eclipse",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bSun\s+eclipse\b", "solar eclipse", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bMoon\s+eclipse\b", "lunar eclipse", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\bis\s+(solar|lunar)\s+eclipse\b",
        r"is a \1 eclipse",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Keep internal ephemeris identifiers out of customer-facing PDF prose.
    cleaned = re.sub(r"\b(?:True|Mean)\s*Node\b", "North Node", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bNorthNode\b", "North Node", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bSouthNode\b", "South Node", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"The clearest supplied contact for ([^.]+?) is a (solar|lunar) eclipse\. This is symbolic timing context, not a promise of an event\.",
        lambda match: (
            f"A {match.group(2).lower()} eclipse is the clearest selected timing marker for "
            f"{match.group(1).strip().casefold()} this month. It is symbolic context, not a prediction of a specific outcome."
        ),
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:powerfully|strongly|notably|gently|subtly)\s+\w+\s+challenges?\s+(?:around|with|for)\s+([^.!?]+)([.!?])",
        lambda match: f"This contact may bring friction around {match.group(1).strip()}{match.group(2)}",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:its|it's)\s+an active chart contact is symbolic context(?:, not a promised result)?\.?",
        "This is symbolic timing context, not a promise of an event.",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _strip_markdown(text: str) -> str:
    """Remove markdown syntax and convert to plain text for PDF rendering.
    
    Markdown → Plain Text conversions:
    - ### Heading → Heading (remove ### and ####)
    - **bold** → bold (remove **)
    - *italic* → italic (remove *)
    - Numbered lists (1. item) → • item
    - Bullet lists (- item or * item) → • item
    - Remove extra blank lines
    """
    if not text:
        return ""

    text = strip_internal_generator_language(text)
    
    lines = text.split('\n')
    cleaned_lines = []

    for line in lines:
        line = line.strip()

        # Skip empty lines
        if not line:
            continue

        # Convert markdown headings (###, ####, etc.) to plain text
        # Remove heading markers both at start and anywhere in the line
        line = re.sub(r'^#{1,6}\s*', '', line)  # At start (space optional)
        line = re.sub(r'\s*#{1,6}\s*', ' ', line)  # Anywhere else (spaces optional)

        # Convert **bold** or __bold__ to plain text (remove markers)
        line = re.sub(r'\*\*([^*]+)\*\*', r'\1', line)
        line = re.sub(r'__([^_]+)__', r'\1', line)

        # Convert *italic* or _italic_ to plain text (remove markers)
        line = re.sub(r'\*([^*]+)\*', r'\1', line)
        line = re.sub(r'_([^_]+)_', r'\1', line)

        # Convert numbered lists (1. item, 2. item) to bullets
        line = re.sub(r'^\d+\.\s+', '• ', line)

        # Convert markdown bullets (- item or * item) to standard bullets
        line = re.sub(r'^[-*]\s+', '• ', line)

        # Remove any leftover repeated markdown markers like **, ###, or ```
        line = re.sub(r'(\*{2,}|#{2,}|`{2,})', ' ', line)

        # Clean up multiple spaces
        line = re.sub(r'\s+', ' ', line).strip()

        if line:
            cleaned_lines.append(line)

    # Join with single space instead of newlines for paragraph text
    cleaned = _clean_reader_phrase_artifacts(' '.join(cleaned_lines))
    # Astrology output can use Swiss Ephemeris point identifiers internally.
    # Use reader-facing node names throughout the PDF while retaining the
    # original identifiers in the calculated data model.
    cleaned = _reader_facing_point_labels(cleaned)
    return collapse_adjacent_duplicate_phrases(cleaned)


def _reader_facing_point_labels(text: str) -> str:
    """Replace calculation identifiers with familiar names at PDF output."""
    cleaned = str(text or "")
    cleaned = re.sub(
        r"\b(?:True|Mean)\s*Node\b|\b(?:True|Mean)Node\b",
        "North Node", cleaned, flags=re.IGNORECASE,
    )
    return re.sub(
        r"\bSouth\s*Node\b|\bSouthNode\b",
        "South Node", cleaned, flags=re.IGNORECASE,
    )

@dataclass
class TocEntry:
    """Table-of-contents entry with bookmark metadata."""

    title: str
    level: int
    page: int
    anchor: str


@dataclass
class RenderState:
    """Tracks pagination, bookmarks, and QA metadata during rendering."""

    collecting: bool
    current_page: int = 0
    current_section: str = ""
    current_month_label: str = ""
    total_pages: int = 0
    toc_entries: List[TocEntry] = field(default_factory=list)
    toc_cursor: int = 0
    paragraph_event_links: List[Dict[str, Any]] = field(default_factory=list)
    monthly_section_registered: bool = False

    def reset(self, collecting: bool) -> None:
        self.collecting = collecting
        self.current_page = 0
        self.current_section = ""
        self.current_month_label = ""
        self.toc_entries = []
        self.toc_cursor = 0
        self.paragraph_event_links = []
        self.monthly_section_registered = False

    def register_section(self, title: str, level: int, pdf: Optional[canvas.Canvas] = None) -> str:
        anchor = _slugify(title, suffix=str(len(self.toc_entries) + self.toc_cursor))
        if self.collecting:
            self.toc_entries.append(TocEntry(title=title, level=level, page=self.current_page, anchor=anchor))
            return anchor

        if self.toc_cursor < len(self.toc_entries):
            entry = self.toc_entries[self.toc_cursor]
            entry.page = self.current_page
            if not entry.anchor:
                entry.anchor = anchor
            anchor = entry.anchor
        else:
            self.toc_entries.append(TocEntry(title=title, level=level, page=self.current_page, anchor=anchor))

        self.toc_cursor += 1
        if pdf is not None:
            pdf.bookmarkPage(anchor)
            pdf.addOutlineEntry(title, anchor, level - 1, closed=False)
        return anchor

    def record_paragraph_events(self, section: str, text: str, events: Iterable[Dict[str, Any]]) -> None:
        links = []
        for ev in events:
            event_id = ev.get("id") or _slugify(
                f"{ev.get('date')} {ev.get('transit_body')} {ev.get('aspect')} {ev.get('natal_body')}"
            )
            links.append(event_id)
        if links:
            self.paragraph_event_links.append({"section": section, "text": text[:120], "events": links})


class ContentValidator:
    """Applies guardrails before rendering copy to the PDF."""

    def __init__(self, target_year: int) -> None:
        self.target_year = target_year
        self.previous_year = target_year - 1

    def clean_text(self, text: str, *, month_label: Optional[str] = None) -> str:
        if not text:
            return ""
        # NOTE: We no longer strip markdown - it will be parsed and formatted by _parse_and_render_markdown()
        cleaned = _clean_reader_phrase_artifacts(text.strip())
        while "  " in cleaned:
            cleaned = cleaned.replace("  ", " ")
        lower = cleaned.lower()
        for prefix in FILLER_PREFIXES:
            if lower.startswith(prefix):
                cleaned = cleaned[len(prefix) :].lstrip(" ,-.!")
                break
        cleaned = self._strip_generic_phrases(cleaned)
        cleaned = self._strip_technical_notation(cleaned)
        if month_label:
            cleaned = self._clean_month_year_mentions(cleaned, month_label)
        else:
            self._guard_year_mentions(cleaned, allow_previous=False)
        return cleaned

    def _strip_generic_phrases(self, text: str) -> str:
        for phrase in GENERIC_BULLET_STRINGS:
            text = re.sub(rf"\b{re.escape(phrase)}\b", "", text, flags=re.IGNORECASE)
        return text.strip()

    def _strip_technical_notation(self, text: str) -> str:
        text = re.sub(r"\[[^\]]+\]", "", text)
        text = re.sub(
            r"(?P<phase>applying|separating)\s+(?P<aspect>[a-z\s]+?)\s+at\s+\d+(?:\.\d+)?°\s+orb",
            lambda m: f"{m.group('aspect').strip().title()} influence",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(r"\d+(?:\.\d+)?°\s*orb", "", text, flags=re.IGNORECASE)
        text = text.replace("Applying opposition", "Opposition")
        return " ".join(text.split())

    def _guard_year_mentions(self, text: str, allow_previous: bool) -> None:
        """Check for wrong year mentions and log warning.
        
        For a 2026 forecast, we only include months from 2026 (Jan-Dec 2026).
        Any mention of 2025 or other years is incorrect and should be logged.
        
        We log warnings instead of raising errors to prevent PDF rendering failures.
        """
        prev = str(self.previous_year)
        if prev in text and not allow_previous:
            # Log warning but DON'T raise - let PDF render with the text
            logger.warning(f"⚠️ WRONG_YEAR_DETECTED: Content mentions {prev} but target year is {self.target_year}")
            logger.debug(f"Text preview: {text[:200]}")

    def _clean_month_year_mentions(self, text: str, month_label: str) -> str:
        allowed_years = {self.target_year}
        month_date = None
        raw_label = str(month_label).strip()
        for pattern in ("%B %Y", "%b %Y", "%Y-%m", "%Y-%m-%d"):
            try:
                value = raw_label[:10] if pattern == "%Y-%m-%d" else raw_label
                month_date = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
        if month_date and month_date.year == self.target_year and month_date.month == 12:
            allowed_years.add(self.target_year + 1)

        allowed_labels = {str(year) for year in allowed_years}
        year_pattern = r"(?<!\d)(?:19|20)\d{2}(?!\d)"
        mismatched = set(re.findall(year_pattern, text)) - allowed_labels
        if not mismatched:
            return text

        logger.warning(
            "yearly_month_text_removed_inconsistent_year",
            extra={"month": month_label, "years": sorted(mismatched)},
        )
        retained = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
            sentence_years = set(re.findall(year_pattern, sentence))
            if sentence.strip() and not (sentence_years - allowed_labels):
                retained.append(sentence.strip())
        return " ".join(retained)

    def sanitize_actions(self, actions: List[str], *, month_label: Optional[str] = None) -> List[str]:
        sanitized: List[str] = []
        for action in (actions or [])[:7]:
            clean = self.clean_text(_strip_markdown(str(action or "")), month_label=month_label)
            clean = clean.strip()
            if clean.endswith("..."):
                clean = clean.rstrip(".")
            if clean:
                sanitized.append(clean)
        return sanitized

    def inject_transit_references(self, text: str, events: List[Dict[str, Any]], min_refs: int = 2) -> str:
        if not events or min_refs <= 0:
            return text
        references = []
        for ev in events[:min_refs]:
            snippet = _format_transit_sentence(ev)
            if snippet:
                references.append(snippet)
        if not references:
            return text
        joiner = " " if text else ""
        return f"{text}{joiner}{' '.join(references)}"

    def ensure_month_has_events(self, events: List[Dict[str, Any]], month_label: str) -> None:
        if len(events) < 2:
            logger.info(
                "yearly_month_has_sparse_transit_evidence",
                extra={"month": month_label, "event_count": len(events)},
            )


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------

def render_enhanced_yearly_pdf(payload: Dict[str, Any], out_path: str) -> str:
    """Render the interpreted yearly forecast with the WhatHoroscope PDF spec."""

    register_reportlab_fonts()
    verify_symbol_fonts()
    for symbol_name, symbol_path in SYMBOL_FONT_FILES.items():
        if symbol_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(symbol_name, str(symbol_path)))
    
    try:
        report = payload.get("report") or {}
        meta = report.get("meta") or {}
        target_year = int(meta.get("target_year") or meta.get("year") or datetime.utcnow().year)
    except Exception as e:
        logger.error(f"ERROR in render_enhanced_yearly_pdf at meta extraction: {e}")
        logger.error(f"Report type: {type(payload.get('report'))}")
        raise
    
    # LOG INCOMING REPORT DATA
    logger.info(
        f"PDF_RENDER_START: year={target_year} months={len(report.get('months', []))} " +
        f"eclipses={len(report.get('eclipses_and_lunations', []))} " +
        f"eclipse_guidance_length={len(report.get('eclipse_guidance', ''))} path={out_path}"
    )
    
    # Log eclipse details
    eclipses = report.get("eclipses_and_lunations", [])
    for i, eclipse in enumerate(eclipses[:5]):  # Log first 5 eclipses
        eclipse_date = eclipse.get("date")
        date_str = eclipse_date.isoformat() if hasattr(eclipse_date, 'isoformat') else str(eclipse_date)
        guidance = eclipse.get("guidance", "")
        guidance_preview = (guidance[:50] + "...") if guidance and len(guidance) > 50 else (guidance or "None")
        
        logger.debug(
            f"PDF_ECLIPSE_{i+1}: {date_str} kind={eclipse.get('kind')} sign={eclipse.get('sign')} " +
            f"house={eclipse.get('house')} guidance_len={len(guidance)} preview={guidance_preview}"
        )
    
    validator = ContentValidator(target_year)
    try:
        sanitized_report = _prepare_report(report, validator)
    except Exception as e:
        logger.error(f"ERROR in _prepare_report: {e}")
        logger.error(f"Report keys: {report.keys() if isinstance(report, dict) else 'not a dict'}")
        logger.error(f"Eclipses type: {type(report.get('eclipses_and_lunations', []))}")
        if 'eclipses_and_lunations' in report:
            eclipses = report['eclipses_and_lunations']
            if eclipses:
                logger.error(f"First eclipse type: {type(eclipses[0])}")
                logger.error(f"First eclipse: {eclipses[0]}")
        raise

    planner_internal_report = payload.get("_planner_internal_report")
    if isinstance(planner_internal_report, dict):
        # This private sidecar bypasses customer-copy sanitization only for
        # Section 06's evidence selection. Renderers use explicit display
        # fields, so canonical IDs and raw ranking data are never printed.
        sanitized_report["_planner_internal_report"] = planner_internal_report
    
    # LOG AFTER SANITIZATION
    logger.info(
        f"PDF_AFTER_SANITIZATION: eclipses={len(sanitized_report.get('eclipses_and_lunations', []))} " +
        f"months={len(sanitized_report.get('months', []))}"
    )

    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    generated_at = payload.get("generated_at") or datetime.utcnow().isoformat()

    # First pass: gather TOC entries and total pages
    buffer = io.BytesIO()
    first_state = RenderState(collecting=True)
    primary_hex = (meta.get("branding") or {}).get("primary_hex")
    palette_token = set_report_primary_color(primary_hex)
    try:
        _render_pdf(
            YearlyBrandCanvas(buffer, pagesize=A4),
            sanitized_report,
            meta,
            generated_at,
            validator,
            first_state,
        )
    finally:
        reset_report_primary_color(palette_token)

    # Second pass: real PDF with TOC, headers, and page counts
    second_state = RenderState(collecting=False)
    second_state.toc_entries = list(first_state.toc_entries)
    second_state.total_pages = first_state.current_page
    pdf = YearlyBrandCanvas(str(path), pagesize=A4)
    pdf.setTitle(f"{target_year} Personalized Yearly Forecast")
    pdf.setAuthor("WhatHoroscope.com")
    pdf.setSubject(f"{target_year} Yearly Forecast for {meta.get('profile_name') or 'Client'}")
    pdf.setKeywords("astrology, yearly horoscope, WhatHoroscope, personalized forecast")
    palette_token = set_report_primary_color(primary_hex)
    try:
        _render_pdf(pdf, sanitized_report, meta, generated_at, validator, second_state)
    finally:
        reset_report_primary_color(palette_token)
    audit_rendered_pdf_advisory(path, "yearly_forecast")
    logger.info("enhanced_yearly_pdf_rendered", extra={"pages": second_state.current_page, "path": str(path)})
    return str(path)


# --------------------------------------------------------------------------------------
# Rendering orchestrator
# --------------------------------------------------------------------------------------

def _render_pdf(
    pdf: canvas.Canvas,
    report: Dict[str, Any],
    meta: Dict[str, Any],
    generated_at: str,
    validator: ContentValidator,
    state: RenderState,
) -> None:
    width, height = A4
    profile = _extract_profile(meta)
    profile["prepared_date"] = _format_generated_at(generated_at)
    branding = meta.get("branding") or report.get("branding") or {}
    _render_cover_page(pdf, width, height, profile, generated_at, state, branding)
    _render_table_of_contents(pdf, width, height, state, profile)
    _render_year_at_glance(pdf, width, height, report.get("year_at_glance") or {}, profile, validator, state)
    if profile.get("system", "").lower() == "western":
        _render_western_birth_chart_2027(
            pdf, width, height, report.get("natal_chart") or {}, profile, state
        )
        _render_western_life_forecasts(
            pdf, width, height, report.get("annual_life_forecasts") or [], profile, state
        )
        _render_western_major_turning_points(
            pdf,
            width,
            height,
            report.get("major_turning_points") or [],
            str((report.get("section_narratives") or {}).get("section_04") or ""),
            profile,
            state,
        )
    else:
        _render_usage_primer(pdf, width, height, profile, state)
        _render_natal_snapshot(pdf, width, height, report, profile, meta, state)
        _render_methodology_page(pdf, width, height, report, profile, meta, state)
    if profile.get("system", "").lower() != "western":
        # Vedic reports retain their established eclipse and retrograde pages.
        _render_eclipses(
            pdf, width, height,
            report.get("eclipses_and_lunations") or [],
            profile, state,
            eclipse_guidance=report.get("eclipse_guidance", "")
        )
        _render_retrograde_summary(pdf, width, height, report, profile, state)

    for month in _ordered_months(report.get("months") or []):
        _render_monthly_section(pdf, width, height, month, profile, validator, state)

    if profile.get("system", "").lower() == "western":
        _render_western_personal_planner(
            pdf, width, height, report, profile, state,
        )
        _render_western_understanding_forecast(
            pdf, width, height, report, profile, meta, state,
        )
    else:
        _render_appendices(pdf, width, height, report, profile, state)
        _render_sources_page(pdf, width, height, profile, meta, generated_at, state)
    pdf.save()


# --------------------------------------------------------------------------------------
# Cover page and TOC
# --------------------------------------------------------------------------------------

def _render_cover_page(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    profile: Dict[str, str],
    generated_at: str,
    state: RenderState,
    branding: Dict[str, Any],
) -> None:
    """Draw the same quiet editorial cover used by the career report."""
    if profile.get("system", "").lower() == "western":
        _render_western_yearly_cover(
            pdf, width, height, profile, generated_at, state, branding
        )
        return

    margin = PAGE_LAYOUT["margin"]
    prepared_date = profile.get("prepared_date") or _format_generated_at(generated_at)
    draw_brand_logo(pdf, margin, height - 3.2 * cm, 3.8 * cm, 1.42 * cm, branding)

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(margin, height - 4.05 * cm, "PERSONALIZED YEARLY ASTROLOGY REPORT")
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 32)
    pdf.drawString(margin, height - 6.05 * cm, "Yearly Forecast")
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    pdf.setFont("Inter", 11)
    pdf.drawString(margin, height - 6.85 * cm, f"A personalized guide to the year ahead, {profile['year']}")

    pdf.setFont("Inter-Bold", 8.5)
    pdf.drawString(margin, height - 8.0 * cm, "PREPARED EXCLUSIVELY FOR")
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    name_font_size = 21
    while name_font_size > 12 and pdf.stringWidth(
        profile["name"], "LibreBaskerville-Bold", name_font_size
    ) > width - 2 * margin:
        name_font_size -= 1
    pdf.setFont("LibreBaskerville-Bold", name_font_size)
    pdf.drawString(margin, height - 8.85 * cm, profile["name"])
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Inter", 9.5)
    y = height - 9.55 * cm
    pdf.drawString(margin, y, f"{profile['birth_date']}  ·  {profile['birth_time']}")
    y -= 0.5 * cm
    pdf.drawString(margin, y, profile["birth_place"])
    if profile.get("chart_convention"):
        y -= 0.5 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.drawString(margin, y, profile["chart_convention"])

    box_x = margin
    box_width = width - 2 * margin
    box_height = 3.15 * cm
    box_y = 4.05 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["paper"])
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(box_x, box_y, box_width, box_height, 5, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(box_x, box_y, 0.12 * cm, box_height, 2, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(box_x + 0.45 * cm, box_y + box_height - 0.62 * cm, "HOW TO USE THIS FORECAST")
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    copy = (
        "Use the dated themes as planning context alongside your own priorities and circumstances. "
        "Astrological timing is symbolic and does not guarantee events or outcomes."
    )
    _draw_wrapped(pdf, copy, box_x + 0.45 * cm, box_y + box_height - 1.22 * cm, box_width - 0.9 * cm, 9, 13)

    draw_report_footer(
        pdf,
        width=width,
        height=height,
        prepared_date=prepared_date,
        page_number=1,
        report_label="YEARLY FORECAST  /  PERSONALIZED REPORT",
    )
    pdf.showPage()
    state.current_page = 1
    state.current_section = ""


def _render_western_yearly_cover(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    profile: Dict[str, str],
    generated_at: str,
    state: RenderState,
    branding: Dict[str, Any],
) -> None:
    """Render the Western yearly cover with the career report's editorial hierarchy."""
    margin = 1.6 * cm
    content_width = width - 2 * margin
    year = profile["year"]
    prepared_date = profile.get("prepared_date") or _format_generated_at(generated_at)
    draw_brand_logo(pdf, margin, height - 3.0 * cm, 3.8 * cm, 1.42 * cm, branding)

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(margin, height - 3.95 * cm, "PERSONALIZED WESTERN ASTROLOGY REPORT")
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 28)
    pdf.drawString(margin, height - 5.55 * cm, f"{year} YEARLY HOROSCOPE")
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    pdf.setFont("Inter", 11)
    pdf.drawString(margin, height - 6.28 * cm, f"A personal guide to {year}")

    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Inter-Bold", 8.5)
    pdf.drawString(margin, height - 7.35 * cm, "PREPARED EXCLUSIVELY FOR")
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    name_size = 21
    while name_size > 12 and pdf.stringWidth(
        profile["name"], "LibreBaskerville-Bold", name_size
    ) > content_width:
        name_size -= 1
    pdf.setFont("LibreBaskerville-Bold", name_size)
    pdf.drawString(margin, height - 8.18 * cm, profile["name"])

    details_x = margin
    details_width = content_width
    details_height = 5.0 * cm
    details_y = height - 14.2 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["pale_blue"])
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(details_x, details_y, details_width, details_height, 5, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(details_x, details_y, 0.12 * cm, details_height, 2, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(details_x + 0.45 * cm, details_y + details_height - 0.58 * cm, "BIRTH & CHART DETAILS")

    detail_lines = [
        f"Birth: {profile['birth_date']}  ·  {profile['birth_time']}",
        f"Birthplace: {profile['birth_place']}",
    ]
    precision = profile.get("birth_time_precision")
    uncertainty = profile.get("birth_time_uncertainty_minutes")
    if precision or uncertainty:
        precision_label = str(precision or "Time precision not supplied").replace("_", " ").title()
        if uncertainty not in (None, ""):
            precision_label += f" (±{uncertainty} minutes)"
        detail_lines.append(f"Birth-time precision: {precision_label}")
    coordinates = profile.get("birth_coordinates")
    timezone = profile.get("birth_timezone")
    location_line = []
    if coordinates and not profile.get("birth_place_is_coordinates"):
        location_line.append(f"Coordinates: {coordinates['latitude']}, {coordinates['longitude']}")
    if timezone:
        location_line.append(f"Time zone: {timezone}")
    if location_line:
        detail_lines.append(" · ".join(location_line))
    if profile.get("chart_convention"):
        detail_lines.append(profile["chart_convention"])
    for setting in profile.get("additional_chart_settings", []):
        detail_lines.append(str(setting))

    line_y = details_y + details_height - 1.13 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    for line in detail_lines:
        line_y = _draw_wrapped(
            pdf, line, details_x + 0.45 * cm, line_y,
            details_width - 0.9 * cm, 9, 13,
        )
        line_y -= 0.07 * cm

    info_x = margin
    info_y = 6.9 * cm
    info_height = 3.0 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["paper"])
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(info_x, info_y, content_width, info_height, 5, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(info_x, info_y, 0.12 * cm, info_height, 2, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(info_x + 0.45 * cm, info_y + info_height - 0.58 * cm, "HOW TO USE THIS FORECAST")
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    _draw_wrapped(
        pdf,
        "Use the dated themes as planning context alongside your priorities and circumstances. "
        "Astrological timing is symbolic; it does not guarantee events or outcomes.",
        info_x + 0.45 * cm,
        info_y + info_height - 1.12 * cm,
        content_width - 0.9 * cm,
        9,
        13,
    )

    draw_report_footer(
        pdf,
        width=width,
        height=height,
        prepared_date=prepared_date,
        page_number=1,
        report_label="YEARLY HOROSCOPE  /  PERSONALIZED REPORT",
    )
    pdf.showPage()
    state.current_page = 1
    state.current_section = ""


def _render_table_of_contents(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    state: RenderState,
    profile: Dict[str, str],
) -> None:
    _start_numbered_page(
        pdf, width, height, state, profile, "Table of Contents",
        include_in_toc=False, finish_previous_page=False,
    )
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 22)
    pdf.drawString(PAGE_LAYOUT["margin"], height - 2.5 * cm, "Table of Contents")

    y = height - 4 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Helvetica", 11)

    for entry in state.toc_entries:
        if y < 3 * cm:
            _start_numbered_page(pdf, width, height, state, profile, "Table of Contents", include_in_toc=False)
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            pdf.setFont("Helvetica", 11)
            y = height - 3 * cm

        indent = 0.5 * cm if entry.level > 1 else 0
        title_x = PAGE_LAYOUT["margin"] + indent
        pdf.drawString(title_x, y, entry.title)
        dots_start = title_x + pdf.stringWidth(entry.title, "Helvetica", 11) + 0.2 * cm
        dots_end = width - PAGE_LAYOUT["margin"] - 1 * cm
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.setDash(1, 2)
        pdf.line(dots_start, y + 0.1 * cm, dots_end, y + 0.1 * cm)
        pdf.setDash()
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.drawRightString(width - PAGE_LAYOUT["margin"], y, str(entry.page))
        if not state.collecting:
            pdf.linkAbsolute(
                "",
                entry.anchor,
                Rect=(PAGE_LAYOUT["margin"], y - 0.1 * cm, width - PAGE_LAYOUT["margin"], y + 0.3 * cm),
            )
        y -= 0.6 * cm


# --------------------------------------------------------------------------------------
# Year at a glance & top events data page
# --------------------------------------------------------------------------------------

def _render_year_at_glance(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    data: Dict[str, Any],
    profile: Dict[str, str],
    validator: ContentValidator,
    state: RenderState,
) -> None:
    if profile.get("system", "").lower() == "western" and (
        data.get("defining_themes") or data.get("significant_months")
    ):
        _render_western_year_at_glance(
            pdf, width, height, data, profile, validator, state
        )
        return

    _start_numbered_page(pdf, width, height, state, profile, "Year at a Glance", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Year at a Glance")
    y -= 1.2 * cm

    commentary = validator.clean_text(data.get("commentary", ""))
    if commentary:
        y = _parse_and_render_markdown(pdf, commentary, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 12, 16)
        state.record_paragraph_events("Year at a Glance", commentary, data.get("top_events", []))
        y -= 0.4 * cm

    # Heatmap / focus summary text
    heat_summary = _summarize_heatmap(data.get("heatmap") or [])
    if heat_summary:
        pdf.setFont("Helvetica-Bold", 12)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.drawString(PAGE_LAYOUT["margin"], y, "Monthly Momentum")
        y -= 0.5 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.setFont("Helvetica", 10)
        y = _draw_wrapped(pdf, heat_summary, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
        y -= 0.4 * cm

    _register_section(state, pdf, "Top Events", level=2)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Top Events")
    y -= 0.8 * cm

    for event in data.get("top_events", [])[:8]:
        if y < 4 * cm:
            _continue_page(pdf, width, height, state, profile)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Helvetica-Bold", 14)
            pdf.drawString(PAGE_LAYOUT["margin"], height - 2.5 * cm, "Top Events (cont.)")
            y = height - 3.7 * cm

        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.setFont("Helvetica-Bold", 11)
        summary = _format_top_event_line(event)
        pdf.drawString(PAGE_LAYOUT["margin"], y, summary)
        y -= 0.4 * cm
        guidance = event.get("summary", "")
        # Strip markdown from event guidance
        guidance = _strip_markdown(guidance)
        y = _draw_wrapped(pdf, guidance, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
        y -= 0.2 * cm


def _wrap_text_to_width(
    text: str,
    width: float,
    font_size: float,
    font_name: str,
) -> List[str]:
    """Wrap text using the actual ReportLab font metrics used to draw it."""
    if not text or width <= 0:
        return []

    # YearlyBrandCanvas remaps legacy Helvetica calls to Inter.  Measure with
    # that same font or the wrapped line can be wider than the text we draw.
    measured_font = YearlyBrandCanvas._FONT_MAP.get(font_name, font_name)

    lines: List[str] = []
    for paragraph in str(text).splitlines() or [str(text)]:
        words = paragraph.split()
        if not words:
            continue
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if stringWidth(candidate, measured_font, font_size) <= width:
                line = candidate
                continue

            if line:
                lines.append(line)
                line = ""

            # Break an unusually long unspaced token so it cannot cross a card edge.
            chunk = ""
            for character in word:
                candidate_chunk = chunk + character
                if chunk and stringWidth(candidate_chunk, measured_font, font_size) > width:
                    lines.append(chunk)
                    chunk = character
                else:
                    chunk = candidate_chunk
            line = chunk
        if line:
            lines.append(line)
    return lines


def _estimate_text_lines(
    text: str,
    width: float,
    font_size: float,
    font_name: str = "Helvetica",
) -> int:
    # YearlyBrandCanvas maps legacy Helvetica names to the embedded Inter
    # family. Measure with the same font that will draw the text; otherwise
    # card-height estimates can be short by one or more wrapped lines.
    measured_font = YearlyBrandCanvas._FONT_MAP.get(font_name, font_name)
    return len(_wrap_text_to_width(text, width, font_size, measured_font))


def _annual_card_height(
    width: float,
    body: str,
    evidence: List[Dict[str, Any]],
    *,
    compact: bool,
    include_evidence_context: bool = True,
) -> float:
    pad = 0.34 * cm
    body_size = 8.8 if compact else 9.2
    text_width = width - 2 * pad
    evidence_rows = []
    for item in evidence[:3 if include_evidence_context else 2]:
        context = _strip_markdown(str(item.get("calculated_context") or "")).strip()
        row = f"{item.get('date') or ''}: {_strip_markdown(str(item.get('contact') or 'Calculated contact'))}"
        if include_evidence_context and context:
            row += f". {context}"
        evidence_rows.append(row)
    body_lines = _estimate_text_lines(body, text_width, body_size)
    evidence_lines = sum(_estimate_text_lines(row, text_width, 7.8) for row in evidence_rows)
    return (
        pad + 14 + 7 + body_lines * (11 if compact else 12)
        + (6 + 11 + evidence_lines * 10 if evidence_rows else 0)
        + pad
    )


def _draw_annual_card(
    pdf: canvas.Canvas,
    x: float,
    top: float,
    width: float,
    heading: str,
    body: str,
    evidence: List[Dict[str, Any]],
    *,
    fill: Tuple[float, float, float] | None = None,
    compact: bool = False,
    include_evidence_context: bool = True,
) -> float:
    """Draw one evidence-linked annual summary card and return its lower edge."""
    pad = 0.34 * cm
    body_size = 8.8 if compact else 9.2
    evidence_rows = []
    for item in evidence[:3 if include_evidence_context else 2]:
        date = str(item.get("date") or "")
        contact = _strip_markdown(str(item.get("contact") or "Calculated contact"))
        context = _strip_markdown(str(item.get("calculated_context") or ""))
        row = f"{date}: {contact}"
        if include_evidence_context and context and context.lower() not in contact.lower():
            row += f". {context}"
        evidence_rows.append(row)

    text_width = width - 2 * pad
    height = _annual_card_height(
        width, body, evidence, compact=compact,
        include_evidence_context=include_evidence_context,
    )
    bottom = top - height
    pdf.setFillColorRGB(*(fill or BRAND_COLORS["paper"]))
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(x, bottom, width, height, 4, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(x, bottom, 0.10 * cm, height, 2, fill=1, stroke=0)

    cursor = top - pad
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    cursor = _draw_wrapped(
        pdf, _strip_markdown(heading), x + pad, cursor, text_width, 9.5, 13,
        font_name="Inter-Bold",
    )
    cursor -= 0.12 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    cursor = _draw_wrapped(pdf, _strip_markdown(body), x + pad, cursor, text_width, body_size, 11 if compact else 12)
    if evidence_rows:
        cursor -= 0.06 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 7.6)
        evidence_heading = "DATES AND WHY THEY MATTER" if include_evidence_context else "DATES AND SUPPORTING CONTACTS"
        pdf.drawString(x + pad, cursor, evidence_heading)
        cursor -= 0.40 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        for row in evidence_rows:
            cursor = _draw_wrapped(pdf, row, x + pad, cursor, text_width, 7.8, 10)
    return bottom - 0.20 * cm


def _draw_annual_group(
    pdf: canvas.Canvas,
    x: float,
    top: float,
    width: float,
    label: str,
    insights: List[Dict[str, Any]],
    *,
    fill: Tuple[float, float, float],
) -> float:
    cursor = top
    for insight in insights[:3]:
        evidence = insight.get("evidence") or []
        cursor = _draw_annual_card(
            pdf,
            x,
            cursor,
            width,
            str(insight.get("title") or label),
            str(insight.get("explanation") or ""),
            evidence,
            fill=fill,
            compact=True,
        )
    return cursor


def _render_western_year_at_glance(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    data: Dict[str, Any],
    profile: Dict[str, str],
    validator: ContentValidator,
    state: RenderState,
) -> None:
    """Render Section 01 on two intentionally composed pages."""
    year = profile["year"]
    section_title = "01 / Annual Overview"
    _start_numbered_page(pdf, width, height, state, profile, section_title, level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin

    def reader_dates(value: Any) -> str:
        """Render machine-formatted ISO dates as reader-friendly dates in Section 01."""
        text = str(value or "")

        def format_match(match: re.Match[str]) -> str:
            try:
                parsed = date.fromisoformat(match.group(0))
            except ValueError:
                return match.group(0)
            return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"

        return re.sub(r"\b20\d{2}-\d{2}-\d{2}\b", format_match, text)

    def clean_copy(value: Any, max_words: int) -> str:
        text = _clean_reader_phrase_artifacts(_strip_markdown(reader_dates(value)))
        text = re.sub(r"\s+", " ", text).strip()
        words = text.split()
        if len(words) <= max_words:
            return text
        selected = []
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if len((" ".join(selected + [sentence])).split()) > max_words:
                break
            selected.append(sentence)
        if selected:
            return " ".join(selected)
        return " ".join(words[: max_words - 1]).rstrip(" ,;:") + "."

    def clean_month_summary(value: Any, max_words: int) -> str:
        """Shorten month cards only at sentence boundaries, never mid-sentence."""
        text = _clean_reader_phrase_artifacts(_strip_markdown(reader_dates(value)))
        text = re.sub(r"\s+", " ", text).strip()
        if len(text.split()) <= max_words:
            return text
        complete_sentences = []
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if len((" ".join(complete_sentences + [sentence])).split()) > max_words:
                break
            complete_sentences.append(sentence)
        # Validated Section 01 summaries are at most 32 words. The full text
        # fallback protects a long deterministic sentence from being cut into
        # a fragment if a future interpretation exceeds the card limit.
        return " ".join(complete_sentences) if complete_sentences else text

    def remove_repeated_month_date(value: str, event_rows: List[Dict[str, Any]]) -> str:
        """Avoid repeating a dated contact already shown in the evidence line."""
        if not value or not event_rows:
            return value
        prefix = re.match(
            r"^(?:On|Around|By)\s+(?P<date>(?:\d{4}-\d{2}-\d{2})|"
            r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:,\s+\d{4})?)[,]\s*",
            value,
            re.IGNORECASE,
        )
        if not prefix:
            return value
        mentioned = prefix.group("date")
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", mentioned):
                mentioned_date = date.fromisoformat(mentioned)
            elif re.search(r",\s+\d{4}$", mentioned):
                mentioned_date = datetime.strptime(mentioned, "%B %d, %Y").date()
            else:
                mentioned_date = datetime.strptime(mentioned, "%B %d").replace(year=int(year)).date()
        except ValueError:
            return value
        evidence_dates = set()
        for event_row in event_rows:
            try:
                evidence_dates.add(date.fromisoformat(str(event_row.get("date") or "")[:10]))
            except ValueError:
                continue
        if mentioned_date not in evidence_dates:
            return value
        return value[prefix.end():].lstrip()

    def draw_panel(
        x: float,
        top: float,
        panel_width: float,
        heading: str,
        body: str,
        *,
        fill: Tuple[float, float, float],
        evidence: str = "",
        action: str = "",
        body_size: float = 8.5,
        body_leading: float = 10.2,
        title_size: float = 9.0,
        min_height: float = 0.0,
    ) -> float:
        pad = 0.27 * cm
        text_width = panel_width - 2 * pad
        title_lines = _estimate_text_lines(heading, text_width, title_size, "Inter-Bold")
        body_lines = _estimate_text_lines(body, text_width, body_size)
        evidence_lines = _estimate_text_lines(evidence, text_width, 7.1) if evidence else 0
        action_lines = _estimate_text_lines(action, text_width, body_size) if action else 0
        content_height = (
            pad + title_lines * 11 + 2 + body_lines * body_leading
            + (5 + 9 + action_lines * body_leading if action else 0)
            + (4 + evidence_lines * 8.4 if evidence else 0) + pad
        )
        panel_height = max(content_height, min_height)
        top_padding = pad + max(0, panel_height - content_height) / 2
        bottom = top - panel_height
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(x, bottom, panel_width, panel_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(x, bottom, 0.09 * cm, panel_height, 2, fill=1, stroke=0)
        cursor = top - top_padding
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        cursor = _draw_wrapped(
            pdf, heading, x + pad, cursor, text_width, title_size, 11,
            font_name="Inter-Bold",
        )
        cursor -= 2
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        cursor = _draw_wrapped(pdf, body, x + pad, cursor, text_width, body_size, body_leading)
        if action:
            cursor -= 5
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 7.1)
            pdf.drawString(x + pad, cursor, "PRACTICAL STEP")
            cursor -= 9
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            cursor = _draw_wrapped(pdf, action, x + pad, cursor, text_width, body_size, body_leading)
        if evidence:
            cursor -= 4
            pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
            _draw_wrapped(pdf, evidence, x + pad, cursor, text_width, 7.1, 8.4)
        return bottom

    themes = [item for item in data.get("defining_themes") or [] if isinstance(item, dict)][:3]
    significant_month_count = len({
        str(item.get("month") or "")
        for item in data.get("significant_months") or []
        if isinstance(item, dict)
        and re.fullmatch(r"\d{4}-\d{2}", str(item.get("month") or ""))
        and str(item.get("month") or "")[:4] == str(year)
    })
    significant_month_count = min(6, significant_month_count)
    opportunities = [item for item in data.get("opportunities") or [] if isinstance(item, dict)][:1]
    challenges = [item for item in data.get("challenges") or [] if isinstance(item, dict)][:1]

    # Page 3: annual overview, natal themes, and the six clearest dated windows.
    y = height - 2.0 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 8.2)
    pdf.drawString(margin, y, "01 / ANNUAL OVERVIEW")
    y -= 0.63 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 21)
    pdf.drawString(margin, y, f"Your {year} at a Glance")
    y -= 0.52 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    theme_label = f"{len(themes)} natal theme" + ("s" if len(themes) != 1 else "")
    month_label = f"{significant_month_count} dated period" + ("s" if significant_month_count != 1 else "")
    y = _draw_wrapped(
        pdf,
        f"{theme_label.capitalize()} and {month_label} to help orient your planning.",
        margin, y, content_width, 8.8, 11,
    )
    y -= 0.20 * cm

    overview = clean_copy(validator.clean_text(str(data.get("commentary") or "")), 48)
    if overview:
        overview_lines = _estimate_text_lines(overview, content_width - 0.56 * cm, 8.8)
        overview_height = 0.22 * cm + overview_lines * 10.4 + 0.22 * cm
        bottom = y - overview_height
        pdf.setFillColorRGB(*BRAND_COLORS["pale_blue"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, overview_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.09 * cm, overview_height, 2, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(
            pdf, overview, margin + 0.28 * cm, y - 0.25 * cm,
            content_width - 0.56 * cm, 8.8, 10.4,
        )
        state.record_paragraph_events(section_title, overview, data.get("top_events", []))
        y = bottom - 0.28 * cm

    if themes:
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9.2)
        pdf.drawString(margin, y, "DEFINING NATAL THEMES")
        y -= 0.38 * cm
    for index, theme in enumerate(themes, start=1):
        body = clean_copy(theme.get("explanation"), 55)
        bottom = draw_panel(
            margin, y, content_width,
            f"{index:02d}  {clean_copy(theme.get('title') or 'Chart theme', 11)}",
            body,
            fill=BRAND_COLORS["paper"],
            body_size=8.5,
            body_leading=10.1,
        )
        y = bottom - 0.12 * cm

    significant = []
    seen_months = set()
    for item in data.get("significant_months") or []:
        if not isinstance(item, dict):
            continue
        month = str(item.get("month") or "")
        if not re.fullmatch(r"\d{4}-\d{2}", month) or month[:4] != str(year) or month in seen_months:
            continue
        seen_months.add(month)
        events = []
        seen_contacts = set()
        for event in item.get("events") or []:
            if not isinstance(event, dict):
                continue
            contact = _clean_reader_phrase_artifacts(
                _strip_markdown(str(event.get("contact") or ""))
            )
            key = (str(event.get("date") or ""), contact.casefold())
            if contact and key not in seen_contacts:
                seen_contacts.add(key)
                events.append({**event, "contact": contact})
        explanation = clean_month_summary(item.get("explanation"), 32)
        explanation = remove_repeated_month_date(explanation, events)
        significant.append({
            "month": month,
            "labels": list(dict.fromkeys(
                re.sub(r"\s+", " ", str(label)).strip()
                for label in item.get("labels") or []
                if str(label).strip()
            )),
            "explanation": explanation,
            "events": events,
        })
    significant = significant[:6]
    def draw_significant_month_grid(items: List[Dict[str, Any]], top: float, heading: str = "") -> float:
        if not items:
            return top
        if heading:
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("Inter-Bold", 9.0)
            pdf.drawString(margin, top, heading)
            top -= 0.34 * cm

        gutter = 0.22 * cm
        col_width = (content_width - gutter) / 2
        row_count = (len(items) + 1) // 2
        for row_index in range(row_count):
            cells = []
            for col_index in range(2):
                item_index = row_index * 2 + col_index
                if item_index >= len(items):
                    cells.append(None)
                    continue
                item = items[item_index]
                try:
                    # Section 01 already names the forecast year. Month-only
                    # labels avoid repeating the year beside every dated row.
                    month_display = datetime.strptime(item["month"], "%Y-%m").strftime("%B")
                except ValueError:
                    month_display = item["month"]
                evidence_rows = []
                for event in item.get("events") or []:
                    if not isinstance(event, dict):
                        continue
                    event_date = _format_month_event_date(event.get("date"))
                    try:
                        parsed_event_date = date.fromisoformat(str(event.get("date") or "")[:10])
                        if parsed_event_date.strftime("%Y-%m") == item.get("month"):
                            event_date = str(parsed_event_date.day)
                    except ValueError:
                        pass
                    timing_note = str(event.get("date_qualification") or "").strip().casefold()
                    if timing_note == "verified exact contact date":
                        event_date = f"{event_date} (verified exact)"
                    elif "closest daily approach" in timing_note:
                        event_date = f"{event_date} (closest approach; exact date unverified)"
                    elif "sampled within orb" in timing_note:
                        event_date = f"{event_date} (sampled; exact date unverified)"
                    elif "chart snapshot" in timing_note:
                        event_date = f"{event_date} (chart snapshot)"
                    elif timing_note:
                        event_date = f"{event_date} (exactness unverified)"
                    elif event_date:
                        event_date = f"{event_date} (exactness not verified)"
                    evidence_row = " | ".join(
                        part for part in (
                            event_date,
                            str(event.get("contact") or "").strip(),
                        ) if part
                    )
                    if evidence_row:
                        evidence_rows.append(evidence_row)
                evidence_line = ";  ".join(evidence_rows) or "No individual contact is selected for this window."
                body = item["explanation"] or "Use the dated contact as a prompt to review the relevant plans."
                cells.append({"title": month_display, "evidence": evidence_line, "body": body})

            row_height = 0.0
            for cell in cells:
                if not cell:
                    continue
                pad = 0.20 * cm
                text_width = col_width - 2 * pad
                cell["height"] = (
                    pad + 11 + 2
                    + _estimate_text_lines(cell["evidence"], text_width, 6.9) * 8.2
                    + 2 + _estimate_text_lines(cell["body"], text_width, 7.6) * 9.0
                    + pad
                )
                row_height = max(row_height, cell["height"])
            for col_index, cell in enumerate(cells):
                if not cell:
                    continue
                x = margin + col_index * (col_width + gutter)
                bottom = top - row_height
                pdf.setFillColorRGB(*(BRAND_COLORS["paper"] if row_index % 2 == 0 else BRAND_COLORS["white"]))
                pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
                pdf.roundRect(x, bottom, col_width, row_height, 3, fill=1, stroke=1)
                cursor = top - 0.20 * cm
                pdf.setFillColorRGB(*BRAND_COLORS["navy"])
                cursor = _draw_wrapped(
                    pdf, cell["title"], x + 0.20 * cm, cursor,
                    col_width - 0.40 * cm, 8.2, 10, font_name="Inter-Bold",
                )
                cursor -= 2
                pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
                cursor = _draw_wrapped(
                    pdf, cell["evidence"], x + 0.20 * cm, cursor,
                    col_width - 0.40 * cm, 6.9, 8.2,
                )
                cursor -= 2
                pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
                _draw_wrapped(
                    pdf, cell["body"], x + 0.20 * cm, cursor,
                    col_width - 0.40 * cm, 7.6, 9.0,
                )
            top -= row_height + 0.10 * cm
        return top

    if significant:
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9.2)
        pdf.drawString(margin, y, "SIGNIFICANT MONTHS AND WINDOWS")
        y = draw_significant_month_grid(significant[:3], y - 0.37 * cm)

    if y < 1.55 * cm:
        raise ValueError("Section 01 first page exceeded its two-page layout budget")

    # Page 4: one opportunity, one challenge, and a short closing planning note.
    _continue_page(pdf, width, height, state, profile)
    y = height - 2.0 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 8.2)
    pdf.drawString(margin, y, "01 / CONTINUED")
    y -= 0.63 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 17)
    pdf.drawString(margin, y, "Using the year in practice")
    y -= 0.52 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    has_cooperative_opportunity = bool(
        opportunities and (opportunities[0].get("evidence") or [])
    )
    if len(significant) > 3:
        if opportunities and not has_cooperative_opportunity and challenges:
            page_note = "The remaining months add dates to review; the focus below comes from natal themes, while the area for care is tied to a calculated contact."
        elif opportunities and not has_cooperative_opportunity:
            page_note = "The remaining months add dates to review; the focus below comes from natal themes, not a dated opportunity."
        else:
            page_note = "The remaining selected months add more dates to review; the opportunity and area for care below are tied to calculated chart contacts."
    elif opportunities and not has_cooperative_opportunity and challenges:
        page_note = "The focus below comes from natal themes, not a dated opportunity; the area for care is tied to a calculated chart contact."
    elif opportunities and not has_cooperative_opportunity:
        page_note = "The focus below is a natal reflection, not a dated opportunity. Use calculated contacts as planning context alongside your circumstances."
    elif opportunities and challenges:
        page_note = "One selected opportunity and one area for care, each tied to the calculated chart contacts."
    elif opportunities:
        page_note = "One selected opportunity tied to the calculated chart contacts."
    elif challenges:
        page_note = "One area for care tied to the calculated chart contacts."
    else:
        page_note = "Use the year's calculated contacts as planning context alongside your actual circumstances."
    y = _draw_wrapped(
        pdf,
        page_note,
        margin, y, content_width, 8.8, 11,
    )
    y -= 0.30 * cm
    if len(significant) > 3:
        remaining_months = significant[3:]
        y = draw_significant_month_grid(
            remaining_months, y,
            "MORE SIGNIFICANT MONTHS",
        ) - 0.25 * cm

    panels = []
    opportunity_label = "KEY OPPORTUNITY" if has_cooperative_opportunity else "FOCUS TO CULTIVATE"
    for label, item, fill in (
        (opportunity_label, opportunities[0] if opportunities else None, BRAND_COLORS["pale_blue"]),
        ("KEY CHALLENGE", challenges[0] if challenges else None, BRAND_COLORS["paper"]),
    ):
        if not item:
            continue
        raw_body = clean_copy(item.get("explanation"), 48)
        if "What to consider:" in raw_body:
            body, action = raw_body.split("What to consider:", 1)
            body = body.strip()
            action = clean_copy(action, 26)
        else:
            body = raw_body
            action = clean_copy(item.get("practical_action"), 26)
        evidence = (item.get("evidence") or [{}])[0]
        evidence_line = " | ".join(
            part for part in (
                reader_dates(evidence.get("date")).strip(),
                _clean_reader_phrase_artifacts(_strip_markdown(str(evidence.get("contact") or ""))),
            ) if part
        )
        title = f"{label}: {clean_copy(item.get('title') or '', 9)}"
        panels.append((title, body, evidence_line, fill, action))

    for title, body, evidence, fill, action in panels:
        y = draw_panel(
            margin, y, content_width,
            title, body, fill=fill, evidence=evidence, action=action,
            body_size=9.2, body_leading=11.4, title_size=9.2,
            min_height=3.8 * cm,
        ) - 0.48 * cm

    if opportunities and not has_cooperative_opportunity:
        note = (
            "Review dated contacts alongside your circumstances. Treat the focus to cultivate as a reflection prompt, "
            "not a forecast or promised outcome."
        )
    else:
        note = (
            "Use these windows to review priorities against your actual circumstances. "
            "Confirm responsibilities, resources and terms before making a commitment; timing is planning context, not a promised outcome."
        )
    note_lines = _estimate_text_lines(note, content_width - 0.60 * cm, 9.0)
    note_height = 0.28 * cm + note_lines * 11 + 0.28 * cm
    note_bottom = y - note_height
    pdf.setFillColorRGB(*BRAND_COLORS["pale_blue"])
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(margin, note_bottom, content_width, note_height, 4, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(margin, note_bottom, 0.09 * cm, note_height, 2, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    _draw_wrapped(pdf, note, margin + 0.30 * cm, y - 0.30 * cm, content_width - 0.60 * cm, 9.0, 11)
    if note_bottom < 1.55 * cm:
        raise ValueError("Section 01 second page exceeded its two-page layout budget")

# --------------------------------------------------------------------------------------
# Western natal chart and annual life-area sections
# --------------------------------------------------------------------------------------

_SIGN_SHORT = ("Ari", "Tau", "Gem", "Can", "Leo", "Vir", "Lib", "Sco", "Sag", "Cap", "Aqu", "Pis")
_PLANET_SHORT = {
    "Sun": "Su", "Moon": "Mo", "Mercury": "Me", "Venus": "Ve", "Mars": "Ma",
    "Jupiter": "Ju", "Saturn": "Sa", "Uranus": "Ur", "Neptune": "Ne", "Pluto": "Pl",
    "TrueNode": "N.Node", "MeanNode": "N.Node", "Chiron": "Chi",
}


def _draw_yearly_section_heading(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    margin: float,
    number: str,
    title: str,
    subtitle: str,
) -> float:
    y = height - 2.25 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 8.5)
    pdf.drawString(margin, y, number)
    y -= 1.02 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    y = _draw_wrapped(pdf, title, margin, y, width - 2 * margin, 20, 24, font_name="LibreBaskerville-Bold")
    y -= 0.12 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    y = _draw_wrapped(pdf, subtitle, margin, y, width - 2 * margin, 9, 12, font_name="Inter")
    return y - 0.30 * cm


def _draw_yearly_continuation_heading(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    margin: float,
    section_number: str,
    title: str,
) -> float:
    y = height - 2.05 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 8)
    pdf.drawString(margin, y, f"{section_number}  /  CONTINUED")
    y -= 0.62 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 17)
    y = _draw_wrapped(pdf, title, margin, y, width - 2 * margin, 17, 20, font_name="LibreBaskerville-Bold")
    return y - 0.35 * cm


def _draw_yearly_data_table(
    pdf: canvas.Canvas,
    x: float,
    top: float,
    widths: List[float],
    headers: List[str],
    rows: List[List[str]],
    *,
    font_size: float = 8.0,
    leading: float = 9.6,
    header_font_size: float = 7.4,
    cell_padding_x: float | None = None,
    cell_padding_y: float | None = None,
    measure_text_width: bool = False,
) -> float:
    """Draw a compact, wrapped table and return its lower edge."""
    total_width = sum(widths)
    padding_x = 0.16 * cm if cell_padding_x is None else cell_padding_x
    padding_y = 0.11 * cm if cell_padding_y is None else cell_padding_y

    def wrapped_cells(
        values: List[str], size: float, *, is_header: bool
    ) -> tuple[List[List[str]], float]:
        cells = []
        max_lines = 1
        for value, cell_width in zip(values, widths):
            text = _reader_facing_point_labels(str(value or "-"))
            if measure_text_width:
                font_name = "Inter-Bold" if is_header else "Inter"
                lines = _wrap_text_to_width(text, cell_width - 2 * padding_x, size, font_name) or [""]
            else:
                char_width = max(5, int((cell_width - 2 * padding_x) / (size * 0.48)))
                lines = textwrap.wrap(text, width=char_width, break_long_words=True) or [""]
            cells.append(lines)
            max_lines = max(max_lines, len(lines))
        return cells, max_lines * leading + 2 * padding_y

    current_top = top
    for row_index, values in enumerate([headers, *rows]):
        is_header = row_index == 0
        values = (values + [""] * len(widths))[:len(widths)]
        active_font_size = header_font_size if is_header else font_size
        cells, row_height = wrapped_cells(values, active_font_size, is_header=is_header)
        bottom = current_top - row_height
        fill = BRAND_COLORS["pale_blue"] if is_header else (
            BRAND_COLORS["paper"] if row_index % 2 else BRAND_COLORS["white"]
        )
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.rect(x, bottom, total_width, row_height, fill=1, stroke=1)
        cursor_x = x
        for cell_index, cell_width in enumerate(widths):
            if cell_index:
                pdf.line(cursor_x, bottom, cursor_x, current_top)
            pdf.setFillColorRGB(*(BRAND_COLORS["navy"] if is_header else BRAND_COLORS["text_dark"]))
            pdf.setFont("Inter-Bold" if is_header else "Inter", active_font_size)
            line_y = current_top - padding_y - active_font_size
            for line in cells[cell_index]:
                pdf.drawString(cursor_x + padding_x, line_y, line)
                line_y -= leading
            cursor_x += cell_width
        current_top = bottom
    return current_top


def _draw_yearly_chart_reference_table(
    pdf: canvas.Canvas,
    x: float,
    top: float,
    width: float,
    chart: Dict[str, Any],
) -> float:
    """Draw compact chart settings and glyph-labeled placements beside the wheel."""
    padding_x = 0.11 * cm
    padding_y = 1.9
    row_leading = 8.1
    label_width = width * 0.35
    value_width = width - label_width
    current_top = top

    house_label = re.sub(
        r"(?<=[a-z])(?=[A-Z])", " ", str(chart.get("house_system") or "Placidus")
    ).replace("_", " ").replace("-", " ").title()
    if chart.get("time_known") is False:
        house_label += " (houses not assigned)"
    precision = str(chart.get("birth_time_precision") or "").replace("_", " ").title()
    uncertainty = chart.get("birth_time_uncertainty_minutes")
    time_value = "Unknown" if chart.get("time_known") is False else "Known"
    if precision:
        time_value += f" · {precision}"
    if uncertainty is not None:
        time_value += f" · ±{uncertainty} min"
    if chart.get("time_known") is False:
        time_value += " · local-noon positions"
    settings = [
        ("ZODIAC", str(chart.get("zodiac") or "tropical").title()),
        ("HOUSE SYSTEM", house_label),
        ("BIRTH TIME", time_value),
    ]

    def draw_row(
        values: list[str],
        *,
        header: bool = False,
        glyph: str = "",
        glyph_label: str = "",
        header_row_index: int = 0,
    ) -> None:
        nonlocal current_top
        active_size = 7.0 if header else 7.2
        body_text_width = label_width - 2 * padding_x - (9.0 if glyph else 0)
        first_lines = _wrap_text_to_width(
            values[0], body_text_width, active_size,
            "Inter-Bold" if header else "Inter",
        ) or [""]
        second_lines = _wrap_text_to_width(
            values[1], value_width - 2 * padding_x, active_size,
            "Inter-Bold" if header else "Inter",
        ) or [""]
        line_count = max(len(first_lines), len(second_lines))
        row_height = max(13.0, line_count * row_leading + 2 * padding_y)
        bottom = current_top - row_height
        if header:
            fill = BRAND_COLORS["pale_blue"]
            text_color = BRAND_COLORS["navy"]
        else:
            fill = BRAND_COLORS["paper"] if header_row_index % 2 else BRAND_COLORS["white"]
            text_color = BRAND_COLORS["text_dark"]
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.rect(x, bottom, width, row_height, fill=1, stroke=1)
        pdf.line(x + label_width, bottom, x + label_width, current_top)

        line_y = current_top - padding_y - active_size
        if glyph:
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont(symbol_font(glyph), 8.2)
            pdf.drawString(x + padding_x, line_y - 0.6, glyph)
            text_x = x + padding_x + 10.0
            first_lines = _wrap_text_to_width(
                glyph_label, label_width - (text_x - x) - padding_x, active_size, "Inter"
            ) or [glyph_label]
        else:
            text_x = x + padding_x
        pdf.setFillColorRGB(*text_color)
        pdf.setFont("Inter-Bold" if header else "Inter", active_size)
        for line in first_lines:
            pdf.drawString(text_x, line_y, line)
            line_y -= row_leading
        line_y = current_top - padding_y - active_size
        for line in second_lines:
            pdf.drawString(x + label_width + padding_x, line_y, line)
            line_y -= row_leading
        current_top = bottom

    for index, (label, value) in enumerate(settings):
        draw_row([label, value], header_row_index=index)

    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 7.3)
    pdf.drawString(x, current_top - 0.34 * cm, "PLANETARY POSITIONS")
    current_top -= 0.55 * cm
    draw_row(["BODY", "SIGN · DEGREE · HOUSE"], header=True)

    angles = chart.get("angles") or {}
    if chart.get("time_known") is not False:
        for key, fallback_label in (("ascendant", "Ascendant"), ("mc", "Midheaven")):
            angle = angles.get(key)
            if not isinstance(angle, dict):
                continue
            try:
                degree = float(angle.get("degree"))
            except (TypeError, ValueError):
                continue
            sign = str(angle.get("sign") or "").strip()
            name = str(angle.get("name") or fallback_label)
            draw_row([name, f"{sign} {degree:.2f}°".strip()], header_row_index=1)

    for index, position in enumerate(chart.get("positions") or []):
        if not isinstance(position, dict):
            continue
        raw_name = str(position.get("name") or "").strip()
        if not raw_name:
            continue
        display_name = _reader_facing_point_labels(raw_name)
        try:
            degree = float(position.get("degree"))
        except (TypeError, ValueError):
            continue
        house = position.get("house")
        house_text = (
            f" · H{house}"
            if chart.get("time_known") is not False and house is not None
            else ""
        )
        glyph = planet_glyph(raw_name)
        draw_row(
            [display_name, f"{str(position.get('sign') or '').strip()} {degree:.2f}°{house_text}".strip()],
            glyph=glyph,
            glyph_label=display_name,
            header_row_index=index + 2,
        )
    return current_top


def _draw_yearly_natal_wheel(
    pdf: canvas.Canvas,
    x: float,
    y_top: float,
    size: float,
    chart: Dict[str, Any],
) -> None:
    """Draw a ReportLab vector wheel; omit houses and angles when time is unknown."""
    cx = x + size / 2
    cy = y_top - size / 2
    radius = size * 0.45
    pdf.saveState()
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.setLineWidth(0.65)
    for scale in (1.0, 0.72, 0.43):
        pdf.circle(cx, cy, radius * scale, fill=0, stroke=1)
    for index, label in enumerate(_SIGN_SHORT):
        theta = math.radians(90 - index * 30)
        pdf.line(
            cx + radius * 0.72 * math.cos(theta), cy + radius * 0.72 * math.sin(theta),
            cx + radius * math.cos(theta), cy + radius * math.sin(theta),
        )
        mid = math.radians(90 - (index * 30 + 15))
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 7.0)
        pdf.drawCentredString(cx + radius * 0.86 * math.cos(mid), cy + radius * 0.86 * math.sin(mid) - 2, label)

    if chart.get("time_known") is not False:
        for house in chart.get("houses") or []:
            try:
                longitude = float(house.get("cusp_longitude")) % 360
                number = int(house.get("number"))
            except (TypeError, ValueError, OverflowError):
                continue
            theta = math.radians(90 - longitude)
            pdf.setStrokeColorRGB(*BRAND_COLORS["crimson"])
            pdf.setLineWidth(0.55)
            pdf.line(
                cx + radius * 0.12 * math.cos(theta), cy + radius * 0.12 * math.sin(theta),
                cx + radius * 0.72 * math.cos(theta), cy + radius * 0.72 * math.sin(theta),
            )
            mid = math.radians(90 - (longitude + 7) % 360)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 6.6)
            pdf.drawCentredString(cx + radius * 0.27 * math.cos(mid), cy + radius * 0.27 * math.sin(mid) - 2, str(number))

    marker_slots: List[tuple[float, float]] = []
    for index, body in enumerate(chart.get("positions") or []):
        try:
            longitude = float(body.get("longitude")) % 360
        except (TypeError, ValueError, OverflowError):
            continue
        theta = math.radians(90 - longitude)
        anchor_x, anchor_y = cx + radius * 0.75 * math.cos(theta), cy + radius * 0.75 * math.sin(theta)
        choices = [0.57, 0.46, 0.65, 0.38]
        marker = None
        for radial in choices:
            candidate = (cx + radius * radial * math.cos(theta), cy + radius * radial * math.sin(theta))
            if all(math.hypot(candidate[0] - ox, candidate[1] - oy) > radius * 0.16 for ox, oy in marker_slots):
                marker = candidate
                break
        if marker is None:
            radial = choices[index % len(choices)]
            marker = (cx + radius * radial * math.cos(theta), cy + radius * radial * math.sin(theta))
        marker_slots.append(marker)
        label = _PLANET_SHORT.get(str(body.get("name") or ""), str(body.get("name") or "?")[:3])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.setLineWidth(0.45)
        pdf.line(anchor_x, anchor_y, marker[0], marker[1])
        pdf.setFillColorRGB(*BRAND_COLORS["white"])
        marker_color = BRAND_COLORS["crimson"] if body.get("retrograde") else BRAND_COLORS["navy"]
        pdf.setStrokeColorRGB(*marker_color)
        pdf.circle(marker[0], marker[1], 0.16 * cm, fill=1, stroke=1)
        pdf.setFillColorRGB(*marker_color)
        pdf.setFont("Inter-Bold", 6.2)
        pdf.drawCentredString(marker[0], marker[1] - 1.8, label)

    if chart.get("time_known") is not False:
        for key, label, color in (("ascendant", "ASC", BRAND_COLORS["crimson"]), ("mc", "MC", BRAND_COLORS["navy"])):
            angle = (chart.get("angles") or {}).get(key)
            if not angle:
                continue
            theta = math.radians(90 - float(angle.get("longitude") or 0))
            pdf.setStrokeColorRGB(*color)
            pdf.setLineWidth(1.0)
            pdf.line(cx, cy, cx + radius * math.cos(theta), cy + radius * math.sin(theta))
            pdf.setFillColorRGB(*color)
            pdf.setFont("Inter-Bold", 6.8)
            pdf.drawCentredString(cx + radius * 1.03 * math.cos(theta), cy + radius * 1.03 * math.sin(theta) - 2, label)
    pdf.restoreState()


def _house_active_label(profile_house: Dict[str, Any]) -> str:
    """Return a non-repetitive marker; the card prose names the exact link."""
    return "2027 ACTIVATION" if profile_house.get("active_2027") else ""


def _section02_house_contact_fallback(profile_house: Dict[str, Any]) -> str:
    """Render a traceable contact summary if the prepared house prose is absent."""
    summaries = []
    for contact in profile_house.get("selected_contacts") or []:
        if not isinstance(contact, dict):
            continue
        date_label = str(contact.get("display_date") or "").strip()
        raw_date = str(contact.get("date") or "").strip()
        if not date_label and raw_date:
            try:
                date_label = datetime.strptime(raw_date[:10], "%Y-%m-%d").strftime("%b %d")
            except ValueError:
                date_label = raw_date[:10]
            qualification = str(contact.get("date_qualification") or "").casefold()
            if "verified exact" in qualification:
                date_label += " (exact)"
            elif "sampled" in qualification or "closest" in qualification:
                date_label += " (sampled; exact date unverified)"
            else:
                date_label += " (timing unverified)"
        label = str(contact.get("contact") or "").strip()
        relationship = str(contact.get("relationship") or "").strip().rstrip(".")
        parts = [value for value in (date_label, label) if value]
        if parts:
            sentence = ": ".join(parts) + "."
            if relationship:
                sentence += f" Evidence link: {relationship}."
            summaries.append(sentence)
    return " ".join(summaries)


def _section02_identity_value(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _section02_event_identity(item: Dict[str, Any], date_value: Any = None) -> tuple[str, ...]:
    point_type = _section02_identity_value(item.get("natal_point_type"))
    midpoint = _section02_identity_value(item.get("midpoint_of"))
    if midpoint or point_type == "midpoint":
        point_type = "midpoint"
    target = item.get("canonical_natal_body") or item.get("natal_body") or ""
    return (
        str(date_value if date_value is not None else item.get("date") or "")[:10],
        _section02_identity_value(item.get("transit_body")),
        _section02_identity_value(target),
        _section02_identity_value(item.get("aspect")),
        point_type,
        midpoint,
        "1" if item.get("midpoint_axis") else "0",
    )


def _section02_profile_row_lookup(rows: List[Dict[str, Any]]) -> Dict[tuple[str, ...], Dict[str, Any]]:
    """Index interpretation rows by contact identity, including grouped exact passes."""
    result: Dict[tuple[str, ...], Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        dates = {str(row.get("date") or "")[:10]}
        dates.update(str(value or "")[:10] for value in row.get("exact_pass_dates") or [])
        for event_date in dates:
            if event_date:
                result.setdefault(_section02_event_identity(row, event_date), row)
    return result


def _section02_filter_unknown_time_contacts(
    activations: List[Dict[str, Any]], positions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Remove house/angle/Moon-sensitive targets without a reliable birth time."""
    normalize = _section02_identity_value
    available = {
        normalize(item.get("name"))
        for item in positions
        if isinstance(item, dict) and item.get("name")
    }
    excluded_points = {"moon", "asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imumcoeli"}
    filtered: List[Dict[str, Any]] = []
    for item in activations:
        if not isinstance(item, dict):
            continue
        midpoint_ref = str(item.get("midpoint_of") or item.get("natal_body") or "")
        is_midpoint = normalize(item.get("natal_point_type")) == "midpoint" or bool(item.get("midpoint_of"))
        if is_midpoint:
            pair = re.sub(r"\s+midpoint(?:\s+axis)?$", "", midpoint_ref, flags=re.IGNORECASE)
            components = [normalize(part) for part in re.split(r"\s*/\s*", pair) if part.strip()]
            if (
                not components
                or any(part in excluded_points or part == "moon" for part in components)
                or any(part not in available for part in components)
            ):
                continue
            filtered.append({**item, "natal_house": None})
            continue
        target = normalize(item.get("canonical_natal_body") or item.get("natal_body"))
        if target in excluded_points or target not in available:
            continue
        filtered.append({**item, "natal_house": None})
    return filtered


def _render_western_birth_chart_2027(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    chart: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    section = "02 / Your Birth Chart & 2027"
    _start_numbered_page(pdf, width, height, state, profile, section, level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    interpretation_profile = chart.get("natal_interpretation_profile")
    if (
        not isinstance(interpretation_profile, dict)
        or interpretation_profile.get("profile_version") != "8"
        or interpretation_profile.get("time_known") is not (chart.get("time_known") is not False)
        or interpretation_profile.get("house_system") != chart.get("house_system")
    ):
        interpretation_profile = build_natal_interpretation_profile(chart)
    y = _draw_yearly_section_heading(
        pdf, width, height, margin, "02 / YOUR BIRTH CHART & 2027",
        "Your Birth Chart & 2027",
        "Natal placements and house themes, followed by selected calculated transit activations for 2027.",
    )

    if not chart:
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(pdf, "Natal chart calculations are unavailable for this report.", margin, y, content_width, 10, 14)
        return

    if chart.get("time_known") is False:
        warnings = chart.get("warnings") or ["Birth time unknown; angles and house placements are not interpreted."]
        warning_text = " ".join(str(item) for item in warnings[:2])
        warning_lines = _estimate_text_lines(
            warning_text, content_width - 0.56 * cm, 8.0, "Inter"
        )
        warning_height = max(1.05 * cm, 0.58 * cm + warning_lines * 10)
        pdf.setFillColorRGB(*BRAND_COLORS["care_amber"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, y - warning_height, content_width, warning_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(pdf, warning_text, margin + 0.28 * cm, y - 0.34 * cm, content_width - 0.56 * cm, 8, 10)
        y -= warning_height + 0.22 * cm

    # Use the available page space for a readable chart wheel. The previous
    # compact wheel left most of the page empty and made planet labels hard to
    # distinguish at normal print size.
    wheel_size = 9.0 * cm
    wheel_x = margin + 0.15 * cm
    _draw_yearly_natal_wheel(pdf, wheel_x, y - 0.05 * cm, wheel_size, chart)
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    pdf.setFont("Inter", 7.5)
    wheel_note = "Zodiac positions; house cusps and angles shown only when time is known."
    _draw_wrapped(pdf, wheel_note, wheel_x, y - wheel_size - 0.22 * cm, wheel_size, 7.5, 9, font_name="Inter")

    right_x = margin + wheel_size + 0.75 * cm
    right_width = content_width - wheel_size - 0.9 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 8.5)
    pdf.drawString(right_x, y - 0.18 * cm, "CHART REFERENCE")
    _draw_yearly_chart_reference_table(
        pdf, right_x, y - 0.56 * cm, right_width, chart
    )

    signatures = (
        interpretation_profile.get("section02_signatures")
        if isinstance(interpretation_profile.get("section02_signatures"), list)
        else interpretation_profile.get("signatures") or []
    )
    if signatures:
        signature_top = y - wheel_size - 0.98 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9)
        pdf.drawString(margin, signature_top, "DEFINING NATAL SIGNATURES")
        signature_top -= 0.31 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        signature_top = _draw_wrapped(
            pdf,
            "Enduring birth-chart patterns, with selected 2027 contacts shown separately.",
            margin, signature_top, content_width, 7.5, 9, font_name="Inter",
        ) - 0.13 * cm
        if interpretation_profile.get("time_quality") == "approximate":
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            signature_top = _draw_wrapped(
                pdf, str(interpretation_profile.get("time_note") or ""),
                margin, signature_top, content_width, 7.2, 8.6, font_name="Inter",
            ) - 0.10 * cm
        if interpretation_profile.get("ascendant_boundary_note"):
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            signature_top = _draw_wrapped(
                pdf, str(interpretation_profile["ascendant_boundary_note"]),
                margin, signature_top, content_width, 7.2, 8.6, font_name="Inter",
            ) - 0.10 * cm
        for index, item in enumerate(signatures[:3]):
            natal_copy = str(item.get("llm_natal_pattern") or item.get("natal_pattern") or "").strip()
            year_copy = str(
                item.get("llm_why_it_matters_in_2027")
                or f"Why it matters in 2027: {str(item.get('why_it_matters_in_2027') or '').strip()}"
            ).strip()
            body = f"{natal_copy} {year_copy}".strip()
            text_width = content_width - 0.48 * cm
            body_lines = _estimate_text_lines(body, text_width, 7.7, "Inter")
            card_height = 0.54 * cm + max(1, body_lines) * 9.2 + 0.12 * cm
            bottom = signature_top - card_height
            pdf.setFillColorRGB(*(BRAND_COLORS["paper"] if index % 2 == 0 else BRAND_COLORS["white"]))
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.roundRect(margin, bottom, content_width, card_height, 3, fill=1, stroke=1)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.roundRect(margin, bottom, 0.09 * cm, card_height, 2, fill=1, stroke=0)
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("Inter-Bold", 8.2)
            pdf.drawString(margin + 0.24 * cm, signature_top - 0.23 * cm, str(item.get("title") or "Natal signature"))
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            _draw_wrapped(
                pdf, body, margin + 0.24 * cm, signature_top - 0.55 * cm,
                text_width, 7.7, 9.2, font_name="Inter",
            )
            signature_top = bottom - 0.12 * cm

    # Give the calculated reference tables their own page so longer lists
    # cannot collide with the footer beneath the birth-chart reference.
    _continue_page(pdf, width, height, state, profile)
    y = _draw_yearly_continuation_heading(pdf, width, height, margin, "02", "Natal placements and aspects")

    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(margin, y, "NATAL PLANETARY PLACEMENTS")
    y -= 0.35 * cm
    placement_rows = []
    for item in chart.get("positions") or []:
        house = (
            f"House {item['house']}"
            if chart.get("time_known") is not False and item.get("house") is not None
            else "Not assigned"
        )
        movement = "Retrograde" if item.get("retrograde") else "Direct"
        placement_rows.append([
            _strip_markdown(str(item.get("name") or "")),
            f"{item.get('sign') or ''} {float(item.get('degree') or 0):.2f}°",
            house,
            movement,
        ])
    placement_bottom = _draw_yearly_data_table(
        pdf, margin, y, [3.0 * cm, 5.0 * cm, 4.5 * cm, content_width - 12.5 * cm],
        ["PLANET", "SIGN AND DEGREE", "HOUSE", "MOTION"], placement_rows,
        font_size=YEARLY_PDF_DESIGN["typography"]["chart_placement_body_pt"],
        leading=YEARLY_PDF_DESIGN["typography"]["chart_table_leading_pt"],
        header_font_size=YEARLY_PDF_DESIGN["typography"]["chart_table_header_pt"],
        cell_padding_x=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_x_pt"],
        cell_padding_y=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_y_pt"],
        measure_text_width=True,
    )
    y = placement_bottom - 0.52 * cm

    aspects = chart.get("aspects") or []
    if chart.get("time_known") is False:
        aspects = [
            item for item in aspects
            if str(item.get("p1") or "").casefold() not in {"moon", "asc", "ascendant", "mc", "midheaven"}
            and str(item.get("p2") or "").casefold() not in {"moon", "asc", "ascendant", "mc", "midheaven"}
        ]
    if aspects:
        if y < 4.2 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(pdf, width, height, margin, "02", "Natal placements and aspects")
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9)
        pdf.drawString(margin, y, "NATAL ASPECTS")
        y -= 0.35 * cm
        aspect_rows = []
        selected_aspects = sorted(
            aspects,
            key=lambda item: float(item.get("orb")) if item.get("orb") is not None else 99.0,
        )[:12]
        for item in selected_aspects:
            applying = "Applying" if item.get("applying") is True else "Separating" if item.get("applying") is False else "Not assigned"
            aspect_rows.append([
                _strip_markdown(str(item.get("p1") or "")), str(item.get("type") or "").title(),
                str(item.get("p2") or ""), f"{float(item.get('orb') or 0):.2f}°", applying,
            ])
        for row in aspect_rows:
            row[0] = _strip_markdown(str(row[0]))
            row[2] = _strip_markdown(str(row[2]))
        y = _draw_yearly_data_table(
            pdf, margin, y,
            [3.1 * cm, 3.5 * cm, 3.1 * cm, 2.6 * cm, content_width - 12.3 * cm],
            ["POINT 1", "ASPECT", "POINT 2", "ORB", "PHASE"], aspect_rows,
            font_size=YEARLY_PDF_DESIGN["typography"]["chart_aspect_body_pt"],
            leading=YEARLY_PDF_DESIGN["typography"]["chart_table_leading_pt"],
            header_font_size=YEARLY_PDF_DESIGN["typography"]["chart_table_header_pt"],
            cell_padding_x=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_x_pt"],
            cell_padding_y=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_y_pt"],
            measure_text_width=True,
        ) - 0.25 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 7)
        pdf.drawString(margin, y, "Selected natal aspects with the closest calculated orbs.")
        y -= 0.3 * cm
    if chart.get("time_known") is False:
        y -= 0.42 * cm
        if y < 3.2 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(pdf, width, height, margin, "02", "Natal aspects and birth-time notes")
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 7.4)
        _draw_wrapped(
            pdf,
            "Contacts to the natal Moon and chart angles are excluded. Exact 2027 contact dates to other fast-moving natal planets use the local-noon reference and may shift.",
            margin, y, content_width, 7.4, 9, font_name="Inter",
        )
        y -= 0.42 * cm

    significant_aspects = interpretation_profile.get("significant_aspects") or []
    if significant_aspects:
        y -= 0.08 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9)
        pdf.drawString(margin, y, f"{len(significant_aspects[:3])} SIGNIFICANT NATAL ASPECT INTERPRETATIONS")
        y -= 0.36 * cm
        for index, item in enumerate(significant_aspects[:3]):
            body = str(item.get("llm_interpretation") or "").strip() or (
                f"{str(item.get('interpretation') or '').strip()} "
                f"2027 link: {str(item.get('2027_relevance') or '').strip()}"
            ).strip()
            inner_width = content_width - 0.46 * cm
            body_font_size = 7.5
            body_leading = 8.8
            body_lines = _estimate_text_lines(body, inner_width, body_font_size, "Inter")
            card_height = 0.36 * cm + max(1, body_lines) * body_leading + 0.12 * cm
            bottom = y - card_height
            if bottom < 2.1 * cm:
                body_font_size = 7.0
                body_leading = 8.0
                body_lines = _estimate_text_lines(body, inner_width, body_font_size, "Inter")
                card_height = 0.33 * cm + max(1, body_lines) * body_leading + 0.10 * cm
                bottom = y - card_height
            pdf.setFillColorRGB(*(BRAND_COLORS["pale_blue"] if index == 0 else BRAND_COLORS["paper"]))
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.roundRect(margin, bottom, content_width, card_height, 3, fill=1, stroke=1)
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("Inter-Bold", 7.8)
            pdf.drawString(margin + 0.22 * cm, y - 0.23 * cm, str(item.get("title") or "Natal aspect"))
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            _draw_wrapped(
                pdf, body, margin + 0.22 * cm, y - 0.55 * cm,
                inner_width, body_font_size, body_leading, font_name="Inter",
            )
            y = bottom - 0.10 * cm

    _continue_page(pdf, width, height, state, profile)
    y = _draw_yearly_continuation_heading(pdf, width, height, margin, "02", "House themes and 2027 activations")
    birth_time_known = chart.get("time_known") is not False
    houses = (chart.get("houses") or []) if birth_time_known else []
    if chart.get("time_known") is False:
        pdf.setFillColorRGB(*BRAND_COLORS["care_amber"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        note_height = 0.95 * cm
        pdf.roundRect(margin, y - note_height, content_width, note_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(
            pdf,
            "The 12 house meanings are shown as a general reference. Without a reliable birth time, this report cannot assign house cusps, planets to houses, house rulers, or personalized house interpretations.",
            margin + 0.28 * cm, y - 0.32 * cm, content_width - 0.56 * cm, 8, 10,
        )
        y -= note_height + 0.3 * cm

    house_rows = houses if houses else chart.get("house_themes") or []
    house_interpretations = {
        int(item.get("house")): str(item.get("interpretation") or "")
        for item in chart.get("house_interpretations") or []
        if isinstance(item, dict) and str(item.get("house", "")).isdigit()
    }
    profile_houses = {
        int(item.get("number")): item
        for item in interpretation_profile.get("houses") or []
        if isinstance(item, dict) and str(item.get("number", "")).isdigit()
    }
    activated_houses = {
        number for number, item in profile_houses.items()
        if birth_time_known and item.get("active_2027")
    }
    natal_houses = {
        int(house.get("number"))
        for house in houses
        if str(house.get("number") or "").isdigit() and house.get("planets")
    }
    expanded_houses = activated_houses | natal_houses
    if birth_time_known:
        note = "All 12 house themes are shown; shaded cards mark natal placements or selected 2027 contacts."
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 7.5)
        y = _draw_wrapped(pdf, note, margin, y, content_width, 7.5, 9, font_name="Inter") - 0.18 * cm
    house_gap = YEARLY_PDF_DESIGN["spacing"]["house_column_gap_pt"]
    house_padding = YEARLY_PDF_DESIGN["spacing"]["house_card_horizontal_padding_pt"]
    house_vertical_gap = YEARLY_PDF_DESIGN["spacing"]["house_card_vertical_gap_pt"]
    left_width = (content_width - house_gap) / 2
    house_inner_width = left_width - 2 * house_padding
    house_heading_size = YEARLY_PDF_DESIGN["typography"]["house_heading_pt"]
    house_active_size = YEARLY_PDF_DESIGN["typography"]["house_active_pt"]
    house_theme_size = YEARLY_PDF_DESIGN["typography"]["house_theme_pt"]
    house_body_size = YEARLY_PDF_DESIGN["typography"]["house_body_pt"]
    house_leading = YEARLY_PDF_DESIGN["typography"]["house_leading_pt"]
    house_pairs_on_page = 0
    for row_index in range(0, len(house_rows), 2):
        pair = house_rows[row_index:row_index + 2]
        card_texts = []
        card_heights = []
        for house in pair:
            number = int(house.get("number") or 0)
            theme = str(house.get("theme") or "").strip()
            if not theme or re.fullmatch(r"house\s+theme\s+\d+", theme, flags=re.IGNORECASE):
                theme = HOUSE_KEYWORDS.get(number, "General life area")
            profile_house = profile_houses.get(number) or {}
            active_2027 = bool(profile_house.get("active_2027"))
            contact_fallback = _section02_house_contact_fallback(profile_house) if active_2027 else ""
            lines = [theme]
            if houses:
                llm_house_interpretation = str(profile_house.get("llm_interpretation") or "").strip()
                activation_interpretation = str(profile_house.get("activation_interpretation") or "").strip()
                if active_2027 or number in expanded_houses:
                    if llm_house_interpretation:
                        lines.append(llm_house_interpretation)
                    elif active_2027 and activation_interpretation:
                        lines.append(activation_interpretation)
                    elif contact_fallback:
                        lines.append(contact_fallback)
                    elif house_interpretations.get(number):
                        interpretation = _strip_markdown(house_interpretations[number])
                        first_sentence = re.split(r"(?<=[.!?])\s+", interpretation, maxsplit=1)[0].strip()
                        if first_sentence:
                            lines.append(first_sentence)
                house_details = []
                cusp_sign = str(house.get("cusp_sign") or "").strip()
                if cusp_sign:
                    house_system = re.sub(
                        r"[^a-z]", "", str(chart.get("house_system") or "").casefold(),
                    )
                    if house_system in {"wholesign", "ws"}:
                        house_details.append(
                            f"Whole Sign places {cusp_sign} in house {number}."
                        )
                    else:
                        house_details.append(f"The house cusp is in {cusp_sign}.")
                ruler = str(house.get("ruler") or "").strip()
                if ruler:
                    ruler_placement = str(house.get("ruler_placement") or "").strip()
                    placement_sign_match = re.match(r"([A-Za-z]+)", ruler_placement)
                    placement_house_match = re.search(
                        r"\bhouse\s+(\d{1,2})\b", ruler_placement, re.IGNORECASE,
                    )
                    placement_degree_match = re.search(
                        r"[A-Za-z]+\s+(\d+(?:\.\d+)?)", ruler_placement,
                    )
                    if placement_sign_match:
                        placement = f"in {placement_sign_match.group(1)}"
                        if placement_degree_match:
                            placement += f" at {placement_degree_match.group(1)} deg"
                        if placement_house_match:
                            placement += f" in House {placement_house_match.group(1)}"
                        house_details.append(f"Its ruler is {ruler}, placed {placement}.")
                    else:
                        house_details.append(f"{ruler} is this house's ruler.")
                natal_planets = []
                for name in house.get("planets") or []:
                    label = str(name).strip()
                    if not label:
                        continue
                    normalized_label = re.sub(r"[^a-z0-9]", "", label.casefold())
                    if normalized_label in {"truenode", "meannode", "northnode"}:
                        label = "North Node"
                    elif normalized_label in {"southnode", "descendingnode"}:
                        label = "South Node"
                    natal_planets.append(label)
                if natal_planets:
                    house_details.append("Natal planets here: " + ", ".join(natal_planets) + ".")
                if house_details:
                    lines.extend(house_details)
            elif chart.get("time_known") is not False:
                lines.append("House cusp and ruler data are unavailable from this chart calculation; no placement is assigned.")
            active_label = _house_active_label(profile_house) if active_2027 else ""
            active_label_lines = _wrap_text_to_width(
                active_label, house_inner_width, house_active_size, "Inter-Bold",
            ) if active_label else []
            rendered_lines = []
            for line_index, line in enumerate(lines):
                font_size = house_theme_size if line_index == 0 else house_body_size
                font_name = "Inter-Bold" if line_index == 0 else "Inter"
                wrapped = _wrap_text_to_width(line, house_inner_width, font_size, font_name)
                rendered_lines.extend((wrapped_line, font_name, font_size) for wrapped_line in wrapped)
            card_texts.append((number, rendered_lines, active_label_lines))
            status_height = len(active_label_lines) * house_leading + (1.0 if active_label_lines else 0.0)
            body_height = len(rendered_lines) * house_leading
            card_heights.append(0.66 * cm + status_height + body_height + 0.16 * cm)
        card_height = max(card_heights, default=1.0 * cm)
        # Place eight houses on the first house page, then four houses above
        # the transit reference when the calculated copy fits. This avoids a
        # nearly half-empty page while retaining the height guard for charts
        # with unusually long or time-uncertain readings.
        if house_pairs_on_page >= 4 or y - card_height < 2.2 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(pdf, width, height, margin, "02", "House themes and 2027 activations")
            house_pairs_on_page = 0
        for pair_index, (house_number, rendered_lines, active_label_lines) in enumerate(card_texts):
            x = margin + pair_index * (left_width + house_gap)
            bottom = y - card_height
            active_2027 = bool(active_label_lines)
            house_fill = BRAND_COLORS["pale_blue"] if active_2027 else (
                BRAND_COLORS["paper"] if row_index % 4 == 0 else BRAND_COLORS["white"]
            )
            pdf.setFillColorRGB(*house_fill)
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.roundRect(x, bottom, left_width, card_height, 3, fill=1, stroke=1)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.roundRect(x, bottom, 0.09 * cm, card_height, 2, fill=1, stroke=0)
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("Inter-Bold", house_heading_size)
            pdf.drawString(x + house_padding, y - 0.34 * cm, f"HOUSE {house_number:02d}")
            cursor = y - 0.60 * cm
            if active_label_lines:
                pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                pdf.setFont("Inter-Bold", house_active_size)
                for label_line in active_label_lines:
                    pdf.drawString(x + house_padding, cursor, label_line)
                    cursor -= house_leading
                cursor -= 1.0
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            for line, font_name, font_size in rendered_lines:
                pdf.setFont(font_name, font_size)
                pdf.drawString(x + house_padding, cursor, line)
                cursor -= house_leading
        y = bottom - house_vertical_gap
        house_pairs_on_page += 1

    if isinstance(interpretation_profile.get("section02_top_transits"), list):
        activations = interpretation_profile["section02_top_transits"]
    else:
        activations = chart.get("section02_activations") or chart.get("activations") or []
    if chart.get("time_known") is False:
        activations = _section02_filter_unknown_time_contacts(
            activations, chart.get("positions") or [],
        )
    if activations:
        selected_activations = activations[:8]
        activation_rows = []
        profile_transits = (
            interpretation_profile.get("section02_top_transits")
            if isinstance(interpretation_profile.get("section02_top_transits"), list)
            else interpretation_profile.get("top_transits") or []
        )
        profile_rows_by_identity = _section02_profile_row_lookup(profile_transits)
        activation_pairs = [
            (
                item,
                item if item.get("contact") or item.get("reading") or item.get("llm_reading")
                else profile_rows_by_identity.get(_section02_event_identity(item), {}),
            )
            for item in selected_activations
        ]
        # The selection is ranked by annual relevance, while the customer-facing
        # reference table is easier to follow chronologically.
        activation_pairs.sort(
            key=lambda pair: (
                str(pair[0].get("date") or ""),
                str(pair[0].get("contact") or "").casefold(),
            )
        )
        for item, profile_transit in activation_pairs:
            contact = str(profile_transit.get("contact") or "").strip()
            if not contact:
                contact, reading = _activation_contact(item, {}, {}, {})
            else:
                reading = str(profile_transit.get("reading") or "").strip()
            if item.get("orb") is not None:
                contact += f" ({float(item['orb']):.2f} deg orb)"
            llm_reading = str(profile_transit.get("llm_reading") or "").strip()
            activation_rows.append([
                str(profile_transit.get("display_date") or item.get("display_date") or item.get("date") or ""),
                contact,
                llm_reading or reading or "The calculated contact is listed; interpretation is unavailable from the supplied chart data.",
            ])
        table_widths = [2.4 * cm, 5.5 * cm, content_width - 7.9 * cm]
        table_font = YEARLY_PDF_DESIGN["typography"]["chart_activation_body_pt"]
        table_leading = YEARLY_PDF_DESIGN["typography"]["chart_table_leading_pt"]
        table_header_font = YEARLY_PDF_DESIGN["typography"]["chart_table_header_pt"]
        table_pad_x = YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_x_pt"]
        table_pad_y = YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_y_pt"]
        table_headers = ["DATE / TIMING", "CALCULATED CONTACT", "PERSONALIZED READING"]

        def estimated_table_height() -> float:
            total = 0.0
            for row_index, values in enumerate([table_headers, *activation_rows]):
                size = table_header_font if row_index == 0 else table_font
                leading = size + 1.0 if row_index == 0 else table_leading
                font = "Inter-Bold" if row_index == 0 else "Inter"
                max_lines = max(
                    len(_wrap_text_to_width(
                        str(value or "-"), table_widths[column] - 2 * table_pad_x,
                        size, font,
                    ) or [""])
                    for column, value in enumerate(values)
                )
                total += max_lines * leading + 2 * table_pad_y
            return total

        approximate_time_note_height = 0.65 * cm if interpretation_profile.get("time_quality") == "approximate" else 0.0
        timing_provenance_note_height = 0.7 * cm
        activation_heading_height = (
            1.45 * cm + 0.55 * cm + approximate_time_note_height
            + timing_provenance_note_height
        )
        table_height = estimated_table_height()
        table_top_gap = 0.25 * cm
        keep_with_house_page = y - table_top_gap - activation_heading_height - table_height >= 2.3 * cm
        if not keep_with_house_page:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "02", "Selected calculated 2027 transit activations",
            )
        else:
            y -= table_top_gap
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 8)
            pdf.drawString(margin, y, "02 / SELECTED 2027 CONTACTS")
            y -= 0.48 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("LibreBaskerville-Bold", 16)
            y = _draw_wrapped(
                pdf, "Calculated transit activations", margin, y, content_width,
                16, 19, font_name="LibreBaskerville-Bold",
            ) - 0.22 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 9)
        pdf.drawString(margin, y, f"TOP {len(selected_activations)} SELECTED 2027 CONTACTS")
        y -= 0.38 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        y = _draw_wrapped(
            pdf,
            "Exact marks a verified contact date. Sampled marks an observation within orb, not an exact date; unverified means exact timing was not confirmed.",
            margin, y, content_width, 7.1, 8.5, font_name="Inter",
        ) - 0.12 * cm
        if interpretation_profile.get("time_quality") == "approximate":
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            y = _draw_wrapped(
                pdf, "House and angle contacts use the supplied approximate birth time and may shift.",
                margin, y, content_width, 7.3, 8.7, font_name="Inter",
            ) - 0.12 * cm
        _draw_yearly_data_table(
            pdf, margin, y,
            table_widths,
            table_headers, activation_rows,
            font_size=YEARLY_PDF_DESIGN["typography"]["chart_activation_body_pt"],
            leading=YEARLY_PDF_DESIGN["typography"]["chart_table_leading_pt"],
            header_font_size=YEARLY_PDF_DESIGN["typography"]["chart_table_header_pt"],
            cell_padding_x=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_x_pt"],
            cell_padding_y=YEARLY_PDF_DESIGN["spacing"]["table_cell_padding_y_pt"],
            measure_text_width=True,
        )


def _section03_period_timing_label(evidence: Dict[str, Any]) -> str:
    """Show the timing precision beside Section 03's repeated contact date."""
    qualification = str(evidence.get("date_qualification") or "").casefold()
    if "verified exact" in qualification:
        return "verified exact"
    if "solar-return chart snapshot" in qualification or "solar return chart snapshot" in qualification:
        return "solar-return snapshot, not a transit pass"
    if "closest daily approach" in qualification:
        return "closest daily approach, exact date not verified"
    if "sampled within orb" in qualification:
        return "sampled within orb, exact date not verified"
    return "exactness not verified"


def _render_western_life_forecasts(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    forecasts: List[Dict[str, Any]],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    section = "03 / Annual Life Areas"
    _start_numbered_page(pdf, width, height, state, profile, section, level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    subtitle = (
        "Six annual outlooks connect your natal chart with selected transits. They synthesize the year rather than repeat the month-by-month forecast."
    )
    if profile.get("time_known", True) is False:
        subtitle += " Birth-time-sensitive dates use a local-noon reference and may shift."
    y = _draw_yearly_section_heading(
        pdf, width, height, margin, "03 / ANNUAL LIFE AREAS",
        f"Your Life in {profile['year']}",
        subtitle,
    )
    if not forecasts:
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(pdf, "Annual life-area narratives are not available for this report.", margin, y, content_width, 10, 14)
        return

    for index, forecast in enumerate(forecasts):
        title = str(forecast.get("title") or forecast.get("area") or "Life area")
        overview = _strip_markdown(str(forecast.get("overview") or ""))
        opportunity = _strip_markdown(str(forecast.get("opportunities") or ""))
        challenge = _strip_markdown(str(forecast.get("challenges") or ""))
        opportunity_label = "OPPORTUNITY"
        if opportunity.casefold().startswith("focus to cultivate:"):
            opportunity_label = "FOCUS TO CULTIVATE"
            opportunity = opportunity.split(":", 1)[1].strip()
        actions = [_strip_markdown(str(value)) for value in forecast.get("practical_actions") or [] if value]
        periods = forecast.get("key_periods") or []
        cooperative_periods = []
        demanding_periods = []
        blended_periods = []
        for item in periods[:3]:
            if not isinstance(item, dict):
                continue
            line = (
                f"{item.get('date')} ({_section03_period_timing_label(item)}): "
                f"{_strip_markdown(str(item.get('contact') or ''))}"
            )
            aspect = str(item.get("aspect") or "").casefold()
            if aspect in {"trine", "sextile"}:
                cooperative_periods.append(line)
            elif aspect in {"square", "opposition", "quincunx"}:
                demanding_periods.append(line)
            else:
                blended_periods.append(line)
        content_items = [
            ("CHART BASIS", " ".join(
                _strip_markdown(str(value)) for value in forecast.get("natal_basis") or [] if value
            ) or "No reliable natal placement was selected for this area."),
            ("YEARLY OUTLOOK", overview),
            (opportunity_label, opportunity),
        ]
        if challenge:
            content_items.append(("CHALLENGE TO MANAGE", challenge))
        if cooperative_periods:
            content_items.append(("COOPERATIVE PERIODS", "  |  ".join(cooperative_periods)))
        if demanding_periods:
            content_items.append(("DEMANDING PERIODS", "  |  ".join(demanding_periods)))
        if blended_periods:
            content_items.append(("BLENDED / OTHER CONTACTS", "  |  ".join(blended_periods)))
        content_items.append(("PRACTICAL ACTIONS", " ".join(actions[:2])))
        text_width = content_width - 0.68 * cm
        card_height = 1.18 * cm  # room for the heading and the final wrapped line
        for label, content in content_items:
            if not content:
                continue
            if label == "PRACTICAL ACTIONS":
                body_lines = sum(
                    _estimate_text_lines(action, text_width - 0.34 * cm, 8.2)
                    for action in actions[:2]
                )
            else:
                body_lines = _estimate_text_lines(content, text_width, 8.2)
            card_height += 0.33 * cm + max(1, body_lines) * 10 + 0.11 * cm
        if y - card_height < 2.25 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(pdf, width, height, margin, "03", f"Your Life in {profile['year']} - continued")
        bottom = y - card_height
        fill = BRAND_COLORS["pale_blue"] if index % 2 == 0 else BRAND_COLORS["paper"]
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, card_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.10 * cm, card_height, 2, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 10)
        pdf.drawString(margin + 0.34 * cm, y - 0.35 * cm, title.upper())
        cursor = y - 0.78 * cm
        for label, content in content_items:
            if not content:
                continue
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 7.2)
            pdf.drawString(margin + 0.34 * cm, cursor, label)
            cursor -= 0.33 * cm
            if label == "PRACTICAL ACTIONS":
                for action in actions[:2]:
                    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                    pdf.circle(margin + 0.43 * cm, cursor + 2, 0.045 * cm, fill=1, stroke=0)
                    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
                    cursor = _draw_wrapped(
                        pdf, action, margin + 0.62 * cm, cursor,
                        content_width - 0.96 * cm, 8.2, 10, font_name="Inter",
                    )
                    cursor -= 0.03 * cm
            else:
                pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
                cursor = _draw_wrapped(pdf, content, margin + 0.34 * cm, cursor, content_width - 0.68 * cm, 8.2, 10, font_name="Inter")
            cursor -= 0.11 * cm
        y = bottom - 0.27 * cm


def _render_western_major_turning_points(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    points: List[Dict[str, Any]],
    section_narrative: str,
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    """Render the ranked Western-only annual timeline of major turning points."""
    section = "04 / Turning-Point Timeline"
    _start_numbered_page(pdf, width, height, state, profile, section, level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    subtitle = (
        "A date-ordered timeline of selected personal contacts and relevant turning points. Major/Notable reflects year-scale "
        "importance from natal relevance and planetary timescale; calculated window length and verified repeat passes contribute "
        "when available. These labels do not mean favourable or difficult. Sampled dates are observations; exact passes are listed separately. "
        "Section 05 develops the month-by-month forecast; Section 06 turns selected contacts into practical planning steps. "
        "A month can contain an important contact without that contact defining every monthly priority. Calendar eclipses and stations "
        "without a close natal contact appear in a compact background list."
    )
    if profile.get("time_known", True) is False:
        subtitle += " House-based areas are omitted because the birth time is unknown."
    y = _draw_yearly_section_heading(
        pdf, width, height, margin, "04 / TURNING-POINT TIMELINE",
        "Major Astrological Turning Points", subtitle,
    )

    section_narrative = _strip_markdown(str(section_narrative or "")).strip()
    if points and section_narrative:
        narrative_lines = _estimate_text_lines(section_narrative, content_width, 8.2)
        if y - narrative_lines * 10 < 2.2 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "04", "Reading the turning-point timeline",
            )
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        y = _draw_wrapped(pdf, section_narrative, margin, y, content_width, 8.2, 10, font_name="Inter")
        y -= 0.20 * cm

    if not points:
        note = section_narrative or (
            "No transit contact, eclipse or station met the report's selection criteria for a major turning point. "
            "The summary does not promote lower-ranked events just to fill the timeline."
        )
        pdf.setFillColorRGB(*BRAND_COLORS["pale_blue"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, y - 1.55 * cm, content_width, 1.55 * cm, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        _draw_wrapped(pdf, note, margin + 0.3 * cm, y - 0.45 * cm, content_width - 0.6 * cm, 9, 12, font_name="Inter")
        return

    def continue_page() -> float:
        _continue_page(pdf, width, height, state, profile)
        return _draw_yearly_continuation_heading(
            pdf, width, height, margin, "04", "Major Astrological Turning Points - continued"
        )

    def compact_affected_areas(values: List[Any]) -> List[str]:
        """Collapse broad labels when a more specific calculated house label exists."""
        result: List[str] = []

        def tokens(value: str) -> set[str]:
            cleaned = re.sub(r"\bhouse\s+\d+\b|\bnatal\s+(?:sun|moon|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|chiron)\b", " ", value, flags=re.IGNORECASE)
            ignored = {"and", "the", "your", "area", "themes", "theme", "career", "public", "role", "work"}
            return {token for token in re.findall(r"[a-z]{3,}", cleaned.casefold()) if token not in ignored}

        for raw in values:
            label = _strip_markdown(str(raw or "")).strip()
            if not label:
                continue
            label_tokens = tokens(label)
            duplicate_index = next((
                index for index, existing in enumerate(result)
                if label.casefold() == existing.casefold()
                or (
                    label_tokens and tokens(existing)
                    and len(label_tokens & tokens(existing)) / min(len(label_tokens), len(tokens(existing))) >= 0.80
                )
            ), None)
            if duplicate_index is None:
                result.append(label)
            else:
                existing = result[duplicate_index]
                new_is_specific = bool(re.search(r"\bHouse\s+\d+\b", label, re.IGNORECASE))
                old_is_specific = bool(re.search(r"\bHouse\s+\d+\b", existing, re.IGNORECASE))
                if (new_is_specific and not old_is_specific) or len(label) > len(existing) + 8:
                    result[duplicate_index] = label
        return result[:3]

    personal_points = [
        point for point in points
        if str(point.get("significance") or "").casefold() != "contextual"
    ]
    contextual_points = [
        point for point in points
        if str(point.get("significance") or "").casefold() == "contextual"
    ]

    def estimated_card_height(point: Dict[str, Any]) -> float:
        evidence = _strip_markdown(str(point.get("evidence") or ""))
        timing = _strip_markdown(str(point.get("timing") or ""))
        affected = "; ".join(
            _strip_markdown(str(value)) for value in point.get("affected_areas") or [] if value
        )
        practical = _strip_markdown(str(point.get("practical_implication") or ""))
        rows = [
            evidence,
            timing if timing and timing.casefold() not in evidence.casefold() else "",
            affected,
            practical,
        ]
        body_lines = sum(
            _estimate_text_lines(text, text_width, 8.3) + 1
            for text in rows if text
        )
        title = _strip_markdown(str(point.get("title") or "Turning point"))
        title_lines = _estimate_text_lines(title, text_width - 2.6 * cm, 10.0)
        return max(3.05 * cm, 0.5 * cm + max(title_lines, 1) * 12 + body_lines * 9.7 + 0.5 * cm)

    cards_on_page = 0
    for index, point in enumerate(personal_points):
        start = point.get("date")
        end = point.get("end_date")
        start_label = _format_turning_point_date(start)
        end_label = _format_turning_point_date(end) if end else ""
        exact_pass_dates = point.get("exact_pass_dates") or []
        timing_text = str(point.get("timing") or "").casefold()
        if exact_pass_dates:
            pass_labels = [
                re.sub(r", \d{4}$", "", _format_turning_point_date(value))
                for value in exact_pass_dates
            ]
            exact_heading = "EXACT PASSES" if len(pass_labels) > 1 else "EXACT CONTACT"
            date_label = "\n".join([exact_heading, *pass_labels])
        elif point.get("category") == "Solar return aspect":
            date_label = f"RETURN\n{start_label}"
        elif timing_text.startswith("calculated exact"):
            date_label = f"EXACT\n{start_label}"
        elif any(marker in timing_text for marker in ("sampled", "closest daily approach", "not verified")):
            date_prefix = "CONTINUING" if "continuing background" in timing_text else "SAMPLED"
            date_label = f"{date_prefix}\n{start_label}"
        elif end_label:
            date_label = f"{start_label} to {end_label}"
        else:
            date_label = start_label
        title = _strip_markdown(str(point.get("title") or "Turning point"))
        category = _strip_markdown(str(point.get("category") or "Calculated event")).upper()
        importance = _strip_markdown(str(point.get("significance") or "Notable")).upper()
        evidence = _strip_markdown(str(point.get("evidence") or ""))
        area_items = compact_affected_areas(point.get("affected_areas") or [])
        affected = "; ".join(area_items)
        practical = _strip_markdown(str(point.get("practical_implication") or ""))
        timing = _strip_markdown(str(point.get("timing") or ""))

        date_width = 2.6 * cm
        gap = 0.35 * cm
        text_x = margin + date_width + gap
        text_width = content_width - date_width - gap - 0.32 * cm
        content_rows = [
            ("CALCULATED CONTACT", evidence),
            ("TIMING QUALIFICATION", timing if timing and timing.casefold() not in evidence.casefold() else ""),
            ("AFFECTED CHART AREA", affected),
            ("PRACTICAL READING", practical),
        ]
        body_lines = sum(
            _estimate_text_lines(text, text_width, 8.3) + 1
            for _, text in content_rows if text
        )
        title_lines = _estimate_text_lines(title, text_width - 2.6 * cm, 10.0)
        card_height = max(3.05 * cm, 0.5 * cm + max(title_lines, 1) * 12 + body_lines * 9.7 + 0.5 * cm)

        # Balance the final continuation page when the last three cards fit
        # together on a fresh page but only one would fit in the space left
        # here. Without this look-ahead, the final two cards can be stranded
        # on a sparse page even though moving the preceding card would produce
        # a more even split, with no change to content or type size.
        if len(points) - index == 3 and cards_on_page >= 3:
            remaining_height = card_height + 0.40 * cm + sum(
                estimated_card_height(points[next_index])
                for next_index in (index + 1, index + 2)
            )
            current_page_space = y - 2.15 * cm
            continuation_page_space = height - 5.5 * cm
            if (
                remaining_height <= continuation_page_space
                and remaining_height > current_page_space
            ):
                y = continue_page()
                cards_on_page = 0

        # If the final two cards would split with only one left on the next
        # page, move both together. This avoids an almost-empty continuation
        # page while preserving the full event detail.
        if index == len(points) - 2 and cards_on_page >= 3:
            next_card_height = estimated_card_height(points[index + 1])
            if y - card_height - 0.20 * cm - next_card_height < 2.15 * cm:
                y = continue_page()
                cards_on_page = 0
        if y - card_height < 2.15 * cm:
            y = continue_page()
            cards_on_page = 0

        bottom = y - card_height
        fill = BRAND_COLORS["pale_blue"] if index % 2 == 0 else BRAND_COLORS["paper"]
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, card_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.10 * cm, card_height, 2, fill=1, stroke=0)

        # Date block and compact category/significance labels make the timeline
        # scannable while keeping all chart evidence in the card itself.
        date_box_x = margin + 0.22 * cm
        date_box_width = date_width - 0.28 * cm
        date_box_height = min(card_height - 0.35 * cm, 1.12 * cm)
        date_box_y = y - 0.18 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
        pdf.roundRect(date_box_x, date_box_y - date_box_height, date_box_width, date_box_height, 3, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson_dark"])
        pdf.setFont("Inter-Bold", 8.0)
        date_lines = []
        for date_part in date_label.splitlines():
            date_lines.extend(textwrap.wrap(date_part, width=14) or [date_part])
        date_cursor = date_box_y - 0.3 * cm
        for date_line in date_lines[:3]:
            pdf.drawCentredString(date_box_x + date_box_width / 2, date_cursor, date_line)
            date_cursor -= 0.31 * cm

        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 7.2)
        pdf.drawString(text_x, y - 0.28 * cm, f"{category}  |  {importance}")
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 10)
        cursor = _draw_wrapped(pdf, title, text_x, y - 0.59 * cm, text_width, 10, 12, font_name="Inter-Bold")
        cursor -= 0.07 * cm
        for label, content in content_rows:
            if not content:
                continue
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 7.2)
            pdf.drawString(text_x, cursor, label)
            cursor -= 0.25 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            cursor = _draw_wrapped(pdf, content, text_x, cursor, text_width, 8.3, 9.7, font_name="Inter")
            cursor -= 0.10 * cm
        y = bottom - 0.20 * cm
        cards_on_page += 1

    if contextual_points:
        if y - 0.8 * cm < 2.2 * cm:
            y = continue_page()
        y -= 0.08 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 8.0)
        pdf.drawString(margin, y, "CALENDAR BACKGROUND")
        y -= 0.22 * cm

        table_widths = [2.9 * cm, 5.1 * cm, content_width - 8.0 * cm]
        table_x = margin
        font_size = 7.3
        leading = 8.5

        def draw_background_header(top: float) -> float:
            row_height = 0.48 * cm
            bottom = top - row_height
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.rect(table_x, bottom, content_width, row_height, fill=1, stroke=0)
            pdf.setFillColorRGB(1, 1, 1)
            pdf.setFont("Inter-Bold", 7.0)
            labels = ["DATE / PERIOD", "CALENDAR ITEM", "TIMING NOTE"]
            x = table_x
            for label, cell_width in zip(labels, table_widths):
                pdf.drawString(x + 0.12 * cm, top - 0.31 * cm, label)
                x += cell_width
            return bottom - 0.04 * cm

        y = draw_background_header(y)
        for row_index, point in enumerate(contextual_points):
            start = _format_turning_point_date(point.get("date"))
            end = point.get("end_date")
            date_text = f"{start} to {_format_turning_point_date(end)}" if end else start
            event_text = _strip_markdown(str(point.get("title") or point.get("category") or "Calendar event"))
            timing_text = _strip_markdown(str(point.get("timing") or point.get("evidence") or "Calculated calendar date."))
            values = [date_text, event_text, timing_text]
            wrapped = [
                _wrap_text_to_width(value, cell_width - 0.24 * cm, font_size, "Inter") or [""]
                for value, cell_width in zip(values, table_widths)
            ]
            row_height = max(0.52 * cm, max(len(lines) for lines in wrapped) * leading + 0.20 * cm)
            if y - row_height < 2.1 * cm:
                y = continue_page()
                pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                pdf.setFont("Inter-Bold", 8.0)
                pdf.drawString(margin, y, "CALENDAR BACKGROUND - CONTINUED")
                y -= 0.22 * cm
                y = draw_background_header(y)
            bottom = y - row_height
            pdf.setFillColorRGB(*(BRAND_COLORS["paper"] if row_index % 2 else BRAND_COLORS["pale_blue"]))
            pdf.rect(table_x, bottom, content_width, row_height, fill=1, stroke=0)
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.setLineWidth(0.35)
            pdf.line(table_x, bottom, table_x + content_width, bottom)
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            x = table_x
            for lines, cell_width in zip(wrapped, table_widths):
                pdf.setFont("Inter-Bold" if x == table_x else "Inter", font_size)
                text_y = y - 0.15 * cm - font_size
                for line in lines:
                    pdf.drawString(x + 0.12 * cm, text_y, line)
                    text_y -= leading
                x += cell_width
            y = bottom


def _render_western_personal_planner(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    """Build Section 06 from calculated yearly events and existing action data."""
    year = int(profile.get("year") or datetime.utcnow().year)
    section = "06 / Annual Action Plan"
    _start_numbered_page(pdf, width, height, state, profile, section, level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    y = _draw_yearly_section_heading(
        pdf, width, height, margin, "06 / ANNUAL ACTION PLAN",
        f"Your {year} Personal Planner",
        "Evidence-backed annual recommendations, followed by a monthly focus and practical first step.",
    )

    planner_report = report.get("_planner_internal_report")
    if not isinstance(planner_report, dict):
        planner_report = report
    months = _personal_planner_months(planner_report.get("months") or [], year)
    recommendations = _personal_planner_recommendations(planner_report, months)
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 10)
    if len(recommendations) == 5:
        recommendation_heading = "FIVE ANNUAL RECOMMENDATIONS"
    elif len(recommendations) == 1:
        recommendation_heading = "1 ANNUAL RECOMMENDATION"
    elif recommendations:
        recommendation_heading = f"{len(recommendations)} ANNUAL RECOMMENDATIONS"
    else:
        recommendation_heading = "ANNUAL RECOMMENDATIONS"
    pdf.drawString(margin, y, recommendation_heading)
    y -= 0.46 * cm
    if not recommendations:
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        y = _draw_wrapped(
            pdf,
            "No evidence-backed annual actions were selected. Use the month-by-month calendar below to review current priorities and commitments.",
            margin, y, content_width, 8.3, 10, font_name="Inter",
        )
        y -= 0.16 * cm
    for index, item in enumerate(recommendations[:5], start=1):
        eyebrow = _strip_markdown(str(item.get("eyebrow") or item.get("title") or f"Priority {index}"))
        headline = _strip_markdown(str(item.get("headline") or "Review one practical priority"))
        action = _strip_markdown(str(item.get("action") or "")).strip()
        if not action:
            continue
        if action[-1] not in ".!?":
            action += "."
        body_width = content_width - 0.82 * cm
        eyebrow_lines = _wrap_month_text(eyebrow, body_width, "Inter-Bold", 6.8)
        headline_lines = _wrap_month_text(headline, body_width, "LibreBaskerville-Bold", 10)
        action_lines = _wrap_month_text(action, body_width, "Inter", 8.3)
        card_height = (
            0.45 * cm + len(eyebrow_lines) * 8.5
            + 3 + len(headline_lines) * 12.5 + len(action_lines) * 10
            + 0.18 * cm
        )
        if y - card_height < 2.0 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "06", f"{recommendation_heading.title()} - continued",
            )
        bottom = y - card_height
        fill = BRAND_COLORS["pale_blue"] if index % 2 else BRAND_COLORS["paper"]
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, card_height, 3, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.09 * cm, card_height, 2, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 6.8)
        cursor = y - 0.28 * cm
        for line in eyebrow_lines:
            pdf.drawString(margin + 0.28 * cm, cursor, line.upper())
            cursor -= 8.5
        cursor -= 3
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        for line in headline_lines:
            pdf.setFont("LibreBaskerville-Bold", 10)
            pdf.drawString(margin + 0.28 * cm, cursor - 1, line)
            cursor -= 12.5
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        for line in action_lines:
            pdf.setFont("Inter", 8.3)
            pdf.drawString(margin + 0.28 * cm, cursor - 1, line)
            cursor -= 10
        y = bottom - 0.10 * cm

    _render_personal_planner_calendar(
        pdf, width, height, planner_report, profile, state, months,
        reserved_actions=[str(item.get("action") or "") for item in recommendations],
    )


def _personal_planner_months(months: List[Dict[str, Any]], year: int) -> List[Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    for source in months:
        if hasattr(source, "model_dump"):
            month = source.model_dump(mode="json")
        elif isinstance(source, dict):
            month = dict(source)
        else:
            continue
        key = _planner_month_key(month.get("month"), year)
        if key:
            by_key[key] = month
    output = []
    for month_number in range(1, 13):
        key = f"{year:04d}-{month_number:02d}"
        month = dict(by_key.get(key) or {})
        month["month"] = key
        month["_planner_data_available"] = bool(by_key.get(key))
        output.append(month)
    return output


def _planner_month_key(value: Any, year: int) -> str:
    raw = str(value or "").strip()
    for pattern in ("%Y-%m", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(raw[:10], pattern)
            return f"{parsed.year:04d}-{parsed.month:02d}"
        except ValueError:
            pass
    for pattern in ("%B %Y", "%b %Y", "%B", "%b"):
        try:
            parsed = datetime.strptime(raw, pattern)
            parsed_year = parsed.year if "%Y" in pattern else year
            return f"{parsed_year:04d}-{parsed.month:02d}"
        except ValueError:
            pass
    return ""


def _is_lunar_node_station(event: Dict[str, Any]) -> bool:
    """Exclude lunar-node direction changes from personal planning dates."""
    fields = (
        "transit_body", "body", "natal_body", "aspect", "event_type", "type",
        "category", "title", "summary", "contact", "note", "raw_note", "user_friendly_summary",
    )
    combined = " ".join(str(event.get(key) or "") for key in fields).casefold()
    if "station" not in combined:
        return False
    normalized = re.sub(r"[^a-z0-9]+", " ", combined)
    compact = re.sub(r"[^a-z0-9]+", "", combined)
    return (
        any(term in normalized for term in ("node", "rahu", "ketu"))
        or any(term in compact for term in ("truenode", "meannode", "northnode", "southnode"))
    )


_PLANNER_SECTION_AREAS = {
    "career": "career",
    "money": "money",
    "love": "love",
    "home_family": "home",
    "health_routines": "health",
    "inner_spiritual": "inner",
    "community_goals": "community",
    "study_travel": "learning",
    "mindset_communication": "learning",
    "creativity_children": "creativity",
    "innovation": "inner",
}
_PLANNER_AREA_LABELS = {
    "career": "Career and public life",
    "identity": "Personal direction",
    "money": "Money and resources",
    "love": "Relationships",
    "home": "Home and family",
    "health": "Health and routines",
    "inner": "Inner work",
    "learning": "Learning and communication",
    "community": "Networks and long-term goals",
    "creativity": "Creativity and expression",
}


def _planner_area_key_for_event(event: Optional[Dict[str, Any]]) -> str:
    """Resolve a planner topic while preserving an explicit natal-house anchor.

    Some upstream event records inherit a broad ``career`` label for a direct
    contact to the Sun even when the natal Sun is in the 1st house. Where no
    explicit life-area link was calculated, use that direct 1st-house context
    for the planner's wording instead of implying an unsupported career link.
    """
    if not isinstance(event, dict):
        return ""
    aliases = {
        "career_and_finance": "career", "career_finance": "career",
        "finance": "money", "financial": "money", "relationships": "love",
        "family": "home", "health_routines": "health",
        "growth_and_learning": "learning",
    }
    explicit = str(event.get("life_area") or "").casefold().strip()
    explicit = aliases.get(explicit, explicit)
    section = str(event.get("section") or "").casefold().strip()
    section_area = _PLANNER_SECTION_AREAS.get(section, "")
    record = event.get("interpretation_record")
    if not isinstance(record, dict):
        record = {}
    natal_body = re.sub(
        r"[^a-z0-9]+", "",
        str(event.get("natal_body") or event.get("natal") or record.get("natal_body") or "").casefold(),
    )
    natal_context = str(event.get("natal_context") or record.get("natal_context") or "")
    house_match = re.search(r"\bhouse\s+(\d{1,2})\b", natal_context, re.IGNORECASE)
    has_midpoint = bool(event.get("midpoint_of") or event.get("midpoint_axis"))
    sun_in_first_house = bool(
        natal_body == "sun"
        and not has_midpoint
        and _planner_target_type({**record, **event}) == "planet"
        and house_match
        and int(house_match.group(1)) == 1
    )
    if explicit in _PLANNER_AREA_LABELS:
        # Some upstream records carry a broad career tag for any high-scoring
        # contact. A direct Sun contact in the 1st house is a personal-direction
        # link unless the calculated chart evidence separately identifies a
        # career-house relationship; the generic tag alone does not establish it.
        if explicit == "career" and sun_in_first_house:
            return "identity"
        return explicit
    if section_area == "career" and sun_in_first_house:
        return "identity"
    if section_area in _PLANNER_AREA_LABELS:
        return section_area
    inferred = _infer_life_area(event)
    inferred = aliases.get(str(inferred or "").casefold(), str(inferred or "").casefold())
    return inferred if inferred in _PLANNER_AREA_LABELS else ""


def _planner_area_title_for_event(event: Optional[Dict[str, Any]]) -> str:
    """Use the natal house to distinguish learning from communication themes."""
    area_key = _planner_area_key_for_event(event)
    if area_key == "learning" and isinstance(event, dict):
        record = _planner_event_record(event)
        context = str(event.get("natal_context") or record.get("natal_context") or "")
        match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
        if match:
            house = int(match.group(1))
            if house == 9:
                return "Learning and wider plans"
            if house == 3:
                return "Communication and learning"
    return _PLANNER_AREA_LABELS.get(area_key, "Planning")


def _planner_event_contact(event: Dict[str, Any]) -> str:
    transit = _strip_markdown(str(event.get("transit_body") or event.get("body") or "Transit").strip())
    aspect = str(event.get("aspect") or "contact").strip()
    natal = _strip_markdown(str(event.get("natal_body") or "").strip())
    midpoint = str(event.get("midpoint_of") or event.get("midpoint_axis") or "").strip()
    if midpoint:
        natal = f"{midpoint} midpoint"
    if re.sub(r"[^a-z]", "", aspect.casefold()) in {"eclipse", "solareclipse", "lunareclipse"}:
        return _month_event_label(event)
    if re.sub(r"[^a-z0-9]+", "", natal.casefold()) in {"", "none", "null"}:
        return " ".join(part for part in (transit, aspect) if part)
    return f"{transit} {aspect} natal {natal}"


def _planner_event_record(event: Dict[str, Any]) -> Dict[str, Any]:
    record = event.get("interpretation_record")
    return record if isinstance(record, dict) else {}


def _planner_event_family_key(event: Dict[str, Any]) -> Tuple[str, ...]:
    """Identify one directed transit-to-natal contact across separate passes."""
    record = _planner_event_record(event)
    def first(key: str, fallback: str = "") -> str:
        return str(event.get(key) or record.get(key) or fallback).strip().casefold()

    return (
        _planner_technique_identity(event),
        re.sub(r"[^a-z0-9]+", "", first("transit_body", "transit")),
        re.sub(r"[^a-z0-9]+", "", str(
            event.get("natal_body") or event.get("natal")
            or record.get("natal_body") or record.get("canonical_natal_body") or ""
        ).casefold()),
        re.sub(r"[^a-z0-9]+", "", first("aspect")),
        _planner_target_type({**record, **event}),
        re.sub(r"[^a-z0-9]+", "", first("midpoint_of")),
        str(bool(event.get("midpoint_axis", record.get("midpoint_axis", False)))),
    )


def _planner_event_timing_quality(event: Dict[str, Any]) -> str:
    record = _planner_event_record(event)
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    quality = str(
        event.get("timing_quality") or record.get("timing_quality")
        or details.get("timing_quality") or ""
    ).casefold().strip()
    if quality:
        return quality
    if event.get("exact_contact_verified") is True:
        return "verified_exact"
    return "unverified"


def _planner_verified_pass_dates(event: Dict[str, Any]) -> List[str]:
    """Return only pass dates explicitly marked verified by the calculator."""
    record = _planner_event_record(event)
    values = event.get("exact_pass_dates") or record.get("exact_pass_dates") or []
    if values:
        candidates = values
    elif _planner_event_timing_quality(event) == "verified_exact":
        candidates = [event.get("date") or record.get("date")]
    else:
        candidates = []
    dates = []
    for value in candidates:
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        raw = str(value or "")[:10]
        try:
            date.fromisoformat(raw)
        except ValueError:
            continue
        if raw not in dates:
            dates.append(raw)
    return sorted(dates)


def _planner_annual_significance_score(
    event: Dict[str, Any],
    *,
    selection_bonus: float = 0.0,
    verified_pass_count: int = 1,
) -> float:
    """Rank planner contacts by year-scale relevance, not orb strength alone."""
    record = _planner_event_record(event)
    transit = re.sub(r"[^a-z0-9]+", "", str(
        event.get("transit_body") or record.get("transit_body") or ""
    ).casefold())
    target = re.sub(r"[^a-z0-9]+", "", str(
        event.get("natal_body") or record.get("canonical_natal_body")
        or record.get("natal_body") or ""
    ).casefold())
    transit_weight = {
        "pluto": 2.2, "uranus": 2.0, "neptune": 1.8, "saturn": 1.9,
        "jupiter": 1.7, "mars": 0.9, "chiron": 0.75,
        "truenode": 0.45, "meannode": 0.4, "northnode": 0.45,
        "southnode": 0.35, "sun": 0.3, "venus": 0.3, "mercury": 0.3,
        "moon": 0.05,
    }.get(transit, 0.25)
    target_type = _planner_target_type({**record, **event})
    target_weight = (
        1.1 if target_type == "angle"
        else 0.9 if target in {"sun", "moon"}
        else 0.45 if target
        else 0.0
    )
    aspect = str(event.get("aspect") or record.get("aspect") or "").casefold()
    aspect_weight = {
        "conjunction": 0.55, "opposition": 0.55, "square": 0.55,
        "trine": 0.4, "sextile": 0.4, "quincunx": 0.25,
    }.get(aspect, 0.1)
    area_link_weight = 0.0
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        try:
            rank = int(link.get("priority_rank") or 0)
        except (TypeError, ValueError, OverflowError):
            rank = 0
        area_link_weight = max(area_link_weight, {3: 1.0, 2: 0.7, 1: 0.25}.get(rank, 0.0))

    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    duration = None
    for source in (event, details, record):
        for field_name in ("calculated_window_days", "window_duration_days", "duration_days"):
            try:
                candidate = float(source.get(field_name))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(candidate) and candidate > 0:
                duration = candidate
                break
        if duration is not None:
            break
    if duration is None:
        start = event.get("window_start_date") or details.get("window_start_date") or record.get("window_start_date")
        end = event.get("window_end_date") or details.get("window_end_date") or record.get("window_end_date")
        try:
            duration = max(0, (date.fromisoformat(str(end)[:10]) - date.fromisoformat(str(start)[:10])).days)
        except (TypeError, ValueError):
            duration = 0
    duration_weight = min(1.0, math.log1p(duration) / math.log1p(180)) if duration else 0.0
    repeat_weight = min(0.55, max(0, verified_pass_count - 1) * 0.275)
    exact_weight = 0.2 if _planner_event_timing_quality(event) == "verified_exact" else 0.0
    try:
        strength = abs(float(_safe_event_ranking_score(event)))
    except (TypeError, ValueError, OverflowError):
        strength = 0.0
    strength_tiebreak = min(5.0, strength) * 0.025
    return (
        transit_weight + target_weight + aspect_weight + area_link_weight
        + duration_weight + repeat_weight + exact_weight
        + max(0.0, float(selection_bonus)) + strength_tiebreak
    )


def _planner_timing_text(event: Dict[str, Any], related_pass_dates: Optional[List[str]] = None) -> str:
    """Describe a selected date without upgrading a sample to an exact hit."""
    # An explicitly empty list means the caller filtered out exact passes
    # outside the displayed month; do not restore dates from elsewhere.
    passes = (
        _planner_verified_pass_dates(event)
        if related_pass_dates is None else related_pass_dates
    )
    contact = _planner_event_contact(event)
    technique = _planner_technique_identity(event)
    technique_labels = {
        "secondary_progression": "Secondary progression",
        "solar_arc_direction": "Solar arc direction",
        "solar_return": "Solar return comparison",
    }
    technique_label = technique_labels.get(technique)
    if technique_label and not contact.casefold().startswith(technique_label.casefold()):
        contact = f"{technique_label}: {contact}"
    if passes:
        date_labels = [_format_month_event_date(value).replace(" 0", " ") for value in passes]
        if len(date_labels) == 2:
            timing = f"{date_labels[0]} and {date_labels[1]} (verified passes)"
        elif len(date_labels) > 2:
            timing = f"{', '.join(date_labels[:-1])}, and {date_labels[-1]} (verified passes)"
        else:
            timing = f"{date_labels[0]} (verified exact)"
        return f"{timing}: {contact}"

    event_date = event.get("date")
    label = _format_month_event_date(event_date).replace(" 0", " ")
    quality = _planner_event_timing_quality(event)
    if quality == "sampled_within_orb":
        timing = f"Observed {label} (within orb)"
    elif quality == "closest_daily_approach":
        timing = f"Closest approach {label}"
    elif quality == "chart_snapshot":
        timing = f"Chart snapshot {label}"
    else:
        timing = f"Listed {label} (exactness unverified)"
    return f"{timing}: {contact}"


def _planner_month_focus_label(event: Optional[Dict[str, Any]]) -> str:
    if not event:
        return "Review current priorities"
    area_key = _planner_area_key_for_event(event)
    area = _planner_area_title_for_event(event).casefold()
    body = str(event.get("transit_body") or "").casefold()
    aspect = str(event.get("aspect") or "").casefold()
    target = re.sub(r"[^a-z0-9]+", "", str(event.get("natal_body") or "").casefold())
    if area_key == "identity" and target == "sun":
        if body == "pluto":
            return "Clarify personal priorities in response to change"
        if body == "uranus":
            return "Make room for a more independent personal direction"
        if body == "saturn":
            return "Set realistic limits around personal priorities"
        return "Choose a clear personal direction"
    if body == "saturn":
        return f"Set realistic limits for {area}"
    if body == "pluto":
        return f"Review responsibility and change in {area}"
    if body == "uranus":
        return f"Test a flexible approach to {area}"
    if body == "jupiter":
        return f"Check the scale of plans for {area}"
    if aspect in {"square", "opposition", "quincunx"}:
        return f"Review demands linked to {area}"
    if aspect in {"trine", "sextile"}:
        return f"Develop a practical plan for {area}"
    return f"Set a clear priority for {area}"


def _planner_monthly_calendar_focus(
    event: Optional[Dict[str, Any]],
    month_key: str = "",
    contact_pass_dates: Optional[List[str]] = None,
) -> str:
    """Summarize a month's selected contact as a distinct chart-linked focus."""
    if not event:
        return "Review current priorities"
    area_key = _planner_area_key_for_event(event)
    areas = {
        "career": "career plans", "money": "income and shared commitments",
        "identity": "personal priorities",
        "love": "relationship agreements", "home": "home arrangements",
        "health": "daily routines", "inner": "private priorities",
        "learning": "learning plans", "community": "shared goals",
        "creativity": "creative projects",
    }
    area = areas.get(area_key, "current priorities")

    transit = re.sub(r"[^a-z0-9]+", "", str(event.get("transit_body") or event.get("body") or "").casefold())
    transit_themes = {
        "sun": "purpose", "moon": "emotional needs", "mercury": "communication",
        "venus": "values", "mars": "initiative", "jupiter": "growth",
        "saturn": "responsibility", "uranus": "change", "neptune": "ideals",
        "pluto": "change", "chiron": "sensitive priorities",
        "northnode": "new directions", "truenode": "new directions",
        "meannode": "new directions", "node": "new directions",
    }
    target_name = re.sub(r"[^a-z0-9]+", "", str(event.get("natal_body") or event.get("natal") or "").casefold())
    target_themes = {
        "sun": "direction", "moon": "emotional needs", "mercury": "communication",
        "venus": "agreements", "mars": "effort", "jupiter": "perspective",
        "saturn": "commitments", "uranus": "independence", "neptune": "assumptions",
        "pluto": "authority", "chiron": "sensitive expectations",
        "northnode": "developmental goals", "truenode": "developmental goals",
        "node": "developmental goals", "ascendant": "self-presentation",
        "asc": "self-presentation", "descendant": "partnership expectations",
        "dsc": "partnership expectations", "midheaven": "public direction",
        "mc": "public direction", "ic": "home foundations", "imumcoeli": "home foundations",
    }
    if event.get("midpoint_of") or event.get("midpoint_axis"):
        return _planner_month_focus_label(event)
    target_theme = target_themes.get(target_name, "a personal priority")
    moving_theme = transit_themes.get(transit, "the current influence")
    aspect = str(event.get("aspect") or "").casefold()
    same_planet = bool(transit and target_name and transit == target_name)

    # Repeated exact passes should give the planner a clear sequence: prepare
    # before the first pass, revisit the earlier decision at a later pass, and
    # review carry-over when a sampled observation follows the final pass.
    # Dates come from the verified annual event registry, never from inferred
    # monthly spacing.
    verified_passes = sorted({str(value)[:10] for value in contact_pass_dates or [] if value})
    if len(verified_passes) > 1:
        current_date = str(event.get("date") or "")[:10]
        current_month = _planner_month_key(month_key, int(current_date[:4]) if current_date[:4].isdigit() else datetime.utcnow().year)
        event_month = _planner_month_key(current_date, int(current_date[:4]) if current_date[:4].isdigit() else datetime.utcnow().year)
        in_this_month = [
            value for value in verified_passes
            if _planner_month_key(value, int(value[:4])) == current_month
        ]
        prior_passes = [value for value in verified_passes if value < current_date]
        future_passes = [value for value in verified_passes if value > current_date]
        if event_month == current_month and current_date in in_this_month and prior_passes:
            previous_label = _format_month_event_date(prior_passes[-1]).replace(" 0", " ")
            return f"Revisit {area} after the {previous_label} pass; update one boundary or commitment"
        if event_month == current_month and current_date in in_this_month and future_passes:
            next_label = _format_month_event_date(future_passes[0]).replace(" 0", " ")
            return f"Set a baseline for {area} before the {next_label} pass"
        if (
            event_month == current_month
            and _planner_event_timing_quality(event) in {
                "sampled_within_orb", "closest_daily_approach", "chart_snapshot", "unverified",
            }
            and prior_passes
        ):
            previous_label = _format_month_event_date(prior_passes[-1]).replace(" 0", " ")
            return f"Review {area} after the {previous_label} pass; separate ongoing changes from new demands"

    if area_key == "identity" and target_name == "sun":
        if transit == "pluto":
            try:
                month_number = int(str(month_key)[5:7])
            except (TypeError, ValueError):
                month_number = 1
            if month_number <= 3:
                return "Set a clear direction as personal change gathers momentum"
            if month_number <= 6:
                return "Check which changes still fit your personal priorities"
            if month_number <= 9:
                return "Adjust one choice to reflect what has changed"
            if month_number == 10:
                return "Review how your personal direction has shifted"
            if month_number == 11:
                return "Decide which ongoing change deserves your attention"
            return "Choose what to carry forward into the next year"
        if transit == "uranus":
            return "Make room for a more independent expression of personal priorities"
        return f"Give personal direction clear attention through {moving_theme}"
    if aspect in {"square", "opposition", "quincunx"}:
        if transit == "saturn":
            return f"Balance {target_theme} against the demands of {area}"
        if transit in {"uranus", "pluto"}:
            verb = "Track" if _planner_event_timing_quality(event) in {
                "sampled_within_orb", "closest_daily_approach", "chart_snapshot", "unverified",
            } else "Review"
            return f"{verb} how change affects {target_theme} and {area}"
        if transit == "jupiter":
            return f"Check whether {target_theme} can fit within {area}"
        return f"Balance {moving_theme} and {target_theme} while reviewing {area}"
    if aspect in {"trine", "sextile"}:
        if same_planet:
            return f"Give {area} focused attention"
        return f"Use {moving_theme} to support {area}; give {target_theme} a clear place"
    if aspect == "conjunction":
        if same_planet:
            return f"Give {area} focused attention"
        return f"Review how {moving_theme} affects {target_theme} and {area}"
    return _planner_month_focus_label(event)


def _planner_recommendation_headline(event: Dict[str, Any]) -> str:
    """Produce a short action heading tied to the event's chart area and planet."""
    focus = _planner_month_focus_label(event)
    focus = re.sub(r"^(?:Set realistic limits for|Review responsibility and change in|Test a flexible approach to|Check the scale of plans for|Review demands linked to|Develop a practical plan for|Set a clear priority for)\s+", "", focus, flags=re.IGNORECASE)
    body = str(event.get("transit_body") or "").casefold()
    aspect = str(event.get("aspect") or "").casefold()
    target = str(event.get("natal_body") or event.get("target") or "").casefold()
    target_key = re.sub(r"[^a-z0-9]+", "", target)
    natal_context = str(event.get("natal_context") or _planner_event_record(event).get("natal_context") or "")
    natal_house = re.search(r"\bhouse\s+(\d{1,2})\b", natal_context, re.IGNORECASE)
    if _planner_area_key_for_event(event) == "identity" and re.sub(r"[^a-z0-9]+", "", target) == "sun":
        return "Clarify what matters most in your personal direction"
    if (
        body == "jupiter"
        and re.sub(r"[^a-z0-9]+", "", target) == "moon"
        and natal_house and int(natal_house.group(1)) == 9
    ):
        return "Give one wider learning goal a sustainable place"
    if body == "saturn" and target_key == "moon" and aspect == "opposition":
        if _planner_area_key_for_event(event) == "learning":
            return "Balance learning commitments with room for recovery"
        return "Protect emotional needs while setting practical limits"
    if body == "saturn" and target_key == "venus" and aspect == "trine":
        return "Turn cooperation into a dependable agreement"
    if body == "saturn" and target_key == "neptune" and aspect == "conjunction":
        return "Give private goals a workable structure"
    if body == "saturn" and target_key in {"mc", "midheaven", "natalmc", "natalmidheaven"} and aspect == "conjunction":
        return "Set a measurable public-role milestone"
    if body == "saturn":
        return f"Set workable boundaries for {focus}"
    if body == "pluto":
        if target in {"mars", "natal mars"}:
            return f"Channel effort deliberately in {focus}"
        if target in {"sun", "natal sun"}:
            return f"Clarify what matters most in {focus}"
        if target in {"mc", "midheaven", "natal mc", "natal midheaven"}:
            return f"Reassess the direction of {focus}"
        return f"Review where responsibility sits in {focus}"
    if body == "uranus":
        return f"Test a more flexible approach to {focus}"
    if body == "jupiter":
        return f"Scale {focus} to fit available capacity"
    if aspect in {"square", "opposition", "quincunx"}:
        return f"Clarify the main pressure point in {focus}"
    if aspect in {"trine", "sextile"}:
        return f"Build on a useful opening in {focus}"
    return f"Choose a practical next step for {focus}"


def _planner_exactify_verified_action_dates(action: str, exact_dates: List[str]) -> str:
    """Use exact language only for dates explicitly verified by the calculator."""
    value = str(action or "")
    for raw in exact_dates:
        try:
            exact_day = date.fromisoformat(str(raw)[:10])
        except (TypeError, ValueError):
            continue
        labels = {
            f"{exact_day.strftime('%B')} {exact_day.day}",
            f"{exact_day.strftime('%b')} {exact_day.day}",
            _format_month_event_date(exact_day).replace(" 0", " "),
        }
        for label in sorted(labels, key=len, reverse=True):
            value = re.sub(
                rf"\b(?:on\s+or\s+near|around|near)\s+{re.escape(label)}\b",
                f"On {label}", value, flags=re.IGNORECASE,
            )
    return value


def _planner_action_identity(action: str) -> str:
    """Normalize date and contact labels so repeated monthly advice is visible."""
    value = _strip_markdown(str(action or "")).strip()
    # A later-pass note is timing metadata, not a new practical instruction.
    # Strip it before comparing actions so adding the note cannot hide a
    # duplicated customer-facing step from another recommendation.
    value = re.sub(
        r"[.;]?\s*Revisit the decision on\s+(?:\d{4}-\d{2}-\d{2}|"
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)\s+\d{1,2}),?\s+noting what changed since the earlier pass\.?$",
        "",
        value,
        flags=re.IGNORECASE,
    ).strip()
    value = re.sub(
        r"[.;]?\s*(?:At the later verified pass on\s+(?:Jan(?:uary)?|Feb(?:ruary)?|"
        r"Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|"
        r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},\s*)?"
        r"Compare (?:this|it) with the earlier pass on\s+(?:Jan(?:uary)?|Feb(?:ruary)?|"
        r"Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|"
        r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:\s+and note what changed|, noting what changed)\.?$",
        "",
        value,
        flags=re.IGNORECASE,
    ).strip()
    value = re.sub(
        r"^(?:\d{4}-\d{2}-\d{2}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2})(?:\s*[-:,]\s*|\s+)",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"\s*\bcontact\s*:\s*.*$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip()
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _planner_add_repeat_pass_context(action: str, pass_dates: List[str]) -> str:
    """Mention the later pass once and make it a comparison with the first."""
    dates: List[date] = []
    for value in pass_dates or []:
        try:
            parsed = date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            continue
        if parsed not in dates:
            dates.append(parsed)
    dates.sort()
    if len(dates) < 2:
        return str(action or "").strip()

    earlier, later = dates[0], dates[-1]
    earlier_label = _format_month_event_date(earlier).replace(" 0", " ")
    later_label = _format_month_event_date(later).replace(" 0", " ")
    later_labels = {
        later_label,
        later.strftime("%B ") + str(later.day),
    }
    value = str(action or "").strip().rstrip(" .")
    mentions_later_pass = any(
        re.search(rf"\b{re.escape(label)}\b", value, re.IGNORECASE)
        for label in later_labels
    )
    if mentions_later_pass:
        if re.search(
            r"\b(?:earlier|first|previous)\s+(?:verified\s+)?pass\b|"
            r"\bwhat changed since (?:the )?(?:earlier|first|previous) pass\b",
            value,
            re.IGNORECASE,
        ):
            return value + "."
        return f"{value}. Compare this with the earlier pass on {earlier_label}, noting what changed."
    return (
        f"{value}. At the later verified pass on {later_label}, compare it with the earlier pass "
        f"on {earlier_label} and note what changed."
    )


def _planner_action_is_incomplete(action: str) -> bool:
    """Reject obvious dangling phrases before they become planner advice."""
    value = re.sub(r"\s+", " ", _strip_markdown(str(action or ""))).strip()
    value = value.rstrip(" .!?;:, ")
    if not value:
        return True
    return bool(re.search(
        r"\b(?:to\s+(?:clarify|confirm|review|consider|assess|identify|decide|protect|compare|support|manage|balance|discuss|plan|organize|set|choose|make|take|keep|track|update|share|address|resolve|prepare|ask|check)|"
        r"requires?|needs?|because|and|or|with|for|to|of|in|on|at|by|from|about|between|including|especially|the|a|an|your|its)$",
        value,
        re.IGNORECASE,
    ))


def _planner_month_focus(
    month: Dict[str, Any],
    events: List[Dict[str, Any]],
    seen_priorities: Optional[set[str]] = None,
    *,
    annual_ranking: bool = False,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    seen_priorities = seen_priorities if seen_priorities is not None else set()
    def as_dict(value: Any) -> Dict[str, Any]:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return value if isinstance(value, dict) else {}

    story = as_dict(month.get("reader_story"))
    primary_references = [
        as_dict(as_dict(activation).get("evidence"))
        for activation in story.get("primary_activations") or []
    ]
    primary_references = [reference for reference in primary_references if reference]
    primary_event_ids = {
        id(event)
        for event in events
        if primary_references and any(
            _planner_evidence_matches_event(reference, event)
            for reference in primary_references
        )
    }
    has_matching_primary = bool(primary_event_ids)

    def event_rank(event: Dict[str, Any]) -> Tuple[int, float]:
        score = (
            float(event.get("_planner_annual_score"))
            if annual_ranking and event.get("_planner_annual_score") is not None
            else _planner_annual_significance_score(event)
            if annual_ranking else abs(_safe_event_ranking_score(event))
        )
        # Section 06 should follow the validated primary activation already
        # selected for Section 05. Use annual significance to choose among
        # those primaries; keep the established global ranking if no primary
        # reference matches the month's report-eligible events.
        primary_rank = 0 if not has_matching_primary or id(event) in primary_event_ids else 1
        return primary_rank, -score

    selected = sorted(
        (event for event in events if not _is_lunar_node_station(event)),
        key=event_rank,
    )
    for event in selected:
        area = _planner_area_key_for_event(event)
        area_label = _PLANNER_AREA_LABELS.get(area, "the relevant area")
        aspect = str(event.get("aspect") or "").casefold()
        if aspect in {"square", "opposition", "quincunx"}:
            instruction = "Review"
        elif aspect in {"trine", "sextile"}:
            instruction = "Plan for"
        elif aspect == "conjunction":
            instruction = "Focus on"
        else:
            instruction = "Track"
        priority = f"{instruction} {area_label}: {_planner_event_contact(event)}"
        identity = re.sub(r"[^a-z0-9]+", " ", priority.casefold()).strip()
        if identity in seen_priorities:
            date_label = _format_month_event_date(event.get("date"))
            if date_label:
                priority = f"{priority} ({date_label})"
                identity = re.sub(r"[^a-z0-9]+", " ", priority.casefold()).strip()
        if identity not in seen_priorities:
            seen_priorities.add(identity)
            return priority, event

    insight = _strip_markdown(str(month.get("key_insight") or "")).strip()
    if insight:
        priority = _compact_month_summary(insight, max_chars=120)
        identity = re.sub(r"[^a-z0-9]+", " ", priority.casefold()).strip()
        if identity not in seen_priorities:
            seen_priorities.add(identity)
            return priority, None
    themes = month.get("key_themes") or []
    if isinstance(themes, str):
        themes = [themes]
    first_theme = next((str(theme).strip() for theme in themes if str(theme).strip()), "") if isinstance(themes, list) else ""
    theme_candidates = [first_theme] if first_theme else []
    if isinstance(themes, list):
        theme_candidates.extend(str(item).strip() for item in themes[1:] if str(item).strip())
    for theme in theme_candidates:
        priority = f"Review current priorities in {theme.casefold()}"
        identity = re.sub(r"[^a-z0-9]+", " ", priority.casefold()).strip()
        if identity not in seen_priorities:
            seen_priorities.add(identity)
            return priority, None
    actions = month.get("planner_actions") or []
    if isinstance(actions, str):
        actions = [actions]
    if isinstance(actions, list):
        for action in actions:
            if not isinstance(action, str) or not action.strip():
                continue
            priority = _compact_month_summary(_strip_markdown(action), max_chars=100)
            identity = _planner_action_identity(priority)
            if identity and identity not in seen_priorities:
                seen_priorities.add(identity)
                return priority, None
    return (
        "No distinct calculated priority selected"
        if month.get("_planner_data_available")
        else "Monthly data unavailable",
        None,
    )


def _planner_month_priority(
    month: Dict[str, Any],
    events: List[Dict[str, Any]],
    seen_priorities: Optional[set[str]] = None,
) -> str:
    return _planner_month_focus(month, events, seen_priorities)[0]


def _planner_evidence_matches_event(
    evidence: Dict[str, Any], event: Dict[str, Any],
) -> bool:
    """Require a planner action's evidence to identify the selected contact."""
    def normalized(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

    def iso_date(value: Any) -> str:
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        return str(value or "")[:10]

    evidence_id = str(evidence.get("canonical_event_id") or "").strip()
    event_id = str(event.get("canonical_event_id") or "").strip()
    if evidence_id and event_id and evidence_id != event_id:
        return False

    event_date = iso_date(event.get("date"))
    evidence_dates = {iso_date(evidence.get("date"))}
    evidence_dates.update(iso_date(item) for item in evidence.get("related_dates") or [])
    if not event_date or event_date not in evidence_dates:
        return False

    # Keep roles directional: moving body and natal target are not
    # interchangeable even when they name the same pair of planets.
    for key, fallback in (("transit_body", "transit"), ("natal_body", "natal"), ("aspect", "aspect")):
        left = evidence.get(key) or evidence.get(fallback)
        right = event.get(key) or event.get(fallback)
        if not left or not right or normalized(left) != normalized(right):
            return False

    for key in ("natal_point_type", "midpoint_of", "midpoint_axis"):
        left, right = evidence.get(key), event.get(key)
        if left is not None and right is not None and normalized(left) != normalized(right):
            return False
        if key == "midpoint_of" and bool(left) != bool(right):
            return False

    def technique(value: Dict[str, Any]) -> str:
        return _planner_technique_identity(value)

    left_technique, right_technique = technique(evidence), technique(event)
    return not (left_technique and right_technique and left_technique != right_technique)


def _planner_technique_identity(value: Dict[str, Any]) -> str:
    """Normalize technique aliases and recognize legacy directed transit rows.

    Some planner inputs are compact copies without stream/event metadata. When
    their directional moving-body, natal-target and aspect fields are present,
    treat the missing technique as transit so the duplicate copy coalesces.
    Explicit progression, solar-arc and solar-return labels remain distinct.
    """
    record = _planner_event_record(value)
    details = value.get("details") if isinstance(value.get("details"), dict) else {}
    candidates = [
        value.get("method_label"), record.get("method_label"), details.get("method_label"),
        value.get("stream"), record.get("stream"), details.get("stream"),
        value.get("event_type"), record.get("source_event_type"), record.get("event_type"),
        details.get("source_event_type"), details.get("event_type"),
    ]
    normalized = [
        re.sub(r"[^a-z0-9]+", "", str(candidate or "").casefold())
        for candidate in candidates if str(candidate or "").strip()
    ]
    for raw in normalized:
        if "solararc" in raw:
            return "solar_arc_direction"
        if "progress" in raw:
            return "secondary_progression"
        if "solarreturn" in raw:
            return "solar_return"
    for raw in normalized:
        if raw in {"nataltransit", "transit", "transitaspect", "planetarytransit"}:
            return "transit"
    if normalized:
        return normalized[0]
    has_directed_contact = bool(
        (value.get("transit_body") or record.get("transit_body"))
        and (value.get("natal_body") or value.get("natal") or record.get("natal_body") or record.get("canonical_natal_body"))
        and (value.get("aspect") or record.get("aspect"))
    )
    return "transit" if has_directed_contact else ""


def _planner_target_type(value: Dict[str, Any]) -> str:
    explicit = re.sub(
        r"[^a-z0-9]+", "", str(value.get("natal_point_type") or "").casefold()
    )
    if explicit:
        return explicit
    if value.get("midpoint_of") or value.get("midpoint_axis"):
        return "midpoint"
    target = re.sub(
        r"[^a-z0-9]+", "", str(value.get("natal_body") or value.get("natal") or "").casefold()
    )
    if target in {
        "asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imumcoeli",
    }:
        return "angle"
    return "planet" if target else ""


def _planner_evidenced_actions(
    month: Dict[str, Any], selected_event: Dict[str, Any],
) -> List[str]:
    """Return only structured monthly actions citing this exact contact."""
    story = month.get("reader_story") or {}
    if hasattr(story, "model_dump"):
        story = story.model_dump(mode="json")
    if not isinstance(story, dict):
        return []

    candidates: List[Tuple[str, List[Any]]] = []
    for action in story.get("practical_actions") or []:
        if hasattr(action, "model_dump"):
            action = action.model_dump(mode="json")
        if isinstance(action, dict):
            candidates.append((str(action.get("text") or ""), action.get("evidence") or []))
    for reading in story.get("life_areas") or []:
        if hasattr(reading, "model_dump"):
            reading = reading.model_dump(mode="json")
        if isinstance(reading, dict):
            candidates.append((
                str(reading.get("practical_action") or ""),
                reading.get("evidence") or [],
            ))

    selected: List[str] = []
    for action_text, references in candidates:
        if not action_text.strip() or not isinstance(references, list):
            continue
        if any(
            isinstance(reference, dict)
            and _planner_evidence_matches_event(reference, selected_event)
            for reference in references
        ):
            selected.append(action_text)
    return selected


def _planner_month_action(
    month: Dict[str, Any],
    events: List[Dict[str, Any]],
    seen_action_ids: set[str],
    *,
    selected_event: Optional[Dict[str, Any]] = None,
    priority: str = "",
) -> str:
    if selected_event:
        area_key = _planner_area_key_for_event(selected_event)
        if area_key not in _PLANNER_AREA_LABELS:
            area_key = _infer_life_area(selected_event) or ""
        selected_context = str(
            selected_event.get("natal_context")
            or _planner_event_record(selected_event).get("natal_context")
            or ""
        )
        selected_house_match = re.search(r"\bhouse\s+(\d{1,2})\b", selected_context, re.IGNORECASE)
        selected_house = int(selected_house_match.group(1)) if selected_house_match else None
        for supplied_action in _planner_evidenced_actions(month, selected_event):
            clean_action = _strip_markdown(supplied_action).strip()
            identity = _planner_action_identity(clean_action)
            # Require an area-specific object for supplied prose. Generic advice
            # is replaced by the selected event's area-aware fallback below.
            specific_markers = {
                "career": {
                    "career", "work", "job", "role", "professional", "responsibility",
                    "scope", "authority", "deadline", "project", "workload",
                },
                "identity": {"personal", "direction", "self", "priorities", "identity"},
                "money": {"money", "pay", "cost", "income", "budget", "resource", "spending", "expense"},
                "home": {"home", "household", "domestic", "family"},
                "love": {"romance", "partner", "relationship", "shared plan", "agreement"},
                "health": {"health", "sleep", "exercise", "diet", "routine", "rest", "energy", "recovery"},
                "inner": {"reflection", "assumption", "private", "rest", "recovery"},
                "learning": {"study", "course", "school", "training", "travel", "learning", "skill", "communication"},
                "community": {"network", "group", "team", "community", "contact", "long-term goal"},
                "creativity": {"creative", "creativity", "expression", "art", "idea"},
            }
            if area_key == "learning" and selected_house == 9:
                # Ninth-house evidence supports wider learning, study, travel,
                # and perspective. A generic H3 communication phrase should
                # not pass just because the same sentence also says learning.
                specific_markers["learning"] = {
                    "study", "course", "school", "training", "travel", "learning",
                    "skill", "education", "research", "perspective", "wider",
                }
                if re.search(r"\b(?:communication|writing|local connections?)\b", clean_action, re.IGNORECASE):
                    continue
            named_areas = {
                key for key, words in specific_markers.items()
                if any(re.search(rf"\b{re.escape(word)}s?\b", clean_action, re.IGNORECASE) for word in words)
            }
            if area_key in specific_markers and area_key not in named_areas:
                # If the supplied sentence never names the selected life area,
                # use the event-specific fallback below instead of passing
                # generic advice such as "confirm shared plans" into a career row.
                continue
            if re.search(
                r"\b(?:set one priority|choose one (?:practical|manageable) step|"
                r"confirm practical details|review current priorities|set a date to review it)\b",
                clean_action,
                re.IGNORECASE,
            ):
                continue
            if (
                identity
                and not _planner_action_is_incomplete(clean_action)
                and identity not in seen_action_ids
            ):
                seen_action_ids.add(identity)
                return clean_action

        area = _planner_area_title_for_event(selected_event)
        aspect = str(selected_event.get("aspect") or "").casefold()
        transit = re.sub(
            r"[^a-z0-9]+", "", str(selected_event.get("transit_body") or "").casefold()
        )
        target = re.sub(r"[^a-z0-9]+", "", str(selected_event.get("natal_body") or "").casefold())
        if area_key == "learning" and selected_house == 9:
            if transit == "jupiter":
                action = "Choose one wider learning goal, set a manageable study schedule, and review what is useful before expanding it."
            elif transit == "saturn":
                action = "Compare study or training commitments with available time, then set one realistic milestone to review."
            else:
                action = "Choose one wider learning goal and schedule a first step that fits your available time."
        elif area_key == "identity" and target == "sun" and transit == "pluto":
            action = "Write down one personal priority that matters most, then name the shared expectation that needs a clear conversation."
        elif transit == "pluto":
            action = f"Map who owns the key decisions in {area.casefold()}; note what needs agreement before responsibilities change."
        elif transit == "saturn":
            action = (
                f"Review {area} plans against current constraints; list existing obligations and set a sustainable limit before accepting more."
            )
        elif transit == "uranus":
            action = f"Choose one small adjustment to {area.casefold()} and set a date to decide whether it is workable."
        elif transit == "jupiter":
            action = f"Set a realistic measure of progress in {area.casefold()} and check available time before expanding."
        elif transit == "venus":
            action = f"Clarify what cooperation and a fair exchange would look like in {area.casefold()}."
        elif transit == "mars":
            action = f"Define one action in {area.casefold()} and the boundary that keeps it manageable."
        elif aspect in {"square", "opposition", "quincunx"}:
            if area_key == "love":
                action = "Compare relationship commitments with your available time; clarify one agreement before proceeding."
            else:
                action = f"Compare current commitments in {area.casefold()} with available time; identify one commitment to clarify before proceeding."
        elif aspect in {"trine", "sextile"}:
            action = f"Choose one practical step for {area.casefold()} and confirm who will handle the follow-up."
        elif aspect == "conjunction":
            action = f"Decide which {area.casefold()} priority needs attention first and how you will track it."
        else:
            action = f"Review {area.casefold()} plans and verify current details before choosing a next step."
        seen_action_ids.add(_planner_action_identity(action))
        return action

    if priority and month.get("_planner_data_available"):
        # Section 05 may provide an editorial action for a month without a
        # selected personal contact. Reuse only a non-astrological action in
        # that case; contact/date claims must be backed by a selected event.
        actions = month.get("planner_actions") or []
        if isinstance(actions, str):
            actions = [actions]
        for action in actions if isinstance(actions, list) else []:
            clean_action = _strip_markdown(str(action or "")).strip()
            if not clean_action or _planner_action_is_incomplete(clean_action):
                continue
            contains_contact_claim = bool(
                re.search(
                    r"\b(?:natal|transit|orb|conjunction|conjunct|square|trine|sextile|opposition|quincunx|"
                    r"sun|moon|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|chiron|node|rahu|ketu)\b",
                    clean_action,
                    re.IGNORECASE,
                )
                or re.search(
                    r"\b\d{4}-\d{2}-\d{2}\b|\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
                    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}\b",
                    clean_action,
                    re.IGNORECASE,
                )
            )
            identity = _planner_action_identity(clean_action)
            if not contains_contact_claim and identity and identity not in seen_action_ids:
                seen_action_ids.add(identity)
                return clean_action
        if priority and priority != "No distinct calculated priority selected":
            return "For this focus, verify one practical requirement and set a date to review it."
        return "Review current circumstances, choose one practical priority, and schedule a follow-up."

    actions = month.get("planner_actions") or []
    if isinstance(actions, str):
        actions = [actions]
    if isinstance(actions, list):
        for action in actions:
            if not isinstance(action, str) or not action.strip():
                continue
            identity = _planner_action_identity(action)
            if identity and identity not in seen_action_ids:
                seen_action_ids.add(identity)
                return _strip_markdown(action)

    month_label = _planner_month_display(str(month.get("month") or ""))
    for event in sorted(
        (item for item in events if not _is_lunar_node_station(item)),
        key=lambda item: -abs(_safe_event_ranking_score(item)),
    ):
        area = str(event.get("life_area") or _PLANNER_SECTION_AREAS.get(str(event.get("section") or "").casefold()) or "current priorities")
        aspect = str(event.get("aspect") or "").casefold()
        action = (
            f"Review {area} responsibilities and options; confirm practical details before committing."
            if aspect in {"square", "opposition", "quincunx"}
            else f"Plan one next step in {area}; confirm practical details before committing."
            if aspect in {"trine", "sextile"}
            else f"Track one relevant development in {area} and set a date to review it."
        )
        action = f"{action} Contact: {_planner_event_contact(event)}."
        identity = _planner_action_identity(action)
        if identity and identity not in seen_action_ids:
            seen_action_ids.add(identity)
            return action

    if month.get("_planner_data_available"):
        return "No distinct action selected; review this month's priority before adding commitments."
    return "No calculated action supplied; choose a next step from current circumstances."


def _planner_distinct_month_action(
    month: Dict[str, Any], selected_event: Dict[str, Any],
) -> str:
    """Create a concise action without turning an observed date into a deadline."""
    area_key = _planner_area_key_for_event(selected_event) or "planning"
    if area_key not in _PLANNER_AREA_LABELS:
        area_key = _infer_life_area(selected_event) or ""
    area = _PLANNER_AREA_LABELS.get(area_key, "current priorities").casefold()
    if area_key == "learning":
        context = str(
            selected_event.get("natal_context")
            or _planner_event_record(selected_event).get("natal_context")
            or ""
        )
        house_match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
        if house_match and int(house_match.group(1)) == 9:
            # This fallback runs after duplicate-action rejection, so it must
            # preserve the same house-specific distinction as the primary
            # action path: ninth-house evidence supports wider learning and
            # travel themes, not third-house communication wording.
            area = "wider learning"
    aspect = str(selected_event.get("aspect") or "").casefold()
    month_label = _planner_month_display(str(month.get("month") or ""))
    lead = f"In {month_label}, " if month_label else "This month, "
    month_text = str(month.get("month") or "")
    try:
        month_number = int(month_text[5:7])
    except (TypeError, ValueError):
        month_number = 1
    target = re.sub(r"[^a-z0-9]+", "", str(selected_event.get("natal_body") or "").casefold())
    transit = re.sub(r"[^a-z0-9]+", "", str(selected_event.get("transit_body") or "").casefold())
    if area_key == "identity" and target == "sun" and transit == "pluto":
        identity_actions = {
            1: "identify the personal priority you want to protect and the decision that matters most.",
            2: "write down which personal choice deserves your attention before you take on something new.",
            3: "name one choice where you want more independence and what would make it workable.",
            4: "compare recent changes in your direction with the priority you set earlier this year.",
            5: "check which personal commitment still fits your priorities and which one needs revision.",
            6: "record one change in how you make decisions and what support would help sustain it.",
            7: "review who has a say in an important personal decision and clarify your own role.",
            8: "adjust one commitment so it reflects what has changed in your priorities.",
            9: "choose one personal boundary that would make your next step more sustainable.",
            10: "note how your direction has shifted since earlier observations and what still matters.",
            11: "decide which ongoing personal change needs attention and name a manageable next step.",
            12: "choose what to carry forward and what no longer fits your personal direction.",
        }
        return lead + identity_actions.get(month_number, identity_actions[1])
    if aspect in {"square", "opposition", "quincunx"}:
        choices = (
            f"review the {area} plan against current constraints, then revisit it after testing it in practice.",
            f"identify one {area} decision that needs more information before you commit.",
            f"write down who is responsible for each next step in {area}.",
            f"compare your available time with the {area} commitment and set a workable limit.",
            f"ask for the terms, costs or expectations that are still unclear in {area}.",
            f"choose one {area} obligation to renegotiate, share or pause.",
            f"check whether a current {area} arrangement still fits your priorities.",
            f"record the trade-offs before taking on more in {area}.",
            f"break a demanding {area} task into a first step and a review point.",
            f"confirm what support is available for your {area} responsibility.",
            f"review what changed in {area} and adjust the plan rather than repeating it.",
            f"note which {area} limit or agreement needs a follow-up conversation.",
        )
    elif aspect in {"trine", "sextile"}:
        choices = (
            f"turn one {area} opening into a specific next step you can complete.",
            f"share a concise {area} proposal and ask for a clear response.",
            f"schedule time to advance the {area} goal while capacity is available.",
            f"confirm who can help move the {area} plan forward.",
            f"test one {area} idea on a small scale before broadening it.",
            f"record what makes the {area} arrangement workable and keep that condition.",
            f"set one milestone for the {area} goal and choose a review date.",
            f"make the next {area} step clear to anyone who needs to coordinate.",
            f"clarify your {area} priorities before adding related commitments.",
            f"ask for feedback on one {area} decision while it is easy to adjust.",
            f"follow through on the {area} conversation or plan you have started.",
            f"review what worked in {area} and carry one useful approach forward.",
        )
    else:
        choices = (
            f"write down the {area} priority you want to keep in view.",
            f"check which {area} plan needs a clearer milestone or owner.",
            f"compare the {area} options and note what information is missing.",
            f"set aside time to review one {area} commitment without making it a deadline.",
            f"clarify what would count as progress in {area}.",
            f"identify one assumption to verify before changing {area} plans.",
            f"list the practical requirements for the next step in {area}.",
            f"record what you want to revisit about {area} at the next check-in.",
            f"choose a manageable {area} task and decide how to track it.",
            f"ask one focused question that will help clarify {area}.",
            f"review the {area} choice in light of any new information.",
            f"summarize the current {area} priority and the next decision needed.",
        )
    return lead + choices[(max(1, month_number) - 1) % len(choices)]


def _personal_planner_activity(
    report: Dict[str, Any],
    months: List[Dict[str, Any]],
) -> Dict[str, Any]:
    values: Dict[str, float] = {}
    available_keys = set()
    report_year = int(str((months[0].get("month") if months else "") or datetime.utcnow().year)[:4])
    for item in (report.get("year_at_glance") or {}).get("heatmap", []) or []:
        if not isinstance(item, dict):
            continue
        key = _planner_month_key(item.get("month"), report_year)
        if not key or not key.startswith(f"{report_year:04d}-"):
            continue
        available_keys.add(key)
        try:
            value = abs(float(item.get("intensity") or 0.0))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value):
            values[key] = value
    for month in months:
        key = str(month.get("month") or "")
        if month.get("_planner_data_available"):
            available_keys.add(key)
        event_sources_present = any(
            source in month
            for source in ("high_score_days", "caution_days", "key_dates", "aspect_grid")
        )
        if event_sources_present:
            available_keys.add(key)
            values[key] = sum(
                abs(_safe_event_score(event))
                for event in _gather_month_events(month)
                if not _is_lunar_node_station(event)
            )
        elif key not in values:
            values[key] = sum(
                abs(_safe_event_score(event))
                for event in _gather_month_events(month)
                if not _is_lunar_node_station(event)
            )

    comparable = sorted(
        ((key, values[key]) for key in available_keys if key in values),
        key=lambda item: item[0],
    )
    average = sum(value for _, value in comparable) / len(comparable) if comparable else 0.0
    above_average = sorted(
        ((key, value) for key, value in comparable if value > average),
        key=lambda item: (-item[1], item[0]),
    )
    peak_cutoff = above_average[min(2, len(above_average) - 1)][1] if above_average else 0.0
    peak_keys = {key for key, value in above_average if value >= peak_cutoff}
    below_average = sorted(
        ((key, value) for key, value in comparable if value < average),
        key=lambda item: (item[1], item[0]),
    )
    quiet_cutoff = below_average[min(1, len(below_average) - 1)][1] if below_average else 0.0
    quiet_keys = {key for key, value in below_average if value <= quiet_cutoff}
    return {
        "scores": values,
        "peak_keys": peak_keys,
        "quiet_keys": quiet_keys,
        "available_keys": available_keys,
        "has_calculated_activity": bool(available_keys),
    }


def _planner_selection_context(
    report: Dict[str, Any],
) -> Tuple[Dict[Tuple[str, ...], float], Dict[Tuple[str, ...], List[str]]]:
    """Collect selected Section 01/03/04 evidence and verified repeat dates."""
    def as_dict(value: Any) -> Dict[str, Any]:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return value if isinstance(value, dict) else {}

    bonuses: Dict[Tuple[str, ...], float] = {}
    exact_dates: Dict[Tuple[str, ...], List[str]] = {}

    def add_evidence(value: Any, bonus: float) -> None:
        event = as_dict(value)
        if not (event.get("transit_body") or event.get("transit")):
            contact = str(event.get("contact") or event.get("title") or "").strip()
            prefix = ""
            if ":" in contact:
                prefix, contact = contact.split(":", 1)
                prefix = prefix.strip().casefold()
            match = re.match(
                r"^([A-Za-z]+)\s+(conjunction|conjunct|square|opposition|opposes|trine|trines|sextile|quincunx)\s+(?:natal\s+)?([A-Za-z]+(?:\s+Node)?)$",
                contact.strip(), re.IGNORECASE,
            )
            if match:
                aspect = match.group(2).casefold()
                aspect = {
                    "conjunct": "conjunction", "opposes": "opposition", "trines": "trine",
                }.get(aspect, aspect)
                event = {
                    **event,
                    "transit_body": match.group(1),
                    "aspect": aspect,
                    "natal_body": match.group(3),
                }
                if "solar arc" in prefix:
                    event["stream"] = "solar_arc_direction"
                elif "progress" in prefix:
                    event["stream"] = "secondary_progression"
        if not (event.get("transit_body") or event.get("transit")):
            return
        key = _planner_event_family_key(event)
        if not key[1] or not key[2] or not key[3]:
            return
        bonuses[key] = max(bonuses.get(key, 0.0), bonus)

    overview = as_dict(report.get("year_at_glance"))
    for field_name in ("defining_themes", "opportunities", "challenges"):
        for source in overview.get(field_name) or []:
            for evidence in as_dict(source).get("evidence") or []:
                add_evidence(evidence, 0.45)
    for source in overview.get("significant_months") or []:
        for evidence in as_dict(source).get("events") or []:
            add_evidence(evidence, 0.35)
    for source in overview.get("top_events") or []:
        add_evidence(source, 0.25)

    # Section 03 key periods are already selected, calculated evidence. Let
    # the planner favor them when the same contact appears in a month, so the
    # annual conclusion and practical calendar keep a coherent thread.
    for forecast in report.get("annual_life_forecasts") or []:
        for evidence in as_dict(forecast).get("key_periods") or []:
            add_evidence(evidence, 0.60)

    for source in report.get("major_turning_points") or []:
        point = as_dict(source)
        significance = str(point.get("significance") or "").casefold()
        if significance == "contextual" or _is_lunar_node_station(point):
            continue
        record = point.get("interpretation_record")
        record = record if isinstance(record, dict) else {}
        event = {**record, **point}
        if not event.get("natal_body") and record.get("canonical_natal_body"):
            event["natal_body"] = record.get("canonical_natal_body")
        key = _planner_event_family_key(event)
        if not key[1] or not key[2] or not key[3]:
            continue
        point_bonus = 0.7 if significance in {"critical", "major"} else 0.4
        bonuses[key] = max(bonuses.get(key, 0.0), point_bonus)
        for value in point.get("exact_pass_dates") or []:
            if hasattr(value, "isoformat"):
                value = value.isoformat()
            raw = str(value or "")[:10]
            try:
                date.fromisoformat(raw)
            except ValueError:
                continue
            if raw not in exact_dates.setdefault(key, []):
                exact_dates[key].append(raw)

    for key, dates in exact_dates.items():
        exact_dates[key] = sorted(dates)
    return bonuses, exact_dates


def _planner_event_pass_dates(
    event: Dict[str, Any],
    exact_dates_by_family: Optional[Dict[Tuple[str, ...], List[str]]] = None,
) -> List[str]:
    family = _planner_event_family_key(event)
    supplied = (exact_dates_by_family or {}).get(family) or []
    return sorted(set(_planner_verified_pass_dates(event)) | set(supplied))


def _planner_event_pass_dates_in_year(
    event: Dict[str, Any],
    year: int,
    exact_dates_by_family: Optional[Dict[Tuple[str, ...], List[str]]] = None,
) -> List[str]:
    """Keep Section 06's recurrence evidence inside the forecast year."""
    year_prefix = f"{int(year):04d}-"
    return [
        value for value in _planner_event_pass_dates(event, exact_dates_by_family)
        if value.startswith(year_prefix)
    ]


def _render_planner_activity_windows(
    pdf: canvas.Canvas,
    width: float,
    y: float,
    activity: Dict[str, Any],
    content_width: float,
) -> float:
    margin = PAGE_LAYOUT["margin"]
    peak_keys = sorted(activity.get("peak_keys") or [])
    quiet_keys = sorted(activity.get("quiet_keys") or [])
    has_activity_data = bool(activity.get("has_calculated_activity"))
    peak_text = ", ".join(_planner_month_display(key) for key in peak_keys) or (
        "No higher-activity months identified" if has_activity_data else "Activity data unavailable"
    )
    quiet_text = ", ".join(_planner_month_display(key) for key in quiet_keys) or (
        "No comparatively quieter months identified" if has_activity_data else "Activity data unavailable"
    )
    card_gap = 0.30 * cm
    card_width = (content_width - card_gap) / 2
    cards = [
        ("HIGHER-ACTIVITY WINDOWS", peak_text, BRAND_COLORS["pale_blue"]),
        ("COMPARATIVELY QUIETER WINDOWS", quiet_text, BRAND_COLORS["paper"]),
    ]
    card_lines = [
        _wrap_month_text(text, card_width - 0.50 * cm, "Inter", 8.5)
        for _, text, _ in cards
    ]
    card_height = max(
        max(1.55 * cm, 0.88 * cm + len(lines) * 11)
        for lines in card_lines
    )
    for index, (title, text, fill) in enumerate(cards):
        x = margin + index * (card_width + card_gap)
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(x, y - card_height, card_width, card_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 7)
        pdf.drawString(x + 0.25 * cm, y - 0.34 * cm, title)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        cursor = y - 0.75 * cm
        for line in card_lines[index]:
            pdf.setFont("Inter", 8.5)
            pdf.drawString(x + 0.25 * cm, cursor, line)
            cursor -= 11
    return y - card_height - 0.34 * cm


def _personal_planner_recommendations(
    report: Dict[str, Any],
    months: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Select planner actions from the validated month-by-month report story.

    Section 06 is a planning view of Sections 01, 04 and 05, not a second
    independently authored set of advice. Annual overview and life-area
    recommendations are therefore not used as an untraceable fallback. The
    selected action must be tied to a Section 05 contact; Section 01
    significant months and Section 04 turning points only affect ordering.
    """
    def as_dict(value: Any) -> Dict[str, Any]:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return value if isinstance(value, dict) else {}

    try:
        report_year = int(str(months[0].get("month") or "")[:4]) if months else datetime.utcnow().year
    except (TypeError, ValueError, OverflowError):
        report_year = datetime.utcnow().year

    selection_bonuses, dates_by_family = _planner_selection_context(report)
    families: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for month in months:
        key = _planner_month_key(month.get("month"), report_year)
        if not key:
            continue
        events = _planner_events_supported_by_report(
            report, month, _gather_month_events(month), report_year,
        )
        for event in events:
            if not event.get("natal_body") or _is_lunar_node_station(event):
                continue
            if is_contextual_calendar_event(event):
                continue
            family = _planner_event_family_key(event)
            if not family[1] or not family[2] or not family[3]:
                continue
            bonus = selection_bonuses.get(family, 0.0)
            verified_dates = _planner_event_pass_dates_in_year(
                event, report_year, dates_by_family,
            )
            score = _planner_annual_significance_score(
                event,
                selection_bonus=bonus,
                verified_pass_count=max(1, len(verified_dates)),
            )
            existing = families.get(family)
            combined_dates = sorted(set((existing or {}).get("verified_pass_dates", [])) | set(verified_dates))
            if existing is None or score > existing["score"]:
                families[family] = {
                    "score": score,
                    "key": key,
                    "month": month,
                    "events": events,
                    "event": event,
                    "verified_pass_dates": combined_dates,
                }
            else:
                existing["verified_pass_dates"] = combined_dates

    ranked = sorted(
        families.values(),
        key=lambda item: (-item["score"], item["key"], _planner_event_contact(item["event"])),
    )
    selected: List[Dict[str, Any]] = []
    area_counts: Counter[str] = Counter()
    target_keys: set[Tuple[str, str, str]] = set()

    def planner_target_key(candidate: Dict[str, Any]) -> Tuple[str, str, str]:
        event = candidate["event"]
        record = _planner_event_record(event)
        target_type = _planner_target_type({**record, **event})
        target = re.sub(
            r"[^a-z0-9]+", "", str(
                event.get("natal_body") or event.get("natal")
                or record.get("canonical_natal_body") or record.get("natal_body") or ""
            ).casefold(),
        )
        midpoint = re.sub(
            r"[^a-z0-9]+", "", str(
                event.get("midpoint_of") or event.get("midpoint_axis")
                or record.get("midpoint_of") or record.get("midpoint_axis") or ""
            ).casefold(),
        )
        return target_type, target, midpoint

    # Prefer recommendations that explain different natal points as well as
    # different life areas. Relax those preferences only if the available
    # chart evidence cannot supply five distinct recommendations.
    for enforce_area_diversity, enforce_target_diversity in (
        (True, True),
        (True, False),
        (False, True),
        (False, False),
    ):
        for candidate in ranked:
            if candidate in selected:
                continue
            event = candidate["event"]
            area = _planner_area_key_for_event(event) or "planning"
            if enforce_area_diversity and area_counts[area] >= 2:
                continue
            target_key = planner_target_key(candidate)
            if enforce_target_diversity and target_key in target_keys:
                continue
            selected.append(candidate)
            area_counts[area] += 1
            target_keys.add(target_key)
            if len(selected) >= 5:
                break
        if len(selected) >= 5:
            break

    recommendations: List[Dict[str, Any]] = []
    seen_actions: set[str] = set()
    for candidate in selected:
        month = candidate["month"]
        key = candidate["key"]
        event = candidate["event"]
        priority, selected_event = _planner_month_focus(
            month, [event], annual_ranking=True,
        )
        if not selected_event:
            continue
        action = _planner_month_action(
            month, candidate["events"], seen_actions,
            selected_event=selected_event,
            priority=priority,
        )
        pass_dates = candidate["verified_pass_dates"]
        action = _planner_exactify_verified_action_dates(action, pass_dates)
        if len(pass_dates) > 1:
            action = _planner_add_repeat_pass_context(action, pass_dates)
        identity = _planner_action_identity(action)
        if not action or not identity:
            continue
        seen_actions.add(identity)
        area = _planner_area_key_for_event(selected_event) or "planning"
        area_title = _planner_area_title_for_event(selected_event)
        timing = _planner_timing_text(selected_event, pass_dates)
        recommendations.append({
            # Keep ``title`` for existing internal consumers while rendering
            # the date/contact as an eyebrow, matching the reference design.
            "title": f"{_planner_month_display(key)} / {area_title}: {_planner_event_contact(selected_event)}",
            "eyebrow": timing,
            "headline": _planner_recommendation_headline(selected_event),
            "action": action,
            "area": area_title,
            "date": str(selected_event.get("date") or ""),
            "contact": _planner_event_contact(selected_event),
            "verified_pass_dates": pass_dates,
        })
    def recommendation_date(item: Dict[str, Any]) -> str:
        dates = item.get("verified_pass_dates") or []
        if dates:
            return min(str(value)[:10] for value in dates)
        return str(item.get("date") or "9999-12-31")[:10]

    # Rank contacts for selection, then present the chosen actions in calendar
    # order so readers can scan the year chronologically.
    recommendations.sort(key=recommendation_date)
    return recommendations


def _render_personal_planner_calendar(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
    months: List[Dict[str, Any]],
    *,
    start_y: float | None = None,
    reserved_actions: Optional[List[str]] = None,
) -> None:
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    year = int(profile.get("year") or datetime.utcnow().year)
    selection_bonuses, dates_by_family = _planner_selection_context(report)
    reserved_action_ids = {
        _planner_action_identity(action)
        for action in (reserved_actions or [])
        if str(action or "").strip()
    }
    seen_action_ids: set[str] = set()
    col_widths = [5.20 * cm, 5.15 * cm, content_width - 10.35 * cm]
    headers = ["MONTH / FOCUS", "PRIMARY TIMING", "FIRST ACTION"]
    table_font = YEARLY_PDF_DESIGN["typography"]["planner_table_body_pt"]
    leading = YEARLY_PDF_DESIGN["typography"]["planner_table_leading_pt"]
    header_font = YEARLY_PDF_DESIGN["typography"]["planner_table_header_pt"]
    header_leading = header_font + 1.0
    padding_x = YEARLY_PDF_DESIGN["spacing"]["planner_table_padding_x_pt"]
    padding_y = YEARLY_PDF_DESIGN["spacing"]["planner_table_padding_y_pt"]

    def cell_lines(
        value: str, cell_width: float, font_name: str, font_size: float
    ) -> List[str]:
        result = []
        for paragraph in str(value or "-").splitlines() or [""]:
            result.extend(_wrap_month_text(
                paragraph, cell_width - 2 * padding_x, font_name, font_size,
            ))
        return result

    def draw_header(top: float) -> float:
        lines_by_cell = [
            cell_lines(value, col_widths[index], "Inter-Bold", header_font)
            for index, value in enumerate(headers)
        ]
        row_height = max(len(lines) for lines in lines_by_cell) * header_leading + 2 * padding_y
        bottom = top - row_height
        pdf.setFillColorRGB(*BRAND_COLORS["pale_blue"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.rect(margin, bottom, content_width, row_height, fill=1, stroke=1)
        cursor_x = margin
        for index, cell_width in enumerate(col_widths):
            if index:
                pdf.line(cursor_x, bottom, cursor_x, top)
            pdf.setFillColorRGB(*BRAND_COLORS["navy"])
            pdf.setFont("Inter-Bold", header_font)
            line_y = top - padding_y - header_font
            for line in lines_by_cell[index]:
                pdf.drawString(cursor_x + padding_x, line_y, line)
                line_y -= header_leading
            cursor_x += cell_width
        return bottom

    def render_period(period_months: List[Dict[str, Any]], period_label: str, *, continued: bool) -> None:
        _continue_page(pdf, width, height, state, profile)
        heading = "Twelve-month planning calendar - continued" if continued else "Twelve-month planning calendar"
        y = _draw_yearly_continuation_heading(pdf, width, height, margin, "06", heading)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 7)
        pdf.drawString(margin, y, period_label.upper())
        y -= 0.34 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 8)
        pdf.drawString(margin, y, "A monthly focus, a selected chart contact when supported, and a practical first action.")
        y -= 0.34 * cm
        y = draw_header(y)

        for row_index, month in enumerate(period_months):
            key = str(month.get("month") or "")
            label = _planner_month_display(key)
            events = _planner_events_supported_by_report(
                report, month, _gather_month_events(month), year,
            )
            for event in events:
                family = _planner_event_family_key(event)
                event["_planner_annual_score"] = _planner_annual_significance_score(
                    event,
                    selection_bonus=selection_bonuses.get(family, 0.0),
                    verified_pass_count=max(
                        1, len(_planner_event_pass_dates_in_year(event, year, dates_by_family)),
                    ),
                )
            priority, selected_focus_event = _planner_month_focus(
                month, events, annual_ranking=True,
            )
            all_contact_pass_dates = (
                _planner_event_pass_dates_in_year(selected_focus_event, year, dates_by_family)
                if selected_focus_event else []
            )
            # When no selected contact is available, keep the month-specific
            # insight/theme returned by _planner_month_focus visible. Falling
            # back to the generic event-free label hid that context entirely.
            focus_label = (
                _planner_monthly_calendar_focus(
                    selected_focus_event, key, contact_pass_dates=all_contact_pass_dates,
                )
                if selected_focus_event else priority
            )
            month_cell = f"{label}\n{focus_label}"
            if selected_focus_event:
                contact_pass_dates = [
                    value for value in all_contact_pass_dates
                    if _planner_month_key(value, year) == key
                ]
                timing = _planner_timing_text(
                    selected_focus_event,
                    contact_pass_dates,
                )
            elif month.get("_planner_data_available"):
                timing = "No selected personal contact"
            else:
                timing = "No calculated data supplied"
            action = _planner_month_action(
                # The selector records a returned action in the set it is
                # given. Pass a copy here so the caller can still distinguish
                # an action already used by a prior month from this month's
                # newly selected action.
                month, events, set(seen_action_ids),
                selected_event=selected_focus_event,
                priority=priority,
            )
            action = _compact_month_summary(_strip_markdown(action), max_chars=190)
            action_identity = _planner_action_identity(action)
            if selected_focus_event and action_identity in (reserved_action_ids | seen_action_ids):
                action = _planner_distinct_month_action(month, selected_focus_event)
            seen_action_ids.add(_planner_action_identity(action))
            row = [month_cell, timing, action]
            wrapped = [
                cell_lines(
                    value,
                    col_widths[index],
                    "Inter-Bold" if index == 0 else "Inter",
                    table_font,
                )
                for index, value in enumerate(row)
            ]
            row_height = max(len(lines) for lines in wrapped) * leading + 2 * padding_y
            if y - row_height < 1.9 * cm:
                _continue_page(pdf, width, height, state, profile)
                y = _draw_yearly_continuation_heading(
                    pdf, width, height, margin, "06", "Planning calendar - continued",
                )
                y = draw_header(y)
            bottom = y - row_height
            fill = BRAND_COLORS["paper"] if row_index % 2 == 0 else BRAND_COLORS["white"]
            pdf.setFillColorRGB(*fill)
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.rect(margin, bottom, content_width, row_height, fill=1, stroke=1)
            cursor_x = margin
            for index, cell_width in enumerate(col_widths):
                if index:
                    pdf.line(cursor_x, bottom, cursor_x, y)
                pdf.setFillColorRGB(*(BRAND_COLORS["navy"] if index == 0 else BRAND_COLORS["text_dark"]))
                pdf.setFont("Inter-Bold" if index == 0 else "Inter", table_font)
                line_y = y - padding_y - table_font
                for line in wrapped[index]:
                    pdf.drawString(cursor_x + padding_x, line_y, line)
                    line_y -= leading
                cursor_x += cell_width
            state.record_paragraph_events(
                f"06 / {row[0]}",
                " | ".join(row[1:]),
                [selected_focus_event] if selected_focus_event else [],
            )
            y = bottom

    render_period(months[:6], "January-June", continued=False)
    render_period(months[6:12], "July-December", continued=True)


def _planner_windows_by_month(
    report: Dict[str, Any],
    months: List[Dict[str, Any]],
    turning_points: List[Dict[str, Any]],
    top_events: List[Dict[str, Any]],
    significant_months: List[Dict[str, Any]],
    report_year: int,
) -> Dict[str, List[str]]:
    candidates: Dict[str, List[Tuple[int, str, str]]] = {}

    def add(key: str, priority: int, text: str, identity: str) -> None:
        if not key or not text:
            return
        normalized_identity = re.sub(
            r"\b(natal|to|conjunction|opposition|square|trine|sextile|quincunx)\b",
            " ",
            identity.casefold(),
        )
        normalized_identity = re.sub(r"[^a-z0-9]+", " ", normalized_identity).strip()
        candidates.setdefault(key, []).append((priority, text, normalized_identity))

    def year_month(value: Any) -> str:
        key = _planner_month_key(value, report_year)
        return key if key.startswith(f"{report_year:04d}-") else ""

    for point in turning_points:
        if hasattr(point, "model_dump"):
            item = point.model_dump(mode="json")
        elif isinstance(point, dict):
            item = point
        else:
            continue
        if _is_lunar_node_station(item):
            continue
        start = item.get("date")
        key = year_month(start)
        start_label = _format_month_event_date(start)
        end = item.get("end_date")
        end_label = _format_month_event_date(end) if end else ""
        if end_label and end_label != start_label:
            start_year = str(start)[:4]
            end_year = str(end)[:4]
            if start_year.isdigit() and end_year.isdigit() and start_year != end_year:
                date_range = f"{_format_turning_point_date(start)}-{_format_turning_point_date(end)}"
            else:
                date_range = f"{start_label}-{end_label}"
        else:
            date_range = start_label
        title = _strip_markdown(str(item.get("title") or item.get("category") or "Major calculated window"))
        add(key, 0, f"{date_range}: {title}", f"{start}|{title}")

    for month in months:
        month_key = str(month.get("month") or "")
        selected_events = _planner_events_supported_by_report(
            report, month, _gather_month_events(month), report_year,
        )
        for event in sorted(selected_events, key=lambda item: -abs(_safe_event_ranking_score(item))):
            if _is_lunar_node_station(event):
                continue
            event_date = event.get("date")
            date_label = _format_month_event_date(event_date)
            contact = _month_event_label(event)
            add(month_key, 1, f"{date_label}: {contact}", f"{event_date}|{contact}")

    for event in top_events:
        if hasattr(event, "model_dump"):
            item = event.model_dump(mode="json")
        elif isinstance(event, dict):
            item = event
        else:
            continue
        if _is_lunar_node_station(item):
            continue
        event_date = item.get("date")
        key = year_month(event_date)
        label = _format_month_event_date(event_date)
        title = _strip_markdown(str(item.get("title") or "Top calculated event"))
        add(key, 2, f"{label}: {title}", f"{event_date}|{title}")

    for item in significant_months:
        if hasattr(item, "model_dump"):
            significant = item.model_dump(mode="json")
        elif isinstance(item, dict):
            significant = item
        else:
            continue
        key = year_month(significant.get("month"))
        for evidence in significant.get("events") or []:
            event_date = evidence.get("date") if isinstance(evidence, dict) else None
            contact = (
                _clean_reader_phrase_artifacts(
                    _strip_markdown(str(evidence.get("contact") or "Calculated contact"))
                )
                if isinstance(evidence, dict) else "Calculated contact"
            )
            if isinstance(evidence, dict) and _is_lunar_node_station(evidence):
                continue
            add(key, 2, f"{_format_month_event_date(event_date)}: {contact}", f"{event_date}|{contact}")

    result: Dict[str, List[str]] = {}
    for key, items in candidates.items():
        seen = set()
        selected = []
        for _, text, identity in sorted(items, key=lambda item: item[0]):
            if identity in seen:
                continue
            seen.add(identity)
            selected.append(text)
            if len(selected) == 2:
                break
        result[key] = selected
    return result


def _methodology_orb_summary(
    default_orb: float,
    orb_options: Dict[str, Any],
    aspects: Dict[str, Any],
) -> str:
    """Describe the active orb limits in concise, customer-facing language."""
    configured: List[str] = []

    def format_value(value: Any) -> Optional[str]:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(number) or number < 0:
            return None
        return f"{number:g}°"

    for key, value in orb_options.items():
        normalized = str(key or "").strip()
        if not normalized or normalized.casefold() == "default":
            continue
        formatted = format_value(value)
        if formatted is None:
            continue
        if normalized.casefold() == "outer":
            label = "outer-planet transits"
        else:
            label = f"contacts involving {normalized}"
        configured.append(f"{label} {formatted}")

    pair_overrides = aspects.get("pair_overrides")
    if isinstance(pair_overrides, dict):
        for pair, value in pair_overrides.items():
            formatted = format_value(value)
            if formatted is None:
                continue
            pair_label = str(pair or "").replace("|", " to ").strip()
            if pair_label:
                configured.append(f"{pair_label} pairs {formatted}")

    angle_orbs = aspects.get("angle_orbs")
    if isinstance(angle_orbs, dict):
        for angle, value in angle_orbs.items():
            formatted = format_value(value)
            if formatted is None:
                continue
            angle_label = str(angle or "").strip()
            if angle_label:
                configured.append(f"{angle_label} contacts {formatted}")

    default_text = f"Default orb: {default_orb:g}°."
    if not configured:
        return default_text
    return f"{default_text} Configured limits: " + "; ".join(configured) + "."


def _section07_cross_section_date_note() -> str:
    """Explain why a continuing contact may carry different sampled dates."""
    return (
        "Sections 01, 03, 05 and 06 draw from the same checked contact records but select evidence for their own summaries, "
        "life-area readings, months and planning steps. A slow contact can remain within orb for months, so monthly pages "
        "may show different sampled observations of the same continuing contact; these are not separate exact passes. "
        "Where the same verified exact pass appears in multiple sections, its date, target and aspect remain the same. "
        "Sampled or closest-approach dates are labeled accordingly. These selections are not likelihood rankings."
    )


def _render_western_understanding_forecast(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, Any],
    meta: Dict[str, Any],
    state: RenderState,
) -> None:
    """Consolidate reader guidance, calculation notes, glossary and credits."""
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    _start_numbered_page(
        pdf, width, height, state, profile, "07 / Methods and Limits", level=1,
    )
    year = int(profile.get("year") or datetime.utcnow().year)
    y = _draw_yearly_section_heading(
        pdf, width, height, margin,
        "07 / METHODS AND LIMITS",
        "Understanding Your Forecast",
        "Read dates beside their contact notes, use monthly actions for planning, and treat the chart as symbolic context. This section explains the calculations and their limits.",
    )

    methodology_narrative = _strip_markdown(
        str((report.get("section_narratives") or {}).get("section_07") or "")
    ).strip()
    if methodology_narrative:
        narrative_card_height = _understanding_card_height(methodology_narrative, content_width)
        if y - narrative_card_height < 2.4 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "07", "Reading the report's method - continued",
            )
        _draw_understanding_card(
            pdf, margin, y, content_width, narrative_card_height,
            "HOW TO READ THIS YEAR'S CALCULATIONS", methodology_narrative, BRAND_COLORS["pale_blue"],
        )
        y -= narrative_card_height + 0.28 * cm

    options = meta.get("options") or {}
    if not isinstance(options, dict):
        options = {}
    detection = options.get("detection") or {}
    if not isinstance(detection, dict):
        detection = {}
    aspects = options.get("aspects") or {}
    if not isinstance(aspects, dict):
        aspects = {}
    orb_options = aspects.get("orb") or {}
    if not isinstance(orb_options, dict):
        orb_options = {}
    try:
        orb_default = float(orb_options.get("default", aspects.get("orb_deg", 3.0)))
        if not math.isfinite(orb_default):
            orb_default = 3.0
    except (TypeError, ValueError, OverflowError):
        orb_default = 3.0
    try:
        scan_hours = max(1, int(detection.get("scan_step_hours", 6)))
    except (TypeError, ValueError, OverflowError):
        scan_hours = 6
    try:
        minimum_strength = float(detection.get("min_strength", 0.6))
        if not math.isfinite(minimum_strength):
            minimum_strength = 0.6
    except (TypeError, ValueError, OverflowError):
        minimum_strength = 0.6
    performance = options.get("performance") or {}
    if not isinstance(performance, dict):
        performance = {}
    try:
        early_drop_floor = float(performance.get("early_drop_below_score", 0.35))
        if not math.isfinite(early_drop_floor):
            early_drop_floor = 0.35
    except (TypeError, ValueError, OverflowError):
        early_drop_floor = 0.35
    transit_score_floor = max(minimum_strength, early_drop_floor)
    exact_refinement = bool(detection.get("refine_exact", True))
    timezone_info = meta.get("timezone") or {}
    if not isinstance(timezone_info, dict):
        timezone_info = {}
    timezone_name = str(
        timezone_info.get("resolved") or timezone_info.get("input")
        or profile.get("birth_timezone") or "the recorded location's time zone"
    )
    convention = str(profile.get("chart_convention") or "Tropical zodiac; house system recorded with the chart")
    transit_options = options.get("transits") or {}
    if not isinstance(transit_options, dict):
        transit_options = {}
    configured_bodies = (
        transit_options.get("bodies_resolved")
        or transit_options.get("bodies")
        or options.get("transit_bodies")
        or []
    )
    if isinstance(configured_bodies, str):
        configured_bodies = [configured_bodies]
    if not isinstance(configured_bodies, (list, tuple)):
        configured_bodies = []
    body_labels = [
        str(body).replace("TrueNode", "True Node").replace("MeanNode", "Mean Node")
        for body in configured_bodies if body
    ]
    configured_aspects = (
        aspects.get("types")
        if "types" in aspects
        else ["conjunction", "opposition", "square", "trine", "sextile", "quincunx"]
    )
    if isinstance(configured_aspects, str):
        configured_aspects = [configured_aspects]
    if not isinstance(configured_aspects, (list, tuple)):
        configured_aspects = []
    supported_aspects = {
        "conjunction", "opposition", "square", "trine", "sextile", "quincunx",
    }
    aspect_labels = []
    for aspect in configured_aspects:
        canonical = str(aspect or "").casefold().replace("_", " ").strip()
        if canonical == "inconjunct":
            canonical = "quincunx"
        if canonical in supported_aspects and canonical.title() not in aspect_labels:
            aspect_labels.append(canonical.title())
    care_aspect_labels = [
        aspect.lower() for aspect in aspect_labels
        if aspect.casefold() in {"square", "opposition", "quincunx"}
    ]
    care_note = (
        f'"Navigate With Care" groups contacts with {", ".join(care_aspect_labels)} aspects by type.'
        if care_aspect_labels
        else '"Navigate With Care" has no selected square, opposition or quincunx contacts in this report.'
    )
    overlap_note = "The same contact can appear in both callouts. " if care_aspect_labels else ""
    refinement_note = (
        "After a contact is found, the calculation refines its time to the closest point."
        if exact_refinement
        else "Without time refinement, the report uses the scan or event time."
    )
    scan_note = (
        f"For {year}, the report checks {', '.join(body_labels) or 'the selected planets'} against natal placements "
        f"using {', '.join(aspect_labels) or 'the selected aspect patterns'}. The chart uses {convention}. "
        f"{_methodology_orb_summary(orb_default, orb_options, aspects)} "
        f"Positions are checked every {scan_hours} hours. {refinement_note}"
    )
    if "grid_points_capped" in (meta.get("warnings") or []):
        scan_note += " In some months, a wider time step was used to complete the search, so contact dates may be less precise."

    def _items(value: Any) -> List[Dict[str, Any]]:
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        return []

    appendix_events = _items(report.get("appendix_all_events"))
    rendered_event_rows = list(appendix_events)
    rendered_event_rows.extend(_items(report.get("major_turning_points")))
    for month_row in _items(report.get("months")):
        rendered_event_rows.extend(_items(month_row.get("high_score_days")))
        rendered_event_rows.extend(_items(month_row.get("caution_days")))
        story = month_row.get("reader_story") if isinstance(month_row.get("reader_story"), dict) else {}
        for field in ("primary_activations", "secondary_dates"):
            for activation in _items(story.get(field)):
                evidence = activation.get("evidence")
                if isinstance(evidence, dict):
                    rendered_event_rows.append(evidence)
    chart_data = report.get("natal_chart") if isinstance(report.get("natal_chart"), dict) else {}
    natal_profile = chart_data.get("natal_interpretation_profile") if isinstance(chart_data.get("natal_interpretation_profile"), dict) else {}
    rendered_event_rows.extend(_items(natal_profile.get("section02_top_transits")))

    def selected_optional_event(
        *, streams: set[str] = set(), event_types: set[str] = set(),
        categories: set[str] = set(), method_labels: set[str] = set(), point_type: str = "",
    ) -> bool:
        for item in rendered_event_rows:
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            stream = str(item.get("stream") or details.get("stream") or "").casefold()
            event_type = str(item.get("event_type") or item.get("type") or details.get("event_type") or "").casefold()
            category = str(item.get("category") or "").casefold()
            method_label = str(item.get("method_label") or details.get("method_label") or "").casefold()
            target_type = str(item.get("natal_point_type") or details.get("natal_point_type") or "").casefold()
            if categories or method_labels:
                if category in categories or method_label in method_labels:
                    return True
                continue
            if (
                (streams and stream in streams)
                or (event_types and event_type in event_types)
                or (categories and category in categories)
                or (point_type and target_type == point_type)
            ):
                return True
        return False

    optional_notes = []
    progression_options = options.get("progressions") if isinstance(options.get("progressions"), dict) else {}
    requested_progressions = (
        ("secondary", "Secondary progressions", "progression", "secondary progression", "secondary progressed"),
        ("solar_arc", "Solar arcs", "solar_arc", "solar arc direction", "solar-arc directed"),
    )
    for option_key, label, event_type, category, method_label in requested_progressions:
        if progression_options.get(option_key) and not selected_optional_event(
            streams={"progressed"}, event_types={event_type}, categories={category},
            method_labels={method_label},
        ):
            optional_notes.append(
                f"{label} were requested, but no qualifying contact was selected for the displayed interpretations."
            )
    secondary_progressions_present = bool(progression_options.get("secondary")) or selected_optional_event(
        streams={"progressed"}, event_types={"progression"},
        categories={"secondary progression"}, method_labels={"secondary progressed"},
    )
    solar_arcs_present = bool(progression_options.get("solar_arc")) or selected_optional_event(
        streams={"progressed"}, event_types={"solar_arc"},
        categories={"solar arc direction"}, method_labels={"solar-arc directed"},
    )
    complementary_method_parts = []
    if secondary_progressions_present:
        complementary_method_parts.append(
            "Secondary progressions use a day-for-a-year correspondence: the forecast age in tropical years is "
            "translated into the same number of days after birth, and those progressed positions are compared "
            "with natal chart points."
        )
    if solar_arcs_present:
        complementary_method_parts.append(
            "Solar-arc directions use the arc from the natal Sun to its secondary-progressed position at each "
            "forecast date, applying that arc to natal planets and eligible angles before checking contacts."
        )
    if complementary_method_parts:
        complementary_method_parts.append(
            "These are separate symbolic timing methods, not transit contacts. A date labelled closest daily "
            "approach is a sampled within-orb date, not an exact hit; only a contact labelled calculated exact "
            "has a refined crossing. Displayed active ranges are approximate and do not imply uninterrupted influence."
        )
    complementary_method_note = " ".join(complementary_method_parts)
    solar_return_options = options.get("solar_return") if isinstance(options.get("solar_return"), dict) else {}
    if solar_return_options.get("enabled") and not selected_optional_event(
        streams={"solar_return"}, event_types={"solar_return_aspect"},
        categories={"solar return aspect"},
        method_labels={"solar-return chart"},
    ):
        optional_notes.append(
            "A solar return was requested, but no qualifying return-chart aspect was selected for the displayed interpretations."
        )
    midpoint_options = options.get("midpoints") if isinstance(options.get("midpoints"), dict) else {}
    if midpoint_options.get("enabled"):
        if selected_optional_event(point_type="midpoint"):
            optional_notes.append(
                "Selected midpoint contacts are labeled as midpoint axes, not as separate contacts to their component planets."
            )
        else:
            optional_notes.append("Midpoint analysis was enabled, but no midpoint contact was selected for display.")
    declination_options = options.get("declination_aspects") if isinstance(options.get("declination_aspects"), dict) else {}
    if (declination_options.get("parallels") or declination_options.get("contraparallels")) and not selected_optional_event(
        event_types={"declination_aspect"},
    ):
        optional_notes.append(
            "Declination aspects were requested but no such contact appears in the displayed interpretations."
        )
    if optional_notes:
        scan_note += " " + " ".join(optional_notes)

    date_note = (
        f"The report covers January through December {year}; dates use {timezone_name}. Each date is labeled as verified exact, "
        "sampled within orb, closest approach, or a calendar event. Ranges appear only for calculated active windows. "
        "Use dates as review points, not promises."
    )
    if declination_options.get("parallels") or declination_options.get("contraparallels"):
        date_note += (
            " Declination dates mark the closest scanned approach within the configured orb, "
            "not a root-refined exact crossing time."
        )
    score_note = (
        "Personal contacts are prioritized using chart relevance, aspect type and distance from exactness; angle contacts, "
        "applying or separating phase, and available timing duration can also matter. Most ordinary transits must meet the "
        f"configured selection threshold of {transit_score_floor:.2f}; calendar events and complementary techniques use separate "
        "rules. These criteria identify useful review points, not favorable outcomes or probabilities."
    )
    if profile.get("time_known") is False:
        birth_time_note = (
            "The birth time was not supplied, so local noon is used as a date-only reference for planetary positions. "
            "The natal Moon can move noticeably during the day, so its displayed position is provisional; contacts to the "
            "natal Moon, angles and houses are omitted. House cusps and angles are unavailable, so house-based conclusions "
            "are not made. Exact dates for contacts to other fast-moving natal planets also use the noon reference and may shift."
        )
    else:
        precision = str(profile.get("birth_time_precision") or "").replace("_", " ").strip()
        uncertainty = profile.get("birth_time_uncertainty_minutes")
        precision_note = f" The recorded precision is {precision}." if precision else ""
        if uncertainty not in (None, ""):
            precision_note += f" The stated uncertainty is plus or minus {uncertainty} minutes."
        birth_time_note = (
            "The supplied birth time is used as a single chart reference; this report does not recalculate a range of possible times. "
            "House and angle readings depend on the accuracy of the supplied time and location. "
            "If the time is approximate, the Ascendant, Midheaven, house cusps and related contacts may shift; "
            "treat conclusions that rely on them with corresponding care." + precision_note
        )

    card_rows = [
        (
            ("WHAT THE CHART CHECKS", scan_note),
            ("HOW DATES ARE SHOWN", date_note),
        ),
        (
            ("HOW CONTACTS ARE PRIORITIZED", score_note),
            ("BIRTH-TIME LIMITS", birth_time_note),
        ),
    ]
    gap = 0.32 * cm
    card_width = (content_width - gap) / 2
    for row in card_rows:
        heights = [
            _understanding_card_height(body, card_width)
            for _, body in row
        ]
        row_height = max(heights)
        if y - row_height < 2.4 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "07", "Calculation and timing notes - continued",
            )
        for index, (title, body) in enumerate(row):
            x = margin + index * (card_width + gap)
            fill = BRAND_COLORS["pale_blue"] if (index + len(row)) % 2 == 0 else BRAND_COLORS["paper"]
            _draw_understanding_card(pdf, x, y, card_width, row_height, title, body, fill)
        y -= row_height + 0.28 * cm

    selection_note = (
        f"Section 02 selects up to {SECTION02_TOP_TRANSIT_LIMIT} significant, distinct natal contacts. It prefers no more than "
        f"{SECTION02_MAX_TRANSITS_PER_MONTH} from one month while eligible contacts from other months remain; if none remain, it can relax that preference to include other distinct eligible evidence. Section 04 prioritizes those contacts, then fills from other eligible events by natal relevance, annual significance, contact geometry, calculated duration when available, and contact strength. "
        f"It selects up to {SECTION04_MAX_TRANSIT_CONTACTS} transit contacts and no more than {SECTION04_MAX_TRANSITS_PER_MONTH} per month; it does not reserve calendar quarters. Eclipses, stations and other events follow separate rules. "
        "A duration factor is used only when a grouped active span is supplied; that span is approximate and does not establish uninterrupted influence. "
        f"{_section07_cross_section_date_note()}"
    )
    selection_height = _understanding_card_height(selection_note, content_width)
    if y - selection_height < 2.4 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = _draw_yearly_continuation_heading(
            pdf, width, height, margin, "07", "How forecast windows are selected",
        )
    _draw_understanding_card(
        pdf, margin, y, content_width, selection_height,
        "HOW FORECAST WINDOWS ARE SELECTED", selection_note, BRAND_COLORS["pale_blue"],
    )
    y -= selection_height + 0.28 * cm

    label_note = (
        "Each chapter pairs selected contacts with six life-area readings. A dated contact describes a calculated "
        "chart relationship; a natal-background note describes an enduring pattern, not a new event that month. "
        "Treat dates as review points, not promises."
    )
    label_height = _understanding_card_height(label_note, content_width)
    if y - label_height < 2.4 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = _draw_yearly_continuation_heading(
            pdf, width, height, margin, "07", "Reading the monthly chapters",
        )
    _draw_understanding_card(
        pdf, margin, y, content_width, label_height,
        "READING THE MONTHLY CHAPTERS", label_note, BRAND_COLORS["white"],
    )

    _continue_page(pdf, width, height, state, profile)
    y = _draw_yearly_continuation_heading(
        pdf, width, height, margin, "07", "Glossary, interpretation and sources",
    )
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(margin, y, "GLOSSARY AND READING KEY")
    y -= 0.25 * cm

    glossary_rows = [
        ["Natal chart", "The positions and chart structure calculated for the birth details supplied."],
        ["Transit", "A planet's position during the forecast year, compared with the natal chart."],
        ["Aspect and orb", "An aspect is the angle between chart points. The orb is how far it is from exact; the report's selected limit determines which contacts are included."],
        ["Aspect patterns", "A conjunction brings two chart points together. Trines and sextiles are conventionally read as more cooperative; squares, oppositions and quincunxes as calling for adjustment. These are symbolic themes, not guaranteed outcomes."],
        ["Applying / separating", "An applying contact is moving toward exactness; a separating contact has passed its exact point."],
        ["House system", "The method used to divide a chart into twelve houses; the selected system is named on the cover."],
        ["Eclipse", "A calculated alignment: a solar eclipse occurs at a New Moon, and a lunar eclipse at a Full Moon. Its date is a timing marker, not a prediction of an outcome."],
        ["Station", "The calculated date when a planet appears to turn between direct and retrograde motion; it is not a good/bad rating."],
    ]
    known_terms = {_canonical_glossary_term(row[0]) for row in glossary_rows}
    covered_glossary_terms = {
        _canonical_glossary_term(term) for term in (
            "natal chart", "transit", "aspect and orb", "aspect patterns",
            "orb", "applying / separating", "house system", "eclipse", "station",
            "aspect", "conjunction", "conjunct", "trine", "sextile",
            "square", "opposition", "quincunx", "inconjunct",
        )
    }
    for term, definition in (report.get("glossary") or {}).items():
        clean_term = _strip_markdown(str(term or "")).strip()
        clean_definition = _compact_month_summary(_strip_markdown(str(definition or "")), max_chars=170)
        term_key = _canonical_glossary_term(clean_term)
        if (
            clean_term and clean_definition
            and term_key not in known_terms
            and term_key not in covered_glossary_terms
        ):
            glossary_rows.append([clean_term, clean_definition])
            known_terms.add(term_key)
        if len(glossary_rows) >= 14:
            break
    table_widths = [3.6 * cm, content_width - 3.6 * cm]
    y = _draw_yearly_data_table(
        pdf, margin, y, table_widths, ["TERM", "PLAIN-LANGUAGE MEANING"],
        glossary_rows, font_size=7.7, leading=9.2,
    ) - 0.42 * cm

    index_note = (
        "Individual contact meanings are kept next to their dates in the monthly forecast. This replaces a separate "
        "event-by-event interpretation list, so readers can see each explanation with its calculated context."
    )
    note_height = _understanding_card_height(index_note, content_width)
    if y - note_height < 2.35 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = _draw_yearly_continuation_heading(
            pdf, width, height, margin, "07", "Interpretation and source notes - continued",
        )
    _draw_understanding_card(
        pdf, margin, y, content_width, note_height,
        "WHERE TO FIND AN INTERPRETATION", index_note, BRAND_COLORS["paper"],
    )
    y -= note_height + 0.35 * cm

    if complementary_method_note:
        complementary_height = _understanding_card_height(
            complementary_method_note, content_width,
        )
        if y - complementary_height < 2.35 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = _draw_yearly_continuation_heading(
                pdf, width, height, margin, "07", "Complementary timing methods - continued",
            )
        _draw_understanding_card(
            pdf, margin, y, content_width, complementary_height,
            "COMPLEMENTARY TIMING METHODS", complementary_method_note,
            BRAND_COLORS["pale_blue"],
        )
        y -= complementary_height + 0.35 * cm

    source_note = (
        "Chart positions and forecast contacts are based on the birth details, location, time zone, zodiac and house "
        "system shown in this report. Dates identify selected contact windows; scores compare contact strength within "
        "this report and are not probabilities, standard ratings or validated predictions. The references below cover "
        "astronomical data background, planetary positions, coordinate conventions and contact calculations. "
        "Interpretations are symbolic planning context, not promises of events or outcomes."
    )
    source_lines = _wrap_text_to_width(
        source_note, content_width - 0.52 * cm, 8.0, "Inter",
    )
    reference_links = (
        (
            "Astrodienst - Astronomical ephemeris overview (planetary data background)",
            "https://www.astro.com/swisseph/sweph_e.htm",
        ),
        (
            "Astrodienst - Calculation guide (positions, coordinates and contact methods)",
            "https://www.astro.com/swisseph-download/doc/swephprg.pdf",
        ),
    )
    reference_row_leading = 10.5
    source_height = (
        0.72 * cm + max(1, len(source_lines)) * 10.2 + 0.28 * cm
        + len(reference_links) * reference_row_leading
    )
    if y - source_height < 2.1 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = _draw_yearly_continuation_heading(
            pdf, width, height, margin, "07", "Calculation notes - continued",
        )
    _draw_understanding_card(
        pdf, margin, y, content_width, source_height,
        "CALCULATION BASIS", source_note, BRAND_COLORS["pale_blue"],
    )
    link_x = margin + 0.27 * cm
    link_y = y - 0.56 * cm - len(source_lines) * 10.2 - 11.0
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("Inter", 7.2)
    for label, url in reference_links:
        pdf.drawString(link_x, link_y, label)
        label_width = stringWidth(label, "Inter", 7.2)
        pdf.linkURL(
            url,
            (link_x, link_y - 2, link_x + label_width, link_y + 9),
            relative=0,
            thickness=0,
        )
        link_y -= reference_row_leading


def _canonical_glossary_term(term: str) -> str:
    words = re.findall(r"[a-z0-9]+", str(term or "").casefold())
    plural_aliases = {
        "aspects": "aspect",
        "transits": "transit",
        "orbs": "orb",
        "conjunctions": "conjunction",
        "conjuncts": "conjunct",
        "trines": "trine",
        "sextiles": "sextile",
        "squares": "square",
        "oppositions": "opposition",
        "quincunxes": "quincunx",
        "inconjunct": "quincunx",
        "inconjuncts": "quincunx",
        "eclipses": "eclipse",
        "stations": "station",
    }
    words = [plural_aliases.get(word, word) for word in words]
    if words in (["applying"], ["separating"], ["applying", "or", "separating"]):
        return "applying separating"
    return " ".join(words)


def _understanding_card_height(body: str, width: float) -> float:
    lines = _estimate_text_lines(body, width - 0.62 * cm, 8.0)
    return 0.72 * cm + max(1, lines) * 10.2 + 0.28 * cm


def _draw_understanding_card(
    pdf: canvas.Canvas,
    x: float,
    top: float,
    width: float,
    height: float,
    title: str,
    body: str,
    fill: tuple[float, float, float],
) -> None:
    bottom = top - height
    pdf.setFillColorRGB(*fill)
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(x, bottom, width, height, 4, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(x, bottom, 0.09 * cm, height, 2, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 6.8)
    pdf.drawString(x + 0.27 * cm, top - 0.30 * cm, title)
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    _draw_wrapped(
        pdf, body, x + 0.27 * cm, top - 0.56 * cm, width - 0.52 * cm,
        8.0, 10.2, font_name="Inter",
    )


def _planner_month_display(key: str) -> str:
    try:
        return datetime.strptime(str(key), "%Y-%m").strftime("%B %Y")
    except ValueError:
        return str(key or "Month")


def _format_turning_point_date(value: Any) -> str:
    if hasattr(value, "strftime"):
        return value.strftime("%b %d, %Y")
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%b %d, %Y")
    except (TypeError, ValueError):
        return str(value or "Date not available")


# --------------------------------------------------------------------------------------
# Usage primer page to minimize monthly repetition
# --------------------------------------------------------------------------------------

def _render_usage_primer(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    _start_numbered_page(pdf, width, height, state, profile, "How to Use This Forecast", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "How to Use This Forecast")
    y -= 1 * cm

    primer_text = (
        "Health, career, and relationship notes appear in every month. Read the overview first, "
        "then skim the Key Dates table and heatbar to spot active weeks. Action plans list "
        "dated tasks tied to specific transits; use them as calendar reminders."
    )
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    y = _draw_wrapped(pdf, primer_text, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 11, 16)
    y -= 0.8 * cm

    bullets = [
        "Career & Finance callouts highlight Midheaven/10th-house transits first.",
        "Relationships & Family emphasizes Venus, Moon, and 4th/7th-house activity.",
        "Health & Energy leans on Mars, Saturn, and Virgo/Pisces placements for wellness timing.",
    ]
    y = _draw_bullet_list(pdf, bullets, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Legend & Score Guide")
    y -= 0.6 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    legend = [
        ("High Score Day", "Score ≥ +0.60 — quick wins and launches."),
        ("Navigate With Care", "Score ≤ -0.40 — slow down, rest, review."),
        ("Aspect Grid", "Squares/Oppositions = friction · Trines/Sextiles = flow."),
        ("Rituals & Journal", "Micro-practices that anchor the month's lesson."),
    ]
    for label, desc in legend:
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(PAGE_LAYOUT["margin"], y, label)
        pdf.setFont("Helvetica", 10)
        pdf.drawString(PAGE_LAYOUT["margin"] + 4.2 * cm, y, desc)
        y -= 0.45 * cm

    y -= 0.2 * cm
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Score Ranges")
    y -= 0.5 * cm
    score_rows = [
        ("+0.80 to +1.00", "Peak momentum · say yes"),
        ("+0.40 to +0.79", "Supportive growth"),
        ("-0.10 to +0.39", "Neutral · focus on maintenance"),
        ("-0.40 to -0.69", "Sensitive · reduce load"),
        ("≤ -0.70", "Storm watch · rest, regroup"),
    ]
    col_widths = [3.5 * cm, width - 2 * PAGE_LAYOUT["margin"] - 3.5 * cm]
    _draw_table_row(pdf, ["Score", "Meaning"], PAGE_LAYOUT["margin"], y, col_widths, header=True)
    y -= 0.6 * cm
    for score, meaning in score_rows:
        _draw_table_row(pdf, [score, meaning], PAGE_LAYOUT["margin"], y, col_widths, header=False)
        y -= 0.5 * cm


def _render_natal_snapshot(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    meta: Dict[str, Any],
    state: RenderState,
) -> None:
    _start_numbered_page(pdf, width, height, state, profile, "Natal Snapshot", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Natal Snapshot & House Themes")
    y -= 1 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
    box_height = 3 * cm
    pdf.roundRect(PAGE_LAYOUT["margin"], y - box_height, width - 2 * PAGE_LAYOUT["margin"], box_height, 0.2 * cm, fill=True, stroke=False)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_dark"])
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(PAGE_LAYOUT["margin"] + 0.4 * cm, y - 0.6 * cm, "Natal Essentials")
    pdf.setFont("Helvetica", 10)
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    snapshot_lines = [
        f"Name: {profile['name']}",
        f"Sun sign: {profile.get('sun_sign', '–')}",
        f"Birth: {profile['birth_date']} · {profile['birth_time']} · {profile['birth_place']}",
        f"Time zone: {meta.get('timezone', {}).get('resolved', 'UTC')}",
    ]
    cursor = y - 1.2 * cm
    for line in snapshot_lines:
        pdf.drawString(PAGE_LAYOUT["margin"] + 0.4 * cm, cursor, line)
        cursor -= 0.45 * cm
    y -= box_height + 0.8 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "House Themes Map")
    y -= 0.6 * cm
    house_focus = _aggregate_house_focus(report.get("appendix_all_events") or [])
    if not house_focus:
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.setFont("Helvetica", 10)
        pdf.drawString(PAGE_LAYOUT["margin"], y, "House emphasis will populate once event data is available.")
        return

    col_widths = [1.8 * cm, 6 * cm, width - 2 * PAGE_LAYOUT["margin"] - 7.8 * cm]
    _draw_table_row(pdf, ["House", "Themes", "Activity"], PAGE_LAYOUT["margin"], y, col_widths, header=True)
    y -= 0.6 * cm
    for entry in house_focus[:8]:
        label = f"{entry['house']}"
        themes = entry["keywords"]
        activity = entry["intensity"]
        _draw_table_row(pdf, [label, themes, activity], PAGE_LAYOUT["margin"], y, col_widths, header=False)
        y -= 0.5 * cm


def _render_methodology_page(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    meta: Dict[str, Any],
    state: RenderState,
) -> None:
    _start_numbered_page(pdf, width, height, state, profile, "Methodology", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Methodology & Scoring")
    y -= 0.8 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    intro = (
        "This forecast compares the chart and timing periods with the birth details and chart settings shown in the report. "
        "The interpretations are symbolic planning context; they do not guarantee events or outcomes."
    )
    y = _draw_wrapped(pdf, intro, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 11, 16)
    y -= 0.4 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Scoring Signals")
    y -= 0.5 * cm
    scoring_opts = (meta.get("options") or {}).get("scoring") or {}
    score_lines = []
    for key, value in scoring_opts.items():
        label = key.replace("_", " ").title()
        score_lines.append(f"{label}: {value}")
    if not score_lines:
        score_lines = [
            "Angle bonus: +0.30 when a transit hits ASC/MC/DSC/IC.",
            "Applying bonus: +0.08 as planets move toward exactness.",
            "Separating penalty: -0.04 once the aspect releases.",
        ]
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    y = _draw_bullet_list(pdf, score_lines, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)

    total_events = len(report.get("appendix_all_events") or [])
    pdf.setFont("Helvetica", 10)
    pdf.drawString(PAGE_LAYOUT["margin"], y + 0.3 * cm, f"Events scored this year: {total_events}")
    y -= 0.4 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "What the numbers mean")
    y -= 0.5 * cm
    meaning = (
        "Scores cap near ±1.00. Values above +0.60 signal green lights and bonus support. "
        "Anything below -0.40 requests gentler pacing, with -0.80 or lower flagging storm-grade windows."
    )
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    _draw_wrapped(pdf, meaning, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
# --------------------------------------------------------------------------------------
# Eclipses & Lunations data cards
# --------------------------------------------------------------------------------------

def _render_eclipses(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    eclipses: List[Dict[str, Any]],
    profile: Dict[str, str],
    state: RenderState,
    eclipse_guidance: str = "",
) -> None:
    if not eclipses:
        return
    _start_numbered_page(pdf, width, height, state, profile, "Eclipses & Lunations", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Eclipses & Lunations")
    y -= 0.8 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    
    # Render full eclipse guidance narrative (LLM-generated with markdown)
    if eclipse_guidance:
        y = _parse_and_render_markdown(
            pdf, 
            eclipse_guidance, 
            PAGE_LAYOUT["margin"], 
            y, 
            width - 2 * PAGE_LAYOUT["margin"],
            base_font_size=10,
            line_height=14
        )
        y -= 1.0 * cm
    else:
        # Fallback primer if no LLM guidance
        primer = (
            "Eclipses accelerate endings and beginnings. Give yourself extra recovery time, "
            "anchor with grounding rituals, and watch what resurfaces in the life area noted on each card."
        )
        if str(profile.get("system") or "").casefold() == "western":
            primer = (
                "These eclipse and lunation dates are symbolic review points. Read each date with its "
                "calculated contact and reliable house context where available; they do not predict a specific event."
            )
        y = _draw_wrapped(pdf, primer, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
        y -= 0.4 * cm
        primer_bullets = [
            "Keep schedules light ±3 days around the event.",
            "Journal what surfaces — themes repeat every ~6 months.",
            "Act on clarity, not urgency; eclipses reveal the assignment, not the entire plan.",
        ]
        if str(profile.get("system") or "").casefold() == "western":
            primer_bullets = [
                "Check the listed contact and date before using a window in your plans.",
                "Review current responsibilities before changing commitments.",
                "Use verified information before making a lasting decision.",
            ]
        y = _draw_bullet_list(pdf, primer_bullets, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
        y -= 0.6 * cm

    for eclipse in eclipses:
        if y < 8 * cm:  # Increased threshold for cards with guidance
            _continue_page(pdf, width, height, state, profile)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Helvetica-Bold", 16)
            pdf.drawString(PAGE_LAYOUT["margin"], height - 2.5 * cm, "Eclipse Insights (cont.)")
            y = height - 3.5 * cm

        bullets = _build_eclipse_bullets(eclipse)
        y = _draw_eclipse_card(pdf, width, y, eclipse, bullets)  # Use returned y position


def _render_retrograde_summary(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    windows = _extract_retrograde_windows(report.get("appendix_all_events") or [])
    if not windows:
        return
    _start_numbered_page(pdf, width, height, state, profile, "Retrogrades & Stations", level=1)
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Retrogrades & Stations")
    y -= 0.8 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    intro = (
        "Retrograde periods stretch over several weeks. Use the start date as your cue to review, and the direct station as a "
        "natural relaunch moment."
    )
    y = _draw_wrapped(pdf, intro, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
    y -= 0.4 * cm

    for window in windows:
        if y < 4 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = height - 2.5 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Helvetica-Bold", 12)
        span = f"{window['start']} → {window['end'] or 'TBD'}"
        body_label = _reader_facing_point_labels(str(window.get("body") or "Planet"))
        pdf.drawString(PAGE_LAYOUT["margin"], y, f"{body_label} retrograde")
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.setFont("Helvetica", 10)
        pdf.drawString(PAGE_LAYOUT["margin"], y - 0.5 * cm, f"Window: {span}")
        y -= 0.9 * cm
        for station in window.get("stations", []):
            pdf.drawString(
                PAGE_LAYOUT["margin"] + 0.4 * cm,
                y,
                f"• {station['date']}: {station['label']}",
            )
            y -= 0.45 * cm
        if window.get("notes"):
            summary = window["notes"]
            y = _draw_wrapped(
                pdf,
                summary,
                PAGE_LAYOUT["margin"],
                y,
                width - 2 * PAGE_LAYOUT["margin"],
                10,
                14,
            )
        y -= 0.2 * cm


# --------------------------------------------------------------------------------------
# Monthly sections
# --------------------------------------------------------------------------------------

def _render_monthly_section(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    month: Dict[str, Any],
    profile: Dict[str, str],
    validator: ContentValidator,
    state: RenderState,
) -> None:
    month_label = str(month.get("month") or "Month")
    display_month = _display_month_label(month_label)
    section_title = "05 - Your Month-by-Month Forecast"
    _start_numbered_page(
        pdf, width, height, state, profile, section_title,
        include_in_toc=False,
    )
    state.current_month_label = display_month
    if not state.monthly_section_registered:
        state.register_section(section_title, 1, pdf if not state.collecting else None)
        state.monthly_section_registered = True
    state.register_section(display_month, 2, pdf if not state.collecting else None)

    y = height - 2.35 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 8)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "05  /  YOUR MONTH-BY-MONTH FORECAST")
    y -= 0.86 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 21)
    pdf.drawString(PAGE_LAYOUT["margin"], y, display_month)
    y -= 0.86 * cm

    story = month.get("reader_story")
    if str(profile.get("system") or "").casefold() == "western" and isinstance(story, dict):
        events = _gather_month_events(month)
        validator.ensure_month_has_events(events, display_month)
        _render_western_month_story(
            pdf, width, height, y, month, story, display_month,
            profile, validator, state, section_title, events,
        )
        state.current_month_label = ""
        return

    events = _gather_month_events(month)
    validator.ensure_month_has_events(events, display_month)
    themes = month.get("key_themes") or _derive_month_themes(month)
    themes_text = "  |  ".join(_strip_markdown(str(theme)) for theme in themes[:4] if theme)
    if themes_text:
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 8.5)
        y = _draw_month_wrapped(
            pdf, f"MONTH THEMES:  {themes_text}", PAGE_LAYOUT["margin"], y,
            width - 2 * PAGE_LAYOUT["margin"], "Inter", 8.5, 11,
        )
        y -= 0.18 * cm

    overview_text = validator.clean_text(month.get("overview", ""), month_label=display_month)
    if not overview_text:
        overview_text = "Use the calculated contacts below as planning context. Keep decisions grounded in current circumstances and verified information."
    y = _render_month_text_card(
        pdf, width, height, y, "MONTH OVERVIEW", overview_text,
        profile, state, fill=BRAND_COLORS["pale_blue"], min_body_lines=2,
    )
    state.record_paragraph_events(section_title, overview_text, events[:3])

    major_shift = validator.clean_text(month.get("key_insight", ""), month_label=display_month)
    if major_shift and not _key_insight_repeats_contact(major_shift, events):
        y = _render_month_text_card(
            pdf, width, height, y, "MAJOR SHIFT", major_shift,
            profile, state, fill=BRAND_COLORS["paper"], min_body_lines=1,
        )
        state.record_paragraph_events(section_title, major_shift, events[:2])

    y = _render_month_transit_dates(
        pdf, width, height, y, events, display_month, profile, state,
        limit=3,
    )

    life_areas = [
        ("Career & Finance", "career_and_finance"),
        ("Love & Romance", "love_and_romance"),
        ("Home & Family", "home_and_family"),
        ("Health & Routines", "health_and_routines"),
        ("Growth & Learning", "growth_and_learning"),
        ("Inner Work", "inner_work"),
    ]
    area_content = [
        (title, validator.clean_text(month.get(field, ""), month_label=display_month))
        for title, field in life_areas
    ]
    if str(profile.get("system") or "").casefold() == "western":
        y = _render_month_life_area_cards(
            pdf, width, height, y, area_content[:2], profile, state, section_title, events,
            heading="SIX LIFE AREAS: FIRST TWO",
        )

        # Each Western month is intentionally split across two pages: the first
        # introduces the month, three dated contacts and the first pair of life
        # areas; the second carries the remaining contacts, areas and planning tools.
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.0 * cm
        y = _render_month_transit_dates(
            pdf, width, height, y, events, display_month, profile, state,
            start_index=3, limit=2, heading="OTHER SIGNIFICANT DATES", show_legend=False,
        )
        y = _render_month_life_area_cards(
            pdf, width, height, y, area_content[2:], profile, state, section_title, events,
            heading="THE OTHER FOUR LIFE AREAS", show_note=False,
        )
        y = _render_heatbar(pdf, width, height, y, events, display_month, profile, state)
    else:
        y = _render_heatbar(pdf, width, height, y, events, display_month, profile, state)
        y = _render_month_life_area_cards(
            pdf, width, height, y, area_content, profile, state, section_title, events,
        )

    actions = _monthly_display_actions(
        validator.sanitize_actions(month.get("planner_actions", []), month_label=display_month),
        display_month,
    )
    y = _render_action_plan(
        pdf, width, y, actions, events, height=height, profile=profile, state=state,
    )
    reflection = validator.clean_text(
        month.get("reflection_prompt") or month.get("rituals_and_journal") or "",
        month_label=display_month,
    )
    _render_month_reflection(pdf, width, height, y, reflection, display_month, profile, state)
    state.current_month_label = ""


def _strip_monthly_chart_link_sentences(text: str) -> str:
    """Drop redundant calculated-link sentences from monthly overview copy.

    The renderer already presents those contacts in structured activation
    cards. Some LLM overviews add ``A separate chart link: ...`` and then a
    dependent sentence beginning ``For <area>, the <aspect/contact> ...``. Retaining
    only that interpretation leaves an unanchored ``the trine`` sentence.
    Consume the lead-in, fact sentence, and dependent interpretation together.
    """
    aspect_or_contact = r"(?:conjunction|opposition|square|trine|sextile|quincunx|contact|transit)"
    cleaned = re.sub(
        rf"(?is)(?:\bA\s+separate\s+)?\bchart\s+link\s*:\s*.*?(?:[.!?](?=\s|$)|$)"
        rf"\s*(?:For\s+[^,]{{2,70}},\s+(?:the\s+)?{aspect_or_contact}\b.*?(?:[.!?](?=\s|$)|$))?",
        " ",
        str(text or ""),
    )
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _render_western_month_story(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    month: Dict[str, Any],
    story: Dict[str, Any],
    display_month: str,
    profile: Dict[str, str],
    validator: ContentValidator,
    state: RenderState,
    section_title: str,
    events: List[Dict[str, Any]],
) -> None:
    """Render selected monthly evidence and only the life areas it supports."""
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    spacing = YEARLY_PDF_DESIGN["spacing"]
    bottom_limit = spacing["monthly_story_bottom_limit_pt"]
    last_story_item: str | None = None
    last_heading = ""

    def reader_copy(value: Any) -> str:
        """Clean legacy generator labels while retaining reader-facing prose."""
        text = validator.clean_text(str(value or ""), month_label=display_month)
        text = strip_internal_generator_language(text)
        text = strip_internal_ids(text)
        text = text.replace(chr(0x00c2) + chr(0x00b0), chr(0x00b0)).replace(chr(0x2014), ",").replace(chr(0x2013), "-")
        # Evidence dates and contacts are rendered from structured fields;
        # remove prompt-era labels that sometimes leaked into generated copy.
        text = _strip_monthly_chart_link_sentences(text)
        text = re.sub(
            r"(?i)\b(?:this|the)\s+(?:area|contact|theme)\s+was\s*[.!?]", " ", text,
        )
        text = re.sub(r"([.!?])[,;:]+", r"\1", text)
        text = re.sub(r"[,;:]{2,}", ",", text)
        text = re.sub(r"\s+([,.;:!?])", r"\1", text)
        # A few generated fields bypass the earlier model-level QA pass.
        # Repair only missing spaces after punctuation at the final Section 05
        # render boundary, so malformed joins cannot reach the PDF.
        text = re.sub(r"([,;:])(?=[A-Za-z])", r"\1 ", text)
        return re.sub(r"\s{2,}", " ", text).strip()

    def heading(label: str, cursor: float) -> float:
        nonlocal last_story_item, last_heading
        if last_story_item == "card":
            cursor -= spacing["monthly_story_section_gap_pt"]
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 8.3)
        pdf.drawString(margin, cursor, label.upper())
        last_story_item = "heading"
        last_heading = label
        return cursor - spacing["monthly_story_heading_to_content_pt"]

    def card(
        cursor: float,
        title: str,
        text: str,
        *,
        meta: str = "",
        fill: Tuple[float, float, float] | None = None,
        font_size: float = 8.5,
    ) -> float:
        nonlocal last_story_item
        clean_title = reader_copy(_strip_markdown(title))
        clean_text = reader_copy(_strip_markdown(text))
        clean_meta = reader_copy(_strip_markdown(meta))
        inner_width = content_width - 0.72 * cm
        title_lines = _wrap_month_text(clean_title, inner_width, "Inter-Bold", 8)
        meta_lines = _wrap_month_text(clean_meta, inner_width, "Inter", 7.2) if clean_meta else []
        body_lines = _wrap_month_text(clean_text, inner_width, "Inter", font_size) if clean_text else []
        card_height = (
            0.28 * cm + len(title_lines) * 9.5
            + len(meta_lines) * 8.5 + len(body_lines) * 10.5 + 0.24 * cm
        )
        if last_story_item == "card":
            cursor -= spacing["monthly_story_card_gap_pt"]
        if cursor - card_height < bottom_limit:
            # Keep every selected reading and action in the PDF. The previous
            # renderer silently skipped cards at the bottom of a crowded page,
            # leaving a large blank area above the footer.
            _continue_page(pdf, width, height, state, profile)
            cursor = height - 2.45 * cm
            last_story_item = None
            if last_heading:
                pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                pdf.setFont("Inter-Bold", 8.3)
                pdf.drawString(margin, cursor, f"{last_heading.upper()} (CONTINUED)")
                cursor -= spacing["monthly_story_heading_to_content_pt"]
            if cursor - card_height < bottom_limit:
                logger.warning(
                    "yearly_month_story_card_too_tall",
                    extra={"month": display_month, "card_title": title},
                )
                return cursor
        bottom = cursor - card_height
        pdf.setFillColorRGB(*(fill or BRAND_COLORS["paper"]))
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, card_height, 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.09 * cm, card_height, 2, fill=1, stroke=0)
        text_x = margin + 0.30 * cm
        text_y = cursor - 0.30 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 8)
        for line in title_lines:
            pdf.drawString(text_x, text_y, line)
            text_y -= 9.5
        if meta_lines:
            pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
            pdf.setFont("Inter", 7.2)
            for line in meta_lines:
                pdf.drawString(text_x, text_y, line)
                text_y -= 8.5
        if body_lines:
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            pdf.setFont("Inter", font_size)
            for line in body_lines:
                pdf.drawString(text_x, text_y, line)
                text_y -= 10.5
        state.record_paragraph_events(section_title, clean_text, events[:3])
        last_story_item = "card"
        return bottom

    def evidence_title(reference: Dict[str, Any]) -> str:
        event_type = str(reference.get("event_type") or "").casefold()
        transit = str(reference.get("transit_body") or "Transit")
        aspect = str(reference.get("aspect") or "contact")
        natal = str(reference.get("natal_body") or "").strip()
        method_label = str(reference.get("method_label") or "").strip()
        if "eclipse" in event_type and not natal:
            return "Contextual eclipse"
        if str(reference.get("natal_point_type") or "").casefold() == "midpoint":
            midpoint = str(reference.get("midpoint_of") or natal).strip()
            axis = " axis" if reference.get("midpoint_axis") else ""
            contact = f"{transit} {aspect} to the {midpoint} midpoint{axis}".strip()
        else:
            contact = " ".join(part for part in (transit, aspect, f"natal {natal}" if natal else "") if part)
        if method_label == "Solar-return chart":
            return f"Solar-return chart: {contact}"
        return f"{method_label} {contact}".strip() if method_label else contact

    def evidence_dates(reference: Dict[str, Any]) -> str:
        contact_date = reference.get("date")
        contact_label = _format_month_event_date(contact_date) if contact_date else ""
        if not contact_label:
            return ""
        window_start = _format_month_event_date(reference.get("window_start_date"))
        window_end = _format_month_event_date(reference.get("window_end_date"))
        active_window = (
            f" Active window: {window_start} to {window_end}."
            if window_start and window_end and window_start != window_end else ""
        )
        orb = reference.get("orb_degrees")
        try:
            orb_value = float(orb) if orb is not None else None
        except (TypeError, ValueError, OverflowError):
            orb_value = None
        exact_passes = list(dict.fromkeys(
            _format_month_event_date(value)
            for value in reference.get("exact_pass_dates") or [] if value
        ))
        quality = str(reference.get("timing_quality") or "unverified").casefold()
        verified_exact = quality != "chart_snapshot" and (
            quality == "verified_exact"
            or reference.get("exact_contact_verified") is True
            or bool(exact_passes)
        )
        if verified_exact:
            if not exact_passes:
                exact_passes = [contact_label]
            return (
                "Verified exact pass" + ("es: " if len(exact_passes) > 1 else ": ")
                + ", ".join(exact_passes) + "." + active_window
            )

        if quality == "chart_snapshot":
            return f"Chart snapshot date: {contact_label}, not a transit pass."
        if quality == "closest_daily_approach":
            lead = f"Closest daily approach: {contact_label}"
        elif quality == "sampled_within_orb":
            lead = f"Sampled observation: {contact_label}"
        else:
            lead = f"Recorded observation: {contact_label}"
        if orb_value is not None:
            lead += f" (orb {orb_value:.2f} deg)"
        if quality in {"closest_daily_approach", "sampled_within_orb", "unverified"}:
            lead += "; exact contact date not verified"
        return lead + "." + active_window

    def action_evidence_label(references: List[Dict[str, Any]]) -> str:
        """Format action provenance from typed event fields, never raw prompt text."""
        labels = []
        for reference in references:
            if not isinstance(reference, dict):
                continue
            contact_date = reference.get("date")
            exact_passes = [
                _format_month_event_date(value)
                for value in reference.get("exact_pass_dates") or [] if value
            ]
            date_label = _format_month_event_date(contact_date) if contact_date else ""
            quality = str(reference.get("timing_quality") or "unverified").casefold()
            window_start = _format_month_event_date(reference.get("window_start_date"))
            window_end = _format_month_event_date(reference.get("window_end_date"))
            verified_exact = quality != "chart_snapshot" and (
                quality == "verified_exact"
                or reference.get("exact_contact_verified") is True
                or bool(exact_passes)
            )
            if verified_exact:
                exact_dates = list(dict.fromkeys(exact_passes)) or ([date_label] if date_label else [])
                date_label = "Exact " + ", ".join(exact_dates) if exact_dates else "Exact contact"
            elif quality == "chart_snapshot":
                date_label = f"Chart date {date_label}" if date_label else "Chart date"
            elif quality == "closest_daily_approach":
                date_label = f"Closest approach {date_label}" if date_label else "Closest approach"
            elif quality == "sampled_within_orb":
                date_label = f"Sampled {date_label}" if date_label else "Sampled timing"
            elif quality == "unverified":
                date_label = f"Recorded {date_label}" if date_label else "Recorded timing"
            if window_start and window_end and window_start != window_end:
                date_label += f"; active {window_start} to {window_end}"
            title = evidence_title(reference).strip().rstrip(".,;:")
            title = re.sub(r"\s*\(\s*\)", "", title).strip()
            if not title:
                continue
            labels.append(f"{date_label}: {title}" if date_label else title)
        return "; ".join(dict.fromkeys(labels)) if labels else ""

    headline = reader_copy(story.get("headline") or "")
    if headline:
        y = heading("Monthly focus", y)
        headline_lines = _wrap_month_text(headline, content_width, "LibreBaskerville-Bold", 13)
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("LibreBaskerville-Bold", 13)
        for line in headline_lines:
            pdf.drawString(margin, y, line)
            y -= 16
        y -= 0.12 * cm

    overview = reader_copy(month.get("overview") or "")
    if overview:
        y = heading("Monthly overview", y)
        y = card(y, "What makes this month distinct", overview, fill=BRAND_COLORS["pale_blue"])

    primary = story.get("primary_activations") or []
    if primary[:2]:
        y = heading("Primary chart activations", y)
        for activation in primary[:2]:
            reference = activation.get("evidence") or {}
            reading = reader_copy(activation.get("interpretation") or reference.get("interpretation") or "")
            if reading:
                y = card(y, evidence_title(reference), reading, meta=evidence_dates(reference))

    areas = story.get("life_areas") or []
    first_area_count = min(3, len(areas))
    if first_area_count:
        y = heading("Life areas in focus", y)
        for area in areas[:first_area_count]:
            title = str(area.get("area") or "").replace("_", " ").title()
            area_text = reader_copy(area.get("interpretation") or "")
            action = reader_copy(area.get("practical_action") or "")
            body = _yearly_month_area_card_body(area_text, action)
            y = card(
                y, title, body, meta=str(area.get("priority") or "").title(),
                fill=BRAND_COLORS["paper"], font_size=7.8,
            )

    # Every Western month retains the agreed two-page chapter layout. The
    # continuation carries the remaining contact readings and the other three
    # life areas; areas without a selected transit are explicitly marked as
    # general reflections by their priority label.
    _continue_page(pdf, width, height, state, profile)
    page_top = height - 2.15 * cm
    last_story_item = None
    last_heading = ""
    other_activations = [*primary[2:], *(story.get("secondary_dates") or [])]

    page_items: List[Dict[str, Any]] = []

    def add_story_group(label: str, cards: List[Dict[str, Any]]) -> None:
        if cards:
            page_items.append({"kind": "heading", "label": label})
            page_items.extend(cards)

    def make_story_card(
        title: str,
        text: str,
        *,
        meta: str = "",
        fill: Tuple[float, float, float] | None = None,
        font_size: float = 8.5,
    ) -> Dict[str, Any]:
        clean_title = reader_copy(_strip_markdown(title))
        clean_text = reader_copy(_strip_markdown(text))
        clean_meta = reader_copy(_strip_markdown(meta))
        inner_width = content_width - 0.72 * cm
        title_lines = _wrap_month_text(clean_title, inner_width, "Inter-Bold", 8)
        meta_lines = _wrap_month_text(clean_meta, inner_width, "Inter", 7.2) if clean_meta else []
        body_lines = _wrap_month_text(clean_text, inner_width, "Inter", font_size) if clean_text else []
        card_height = (
            0.28 * cm + len(title_lines) * 9.5
            + len(meta_lines) * 8.5 + len(body_lines) * 10.5 + 0.24 * cm
        )
        return {
            "kind": "card",
            "title": clean_title,
            "text": clean_text,
            "meta": clean_meta,
            "fill": fill or BRAND_COLORS["paper"],
            "font_size": font_size,
            "title_lines": title_lines,
            "meta_lines": meta_lines,
            "body_lines": body_lines,
            "height": card_height,
        }

    activation_cards = []
    for activation in other_activations[:3]:
        reference = activation.get("evidence") or {}
        reading = reader_copy(activation.get("interpretation") or reference.get("interpretation") or "")
        if reading:
            activation_cards.append(make_story_card(
                evidence_title(reference), reading, meta=evidence_dates(reference),
                fill=BRAND_COLORS["paper"], font_size=8,
            ))
    add_story_group("Other dates and chart connections", activation_cards)

    remaining_areas = areas[first_area_count:]
    area_cards = []
    for area in remaining_areas[:3]:
        title = str(area.get("area") or "").replace("_", " ").title()
        area_text = reader_copy(area.get("interpretation") or "")
        action = reader_copy(area.get("practical_action") or "")
        body = _yearly_month_area_card_body(area_text, action)
        area_cards.append(make_story_card(
            title, body, meta=str(area.get("priority") or "").title(),
            font_size=7.8,
        ))
    add_story_group("Other life areas", area_cards)

    action_rows = story.get("practical_actions") or []
    if not action_rows:
        action_rows = [{"text": action, "evidence": []} for action in (month.get("planner_actions") or [])]
    action_rows = action_rows[:3]
    action_cards = []
    for index, action_row in enumerate(action_rows, start=1):
        action = reader_copy(action_row.get("text") or "")
        if not action:
            continue
        refs = action_row.get("evidence") or []
        # The adjacent provenance line already names the event and its date.
        # In deterministic fallback copy, keep only the concrete action here
        # to avoid repeating the same contact in both lines of the card.
        if refs and re.search(r"\bas a prompt to\b", action, re.IGNORECASE):
            action = re.split(r"\bas a prompt to\b", action, maxsplit=1, flags=re.IGNORECASE)[-1]
            action = action.strip().rstrip(" .")
            if action:
                action = action[:1].upper() + action[1:] + "."
        basis = action_evidence_label(refs)
        action_cards.append(make_story_card(
            f"{index:02d}  Next step", action,
                meta=basis,
                fill=BRAND_COLORS["pale_blue"] if index == 1 else BRAND_COLORS["paper"],
        ))
    add_story_group("Practical actions", action_cards)

    reflection = reader_copy(month.get("reflection_prompt") or "")
    if reflection:
        page_items.append(make_story_card(
            "Reflection", reflection, fill=BRAND_COLORS["crimson_light"], font_size=7.8,
        ))

    if not primary and not other_activations and not areas:
        page_items.append(make_story_card(
            "A note on this month's timing",
            "No close transit-to-natal contact was selected for this month. That limits chart-specific timing; it does not imply that the month will be inactive.",
            fill=BRAND_COLORS["pale_blue"],
        ))

    def measure_story_items(items: List[Dict[str, Any]], gaps: Dict[str, float]) -> float:
        total = sum(item["height"] for item in items if item["kind"] == "card")
        for index, item in enumerate(items[:-1]):
            following = items[index + 1]
            if item["kind"] == "heading":
                total += gaps["heading"]
            elif following["kind"] == "heading":
                total += gaps["section"]
            else:
                total += gaps["card"]
        return total

    # Optional synthesis follows the required actions and reflection. It is
    # omitted when space is tight so every month keeps its reflection card.
    opportunity = reader_copy(story.get("opportunity") or "")
    area_for_care = reader_copy(story.get("area_for_care") or "")
    if opportunity or area_for_care:
        optional_items = [{"kind": "heading", "label": "How to work with this month"}]
        if opportunity:
            optional_items.append(make_story_card(
                "Opportunity", opportunity, fill=BRAND_COLORS["pale_blue"], font_size=7.8,
            ))
        if area_for_care:
            optional_items.append(make_story_card("Area for care", area_for_care, font_size=7.8))
        minimum_gaps = {
            "card": spacing["monthly_story_compact_card_gap_pt"],
            "section": spacing["monthly_story_compact_section_gap_pt"],
            "heading": spacing["monthly_story_compact_heading_to_content_pt"],
        }
        available = page_top - bottom_limit

        if available - measure_story_items(page_items + optional_items, minimum_gaps) >= 4.0 * cm:
            page_items.extend(optional_items)

    desired_gaps = {
        "card": spacing["monthly_story_card_gap_pt"],
        "section": spacing["monthly_story_section_gap_pt"],
        "heading": spacing["monthly_story_heading_to_content_pt"],
    }
    compact_gaps = {
        "card": spacing["monthly_story_compact_card_gap_pt"],
        "section": spacing["monthly_story_compact_section_gap_pt"],
        "heading": spacing["monthly_story_compact_heading_to_content_pt"],
    }
    available = page_top - bottom_limit
    minimum_height = measure_story_items(page_items, compact_gaps)
    desired_height = measure_story_items(page_items, desired_gaps)
    if desired_height > available:
        if minimum_height < desired_height:
            fit_ratio = max(0.0, min(1.0, (available - minimum_height) / (desired_height - minimum_height)))
            desired_gaps = {
                name: compact_gaps[name] + (desired_gaps[name] - compact_gaps[name]) * fit_ratio
                for name in desired_gaps
            }
        else:
            desired_gaps = compact_gaps
    else:
        # Use a modest portion of otherwise empty page space to maintain a
        # balanced bottom margin. The expansion is shared across every gap,
        # so headings and cards keep the same rhythm.
        gap_count = max(1, len(page_items) - 1)
        free_space = available - desired_height
        extra_per_gap = min(
            spacing["monthly_story_max_extra_gap_pt"],
            max(0.0, free_space - spacing["monthly_story_target_bottom_space_pt"]) / gap_count,
        )
        desired_gaps = {name: value + extra_per_gap for name, value in desired_gaps.items()}

    def draw_story_card(item: Dict[str, Any], cursor: float) -> float:
        bottom = cursor - item["height"]
        pdf.setFillColorRGB(*item["fill"])
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, item["height"], 4, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.09 * cm, item["height"], 2, fill=1, stroke=0)
        text_x = margin + 0.30 * cm
        text_y = cursor - 0.30 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 8)
        for line in item["title_lines"]:
            pdf.drawString(text_x, text_y, line)
            text_y -= 9.5
        if item["meta_lines"]:
            pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
            pdf.setFont("Inter", 7.2)
            for line in item["meta_lines"]:
                pdf.drawString(text_x, text_y, line)
                text_y -= 8.5
        if item["body_lines"]:
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            pdf.setFont("Inter", item["font_size"])
            for line in item["body_lines"]:
                pdf.drawString(text_x, text_y, line)
                text_y -= 10.5
        state.record_paragraph_events(section_title, item["text"], events[:3])
        return bottom

    cursor = page_top
    for index, item in enumerate(page_items):
        next_item = page_items[index + 1] if index + 1 < len(page_items) else None
        if item["kind"] == "heading":
            needed = desired_gaps["heading"]
            if next_item and next_item["kind"] == "card":
                needed += next_item["height"]
            if cursor - needed < bottom_limit and cursor < page_top:
                _continue_page(pdf, width, height, state, profile)
                cursor = height - 2.45 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 8.3)
            pdf.drawString(margin, cursor, item["label"].upper())
        else:
            if cursor - item["height"] < bottom_limit:
                _continue_page(pdf, width, height, state, profile)
                cursor = height - 2.45 * cm
                prior_heading = next(
                    (
                        previous["label"] for previous in reversed(page_items[:index])
                        if previous["kind"] == "heading"
                    ),
                    "",
                )
                if prior_heading:
                    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                    pdf.setFont("Inter-Bold", 8.3)
                    pdf.drawString(margin, cursor, f"{prior_heading.upper()} (CONTINUED)")
                    cursor -= desired_gaps["heading"]
            cursor = draw_story_card(item, cursor)

        if next_item:
            if item["kind"] == "heading":
                cursor -= desired_gaps["heading"]
            elif next_item["kind"] == "heading":
                cursor -= desired_gaps["section"]
            else:
                cursor -= desired_gaps["card"]


# --------------------------------------------------------------------------------------
# Shared monthly forecast template
# --------------------------------------------------------------------------------------

def _display_month_label(value: str) -> str:
    """Convert supported month keys into a readable month and year."""
    raw = str(value or "Month").strip()
    for pattern in ("%Y-%m", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(raw[:10], pattern)
            return parsed.strftime("%B %Y")
        except ValueError:
            pass
    for pattern in ("%B %Y", "%b %Y"):
        try:
            return datetime.strptime(raw, pattern).strftime("%B %Y")
        except ValueError:
            pass
    return raw


def _wrap_month_text(
    text: str,
    width: float,
    font_name: str,
    font_size: float,
) -> List[str]:
    """Wrap monthly copy against the embedded font's actual measured width."""
    if width <= 0:
        return [str(text or "")]
    paragraphs = str(text or "").splitlines() or [""]
    wrapped: List[str] = []

    def split_long_word(word: str) -> List[str]:
        chunks: List[str] = []
        current = ""
        for character in word:
            candidate = current + character
            if current and stringWidth(candidate, font_name, font_size) > width:
                chunks.append(
                    current + "-"
                    if stringWidth(current + "-", font_name, font_size) <= width
                    else current
                )
                current = character
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks or [word]

    for paragraph in paragraphs:
        words = paragraph.split()
        if not words:
            wrapped.append("")
            continue
        current = ""
        for word in words:
            if stringWidth(word, font_name, font_size) > width:
                if current:
                    wrapped.append(current)
                    current = ""
                pieces = split_long_word(word)
                wrapped.extend(pieces[:-1])
                current = pieces[-1]
                continue
            candidate = f"{current} {word}" if current else word
            if current and stringWidth(candidate, font_name, font_size) > width:
                wrapped.append(current)
                current = word
            else:
                current = candidate
        if current:
            wrapped.append(current)
    return wrapped or [""]


def _select_monthly_event_cards(
    events: List[Dict[str, Any]], limit: int = 5
) -> List[Dict[str, Any]]:
    """Select strong, distinct contacts and return them in calendar order."""
    return select_monthly_event_cards(events, limit=limit)


def _draw_month_wrapped(
    pdf: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    width: float,
    font_name: str,
    font_size: float,
    leading: float,
) -> float:
    pdf.setFont(font_name, font_size)
    for line in _wrap_month_text(text, width, font_name, font_size):
        pdf.drawString(x, y, line)
        y -= leading
    return y


def _render_month_text_card(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    title: str,
    text: str,
    profile: Dict[str, str],
    state: RenderState,
    *,
    fill: Tuple[float, float, float],
    min_body_lines: int = 1,
) -> float:
    clean_text = _strip_markdown(text or "")
    content_width = width - 2 * PAGE_LAYOUT["margin"]
    inner_width = content_width - 0.72 * cm
    wrapped = _wrap_month_text(clean_text, inner_width, "Inter", 9)
    line_count = max(min_body_lines, len(wrapped))
    card_height = 0.42 * cm + 0.48 * cm + line_count * 12 + 0.28 * cm
    if y - card_height < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm

    pdf.setFillColorRGB(*fill)
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - card_height, content_width, card_height, 4, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - card_height, 0.10 * cm, card_height, 2, fill=1, stroke=0)
    text_x = PAGE_LAYOUT["margin"] + 0.32 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 7.2)
    pdf.drawString(text_x, y - 0.34 * cm, title)
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    cursor = y - 0.64 * cm
    for line in wrapped:
        pdf.setFont("Inter", 9)
        pdf.drawString(text_x, cursor, line)
        cursor -= 12
    return y - card_height - 0.42 * cm


def _event_tone(aspect: Any) -> str:
    normalized = re.sub(r"[^a-z]", "", str(aspect or "").casefold())
    if normalized in {"trine", "sextile"}:
        return "Supportive geometry"
    if normalized in {"square", "opposition", "quincunx"}:
        return "Demanding geometry"
    if normalized in {"conjunction"}:
        return "Combined influence"
    return "Active contact"


def _month_event_label(event: Dict[str, Any], *, system: str = "") -> str:
    """Format a monthly contact title in reader-facing language."""
    transit_body = str(event.get("transit_body") or "Transit").strip()
    aspect = str(event.get("aspect") or "contact").strip()
    natal_body = str(event.get("natal_body") or "").strip()
    normalized_aspect = re.sub(r"[^a-z]", "", aspect.casefold())
    source_text = " ".join(
        str(event.get(key) or "")
        for key in ("title", "kind", "raw_note", "user_friendly_summary", "summary")
    ).casefold()
    is_eclipse = (
        str(system or "").casefold() == "western"
        and ("eclipse" in normalized_aspect or "eclipse" in source_text)
    )
    if is_eclipse:
        if "solar" in source_text or transit_body.casefold() == "sun":
            label = "Solar eclipse"
        elif "lunar" in source_text or transit_body.casefold() == "moon":
            label = "Lunar eclipse"
        else:
            label = "Eclipse"
        has_natal_contact = (
            normalized_aspect in {"conjunction", "opposition", "square", "trine", "sextile", "quincunx"}
            and natal_body.casefold() not in {"", "none", "null", "—", "-"}
        )
        if has_natal_contact:
            return f"{label}: {transit_body} {aspect} natal {natal_body}"
        return f"{label} (contextual)"
    if normalized_aspect in {"eclipse", "solareclipse", "lunareclipse"}:
        if "solar" in source_text or transit_body.casefold() == "sun":
            return "Solar eclipse"
        if "lunar" in source_text or transit_body.casefold() == "moon":
            return "Lunar eclipse"
        return "Eclipse"
    return " ".join(filter(None, (transit_body, aspect, natal_body)))


def _key_insight_repeats_contact(text: str, events: List[Dict[str, Any]]) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()
    if not normalized:
        return False
    for event in events:
        transit = str(event.get("transit_body") or "").casefold()
        natal = str(event.get("natal_body") or "").casefold()
        aspect = str(event.get("aspect") or "").casefold()
        contact = " ".join(part for part in (transit, aspect, "natal" if natal else "", natal) if part)
        normalized_contact = re.sub(r"[^a-z0-9]+", " ", contact).strip()
        if normalized_contact and normalized == normalized_contact:
            return True
        for summary in (event.get("user_friendly_summary"), event.get("raw_note")):
            normalized_summary = re.sub(r"[^a-z0-9]+", " ", str(summary or "").casefold()).strip()
            if normalized_summary and normalized == normalized_summary:
                return True
    return False


def _contact_strength_label(score: Any, system: str = "") -> str:
    value = abs(_safe_event_score({"score": score}))
    if str(system or "").casefold() == "western" or (not system and value <= 1):
        return f"Score {value:.2f}/1.00"
    # Legacy Vedic yearly contacts use a 0-10 score, so map that range to the
    # five-step display without the previous non-monotonic scale conversion.
    strength = int(math.floor(value / 2 + 0.5))
    return f"Intensity {min(5, max(0, strength))}/5"


def _month_event_score_caption(event: Dict[str, Any], system: str = "") -> str:
    if is_contextual_calendar_event(event):
        return "Calendar context"
    return _contact_strength_label(event.get("score"), system)


def _render_month_transit_dates(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    events: List[Dict[str, Any]],
    month_label: str,
    profile: Dict[str, str],
    state: RenderState,
    *,
    start_index: int = 0,
    limit: int = 5,
    heading: str = "KEY TRANSITS AND SIGNIFICANT DATES",
    show_legend: bool = True,
) -> float:
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    all_selected = _select_monthly_event_cards(events, limit=5)
    selected = all_selected[start_index:start_index + limit]
    if not selected and start_index > 0:
        return y
    if y - 2.0 * cm < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 10)
    pdf.drawString(margin, y, heading)
    y -= 0.38 * cm
    if show_legend:
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 7.5)
        legend = "Scores apply only to personal natal contacts. Contextual eclipses are calendar markers with no personal-contact score."
        y = _draw_month_wrapped(pdf, legend, margin, y, content_width, "Inter", 7.5, 9)
        y -= 0.08 * cm

    if not selected and start_index == 0:
        selected = [{
            "date": "", "transit_body": "No dated contact available",
            "user_friendly_summary": "No specific transit date is listed for this month.",
            "aspect": "", "score": 0,
        }]

    for event in selected:
        date_label = _format_month_event_date(event.get("date")) or month_label
        transit = _month_event_label(event, system=profile.get("system", ""))
        tone = (
            "Eclipse context"
            if transit.casefold().endswith("(contextual)")
            else _event_tone(event.get("aspect"))
        )
        summary = _strip_markdown(str(event.get("user_friendly_summary") or event.get("raw_note") or ""))
        if str(event.get("aspect") or "").strip().casefold() in {
            "eclipse", "solar eclipse", "lunar eclipse",
        }:
            summary = re.sub(r"\s*\[(?:solar\s+|lunar\s+)?eclipse\]\s*", " ", summary, flags=re.IGNORECASE).strip()
        summary = _clean_month_summary_language(
            summary, event, system=profile.get("system", ""),
        )
        if not summary:
            summary = "Calculated contact included in this month's forecast."
        summary = _compact_month_summary(summary, max_chars=360)
        body_width = content_width - 0.72 * cm
        lines = _wrap_month_text(summary, body_width, "Inter", 8.2)
        header = f"{date_label}  |  {transit}"
        header_width = content_width - 3.0 * cm
        header_lines = _wrap_month_text(header, header_width, "Inter-Bold", 8.2)
        card_height = (
            0.48 * cm + max(1, len(header_lines)) * 9.5
            + 0.18 * cm + max(1, len(lines)) * 10 + 0.18 * cm
        )
        if y - card_height < 2.0 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = height - 2.45 * cm
        bottom = y - card_height
        fill = BRAND_COLORS["paper"]
        pdf.setFillColorRGB(*fill)
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.roundRect(margin, bottom, content_width, card_height, 3, fill=1, stroke=1)
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.roundRect(margin, bottom, 0.08 * cm, card_height, 2, fill=1, stroke=0)

        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 8.2)
        cursor = y - 0.30 * cm
        for header_line in header_lines:
            pdf.drawString(margin + 0.30 * cm, cursor, header_line)
            cursor -= 9.5
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.setFont("Inter-Bold", 6.7)
        tone_color = {
            "Supportive geometry": (0.12, 0.43, 0.25),
            "Demanding geometry": (0.66, 0.27, 0.08),
            "Combined influence": BRAND_COLORS["navy"],
            "Eclipse context": BRAND_COLORS["navy"],
            "Active contact": BRAND_COLORS["text_light"],
        }.get(tone, BRAND_COLORS["text_light"])
        pdf.setFillColorRGB(*tone_color)
        pdf.drawRightString(width - margin - 0.24 * cm, y - 0.30 * cm, tone.upper())
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        pdf.setFont("Inter", 6.8)
        score_caption = _month_event_score_caption(event, profile.get("system", ""))
        pdf.drawRightString(width - margin - 0.24 * cm, y - 0.58 * cm, score_caption)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        cursor = y - 0.30 * cm - len(header_lines) * 9.5 - 0.18 * cm
        for line in lines:
            pdf.setFont("Inter", 8.2)
            pdf.drawString(margin + 0.30 * cm, cursor, line)
            cursor -= 10
        y = bottom - 0.13 * cm
    return y - 0.17 * cm


def _render_month_life_area_cards(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    areas: List[Tuple[str, str]],
    profile: Dict[str, str],
    state: RenderState,
    section_title: str,
    events: List[Dict[str, Any]],
    *,
    heading: str = "SIX LIFE AREAS",
    show_note: bool = True,
) -> float:
    margin = PAGE_LAYOUT["margin"]
    gap = 0.30 * cm
    card_width = (width - 2 * margin - gap) / 2
    if y - 2.0 * cm < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 10)
    pdf.drawString(margin, y, heading)
    y -= 0.48 * cm
    if show_note and str(profile.get("system") or "").casefold() == "western":
        note = "Cards with direct natal contacts receive chart-specific readings; other notes are general planning checks, not personal transit forecasts."
        pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
        y = _draw_month_wrapped(
            pdf, note, margin, y, width - 2 * margin, "Inter", 7.0, 8.2,
        ) - 0.10 * cm

    prepared = []
    for title, text in areas:
        clean = _strip_markdown(text or "")
        if not clean:
            neutral_checks = {
                "career & finance": "Review current work demands against the time and resources available.",
                "love & romance": "Clarify plans and expectations that matter in your relationships.",
                "home & family": "Confirm practical needs and shared responsibilities at home.",
                "health & routines": "Review sustainable routines; use qualified guidance for health concerns.",
                "growth & learning": "Choose a learning goal that fits your available time.",
                "inner work": "Reflect on current priorities and check assumptions against what you know.",
            }
            clean = neutral_checks.get(title.casefold(), "Use current circumstances to guide decisions in this area.")
        inner_width = card_width - 0.52 * cm
        wrapped = _wrap_month_text(clean, inner_width, "Inter", 8.2)
        prepared.append((title, clean, wrapped))

    for index in range(0, len(prepared), 2):
        pair = prepared[index:index + 2]
        line_count = max(len(item[2]) for item in pair)
        card_height = max(1.42 * cm, 0.74 * cm + line_count * 10 + 0.24 * cm)
        if y - card_height < 2.0 * cm:
            _continue_page(pdf, width, height, state, profile)
            y = height - 2.45 * cm
        for offset, (title, text, lines) in enumerate(pair):
            x = margin + offset * (card_width + gap)
            bottom = y - card_height
            fill = BRAND_COLORS["pale_blue"] if (index // 2) % 2 == 0 else BRAND_COLORS["paper"]
            pdf.setFillColorRGB(*fill)
            pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
            pdf.roundRect(x, bottom, card_width, card_height, 3, fill=1, stroke=1)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.roundRect(x, bottom, 0.08 * cm, card_height, 2, fill=1, stroke=0)
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Inter-Bold", 7.5)
            pdf.drawString(x + 0.24 * cm, y - 0.32 * cm, title.upper())
            cursor = y - 0.65 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            for line in lines:
                pdf.setFont("Inter", 8.2)
                pdf.drawString(x + 0.24 * cm, cursor, line)
                cursor -= 10
            state.record_paragraph_events(f"{section_title} - {title}", text, events[:2])
        y -= card_height + 0.20 * cm
    return y - 0.08 * cm


def _monthly_display_actions(actions: List[str], month_label: str) -> List[str]:
    selected = []
    seen = set()
    for action in actions or []:
        clean = " ".join(str(action or "").split()).strip()
        key = re.sub(r"[^a-z0-9]+", " ", clean.casefold()).strip()
        if not clean or key in seen:
            continue
        seen.add(key)
        selected.append(clean)
        if len(selected) >= 3:
            break
    if not selected:
        selected.append(
            f"{month_label}: Choose one current priority, verify its practical requirements and schedule a check-in."
        )
    return selected


def _render_month_reflection(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    reflection: str,
    month_label: str,
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    question = _strip_markdown(reflection or "")
    question = question.strip().strip('"“”')
    if not question:
        question = f"What is one practical choice I can make in {month_label} that reflects what matters most to me?"
    if not question.endswith(("?", ".", "!")):
        question += "?"
    content_width = width - 2 * PAGE_LAYOUT["margin"]
    wrapped = _wrap_month_text(question, content_width - 0.72 * cm, "Inter", 9)
    card_height = 0.52 * cm + len(wrapped) * 11 + 0.30 * cm
    if y - card_height < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - card_height, content_width, card_height, 4, fill=1, stroke=0)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 7.2)
    pdf.drawString(PAGE_LAYOUT["margin"] + 0.30 * cm, y - 0.34 * cm, "REFLECTION")
    cursor = y - 0.66 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    for line in wrapped:
        pdf.setFont("Inter", 9)
        pdf.drawString(PAGE_LAYOUT["margin"] + 0.30 * cm, cursor, line)
        cursor -= 11


def _format_month_event_date(value: Any) -> str:
    if hasattr(value, "strftime"):
        return value.strftime("%b %d")
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%b %d")
    except (TypeError, ValueError):
        return str(value or "")


def _safe_event_score(event: Dict[str, Any]) -> float:
    try:
        value = float(event.get("score") or 0.0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _safe_event_ranking_score(event: Dict[str, Any]) -> float:
    """Use the uncapped ranking value when available; retain legacy fallback."""
    try:
        value = float(event.get("ranking_score"))
    except (TypeError, ValueError, OverflowError):
        return _safe_event_score(event)
    return value if math.isfinite(value) else _safe_event_score(event)


def _compact_month_summary(text: str, max_chars: int = 210) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    sentence = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0]
    if sentence and sentence[-1:] in {".", "!", "?"}:
        # Keep complete prose. The measured-width card can wrap a longer first
        # sentence safely; cutting it to fit a character budget made fragments.
        return sentence
    return cleaned


def _clean_month_summary_language(
    text: str, event: Dict[str, Any], *, system: str = "",
) -> str:
    """Replace legacy adjective combinations with plain aspect descriptions."""
    cleaned = " ".join(str(text or "").split())
    event_label = _month_event_label(event, system=system)
    if str(system or "").casefold() == "western" and event_label.casefold().endswith("(contextual)"):
        return (
            f"{event_label.split(' (', 1)[0]} is a broad calendar marker. "
            "No close contact to a named natal point is identified, so read this as background context rather than a personal activation."
        )
    if str(system or "").casefold() == "western" and "eclipse" in event_label.casefold() and re.search(
        r"eclipse\s+(?:your\s+)?natal\s+[—–-]|eclipse\s+your\s+natal\s+(?:links|connects|brings)",
        cleaned,
        re.IGNORECASE,
    ):
        natal = str(event.get("natal_body") or "").strip()
        aspect = str(event.get("aspect") or "contact").strip().casefold()
        return (
            f"This eclipse forms a calculated {aspect} to your natal {natal}. "
            "Use the symbolism as a prompt to review current plans, not as a prediction of a specific event."
        )
    legacy = re.match(
        r"^(?:powerfully|strongly|notably|gently|subtly)\s+\w+\s+challenges?\s+(?:around|with|for)\s+([^.!?]+)([.!?])",
        cleaned,
        flags=re.IGNORECASE,
    )
    if not legacy:
        return cleaned

    aspect = str(event.get("aspect") or "contact").strip().casefold()
    theme = legacy.group(1).strip()
    replacements = {
        "square": f"This square may bring friction around {theme}.",
        "opposition": f"This opposition may create tension around {theme}.",
        "quincunx": f"This quincunx may call for adjustments around {theme}.",
    }
    sentence = replacements.get(aspect, f"This contact may bring friction around {theme}.")
    remainder = cleaned[legacy.end():].lstrip()
    return f"{sentence} {remainder}".strip()


# --------------------------------------------------------------------------------------
# Appendices & reference tables
# --------------------------------------------------------------------------------------

def _render_appendices(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    report: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    glossary = report.get("glossary") or {}
    interpretation = report.get("interpretation_index") or {}

    if glossary:
        _start_numbered_page(pdf, width, height, state, profile, "Appendix – Glossary", level=1)
        _register_section(state, pdf, "Glossary", level=2)
        y = height - 2.5 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("LibreBaskerville-Bold", 18)
        pdf.drawString(PAGE_LAYOUT["margin"], y, "Glossary")
        y -= 1 * cm
        for term, definition in glossary.items():
            if y < 3 * cm:
                _continue_page(pdf, width, height, state, profile)
                y = height - 2.5 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
            pdf.setFont("Helvetica-Bold", 11)
            pdf.drawString(PAGE_LAYOUT["margin"], y, term)
            y -= 0.4 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            y = _draw_wrapped(pdf, definition, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
            y -= 0.4 * cm

    if interpretation:
        _start_numbered_page(pdf, width, height, state, profile, "Appendix – Interpretation Index", level=1)
        _register_section(state, pdf, "Interpretation Index", level=2)
        y = height - 2.5 * cm
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("LibreBaskerville-Bold", 18)
        pdf.drawString(PAGE_LAYOUT["margin"], y, "Interpretation Index")
        y -= 1 * cm
        for term, definition in interpretation.items():
            if y < 3 * cm:
                _continue_page(pdf, width, height, state, profile)
                y = height - 2.5 * cm
            pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            pdf.setFont("Helvetica", 10)
            y = _draw_wrapped(
                pdf,
                f"{term}: {definition}",
                PAGE_LAYOUT["margin"],
                y,
                width - 2 * PAGE_LAYOUT["margin"],
                10,
                14,
            )
            y -= 0.3 * cm


def _render_sources_page(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    profile: Dict[str, str],
    meta: Dict[str, Any],
    generated_at: str,
    state: RenderState,
) -> None:
    _start_numbered_page(pdf, width, height, state, profile, "Calculation Notes", level=1)
    margin = PAGE_LAYOUT["margin"]
    content_width = width - 2 * margin
    y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["navy"])
    pdf.setFont("LibreBaskerville-Bold", 20)
    pdf.drawString(margin, y, "Calculation Notes")
    y -= 0.8 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Helvetica", 10)
    pdf.drawString(margin, y, f"Prepared: {_format_generated_at(generated_at)}")
    y -= 0.55 * cm
    note = (
        "Chart placements and timing periods use the birth details and chart settings shown in this report. "
        "Scores summarize selected contacts; they are not probabilities or predictions. Interpretations are "
        "symbolic planning context and should be considered alongside current circumstances."
    )
    y = _draw_wrapped(pdf, note, margin, y, content_width, 10, 14)
    y -= 0.35 * cm

    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(margin, y, "Reading Notes")
    y -= 0.45 * cm
    bullets = [
        "Dates identify selected timing periods, not guaranteed events.",
        "This report is informational only and is not medical, financial, or legal advice.",
        "Copyright WhatHoroscope. Please do not redistribute without permission.",
    ]
    _draw_bullet_list(pdf, bullets, margin, y, content_width, 10, 14)


# --------------------------------------------------------------------------------------
# Helper drawing functions
# --------------------------------------------------------------------------------------

def _start_numbered_page(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    state: RenderState,
    profile: Dict[str, str],
    section_name: str,
    *,
    include_in_toc: bool = True,
    level: int = 1,
    finish_previous_page: bool = True,
) -> None:
    if finish_previous_page:
        pdf.showPage()
    state.current_page += 1
    state.current_section = section_name
    _render_header(pdf, width, height, section_name)
    _render_footer(pdf, width, height, profile, state)
    if include_in_toc:
        state.register_section(section_name, level, pdf if not state.collecting else None)


def _continue_page(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    state: RenderState,
    profile: Dict[str, str],
) -> None:
    pdf.showPage()
    state.current_page += 1
    _render_header(pdf, width, height, state.current_section)
    _render_footer(pdf, width, height, profile, state)
    if state.current_month_label:
        margin = PAGE_LAYOUT["margin"]
        pdf.setFillColorRGB(*BRAND_COLORS["navy"])
        pdf.setFont("Inter-Bold", 7.5)
        pdf.drawString(
            margin,
            height - 1.18 * cm,
            f"05  /  {state.current_month_label.upper()}  /  MONTH FORECAST CONTINUED",
        )
        pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
        pdf.setLineWidth(0.5)
        pdf.line(margin, height - 1.36 * cm, width - margin, height - 1.36 * cm)


def _render_header(pdf: canvas.Canvas, width: float, height: float, section_name: str) -> None:
    # The shared report chrome prints a stable report label in the top-right
    # corner. Section names remain in the page body and table of contents.
    return None


def _render_footer(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    draw_report_footer(
        pdf,
        width=width,
        height=height,
        prepared_date=profile.get("prepared_date"),
        page_number=state.current_page,
        report_label="YEARLY FORECAST  /  PERSONALIZED REPORT",
    )


def _register_section(state: RenderState, pdf: canvas.Canvas, title: str, level: int) -> None:
    state.register_section(title, level, pdf if not state.collecting else None)


def _normalize_markdown_text(text: str) -> str:
    """Normalize markdown by adding newlines where LLM forgot them.
    
    Fixes patterns like:
    - "### Heading Content here" → "### Heading\n\nContent here"
    - "text - **Bullet** content" → "text\n\n- **Bullet** content"
    """
    if not text:
        return ""
    
    # Fix 1: Heading followed immediately by content (no newline)
    # Pattern: "### Some Title: 2026 Welcome to..." 
    # → "### Some Title: 2026\n\nWelcome to..."
    # Strategy: If heading line is >80 chars and has capital letter after colon+year, split there
    def split_long_heading(match):
        hashes = match.group(1)
        content = match.group(2)
        
        # Find split point: after "Title: YYYY " followed by capital letter
        split_match = re.search(r'^(.{10,80}?:\s*\d{4})\s+([A-Z])', content)
        if split_match:
            heading = split_match.group(1)
            rest = split_match.group(2) + content[split_match.end(2):]
            return f'{hashes} {heading}\n\n{rest}'
        
        # Fallback: Just take first sentence/clause as heading
        if len(content) > 80 and '. ' in content:
            parts = content.split('. ', 1)
            return f'{hashes} {parts[0]}.\n\n{parts[1]}'
        
        return match.group(0)
    
    text = re.sub(r'^(#{1,6})\s+(.+)$', split_long_heading, text, flags=re.MULTILINE)
    
    # Fix 2: Bullets that appear mid-sentence after period
    # "sentence. - **Item**: text" → "sentence.\n\n- **Item**: text"
    text = re.sub(r'([.!?])\s+(-\s+\*\*)', r'\1\n\n\2', text)
    
    # Fix 3: Headings that appear mid-text (after period)
    # "sentence. ### Heading" → "sentence.\n\n### Heading"
    text = re.sub(r'([.!?])\s+(#{1,6}\s+)', r'\1\n\n\2', text)
    
    return text


def _parse_and_render_markdown(
    pdf: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    max_width: float,
    base_font_size: int = 10,
    line_height: int = 14,
) -> float:
    """Parse markdown text from LLM and render with proper formatting.
    
    ROBUST PARSER - handles markdown even when LLM doesn't add newlines properly.
    
    Supports:
    - ### H3, #### H4 headings
    - **bold** inline text
    - - bullet lists
    - Paragraph breaks
    
    Returns: new y position after rendering
    """
    if not text:
        return y
    
    # Normalize text to fix LLM formatting issues
    text = _normalize_markdown_text(text)
    
    current_y = y
    lines = text.split('\n')
    i = 0
    
    while i < len(lines):
        line = lines[i].strip()
        
        # Skip empty lines but add spacing
        if not line:
            current_y -= line_height * 0.5
            i += 1
            continue
        
        # Check for headings
        heading_match = re.match(r'^(#{1,6})\s+(.+)$', line)
        if heading_match:
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            
            # Add spacing before heading
            if i > 0:
                current_y -= line_height * 0.8
            
            # Render heading with appropriate style
            if level == 1:  # # H1
                pdf.setFillColorRGB(*BRAND_COLORS["navy"])
                pdf.setFont("LibreBaskerville-Bold", 18)
                current_y = _draw_wrapped(
                    pdf, heading_text, x, current_y, max_width, 18, 22,
                    font_name="LibreBaskerville-Bold",
                )
                pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            elif level == 2:  # ## H2
                pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                pdf.setFont("Helvetica-Bold", 14)
                current_y = _draw_wrapped(pdf, heading_text, x, current_y, max_width, 14, 18)
                pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            elif level == 3:  # ### H3
                pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
                pdf.setFont("Helvetica-Bold", 12)
                current_y = _draw_wrapped(pdf, heading_text, x, current_y, max_width, 12, 16)
                pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
            else:  # #### H4+
                pdf.setFont("Helvetica-Bold", 11)
                current_y = _draw_wrapped(pdf, heading_text, x, current_y, max_width, 11, 14)
            
            current_y -= line_height * 0.3
            i += 1
            continue
        
        # Check for bullet list
        bullet_match = re.match(r'^[-*]\s+(.+)$', line)
        if bullet_match:
            bullet_text = bullet_match.group(1).strip()
            # Parse inline formatting in bullet text
            formatted_text = _parse_inline_formatting(bullet_text)
            pdf.setFont("Helvetica", base_font_size)
            # Render bullet with text
            current_y = _render_bullet_with_formatting(pdf, formatted_text, x, current_y, max_width, base_font_size, line_height)
            i += 1
            continue
        
        # Regular paragraph - parse inline formatting
        formatted_text = _parse_inline_formatting(line)
        pdf.setFont("Helvetica", base_font_size)
        current_y = _render_paragraph_with_formatting(pdf, formatted_text, x, current_y, max_width, base_font_size, line_height)
        
        i += 1
    
    return current_y


def _parse_inline_formatting(text: str) -> List[Tuple[str, str]]:
    """Parse inline markdown formatting and return list of (text, style) tuples.
    
    Returns: [(text, style), ...] where style is 'bold', 'regular', etc.
    """
    segments = []
    current_pos = 0
    
    # Pattern to match **bold** or __bold__
    bold_pattern = re.compile(r'(\*\*|__)(.+?)\1')
    
    for match in bold_pattern.finditer(text):
        # Add text before match as regular
        if match.start() > current_pos:
            segments.append((text[current_pos:match.start()], 'regular'))
        # Add matched text as bold
        segments.append((match.group(2), 'bold'))
        current_pos = match.end()
    
    # Add remaining text as regular
    if current_pos < len(text):
        segments.append((text[current_pos:], 'regular'))
    
    return segments if segments else [(text, 'regular')]


def _render_paragraph_with_formatting(
    pdf: canvas.Canvas,
    formatted_segments: List[Tuple[str, str]],
    x: float,
    y: float,
    max_width: float,
    font_size: int,
    line_height: int,
) -> float:
    """Render a paragraph with mixed formatting (bold, regular)."""
    current_y = y
    current_line = []
    current_width = 0
    
    for text, style in formatted_segments:
        # Set font based on style
        if style == 'bold':
            pdf.setFont("Helvetica-Bold", font_size)
        else:
            pdf.setFont("Helvetica", font_size)
        
        # Split text into words
        words = text.split()
        for word in words:
            word_width = pdf.stringWidth(word + ' ', pdf._fontname, font_size)
            
            # Check if word fits on current line
            if current_width + word_width > max_width and current_line:
                # Render current line
                current_y = _render_line_segments(pdf, current_line, x, current_y, font_size, line_height)
                current_line = []
                current_width = 0
            
            current_line.append((word + ' ', style))
            current_width += word_width
    
    # Render remaining line
    if current_line:
        current_y = _render_line_segments(pdf, current_line, x, current_y, font_size, line_height)
    
    return current_y - line_height * 0.3


def _render_bullet_with_formatting(
    pdf: canvas.Canvas,
    formatted_segments: List[Tuple[str, str]],
    x: float,
    y: float,
    max_width: float,
    font_size: int,
    line_height: int,
) -> float:
    """Render a bullet point with mixed formatting."""
    # Draw bullet
    pdf.setFont("Helvetica", font_size)
    pdf.drawString(x, y, "•")
    
    # Render text with indentation
    return _render_paragraph_with_formatting(
        pdf, formatted_segments, x + 0.5 * cm, y, max_width - 0.5 * cm, font_size, line_height
    )


def _render_line_segments(
    pdf: canvas.Canvas,
    segments: List[Tuple[str, str]],
    x: float,
    y: float,
    font_size: int,
    line_height: int,
) -> float:
    """Render a line with mixed bold/regular segments."""
    current_x = x
    
    for text, style in segments:
        if style == 'bold':
            pdf.setFont("Helvetica-Bold", font_size)
        else:
            pdf.setFont("Helvetica", font_size)
        
        pdf.drawString(current_x, y, text)
        current_x += pdf.stringWidth(text, pdf._fontname, font_size)
    
    return y - line_height


def _draw_wrapped(
    pdf: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    width: float,
    font_size: int,
    leading: int,
    *,
    font_name: str = "Helvetica",
) -> float:
    if not text:
        return y
    text = _reader_facing_point_labels(text)
    pdf.setFont(font_name, font_size)
    for line in _wrap_text_to_width(text, width, font_size, font_name):
        pdf.drawString(x, y, line)
        y -= leading
    return y


def _draw_bullet_list(
    pdf: canvas.Canvas,
    items: List[str],
    x: float,
    y: float,
    width: float,
    font_size: int,
    leading: int,
) -> float:
    pdf.setFont("Helvetica", font_size)
    for item in items:
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.circle(x + 0.1 * cm, y + 0.1 * cm, 0.05 * cm, fill=True, stroke=False)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        y = _draw_wrapped(pdf, item, x + 0.4 * cm, y, width - 0.4 * cm, font_size, leading)
        y -= 0.2 * cm
    return y


def _draw_eclipse_card(pdf: canvas.Canvas, width: float, y: float, eclipse: Dict[str, Any], bullets: List[str]) -> float:
    """Draw individual eclipse card WITH specific guidance for major eclipses.
    
    Returns: new y position after card
    """
    # Check if this eclipse has specific guidance
    guidance = eclipse.get("guidance", "").strip()
    has_guidance = len(guidance) > 20  # Only show if substantial guidance exists
    
    # Adjust card height based on whether guidance exists
    card_height = 6.5 * cm if has_guidance else 3.4 * cm
    
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - card_height, width - 2 * PAGE_LAYOUT["margin"], card_height, 0.2 * cm, fill=True, stroke=False)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 12)
    
    # Render header: date, kind, sign
    kind = _strip_markdown(eclipse.get('kind', ''))
    date_obj = eclipse.get('date', '')
    # Convert date object to string if needed
    if hasattr(date_obj, 'isoformat'):
        date_str = date_obj.isoformat()
    elif hasattr(date_obj, 'strftime'):
        date_str = date_obj.strftime('%Y-%m-%d')
    else:
        date_str = str(date_obj)
    
    line = f"{date_str} • {kind}"
    sign = eclipse.get("sign")
    if sign:
        line += f" in {sign}"
    pdf.drawString(PAGE_LAYOUT["margin"] + 0.4 * cm, y - 0.6 * cm, line)
    
    # Render house/life area
    pdf.setFont("Helvetica", 10)
    house = eclipse.get("house") or eclipse.get("life_area")
    if house:
        house = _strip_markdown(house)
        pdf.drawString(PAGE_LAYOUT["margin"] + 0.4 * cm, y - 1.2 * cm, f"Life Area: {house}")
    
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    cursor = y - 1.9 * cm
    
    # Render guidance if present (for major eclipses)
    if has_guidance:
        guidance = _strip_markdown(guidance)  # Strip any markdown from LLM output
        cursor = _draw_wrapped(
            pdf,
            guidance,
            PAGE_LAYOUT["margin"] + 0.4 * cm,
            cursor,
            width - 2 * PAGE_LAYOUT["margin"] - 0.8 * cm,
            10,
            14
        )
        cursor -= 0.5 * cm
    
    # Render bullet points (quick action items)
    for bullet in bullets[:3]:  # Limit to 3 bullets when guidance exists
        pdf.drawString(PAGE_LAYOUT["margin"] + 0.4 * cm, cursor, f"• {bullet}")
        cursor -= 0.5 * cm
    
    return y - card_height - 0.8 * cm  # Return new y position with spacing


def _build_eclipse_bullets(eclipse: Dict[str, Any]) -> List[str]:
    bullets: List[str] = []
    house = eclipse.get("house") or eclipse.get("life_area")
    if house:
        # Strip markdown from house/life_area
        house = _strip_markdown(house)
        bullets.append(f"Tend to {house.lower()} shifts.")
    sign = eclipse.get("sign")
    if sign:
        # Strip markdown from sign
        sign = _strip_markdown(sign)
        bullets.append(f"Lean into {sign} traits — do it with that zodiac tone.")
    
    # No longer using per-eclipse guidance - it's now stored once at report level
    if not bullets:
        bullets = ["Observe, rest, and log insights."]
    return bullets


def _render_key_insight(pdf: canvas.Canvas, width: float, y: float, month: Dict[str, Any]) -> float:
    insight = month.get("key_insight")
    if not insight:
        overview = month.get("overview", "")
        sentences = re.split(r"(?<=[.!?]) +", overview)
        insight = sentences[0].strip() if sentences else "Use this month to anchor your next bold step."
    # Strip markdown from insight
    insight = _strip_markdown(insight)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - 1.6 * cm, width - 2 * PAGE_LAYOUT["margin"], 1.4 * cm, 0.2 * cm, fill=True, stroke=False)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_dark"])
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(PAGE_LAYOUT["margin"] + 0.3 * cm, y - 0.7 * cm, f"Key Insight: {insight[:220]}")
    return y - 2 * cm


def _render_key_dates_table(
    pdf: canvas.Canvas,
    width: float,
    y: float,
    events: List[Dict[str, Any]],
) -> float:
    if not events:
        return y
    table_events = sorted(events, key=lambda ev: -abs(ev.get("score", 0)))[:6]
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Key Dates")
    y -= 0.5 * cm

    col_widths = [3 * cm, 5 * cm, 4 * cm, 2 * cm, (width - 2 * PAGE_LAYOUT["margin"]) - 14 * cm]
    headers = ["Date", "Transit", "Theme", "Score", "Guidance"]
    _draw_table_row(pdf, headers, PAGE_LAYOUT["margin"], y, col_widths, header=True)
    y -= 0.6 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Helvetica", 9)
    for ev in table_events:
        if y < 4 * cm:
            break
        transit = f"{ev.get('transit_body')} {ev.get('aspect')} {ev.get('natal_body') or ''}".strip()
        theme = ev.get("life_area") or _infer_life_area(ev) or "Focus"
        # Strip markdown from theme
        theme = _strip_markdown(theme)
        score = f"{ev.get('score', 0):.2f}"
        guidance = ev.get("user_friendly_summary") or ev.get("raw_note", "")
        # Strip markdown from guidance
        guidance = _strip_markdown(guidance)
        row = [ev.get("date", ""), transit, theme, score, guidance[:90]]
        _draw_table_row(pdf, row, PAGE_LAYOUT["margin"], y, col_widths)
        y -= 0.5 * cm
    return y - 0.4 * cm


def _render_heatbar(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    events: List[Dict[str, Any]],
    month_label: str,
    profile: Dict[str, str],
    state: RenderState,
) -> float:
    intensities = _compute_weekly_intensity(events, month_label)
    if y - 1.35 * cm < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 9)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "WEEKLY CONTACT ACTIVITY")
    pdf.setFillColorRGB(*BRAND_COLORS["text_light"])
    pdf.setFont("Inter", 6.8)
    pdf.drawRightString(width - PAGE_LAYOUT["margin"], y, "Relative within this month, not an outcome")
    y -= 0.45 * cm
    start_x = PAGE_LAYOUT["margin"]
    gap = 0.18 * cm
    content_width = width - 2 * PAGE_LAYOUT["margin"]
    box_width = (content_width - gap * (len(intensities) - 1)) / len(intensities)
    for label, intensity in intensities:
        if intensity == 0:
            color_scale = BRAND_COLORS["pale_blue"]
        elif intensity <= 2:
            color_scale = BRAND_COLORS["crimson_light"]
        elif intensity <= 3:
            color_scale = tuple(
                (BRAND_COLORS["crimson_light"][index] + BRAND_COLORS["crimson"][index]) / 2
                for index in range(3)
            )
        else:
            color_scale = BRAND_COLORS["crimson"]
        pdf.setFillColorRGB(*color_scale)
        pdf.roundRect(start_x, y - 0.32 * cm, box_width, 0.32 * cm, 2, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        pdf.setFont("Inter-Bold", 7)
        pdf.drawCentredString(start_x + box_width / 2, y - 0.56 * cm, label)
        pdf.setFont("Inter", 7)
        pdf.drawCentredString(start_x + box_width / 2, y - 0.82 * cm, f"{intensity}/5")
        start_x += box_width + gap
    return y - 1.30 * cm


def _render_life_area_summary(
    pdf: canvas.Canvas,
    width: float,
    y: float,
    events: List[Dict[str, Any]],
) -> float:
    summary = _summarize_life_areas(events)
    if not summary:
        return y
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(PAGE_LAYOUT["margin"], y, "Life Areas in Focus")
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Helvetica", 10)
    y -= 0.5 * cm
    return _draw_wrapped(pdf, summary, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14) - 0.4 * cm


def _render_subsection_text(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    title: str,
    text: str,
    state: RenderState,
    profile: Dict[str, str],
    section_name: str,
    events: List[Dict[str, Any]],
) -> float:
    if y < 5 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(PAGE_LAYOUT["margin"], y, title)
    y -= 0.5 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    y = _parse_and_render_markdown(pdf, text, PAGE_LAYOUT["margin"], y, width - 2 * PAGE_LAYOUT["margin"], 10, 14)
    state.record_paragraph_events(section_name, text, events[:2])
    return y - 0.3 * cm


def _render_action_plan(
    pdf: canvas.Canvas,
    width: float,
    y: float,
    actions: List[str],
    events: List[Dict[str, Any]],
    *,
    height: float,
    profile: Dict[str, str],
    state: RenderState,
) -> float:
    if not actions:
        return y
    actions = actions[:3]
    content_width = width - 2 * PAGE_LAYOUT["margin"]
    text_width = content_width - 1.05 * cm
    wrapped_actions = [
        _wrap_month_text(_strip_markdown(str(action)), text_width, "Inter", 8.6)
        for action in actions
    ]
    box_height = 0.72 * cm + sum(max(1, len(lines)) * 10.5 + 0.17 * cm for lines in wrapped_actions) + 0.18 * cm
    if y - box_height < 2.0 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.45 * cm
    pdf.setFillColorRGB(*BRAND_COLORS["crimson_light"])
    pdf.setStrokeColorRGB(*BRAND_COLORS["divider"])
    pdf.roundRect(PAGE_LAYOUT["margin"], y - box_height, content_width, box_height, 4, fill=1, stroke=1)
    pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
    pdf.setFont("Inter-Bold", 7.2)
    pdf.drawString(PAGE_LAYOUT["margin"] + 0.30 * cm, y - 0.36 * cm, "PRACTICAL ACTIONS")
    cursor = y - 0.68 * cm
    for index, lines in enumerate(wrapped_actions, start=1):
        pdf.setFillColorRGB(*BRAND_COLORS["crimson"])
        pdf.circle(PAGE_LAYOUT["margin"] + 0.38 * cm, cursor + 1.3, 0.11 * cm, fill=1, stroke=0)
        pdf.setFillColorRGB(*BRAND_COLORS["white"])
        pdf.setFont("Inter-Bold", 6.3)
        pdf.drawCentredString(PAGE_LAYOUT["margin"] + 0.38 * cm, cursor - 0.7, str(index))
        pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
        for line in lines:
            pdf.setFont("Inter", 8.6)
            pdf.drawString(PAGE_LAYOUT["margin"] + 0.72 * cm, cursor, line)
            cursor -= 10.5
        cursor -= 0.17 * cm
    return y - box_height - 0.22 * cm


def _render_energy_callouts(
    pdf: canvas.Canvas,
    width: float,
    height: float,
    y: float,
    month: Dict[str, Any],
    profile: Dict[str, str],
    state: RenderState,
) -> None:
    high = _format_day_callouts(month.get("high_score_days", []), top_n=5)
    care = _format_day_callouts(month.get("caution_days", []), top_n=5)
    if not high and not care:
        return
    if y < 5 * cm:
        _continue_page(pdf, width, height, state, profile)
        y = height - 2.5 * cm
    col_width = (width - 2 * PAGE_LAYOUT["margin"] - 1 * cm) / 2
    _draw_callout_box(pdf, PAGE_LAYOUT["margin"], y, col_width, "High Energy Days", high, BRAND_COLORS["energy_green"])
    _draw_callout_box(
        pdf,
        PAGE_LAYOUT["margin"] + col_width + 1 * cm,
        y,
        col_width,
        "Navigate With Care",
        care,
        BRAND_COLORS["care_amber"],
    )


# --------------------------------------------------------------------------------------
# Data prep helpers
# --------------------------------------------------------------------------------------

def _prepare_report(report: Dict[str, Any], validator: ContentValidator) -> Dict[str, Any]:
    """Clean ALL text fields in the report to remove markdown and apply guardrails."""
    cleaned = dict(report)
    
    # Clean monthly sections
    cleaned["months"] = [
        {
            **month,
            "overview": validator.clean_text(month.get("overview", ""), month_label=month.get("month")),
            "career_and_finance": validator.clean_text(month.get("career_and_finance", ""), month_label=month.get("month")),
            "love_and_romance": validator.clean_text(month.get("love_and_romance", ""), month_label=month.get("month")),
            "home_and_family": validator.clean_text(month.get("home_and_family", ""), month_label=month.get("month")),
            "health_and_routines": validator.clean_text(month.get("health_and_routines", ""), month_label=month.get("month")),
            "growth_and_learning": validator.clean_text(month.get("growth_and_learning", ""), month_label=month.get("month")),
            "inner_work": validator.clean_text(month.get("inner_work", ""), month_label=month.get("month")),
            "key_insight": validator.clean_text(month.get("key_insight", ""), month_label=month.get("month")),
            "reflection_prompt": validator.clean_text(
                month.get("reflection_prompt") or month.get("rituals_and_journal", ""),
                month_label=month.get("month"),
            ),
            "planner_actions": validator.sanitize_actions(
                month.get("planner_actions", []), month_label=month.get("month")
            ),
        }
        for month in report.get("months", [])
    ]
    
    # Clean year at a glance
    yag = report.get("year_at_glance") or {}
    cleaned_top_events = []
    for event in yag.get("top_events", []):
        # Handle both dict and Pydantic model cases
        if hasattr(event, 'model_dump'):
            event_dict = event.model_dump()
        elif isinstance(event, dict):
            event_dict = event
        else:
            event_dict = dict(event) if hasattr(event, '__dict__') else {}
        
        cleaned_top_events.append({
            **event_dict,
            "title": _strip_markdown(event_dict.get("title", "")),
            "summary": _strip_markdown(event_dict.get("summary", "")),
            "tags": [_strip_markdown(str(tag)) for tag in (event_dict.get("tags", []) or [])]
        })
    
    cleaned["year_at_glance"] = {
        **yag, 
        "commentary": validator.clean_text(yag.get("commentary", "")),
        "top_events": cleaned_top_events
    }
    
    # Clean eclipses and lunations
    # - General eclipse guidance is stored at report.eclipse_guidance (shown once at section top)
    # - Individual eclipse guidance is stored in each eclipse.guidance (specific to that eclipse)
    cleaned_eclipses = []
    for eclipse in report.get("eclipses_and_lunations", []):
        # Handle both dict and Pydantic model cases
        if hasattr(eclipse, 'model_dump'):
            eclipse_dict = eclipse.model_dump()
        elif isinstance(eclipse, dict):
            eclipse_dict = eclipse
        else:
            # Fallback: try to access as attributes
            eclipse_dict = {
                "date": getattr(eclipse, 'date', None),
                "kind": getattr(eclipse, 'kind', ''),
                "sign": getattr(eclipse, 'sign', ''),
                "house": getattr(eclipse, 'house', ''),
                "life_area": getattr(eclipse, 'life_area', ''),
                "guidance": getattr(eclipse, 'guidance', ''),
            }
        
        cleaned_eclipse = {
            "date": eclipse_dict.get("date"),
            "kind": _strip_markdown(eclipse_dict.get("kind", "")),  # Short label - strip markdown
            "sign": _strip_markdown(eclipse_dict.get("sign", "")),  # Short label - strip markdown
            "house": _strip_markdown(eclipse_dict.get("house", "")),  # Short label - strip markdown
            "life_area": _strip_markdown(eclipse_dict.get("life_area", "")),  # Short label - strip markdown
            "guidance": eclipse_dict.get("guidance", ""),  # KEEP individual guidance (specific to this eclipse)
        }
        cleaned_eclipses.append(cleaned_eclipse)
    cleaned["eclipses_and_lunations"] = cleaned_eclipses

    cleaned_turning_points = []
    for point in report.get("major_turning_points", []) or []:
        if hasattr(point, "model_dump"):
            point_dict = point.model_dump()
        elif isinstance(point, dict):
            point_dict = point
        else:
            continue
        cleaned_turning_points.append({
            **point_dict,
            "category": _strip_markdown(str(point_dict.get("category") or "")),
            "title": _strip_markdown(str(point_dict.get("title") or "")),
            "significance": _strip_markdown(str(point_dict.get("significance") or "")),
            "timing": _strip_markdown(str(point_dict.get("timing") or "")),
            "evidence": _strip_markdown(str(point_dict.get("evidence") or "")),
            "affected_areas": [
                _strip_markdown(str(value)) for value in point_dict.get("affected_areas") or []
            ],
            "practical_implication": _strip_markdown(str(point_dict.get("practical_implication") or "")),
            "monthly_context": _strip_markdown(str(point_dict.get("monthly_context") or "")),
        })
    cleaned["major_turning_points"] = cleaned_turning_points
    
    # Eclipse guidance is stored once at report level (not duplicated per eclipse)
    # Keep markdown in eclipse_guidance - it will be parsed and formatted during rendering
    # No stripping needed here
    
    # Clean appendix events
    if "appendix_all_events" in report:
        cleaned_events = []
        for event in report.get("appendix_all_events", []):
            # Handle both dict and Pydantic model cases
            if hasattr(event, 'model_dump'):
                event_dict = event.model_dump()
            elif isinstance(event, dict):
                event_dict = event
            else:
                event_dict = dict(event) if hasattr(event, '__dict__') else {}
            
            cleaned_events.append({
                **event_dict,
                "user_friendly_summary": _strip_markdown(event_dict.get("user_friendly_summary", "")),
                "raw_note": _strip_markdown(event_dict.get("raw_note", "")),
                "life_area": _strip_markdown(event_dict.get("life_area", ""))
            })
        cleaned["appendix_all_events"] = cleaned_events
    
    # This renderer can be invoked directly, so enforce the same customer-copy
    # safeguard here as the interpretation pipeline does before persistence.
    return strip_internal_ids_recursive(strip_internal_event_metadata_recursive(cleaned))


def _ordered_months(months: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def index(month: Dict[str, Any]) -> Tuple[int, int, str]:
        label = str(month.get("month") or "")
        for pattern in ("%Y-%m", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(label[:10], pattern)
                return (parsed.year, parsed.month, label)
            except ValueError:
                pass
        for pattern in ("%B %Y", "%b %Y"):
            try:
                parsed = datetime.strptime(label, pattern)
                return (parsed.year, parsed.month, label)
            except ValueError:
                pass
        month_name = label.split()[0].casefold() if label else ""
        fallback_order = {name.casefold(): position for position, name in enumerate(calendar.month_name) if name}
        fallback_order.update({name.casefold(): position for position, name in enumerate(calendar.month_abbr) if name})
        return (9999, fallback_order.get(month_name, 99), label)

    return sorted(months, key=index)


def _gather_month_events(month: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize overlapping monthly event collections and remove duplicates."""
    merged: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for source_name in ("high_score_days", "caution_days", "key_dates", "aspect_grid"):
        values = month.get(source_name) or []
        if not isinstance(values, list):
            continue
        for value in values:
            if hasattr(value, "model_dump"):
                source = value.model_dump(mode="json")
            elif isinstance(value, dict):
                source = dict(value)
            else:
                continue
            event_date = source.get("date")
            if hasattr(event_date, "isoformat"):
                event_date = event_date.isoformat()
            event_date = str(event_date or "")[:10]
            transit = str(source.get("transit_body") or source.get("transit") or "").strip()
            natal = str(source.get("natal_body") or source.get("natal") or "").strip()
            aspect = str(source.get("aspect") or "").strip()
            event = {
                **source,
                "date": event_date,
                "transit_body": transit,
                "natal_body": natal,
                "aspect": aspect,
                "raw_note": str(source.get("raw_note") or source.get("note") or ""),
                "user_friendly_summary": str(source.get("user_friendly_summary") or source.get("summary") or source.get("note") or ""),
            }
            if not event_date or (not transit and not natal and not aspect):
                continue
            key = (
                event_date,
                str(event.get("canonical_event_id") or "").strip(),
                _planner_technique_identity(event),
                transit.casefold(),
                natal.casefold(),
                re.sub(r"[^a-z]", "", aspect.casefold()),
                _planner_target_type(event),
                re.sub(r"[^a-z0-9]", "", str(event.get("midpoint_of") or "").casefold()),
                str(bool(event.get("midpoint_axis"))),
            )
            existing = merged.get(key)
            if existing is None:
                merged[key] = event
                continue
            if abs(_safe_event_ranking_score(event)) > abs(_safe_event_ranking_score(existing)):
                if event.get("ranking_score") is not None:
                    existing["ranking_score"] = event["ranking_score"]
                for field_name in ("canonical_event_id", "interpretation_record", "event_type", "stream", "natal_point_type", "midpoint_of", "midpoint_axis"):
                    if event.get(field_name) not in (None, "", {}):
                        existing[field_name] = event[field_name]
            if abs(_safe_event_score(event)) > abs(_safe_event_score(existing)):
                existing["score"] = event.get("score")
            for field_name in ("raw_note", "user_friendly_summary", "section", "life_area"):
                if len(str(event.get(field_name) or "")) > len(str(existing.get(field_name) or "")):
                    existing[field_name] = event[field_name]
    for event in merged.values():
        contextual_calendar = is_contextual_calendar_event(event)
        event["score_kind"] = (
            "calendar_event_prominence"
            if contextual_calendar else "personal_natal_contact_strength"
        )
        event["personal_contact_score"] = None if contextual_calendar else event.get("score")
        event["calendar_event_prominence_score"] = event.get("score") if contextual_calendar else None
    return sorted(merged.values(), key=lambda event: (str(event.get("date") or ""), -abs(_safe_event_ranking_score(event))))


def _planner_events_supported_by_report(
    report: Dict[str, Any],
    month: Dict[str, Any],
    events: List[Dict[str, Any]],
    report_year: int,
) -> List[Dict[str, Any]]:
    """Restrict planner contact actions to evidence selected elsewhere in the report."""
    def as_dict(value: Any) -> Dict[str, Any]:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return value if isinstance(value, dict) else {}

    def event_date(value: Dict[str, Any]) -> str:
        raw = value.get("date")
        if hasattr(raw, "isoformat"):
            raw = raw.isoformat()
        return str(raw or "")[:10]

    def normalized_contact(text: Any) -> str:
        value = str(text or "").casefold()
        value = re.sub(r"\(\s*\d+\s+exact\s+passes?\s*\)", " ", value)
        value = re.sub(r"\b(?:natal|the)\b", " ", value)
        return re.sub(r"[^a-z0-9]+", " ", value).strip()

    story = as_dict(month.get("reader_story"))
    selected_refs: List[Dict[str, Any]] = []
    for field in ("headline_evidence", "overview_evidence", "opportunity_evidence", "area_for_care_evidence", "reflection_evidence"):
        selected_refs.extend(as_dict(item) for item in story.get(field) or [])
    for field in ("primary_activations", "secondary_dates"):
        for activation in story.get(field) or []:
            reference = as_dict(as_dict(activation).get("evidence"))
            if reference:
                selected_refs.append(reference)
    for area in story.get("life_areas") or []:
        selected_refs.extend(as_dict(item) for item in as_dict(area).get("evidence") or [])
    for action in story.get("practical_actions") or []:
        selected_refs.extend(as_dict(item) for item in as_dict(action).get("evidence") or [])

    # Also include selected contacts already used by Sections 01, 03 and 04.
    # These are valid planner evidence even when the structured Section 05
    # story has its own, narrower list of monthly references.
    selected_labels: List[Tuple[str, str]] = []

    def add_label(value: Any, *, label_fields: Tuple[str, ...] = ("contact", "title")) -> None:
        row = as_dict(value)
        dates = [row.get("date")]
        dates.extend(re.findall(r"\d{4}-\d{2}-\d{2}", str(row.get("evidence") or "")))
        label = ""
        if row.get("transit_body") and row.get("aspect") and row.get("natal_body"):
            label = f"{row['transit_body']} {row['aspect']} natal {row['natal_body']}"
        if not label:
            label = next((str(row.get(field) or "").strip() for field in label_fields if row.get(field)), "")
        identity = normalized_contact(label)
        if not identity:
            return
        for date_value in dates:
            if date_value:
                selected_labels.append((str(date_value)[:10], identity))

    year_at_glance = as_dict(report.get("year_at_glance"))
    for field in ("defining_themes", "opportunities", "challenges"):
        for insight in year_at_glance.get(field) or []:
            for evidence in as_dict(insight).get("evidence") or []:
                add_label(evidence)
    for significant in year_at_glance.get("significant_months") or []:
        for evidence in as_dict(significant).get("events") or []:
            add_label(evidence)
    for top_event in year_at_glance.get("top_events") or []:
        add_label(top_event)
    for forecast in report.get("annual_life_forecasts") or []:
        for evidence in as_dict(forecast).get("key_periods") or []:
            add_label(evidence)
    for point in report.get("major_turning_points") or []:
        row = as_dict(point)
        if str(row.get("significance") or "").casefold() == "contextual" or _is_lunar_node_station(row):
            continue
        add_label(row, label_fields=("title", "evidence"))

    if story:
        personal_story_refs = [
            reference for reference in selected_refs
            if str(reference.get("score_kind") or "personal_natal_contact_strength")
            == "personal_natal_contact_strength"
        ]
        # Add only selected Section 05 references or selected annual contacts
        # from Sections 01/03/04, never an unselected raw event.
        matching: List[Dict[str, Any]] = []
        for event in events:
            if not (
                event.get("natal_body") or event.get("natal")
                or _planner_event_record(event).get("canonical_natal_body")
            ) or is_contextual_calendar_event(event) or _is_lunar_node_station(event):
                continue
            event_date_value = event_date(event)
            event_label = normalized_contact(_planner_event_contact(event))
            selected_in_story = any(
                _planner_evidence_matches_event(reference, event)
                for reference in personal_story_refs
            )
            selected_in_01_or_04 = any(
                date_value == event_date_value
                and (event_label == label or event_label in label or label in event_label)
                for date_value, label in selected_labels
            )
            if selected_in_story or selected_in_01_or_04:
                matching.append(event)
        # A structured story with no personal references is therefore only
        # populated by separately validated Section 01/04 selections.
        return [
            event for event in matching
            if (event.get("natal_body") or event.get("natal") or _planner_event_record(event).get("canonical_natal_body"))
            and not _is_lunar_node_station(event)
            and not is_contextual_calendar_event(event)
        ]

    # Legacy/non-LLM monthly chapters lack structured Section 05 references.
    # In that case, allow only exact contacts already selected by Section 01,
    # Section 02's top-contact list, or a personal Section 04 turning point.
    available_month_key = _planner_month_key(month.get("month"), report_year)
    matching = []
    for event in events:
        if not (
            event.get("natal_body") or event.get("natal")
            or _planner_event_record(event).get("canonical_natal_body")
        ) or is_contextual_calendar_event(event) or _is_lunar_node_station(event):
            continue
        event_date_value = event_date(event)
        if _planner_month_key(event_date_value, report_year) != available_month_key:
            continue
        event_label = normalized_contact(_planner_event_contact(event))
        if any(
            date_value == event_date_value
            and (event_label == label or event_label in label or label in event_label)
            for date_value, label in selected_labels
        ):
            matching.append(event)
    return matching


def _aggregate_house_focus(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts: Counter[int] = Counter()
    for event in events:
        house = _normalize_house(event.get("house"))
        if house:
            counts[house] += 1
    if not counts:
        return []
    max_count = max(counts.values())
    focus = []
    for house, count in counts.most_common():
        keywords = HOUSE_KEYWORDS.get(house, "Key life territory")
        intensity = _intensity_label(count, max_count)
        focus.append({"house": house, "keywords": keywords, "intensity": intensity})
    return focus


def _normalize_house(value: Any) -> Optional[int]:
    if isinstance(value, int):
        return value if 1 <= value <= 12 else None
    if isinstance(value, str):
        match = re.search(r"(\d{1,2})", value)
        if match:
            num = int(match.group(1))
            if 1 <= num <= 12:
                return num
    return None


def _intensity_label(count: int, max_count: int) -> str:
    if max_count <= 0:
        return "Trace"
    ratio = count / max_count
    if ratio >= 0.75:
        return "Primary focus"
    if ratio >= 0.45:
        return "Active"
    if ratio >= 0.25:
        return "Background hum"
    return "Trace"


def _derive_month_themes(month: Dict[str, Any]) -> List[str]:
    events = _gather_month_events(month)
    summary = _summarize_life_areas(events)
    if summary:
        return [part.strip() for part in summary.split(";")[:3] if part.strip()]
    return ["Career", "Relationships", "Inner Growth"]


def _format_top_event_line(event: Dict[str, Any]) -> str:
    date = event.get("date") or "Date TBC"
    title = _strip_markdown(event.get("title") or "Transit")
    theme = event.get("tags") or []
    # Strip markdown from theme tags
    theme_clean = [_strip_markdown(str(t)) for t in theme[:2]] if theme else []
    theme_str = " • ".join(theme_clean) if theme_clean else "Impact"
    score = event.get("score")
    score_str = f" (Score: {score:.2f})" if isinstance(score, (int, float)) else ""
    return f"{date} • {title} • {theme_str}{score_str}"


def _summarize_heatmap(heatmap: List[Dict[str, Any]]) -> str:
    if not heatmap:
        return ""
    hottest = sorted(heatmap, key=lambda item: item.get("score", 0), reverse=True)[:2]
    calm = sorted(heatmap, key=lambda item: item.get("score", 0))[:2]
    hot_months = ", ".join([item.get("label", "") for item in hottest if item.get("label")])
    calm_months = ", ".join([item.get("label", "") for item in calm if item.get("label")])
    return f"Peak windows: {hot_months}. Restoration windows: {calm_months}."


def _summarize_high_score_days(days: List[Dict[str, Any]]) -> str:
    if not days:
        return "Use the callout cards below to time bold moves."
    entries = []
    for day in days[:3]:
        entries.append(_format_transit_sentence(day))
    return " ".join(filter(None, entries))


def _format_transit_sentence(event: Dict[str, Any]) -> str:
    date = event.get("date") or "TBC"
    transit = f"{event.get('transit_body')} {event.get('aspect')} {event.get('natal_body') or ''}".strip()
    summary = _sanitize_bullet_artifacts(event.get("user_friendly_summary") or event.get("raw_note") or "brings a noticeable shift.")
    return f"{date}: {transit} — {summary}"


def _split_do_dont(guidance: str) -> Tuple[str, str]:
    if not guidance:
        return ("Focus on grounding steps.", "Avoid multitasking.")
    parts = re.split(r"do:?", guidance, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[1].strip(), "Hold steady and avoid extremes."
    return guidance[:90], guidance[90:180] or "Skip rash reactions."


def _extract_retrograde_windows(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[str, Dict[str, Any]] = {}
    for event in events:
        note = " ".join(
            filter(
                None,
                [
                    event.get("raw_note"),
                    event.get("user_friendly_summary"),
                    event.get("title"),
                ],
            )
        )
        text = note.lower()
        if "retrograde" not in text and "station" not in text:
            continue
        body = event.get("transit_body") or event.get("title") or "Planet"
        bucket = buckets.setdefault(body, {"start": None, "end": None, "stations": [], "notes": "", "body": body})
        date = event.get("date") or "TBC"
        summary = _sanitize_bullet_artifacts(event.get("user_friendly_summary") or event.get("raw_note") or "")
        if "retrograde" in text:
            bucket["start"] = bucket["start"] or date
            bucket["end"] = date
            if summary:
                bucket["notes"] = summary
        if "station" in text:
            if "retrograde" in text:
                label = "Station retrograde"
            elif "direct" in text:
                label = "Station direct"
            else:
                label = "Station"
            bucket["stations"].append({"date": date, "label": label})
            if "direct" in text:
                bucket["end"] = date
            if "retrograde" in text and not bucket["start"]:
                bucket["start"] = date
    windows = [bucket for bucket in buckets.values() if bucket["start"] or bucket["stations"]]
    return sorted(windows, key=lambda item: item.get("start") or "")


def _format_day_callouts(days: List[Dict[str, Any]], top_n: int) -> List[str]:
    sliced = sorted(days, key=lambda ev: -ev.get("score", 0))[:top_n]
    formatted = []
    for ev in sliced:
        label = _format_transit_sentence(ev)
        clean = _sanitize_bullet_artifacts(label)
        if clean:
            formatted.append(clean)
    return formatted


def _draw_callout_box(
    pdf: canvas.Canvas,
    x: float,
    y: float,
    width: float,
    title: str,
    lines: List[str],
    bg_color: Tuple[float, float, float],
) -> None:
    if not lines:
        return
    box_height = 1.1 * cm + len(lines) * 0.5 * cm
    pdf.setFillColorRGB(*bg_color)
    pdf.roundRect(x, y - box_height, width, box_height, 0.2 * cm, fill=True, stroke=False)
    pdf.setFillColorRGB(*BRAND_COLORS["text_dark"])
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(x + 0.3 * cm, y - 0.6 * cm, title)
    pdf.setFont("Helvetica", 9)
    y -= 1.1 * cm
    for line in lines:
        pdf.drawString(x + 0.3 * cm, y, line[:100])
        y -= 0.45 * cm


def _draw_table_row(
    pdf: canvas.Canvas,
    values: List[str],
    x: float,
    y: float,
    widths: List[float],
    header: bool = False,
) -> None:
    font = "Helvetica-Bold" if header else "Helvetica"
    size = 10 if header else 9
    pdf.setFont(font, size)
    fill = BRAND_COLORS["crimson"] if header else BRAND_COLORS["text_dark"]
    pdf.setFillColorRGB(*fill)
    cursor = x
    for value, width_part in zip(values, widths):
        # Convert value to string first (handles date objects, numbers, etc.)
        value_str = str(value) if value is not None else ""
        pdf.drawString(cursor + 0.1 * cm, y, value_str[:120])
        cursor += width_part


def _format_generated_at(generated_at: str) -> str:
    try:
        dt = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        return f"Generated {dt.strftime('%d %B %Y %H:%M %Z')}"
    except ValueError:
        return f"Generated {generated_at}"


def _compute_weekly_intensity(events: List[Dict[str, Any]], month_label: str) -> List[Tuple[str, int]]:
    buckets: Dict[int, float] = {week: 0.0 for week in range(1, 6)}
    for ev in events:
        event_date = ev.get("date")
        if not event_date:
            continue
        if is_contextual_calendar_event(ev):
            continue
        
        # Handle both string and datetime.date objects
        if isinstance(event_date, str):
            if len(event_date) < 10:
                continue
            try:
                dt = datetime.fromisoformat(event_date[:10])
            except ValueError:
                continue
        elif isinstance(event_date, datetime):
            dt = event_date
        elif isinstance(event_date, date):
            dt = datetime.combine(event_date, datetime.min.time())
        else:
            continue
        week = min(5, (dt.day - 1) // 7 + 1)
        buckets[week] += abs(_safe_event_score(ev))
    ranges = {1: "1-7", 2: "8-14", 3: "15-21", 4: "22-28", 5: "29-end"}
    peak_activity = max(buckets.values(), default=0.0)
    result = []
    for week, total in buckets.items():
        if peak_activity <= 0 or total <= 0:
            result.append((ranges[week], 0))
            continue
        relative_activity = total / peak_activity
        intensity = int(math.floor(relative_activity * 5 + 0.5))
        result.append((ranges[week], min(5, max(1, intensity))))
    return result


def _summarize_life_areas(events: List[Dict[str, Any]]) -> str:
    if not events:
        return ""
    counts: Dict[str, int] = {}
    for ev in events:
        area = _infer_life_area(ev)
        if area:
            counts[area] = counts.get(area, 0) + 1
    if not counts:
        return ""
    strongest = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    active = ", ".join(area.title() for area, _ in strongest[:3])
    quiet = ", ".join(area.title() for area, _ in strongest[-2:])
    return f"Strong: {active}. Quieter: {quiet}."


def _infer_life_area(event: Dict[str, Any]) -> Optional[str]:
    explicit = event.get("life_area")
    if explicit:
        return explicit.lower()
    section = str(event.get("section") or "").casefold()
    if section in _PLANNER_SECTION_AREAS:
        return _PLANNER_SECTION_AREAS[section]
    text = " ".join(
        filter(
            None,
            [event.get("transit_body"), event.get("natal_body"), event.get("user_friendly_summary"), event.get("raw_note")],
        )
    ).lower()
    for area, keywords in LIFE_AREA_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return area
    return None


def _ensure_action_format(action: str) -> str:
    match = re.match(r"(\d{1,2})\s*([A-Za-z]{3,})", action)
    if match:
        return f"{match.group(1)} {match.group(2)} – {action[match.end():].strip()}"
    return action


def _split_month_label(month_label: str) -> Tuple[str, str]:
    if not month_label:
        return ("", "")
    parts = month_label.split()
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return month_label, ""


def _extract_profile(meta: Dict[str, Any]) -> Dict[str, Any]:
    birth = meta.get("birth_info") or {}
    name = meta.get("profile_name") or "Personal Report"
    sun_sign = meta.get("sun_sign") or birth.get("sun_sign") or ""
    birth_date = birth.get("date") or meta.get("birth_date") or "Birth date not provided"
    if meta.get("time_known") is False:
        birth_time = "Birth time unknown"
    else:
        birth_time = birth.get("time") or meta.get("birth_time") or "Birth time not provided"
        if birth_time not in {"Birth time unknown", "Birth time not provided"}:
            birth_time = _format_birth_time_for_cover(
                str(birth_time), str(meta.get("birth_timezone") or ""), str(birth_date)
            )
    birth_place = birth.get("place") or meta.get("birth_place") or "Birthplace not provided"
    year = int(meta.get("target_year") or meta.get("year") or datetime.utcnow().year)
    coordinates = meta.get("birth_coordinates") or {}
    chart_settings = meta.get("chart_settings") or {}
    known_settings = {"zodiac", "house_system", "ayanamsha", "ayanamsa"}
    additional_settings = []
    for key, value in chart_settings.items():
        if key in known_settings or value in (None, ""):
            continue
        label = str(key).replace("_", " ").title()
        additional_settings.append(f"{label}: {value}")
    latitude = coordinates.get("latitude")
    longitude = coordinates.get("longitude")
    formatted_coordinates = None
    if latitude is not None and longitude is not None:
        formatted_coordinates = {
            "latitude": str(latitude),
            "longitude": str(longitude),
        }
    return {
        "name": name,
        "sun_sign": sun_sign,
        "birth_date": birth_date,
        "birth_time": birth_time,
        "time_known": meta.get("time_known", True),
        "birth_place": birth_place,
        "year": year,
        "chart_convention": meta.get("chart_convention") or "",
        "system": str(meta.get("system") or "").lower(),
        "zodiac": str(meta.get("zodiac") or ""),
        "house_system": str(meta.get("house_system") or ""),
        "ayanamsha": str(meta.get("ayanamsha") or ""),
        "birth_time_precision": str(meta.get("birth_time_precision") or ""),
        "birth_time_uncertainty_minutes": meta.get("birth_time_uncertainty_minutes"),
        "birth_coordinates": formatted_coordinates,
        "birth_place_is_coordinates": bool(meta.get("birth_place_is_coordinates")),
        "birth_timezone": str(meta.get("birth_timezone") or ""),
        "additional_chart_settings": additional_settings,
    }


def _format_birth_time_for_cover(time_value: str, timezone_name: str, birth_date: str) -> str:
    """Show the supplied local birth time with its zone abbreviation when available."""
    clean = str(time_value or "").strip()
    if not clean or re.search(r"\s(?:[A-Z]{2,5}|GMT[+-]\d{1,2}(?::\d{2})?)$", clean, re.IGNORECASE):
        return clean
    try:
        parsed_time = datetime.strptime(clean[:8], "%H:%M:%S")
    except ValueError:
        try:
            parsed_time = datetime.strptime(clean[:5], "%H:%M")
        except ValueError:
            return clean
    display = parsed_time.strftime("%H:%M:%S")
    if not timezone_name:
        return display
    try:
        date_value = datetime.strptime(birth_date, "%d %B %Y").date()
        local = datetime.combine(date_value, parsed_time.time()).replace(
            tzinfo=ZoneInfo(timezone_name)
        )
        abbreviation = local.tzname()
    except (ValueError, TypeError, KeyError):
        try:
            abbreviation = datetime.now(ZoneInfo(timezone_name)).tzname()
        except Exception:
            abbreviation = None
    return f"{display} {abbreviation}" if abbreviation else display


def _slugify(value: str, suffix: str = "") -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    if suffix:
        value = f"{value}-{suffix}"
    return value or "section"


__all__ = ["render_enhanced_yearly_pdf"]
