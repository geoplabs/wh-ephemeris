"""Interpret yearly forecast payloads into narrative report sections."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import re
import os
import logging
import threading
from typing import Any, Dict, Iterable, List, Optional, Set

from ..schemas.yearly_forecast_report import (
    EclipseSummary,
    MajorTurningPoint,
    AnnualEvidence,
    AnnualLifeAreaForecast,
    AnnualPlannerRecommendation,
    EventSummary,
    MonthlyActivation,
    MonthlyEvidenceReference,
    MonthlyLifeAreaReading,
    MonthlyPracticalAction,
    MonthlyReaderStory,
    MonthlySection,
    TopEventSummary,
    SignificantMonth,
    YearlyInsight,
    YearAtGlance,
    YearlyForecastReport,
)
from .llm_client import (
    LLMUnavailableError,
    generate_section_text,
    generate_section_text_with_metadata,
)
from .yearly_interpretation_layer import (
    SECTION02_TOP_TRANSIT_LIMIT,
    SECTION04_MAX_TRANSIT_CONTACTS,
    SECTION04_MAX_TRANSITS_PER_MONTH,
    build_canonical_event_registry,
    build_yearly_interpretation_layer,
    canonical_event_id,
    canonical_event_key,
    calculated_event_window_days,
    verified_exact_contact_time,
    _event_target,
    contains_internal_id,
    contains_internal_generator_language,
    is_contextual_calendar_event,
    is_contextual_eclipse_event,
    is_contextual_lunation_event,
    select_monthly_event_cards,
    strip_internal_generator_language,
    unsupported_astrology_facts,
)
from .yearly_natal_interpretation import PLANET_WEIGHTS, SIGN_RULERS
from .report_editorial_quality import sentence_quality_issues

logger = logging.getLogger(__name__)

_ANNUAL_LIFE_AREAS = (
    {"key": "career", "title": "Career", "houses": {6, 10}, "house_priority": [10, 6], "bodies": {"sun", "saturn", "mars", "jupiter", "midheaven", "mc"},
     "focus": "responsibilities, contribution, direction and public work",
     "actions": ["Choose one professional priority and define a practical next step.", "Review responsibilities and follow through on the commitments you control."]},
    {"key": "finance", "title": "Finance", "houses": {2, 8}, "house_priority": [2, 8], "bodies": {"venus", "jupiter", "saturn", "pluto"},
     "focus": "income, spending, savings and shared financial commitments",
     "actions": ["Review recurring costs, savings goals and shared financial obligations.", "Make significant financial decisions from verified figures and terms."]},
    {"key": "love", "title": "Love and close relationships", "houses": {5, 7}, "house_priority": [7, 5], "bodies": {"venus", "moon", "mars", "descendant", "dsc"},
     "focus": "romance, affection, attraction and creative expression through the 5th house, plus reciprocity and one-to-one agreements where the 7th house is linked",
     "actions": ["Make room for affection, shared enjoyment or creative interests, and notice what feels mutual.", "Discuss expectations clearly when a romantic or one-to-one connection needs it."]},
    {"key": "family", "title": "Family and home", "houses": {4}, "house_priority": [4], "bodies": {"moon", "venus", "saturn", "ic"},
     "focus": "home life, family responsibilities and the foundations that support you",
     "actions": ["Review household needs and agree responsibilities before they become urgent.", "Protect time for the home and family commitments that matter to you."]},
    {"key": "health", "title": "Health, energy and routines", "houses": {6}, "house_priority": [6], "bodies": set(),
     "focus": "daily routines, workload and sustainable habits",
     "actions": ["Keep daily routines sustainable and adjust them when your schedule changes.", "Check whether weekly commitments leave enough time for rest and routine maintenance."]},
    {"key": "personal_growth", "title": "Personal growth", "houses": {3, 9, 12}, "house_priority": [9, 3, 12], "theme_house_limit": 1, "bodies": {"mercury", "jupiter", "uranus", "neptune", "pluto", "truenode", "northnode"},
     "focus": "learning, wider perspective, reflection and the ideas you want to develop",
     "actions": ["Choose a learning or reflection goal and give it regular time.", "Turn useful insights into one small experiment you can review."]},
)

# Rate limiting: Max concurrent LLM calls sharing one event loop.
# OpenAI API limits by tier:
# - Tier 1 (Free): 500 RPM = ~8/second
# - Tier 2 ($5+ spent): 3,500 RPM = ~58/second
# - Tier 3 ($50+ spent): 3,500 RPM = ~58/second
# - Tier 4 ($100+ spent): 10,000 RPM = ~166/second
# - Tier 5 ($1000+ spent): 10,000 RPM = ~166/second
#
# For paid service: Set to 50-100 concurrent calls (safe for Tier 2+)
# For production: Increase to 100-200 (Tier 3+)
MAX_CONCURRENT_LLM_CALLS = int(os.getenv("MAX_CONCURRENT_LLM_CALLS", "100"))
_llm_semaphore_attr = "_wh_yearly_llm_semaphore"
_llm_semaphore_creation_lock = threading.Lock()


def _llm_semaphore_for_running_loop() -> asyncio.Semaphore:
    """Return the yearly LLM limiter owned by the current event loop.

    Queued report workers call ``asyncio.run`` for each job, so a module-global
    asyncio.Semaphore can be bound by one job's loop and then reused by the
    next job's new loop. Store one limiter on each loop instead. Coroutines in
    the same loop still share the configured concurrency cap.
    """
    loop = asyncio.get_running_loop()
    semaphore = getattr(loop, _llm_semaphore_attr, None)
    if semaphore is None:
        # A process can host multiple event loops on different threads. Guard
        # creation so tasks using the same loop cannot install separate caps.
        with _llm_semaphore_creation_lock:
            semaphore = getattr(loop, _llm_semaphore_attr, None)
            if semaphore is None:
                semaphore = asyncio.Semaphore(MAX_CONCURRENT_LLM_CALLS)
                setattr(loop, _llm_semaphore_attr, semaphore)
    return semaphore

SUPPORTIVE_ASPECTS = {"trine", "sextile"}
CHALLENGING_ASPECTS = {"square", "opposition", "quincunx"}


def _annual_contact_character(aspect: str | None) -> str:
    """Label contact geometry without promising that outcomes will be good or bad."""
    normalized = str(aspect or "").strip().casefold()
    if normalized in {"trine", "sextile"}:
        return "cooperative"
    if normalized in CHALLENGING_ASPECTS:
        return "demanding"
    if normalized == "conjunction":
        return "blended"
    return "other"

SYSTEM_PROMPT = """You are a renowned astrologer writing for WhatHoroscope, a trusted platform known for empowering, practical astrological guidance.

BRAND VOICE & TONE:
- Empowering, not fatalistic: Frame challenges as opportunities for growth
- Warm & personal: Use second person ("you") and conversational language
- Practical & actionable: Focus on specific steps the reader can take
- Optimistic but realistic: Acknowledge difficulties while emphasizing agency
- Professional but accessible: Avoid overly technical jargon
- Use natural, plain English. Keep sentences direct and grammatically complete.
- Avoid poetic adjective combinations, inflated intensifiers, fragments, and repeated advice.

OUTPUT REQUIREMENTS - MARKDOWN FORMATTING:
- Headings (end at newline, NO closing tag):
  * ### Heading Text (one line only, creates H3 section heading)
  * #### Sub-Heading (one line only, creates H4 sub-section)
  * Always add a BLANK LINE after headings before starting paragraph text

- Paragraphs (use blank lines to separate):
  * Write 2-4 sentences of regular text
  * Press ENTER TWICE (blank line) to start a new paragraph
  * Single newlines within a paragraph will word-wrap together

- Emphasis:
  * **bold text** for key dates (e.g., **January 15**), important insights, theme names
  * Use bold liberally but purposefully

- Lists:
  * - Bullet item (use for action steps, key points)
  * Add blank line before and after bullet lists

EXAMPLE FORMAT:
### Career Highlights
(blank line)
This month brings three major career transits. **Mars enters your 10th house on January 5**, energizing your professional goals.
(blank line)
Around **January 15**, a Full Moon illuminates achievements and completion. This is your moment to shine.
(blank line)
#### Action Steps
(blank line)
- Update your resume and LinkedIn profile before **January 5**
- Schedule a meeting with your manager around **January 15**
- Network at industry events during the third week
(blank line)

- Structure: Clear headings, short paragraphs (2-4 sentences), bullet lists for actions
- Length: Concise and focused (avoid rambling or filler phrases like "Absolutely!", "Here are some...")
- Specificity: Reference specific dates, transits, and life areas when possible

WHAT TO AVOID:
- Fatalistic predictions ("you will...", "this guarantees...")
- Medical advice or diagnoses
- Financial guarantees or investment advice
- Generic advice that could apply to anyone
- Overly dramatic or fear-based language
- Chatbot-style responses ("As you step into...", "Here's what...")

WHAT TO INCLUDE:
- Specific transit dates and their themes
- Concrete action steps tied to the astrology
- Both opportunities and challenges for each area
- Encouragement for the reader's personal agency
- Practical rituals, journaling prompts, or reflection questions"""


_THEMES: Dict[str, Set[str]] = {
    # Work, public role, achievement, status (10th house)
    "career": {
        "mc", "midheaven", "10th house",
        "saturn", "sun", "mars", "jupiter",
        "capricorn",
    },

    # Income, savings, assets, shared money (2nd & 8th houses)
    "money": {
        "2nd house", "8th house",
        "taurus", "scorpio",
        "venus", "pluto", "jupiter",
    },

    # Dating, romance, partnership, one-to-one relationships (7th house)
    "love": {
        "venus", "moon",
        "7th house", "descendant",
        "juno",
        "libra",
    },

    # Family, home, living situation, roots, parents (4th house)
    "home_family": {
        "4th house", "ic",
        "cancer", "moon",
        "north node in 4th", "south node in 10th",
    },

    # Friendships, networks, community, future goals, social circles (11th house)
    "community_goals": {
        "11th house",
        "aquarius",
        "uranus", "jupiter", "saturn",
    },

    # Creativity, children, hobbies, pleasure, self-expression (5th house)
    "creativity_children": {
        "5th house",
        "leo", "sun", "venus",
    },

    # Health, routines, work habits, service, daily life (6th house)
    "health_routines": {
        "6th house",
        "virgo",
        "chiron", "mars", "saturn",
        "ascendant",
    },

    # Mindset, communication, siblings, short trips, learning (3rd house)
    "mindset_communication": {
        "3rd house",
        "mercury", "gemini",
    },

    # Study, travel, publishing, beliefs, higher education (9th house)
    "study_travel": {
        "9th house",
        "sagittarius",
        "jupiter",
    },

    # Inner work, subconscious, rest, retreat, spirituality (12th house)
    "inner_spiritual": {
        "12th house",
        "pisces",
        "neptune", "pluto",
        "true node", "south node",
    },

    # Tech, disruption, innovation, experimentation, sudden change
    "innovation": {
        "uranus",
        "aquarius",
        "mercury",
    },
}


def classify_event(event: Dict[str, Any]) -> Set[str]:
    """Assign high-level themes to an event using simple heuristics."""

    themes: Set[str] = set()
    note = (event.get("note") or "").lower()
    bodies = {str(event.get("transit_body", "")).lower(), str(event.get("natal_body", "")).lower()}
    for theme, markers in _THEMES.items():
        if bodies & markers:
            themes.add(theme)
    # Career & public life
    if any(tok in note for tok in ["career", "work", "job", "promotion", "profession", "status", "reputation", "authority", "boss", "achievement"]):
        themes.add("career")

    # Money & resources
    if any(tok in note for tok in ["money", "income", "finance", "salary", "wealth", "assets", "savings", "investment", "debt", "inheritance"]):
        themes.add("money")

    # Love & romance
    if any(tok in note for tok in ["love", "romance", "dating", "attraction", "partner", "soulmate", "marriage", "commitment", "relationship", "intimacy"]):
        themes.add("love")

    # Home & family
    if any(tok in note for tok in ["home", "family", "parent", "mother", "father", "property", "living", "domestic", "roots", "foundation"]):
        themes.add("home_family")

    # Community & future goals
    if any(tok in note for tok in ["friend", "friendship", "network", "community", "group", "social", "circle", "future", "aspiration", "hope"]):
        themes.add("community_goals")

    # Creativity & children
    if any(tok in note for tok in ["creative", "creativity", "child", "children", "hobby", "fun", "pleasure", "joy", "expression", "art"]):
        themes.add("creativity_children")

    # Health & routines
    if any(tok in note for tok in ["health", "vitality", "wellness", "routine", "habit", "service", "work", "daily", "diet", "exercise"]):
        themes.add("health_routines")

    # Mindset & communication
    if any(tok in note for tok in ["think", "thought", "mindset", "communicate", "communication", "sibling", "neighbor", "learn", "study", "teach"]):
        themes.add("mindset_communication")

    # Study & travel
    if any(tok in note for tok in ["travel", "journey", "adventure", "explore", "belief", "philosophy", "education", "publish", "abroad", "foreign"]):
        themes.add("study_travel")

    # Inner & spiritual
    if any(tok in note for tok in ["spiritual", "intuition", "dream", "subconscious", "meditation", "retreat", "solitude", "karma", "healing", "psychic"]):
        themes.add("inner_spiritual")

    # Innovation & change
    if any(tok in note for tok in ["change", "innovation", "technology", "tech", "disrupt", "reinvent", "pivot", "sudden", "unexpected", "revolution"]):
        themes.add("innovation")
    return themes or {"general"}


_MONTHLY_HOUSE_THEME = {
    2: "money", 3: "mindset_communication", 4: "home_family",
    5: "creativity_children", 6: "health_routines", 7: "love",
    8: "money", 9: "study_travel", 10: "career",
    11: "community_goals", 12: "inner_spiritual",
}


def _birth_time_is_unknown(natal_chart: Dict[str, Any]) -> bool:
    precision = re.sub(
        r"[^a-z0-9]+", "_",
        str(natal_chart.get("birth_time_precision") or "").casefold(),
    ).strip("_")
    return natal_chart.get("time_known") is False or precision in {
        "unknown", "unknown_time", "time_unknown", "date_only", "not_known", "not_provided",
    }


def _birth_time_is_approximate(natal_chart: Dict[str, Any]) -> bool:
    precision = re.sub(
        r"[^a-z0-9]+", "_",
        str(natal_chart.get("birth_time_precision") or "").casefold(),
    ).strip("_")
    return "approx" in precision or precision in {"estimated", "uncertain"}


def _event_natal_context(event: Dict[str, Any], natal_chart: Dict[str, Any]) -> str:
    target = str(event.get("natal_body") or "").strip().casefold()
    positions = {
        str(row.get("name") or "").casefold(): row
        for row in natal_chart.get("positions") or []
        if isinstance(row, dict)
    }
    position = positions.get(target)
    if position:
        sign = str(position.get("sign") or "").strip()
        house = position.get("house") if not _birth_time_is_unknown(natal_chart) else None
        house_text = f"house {house}" if house is not None else ""
        if house is not None and _birth_time_is_approximate(natal_chart):
            house_text += " (provisional)"
        placement = ", ".join(
            part for part in (sign, house_text) if part
        )
        return f"Natal {event.get('natal_body')} in {placement}" if placement else ""

    angle_key = {
        "asc": "ascendant", "ascendant": "ascendant",
        "mc": "mc", "midheaven": "mc",
    }.get(target)
    angle = (natal_chart.get("angles") or {}).get(angle_key) if angle_key else None
    if angle and not _birth_time_is_unknown(natal_chart):
        sign = str(angle.get("sign") or "").strip()
        provisional = " (provisional)" if _birth_time_is_approximate(natal_chart) else ""
        return f"Natal {angle.get('name') or event.get('natal_body')} in {sign}{provisional}" if sign else ""
    return ""


def _primary_monthly_event_theme(
    event: Dict[str, Any], themes: Set[str], natal_chart: Dict[str, Any]
) -> str:
    explicit = str(event.get("section") or "").casefold()
    allowed = {
        "career", "money", "love", "home_family", "community_goals",
        "creativity_children", "health_routines", "mindset_communication",
        "study_travel", "inner_spiritual", "innovation", "general",
    }
    if explicit in allowed:
        return explicit

    context = _event_natal_context(event, natal_chart)
    match = re.search(r"house\s+(\d{1,2})", context.casefold())
    if match:
        house_theme = _MONTHLY_HOUSE_THEME.get(int(match.group(1)))
        if house_theme:
            return house_theme

    note = str(event.get("note") or "").casefold()
    note_groups = (
        ("money", ("income", "salary", "money", "finance", "savings", "resources")),
        ("career", ("career", "profession", "work", "job", "promotion", "reputation")),
        ("love", ("relationship", "romance", "partner", "agreement", "collaboration")),
        ("home_family", ("home", "family", "parent", "roots", "domestic")),
        ("health_routines", ("routine", "health", "service", "daily work", "wellness")),
        ("study_travel", ("study", "learning", "travel", "foreign", "education")),
        ("mindset_communication", ("communication", "writing", "speaking", "ideas")),
        ("creativity_children", ("creative", "art", "children", "self-expression")),
        ("community_goals", ("network", "friends", "community", "long-term goals")),
        ("inner_spiritual", ("reflection", "behind the scenes", "solitude", "inner")),
        ("innovation", ("innovation", "technology", "disruption", "experimentation")),
    )
    for theme, markers in note_groups:
        if theme in themes and any(marker in note for marker in markers):
            return theme

    theme_order = (
        "career", "money", "love", "home_family", "health_routines",
        "study_travel", "mindset_communication", "creativity_children",
        "community_goals", "inner_spiritual", "innovation", "general",
    )
    return next((theme for theme in theme_order if theme in themes), "general")


def _event_summary(
    event: Dict[str, Any],
    natal_chart: Optional[Dict[str, Any]] = None,
    interpretation_record: Optional[Dict[str, Any]] = None,
) -> EventSummary:
    natal_chart = natal_chart or {}
    themes = classify_event(event)
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    event_type = str(event.get("event_type") or event.get("type") or details.get("event_type") or "transit")
    target_info = _event_target(event)
    point_type = str(target_info.get("type") or "planet").casefold()
    midpoint_of = str(target_info.get("midpoint_of") or "").strip()
    midpoint_axis = bool(target_info.get("midpoint_axis"))
    target = str(target_info.get("label") or "").strip()
    raw_note = str(event.get("note") or "")
    if point_type == "midpoint":
        # Engine tags such as "[midpoint]" are metadata. Keep the customer
        # label explicit without exposing the tag or treating components as
        # separate natal planets.
        raw_note = f"{event.get('transit_body')} {event.get('aspect')} to the {target}"
    return EventSummary(
        date=dt.date.fromisoformat(str(event.get("date"))),
        transit_body=str(event.get("transit_body")),
        natal_body=target or None,
        natal_point_type=point_type or "planet",
        midpoint_of=midpoint_of or None,
        midpoint_axis=midpoint_axis,
        event_type=event_type,
        stream=str(event.get("stream") or "transit"),
        aspect=event.get("aspect"),
        score=float(event.get("score", 0.0)),
        ranking_score=float(event.get("ranking_score", event.get("score", 0.0))),
        raw_note=raw_note,
        section=str((interpretation_record or {}).get("primary_topic") or _primary_monthly_event_theme(event, themes, natal_chart)),
        user_friendly_summary=raw_note,
        natal_context="" if point_type == "midpoint" else _event_natal_context(event, natal_chart),
        interpretation_record=interpretation_record or {},
        canonical_event_id=canonical_event_id(event),
    )


def _western_month_buckets_from_raw_events(
    raw_events: List[Dict[str, Any]],
    *,
    target_year: str,
    natal_chart: Dict[str, Any],
    fallback_months: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Build report candidates from the complete event pool, before API caps.

    The calculation endpoint keeps its legacy, capped, transit-only ``months``
    output. The personalized report uses this internal view so complementary
    methods and contacts omitted by that output cap remain eligible for their
    own report-level ranking.
    """
    month_keys = {
        key for key in fallback_months
        if not target_year or str(key).startswith(str(target_year))
    }
    if target_year:
        month_keys.update(f"{target_year}-{month:02d}" for month in range(1, 13))
    months: Dict[str, List[Dict[str, Any]]] = {key: [] for key in month_keys}
    candidates_by_key: Dict[tuple, Dict[str, Any]] = {}
    for source in raw_events:
        if not isinstance(source, dict):
            continue
        stream = str(source.get("stream") or "transit").casefold()
        event_type = str(
            source.get("event_type") or source.get("type")
            or (source.get("details") or {}).get("event_type") or "transit"
        ).casefold()
        details = source.get("details") if isinstance(source.get("details"), dict) else {}
        score_kind = str(source.get("score_kind") or details.get("score_kind") or "").casefold()
        is_report_contact = (
            (stream == "transit" and event_type not in {"station", "house_blueprint"})
            or (stream == "progressed" and event_type in {"progression", "solar_arc"})
            or (stream == "solar_return" and event_type == "solar_return_aspect")
        )
        if not is_report_contact or score_kind == "structural_context":
            continue
        event_date = _turning_point_date(source)
        if not event_date or (target_year and str(event_date.year) != str(target_year)):
            continue
        if natal_chart.get("time_known") is False and _event_requires_birth_time(source):
            continue
        normalized = {**source, "date": event_date.isoformat()}
        key = canonical_event_key(normalized)
        existing = candidates_by_key.get(key)
        if existing is None:
            candidates_by_key[key] = normalized
            continue
        try:
            candidate_rank = float(normalized.get("ranking_score", normalized.get("score", 0)) or 0)
            existing_rank = float(existing.get("ranking_score", existing.get("score", 0)) or 0)
        except (TypeError, ValueError, OverflowError):
            candidate_rank, existing_rank = 0.0, 0.0
        if candidate_rank > existing_rank:
            candidates_by_key[key] = normalized

    for event in candidates_by_key.values():
        key = str(event["date"])[:7]
        months.setdefault(key, []).append(event)
    def rank_value(event: Dict[str, Any]) -> float:
        try:
            value = float(event.get("ranking_score", event.get("score", 0)) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return value if math.isfinite(value) else 0.0

    for events in months.values():
        events.sort(key=lambda event: (
            str(event.get("date") or ""),
            str(event.get("stream") or "transit"),
            -abs(rank_value(event)),
        ))
    return months


def _event_display_target(event: Dict[str, Any]) -> str:
    target = _event_target(event)
    label = str(target.get("label") or "").strip()
    if label:
        return label
    if is_contextual_eclipse_event(event):
        return "contextual eclipse"
    return "calculated event"


def _top_event_title(event: Dict[str, Any]) -> str:
    event_type = str(event.get("event_type") or event.get("type") or "").casefold()
    if is_contextual_eclipse_event(event):
        body = str(event.get("transit_body") or "").casefold()
        note = str(event.get("note") or "").casefold()
        family = "Solar" if body in {"sun", "sol"} or "solar" in note else "Lunar" if body in {"moon", "luna"} or "lunar" in note else ""
        return f"{family} eclipse" if family else "Contextual eclipse"
    if is_contextual_lunation_event(event):
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        phase_info = details.get("lunar_phase_info") if isinstance(details.get("lunar_phase_info"), dict) else {}
        phase = str(phase_info.get("phase_name") or details.get("phase_name") or "").replace("_", " ").strip()
        return (phase if phase.endswith("moon") else f"{phase} moon").title() if phase else "Lunar phase"
    transit = str(event.get("transit_body") or "Calculated")
    target = _event_display_target(event)
    if target == "calculated event":
        return f"{transit} {event.get('aspect') or 'event'}"
    return f"{transit} to {target}"


def _shared_interpretation_text(event: Any) -> str:
    """Return the canonical reading for an event, with a legacy fallback.

    Western yearly sections use this helper so a contact is not given one
    shared reading and a second, potentially conflicting engine narrative.
    The fallback keeps older direct callers and the Vedic path compatible.
    """
    record = getattr(event, "interpretation_record", None)
    if not isinstance(record, dict) and isinstance(event, dict):
        record = event.get("interpretation_record")
    if isinstance(record, dict):
        canonical = strip_internal_generator_language(
            re.sub(r"\s+", " ", str(record.get("canonical_interpretation") or ""))
        )
        if canonical:
            return canonical
    if isinstance(event, dict):
        return str(event.get("user_friendly_summary") or event.get("note") or event.get("raw_note") or "").strip()
    return strip_internal_generator_language(str(
        getattr(event, "user_friendly_summary", "")
        or getattr(event, "raw_note", "")
        or getattr(event, "summary", "")
        or ""
    ).strip())


def _build_heatmap(months: Dict[str, List[EventSummary]]) -> List[Dict[str, Any]]:
    """Summarize ordinary transit activity, keeping supplemental methods separate."""
    heatmap = []
    for month, events in months.items():
        transit_events = [ev for ev in events if str(ev.stream or "transit").casefold() == "transit"]
        intensity = sum(abs(ev.score) for ev in transit_events)
        peak_score = max((ev.score for ev in transit_events), default=0.0)
        heatmap.append({"month": month, "intensity": intensity, "peak_score": peak_score})
    return sorted(heatmap, key=lambda item: item["month"])


def _extract_eclipses(events: Iterable[EventSummary]) -> List[EclipseSummary]:
    """Extract eclipse/lunation events WITH our calculated interpretations.

    The engine already calculates the astrological interpretation in ev.raw_note.
    We extract sign/house from the event data and keep that interpretation as
    guidance; an enabled LLM may rephrase it for readability.
    """
    eclipses: List[EclipseSummary] = []
    for ev in events:
        note = ev.raw_note.lower()
        aspect_lower = (ev.aspect or "").lower()

        # Check if this is an eclipse or lunation event
        is_eclipse_event = (
            "eclipse" in aspect_lower or
            "eclipse" in note or
            "lunar_phase" in aspect_lower or
            "new moon" in note or
            "full moon" in note
        )

        if not is_eclipse_event:
            continue

        # Extract sign from transit_body (e.g., "Sun in Aries" -> "Aries")
        sign = None
        if " in " in ev.transit_body:
            parts = ev.transit_body.split(" in ")
            if len(parts) == 2:
                sign = parts[1].strip()

        # Use section as house/life area (this is calculated by classify_event)
        house = ev.section or None

        # Determine kind with better classification
        kind = "lunar_phase"  # Default

        if "solar eclipse" in note:
            kind = next((label for token, label in (
                ("hybrid solar eclipse", "Hybrid Solar Eclipse"),
                ("annular solar eclipse", "Annular Solar Eclipse"),
                ("total solar eclipse", "Total Solar Eclipse"),
                ("partial solar eclipse", "Partial Solar Eclipse"),
            ) if token in note), "Solar Eclipse")
        elif "lunar eclipse" in note:
            kind = next((label for token, label in (
                ("total lunar eclipse", "Total Lunar Eclipse"),
                ("partial lunar eclipse", "Partial Lunar Eclipse"),
                ("penumbral lunar eclipse", "Penumbral Lunar Eclipse"),
            ) if token in note), "Lunar Eclipse")
        elif "eclipse" in aspect_lower:
            # Check transit_body to determine if solar or lunar
            if "sun" in ev.transit_body.lower():
                kind = "Solar Eclipse"
            elif "moon" in ev.transit_body.lower():
                kind = "Lunar Eclipse"
            else:
                kind = "Eclipse"
        elif "new moon" in note:
            kind = "New Moon"
        elif "full moon" in note:
            kind = "Full Moon"
        elif "lunar_phase" in aspect_lower:
            # Try to determine from transit_body or note
            if "new moon" in ev.transit_body.lower():
                kind = "New Moon"
            elif "full moon" in ev.transit_body.lower():
                kind = "Full Moon"

        # Use OUR calculated interpretation (from engine), not LLM-generated content
        # The raw_note contains the astrological calculation - this is TRUTH
        guidance = ev.user_friendly_summary or ev.raw_note

        eclipse = EclipseSummary(
            date=ev.date,
            kind=kind,
            sign=sign,
            house=house,
            guidance=guidance,  # OUR calculated interpretation from engine
        )

        eclipses.append(eclipse)

        # LOG each eclipse extraction for debugging
        logger.debug(
            f"ECLIPSE_EXTRACTED: {ev.date} kind={kind} sign={sign} house={house} " +
            f"aspect={ev.aspect} transit={ev.transit_body} note_preview={ev.raw_note[:50]}"
        )

    logger.info(f"TOTAL_ECLIPSES_EXTRACTED: {len(eclipses)}")
    return eclipses


def build_year_overview_prompt(meta: Dict[str, Any], top_events: List[TopEventSummary], heatmap: List[Dict[str, Any]]) -> str:
    year = meta.get("target_year", "this year")
    top_3_events = [f"- {e.title} on {e.date}: {e.summary} (score: {e.score:.2f})" for e in top_events[:3]]
    peak_months = sorted(heatmap, key=lambda x: x["intensity"], reverse=True)[:3]

    return f"""Write a Year at a Glance overview for {year}. This is the opening section of the annual report.

KEY EVENTS (top 3):
{chr(10).join(top_3_events)}

INTENSITY PEAKS:
- Most active months: {', '.join([m['month'] for m in peak_months])}

INSTRUCTIONS:
- Start with a welcoming, empowering opening (2-3 sentences)
- Add a blank line, then highlight the 2-3 major themes or turning points of the year
- Use ### for section headings if needed
- Add blank lines between paragraphs for readability
- Keep total length to 200-250 words
- End with an encouraging note about the reader's ability to navigate the year"""


def _event_contact(event: EventSummary) -> str:
    parts = [event.transit_body]
    if event.aspect:
        parts.append(event.aspect)
    if event.natal_body:
        parts.append(event.natal_body)
    return " ".join(parts)


def _annual_event_contact(event: EventSummary) -> str:
    """Give Section 01 clean labels for calendar events without natal targets."""
    record = event.interpretation_record or {}
    if str(record.get("event_type") or "").casefold() == "contextual_eclipse":
        label = str(event.raw_note or "").strip()
        if "eclipse" in label.casefold():
            return label
        return "Eclipse"
    if is_contextual_lunation_event(event):
        note = str(event.raw_note or "").casefold()
        for label in ("New Moon", "Full Moon", "First Quarter Moon", "Last Quarter Moon"):
            if label.casefold() in note:
                return label
        return "Lunar phase"
    contact = _event_contact(event)
    method_label = str(record.get("method_label") or "").strip()
    return f"{method_label}: {contact}" if method_label else contact


def _event_requires_birth_time(event: Dict[str, Any]) -> bool:
    """Return whether an event depends on birth-time angles or house cusps."""
    stream = str(event.get("stream") or "").casefold()
    event_type = str(event.get("type") or "").casefold()
    aspect = str(event.get("aspect") or "").casefold()
    target = str(event.get("natal_body") or "").strip().casefold()
    if stream == "houses" or event_type in {"house_change", "house_blueprint"}:
        return True
    if aspect in {"house_change", "house_setup"}:
        return True
    if target.startswith("house "):
        return True
    return target in {
        "moon", "asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imum coeli",
    }


_TURNING_POINT_MAJOR_ASPECTS = {
    "conjunction", "opposition", "square", "trine", "sextile", "quincunx",
}
_TURNING_POINT_HOUSE_THEMES = {
    1: "Identity and self-direction",
    2: "Income, resources and values",
    3: "Communication, learning and local connections",
    4: "Home, family and foundations",
    5: "Creativity and self-expression",
    6: "Daily work, routines and service",
    7: "Partnerships, clients and agreements",
    8: "Shared resources and significant changes",
    9: "Higher learning, travel and wider perspectives",
    10: "Career, responsibility and public role",
    11: "Networks, allies and long-term aims",
    12: "Rest, reflection and work behind the scenes",
}
_TURNING_POINT_BODY_THEMES = {
    "sun": "purpose, confidence and visibility",
    "moon": "needs, habits and responsiveness",
    "mercury": "communication, information and learning",
    "venus": "relationships, values and cooperation",
    "mars": "initiative, effort and boundaries",
    "jupiter": "growth, learning and perspective",
    "saturn": "responsibility, structure and sustained effort",
    "uranus": "independence, change and experimentation",
    "neptune": "imagination, ideals and discernment",
    "pluto": "deep change, control and renewal",
    "chiron": "learning through difficulty and support",
}
_TURNING_POINT_AREA_ACTIONS = {
    1: "test the next step against your priorities and available capacity",
    2: "compare costs, income and available resources before committing",
    3: "confirm important details in writing and check that everyone understands them",
    4: "check how the choice affects home, family or other foundations",
    5: "set a clear scope and date to review progress on the creative work",
    6: "review workload, routines and available support before taking on more",
    7: "agree responsibilities and terms directly with the other party",
    8: "confirm shared costs, obligations and decision rights before committing",
    9: "verify travel, study and qualification requirements before setting a date",
    10: "clarify responsibilities, decision authority and how success will be assessed",
    11: "ask professional contacts for specific information and define the next milestone",
    12: "plan the behind-the-scenes work, time commitments and recovery needed",
}


def _turning_point_contact_action(
    house: Optional[int],
    transit_theme: Optional[str],
    natal_theme: Optional[str],
    fallback: str,
) -> str:
    """Make Section 04's practical prompt specific to its chart link.

    The house sets the life area, while the contact's planetary themes shape
    the suggested check. This is deterministic editorial guidance only; it
    does not affect event calculation, ranking, timing, or classification.
    """
    moving = (transit_theme or "").casefold()
    natal = (natal_theme or "").casefold()
    if house == 1:
        if "independence" in moving:
            return "test one change to your usual approach and keep an option to revise it"
        if "imagination" in moving:
            return "name the ideal guiding the choice, then check it against current priorities"
    elif house == 9:
        if "responsibility" in moving:
            return "set time and cost limits for a study or travel plan"
        if "growth" in moving:
            return "choose one learning or travel goal that fits your schedule and available support"
    elif house == 10:
        if "deep change" in moving:
            return "review decision rights and identify which responsibility needs renegotiation"
        if "growth" in moving and "responsibility" in natal:
            return "compare a proposed expansion with available time, authority and support"
        if "responsibility" in moving:
            return "agree on one measurable role milestone and who will support it"
    elif house == 12:
        if "growth" in moving and "communication" in natal:
            return "set a time limit for private research and record the information needed to decide"
        if "responsibility" in moving and "imagination" in natal:
            return "set boundaries around private work and protect time for recovery"
    return fallback


def _turning_point_date(event: Dict[str, Any]) -> Optional[dt.date]:
    # Timeline timestamps are already localized to the request's forecast
    # timezone. Prefer them over the UTC date retained by older event payloads.
    for value in (event.get("timestamp"), event.get("date")):
        if not value:
            continue
        try:
            text = str(value)
            if "T" in text:
                parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
                return parsed.date()
            return dt.date.fromisoformat(text[:10])
        except (TypeError, ValueError):
            continue
    return None


def _turning_point_time_label(value: Any) -> str:
    """Format a verified local event timestamp without losing its UTC offset."""
    try:
        parsed = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return ""
    offset = parsed.strftime("%z")
    if len(offset) == 5:
        offset = f"{offset[:3]}:{offset[3:]}"
    return f"{parsed.day} {parsed.strftime('%b %Y')} at {parsed.strftime('%H:%M')} (UTC{offset})"


def _turning_point_eclipse_metadata(
    event: Dict[str, Any],
) -> tuple[str, str]:
    """Return normalized eclipse family and subtype from calculated metadata."""
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    nested = details.get("eclipse_info") if isinstance(details.get("eclipse_info"), dict) else {}
    category_value = (
        details.get("eclipse_category")
        or nested.get("eclipse_category")
        or event.get("eclipse_category")
    )
    category = str(category_value or "").casefold().replace("_", " ").strip()
    body = str(event.get("transit_body") or "").casefold().replace(" ", "")
    note = " ".join((
        str(details.get("note") or ""),
        str(details.get("description") or ""),
        str(nested.get("description") or ""),
    )).casefold()
    if category.startswith("solar") or "solar eclipse" in note:
        family = "Solar"
    elif category.startswith("lunar") or "lunar eclipse" in note:
        family = "Lunar"
    elif body in {"sun", "sol"}:
        family = "Solar"
    elif body in {"moon", "luna"}:
        family = "Lunar"
    else:
        family = ""

    subtype_text = " ".join(str(value or "") for value in (
        details.get("eclipse_type"), nested.get("eclipse_type"),
        event.get("eclipse_type"), note,
    )).casefold().replace("_", " ").strip()
    subtype = next((candidate for candidate in (
        "hybrid", "annular", "penumbral", "total", "partial",
    ) if candidate in subtype_text), "")
    if family == "Solar" and subtype == "penumbral":
        subtype = ""
    if family == "Lunar" and subtype in {"annular", "hybrid"}:
        subtype = ""
    return family, subtype


def _is_lunar_node_station(body: str) -> bool:
    normalized = "".join(ch for ch in str(body).casefold() if ch.isalnum())
    if normalized in {
        "node", "truenode", "meannode", "northnode", "southnode",
        "ascendingnode", "descendingnode", "lunarnode", "rahu", "ketu", "rahuketu",
    }:
        return True
    return "node" in normalized and any(
        marker in normalized
        for marker in ("true", "mean", "north", "south", "ascending", "descending", "lunar")
    )


def _turning_point_house_for_longitude(
    natal_chart: Dict[str, Any], longitude: Any
) -> Optional[int]:
    """Resolve a transit longitude to the supplied chart's calculated house."""
    if natal_chart.get("time_known") is False:
        return None
    try:
        target = float(longitude) % 360.0
    except (TypeError, ValueError, OverflowError):
        return None
    houses = {
        int(row["number"]): float(row["cusp_longitude"]) % 360.0
        for row in natal_chart.get("houses") or []
        if isinstance(row, dict)
        and str(row.get("number", "")).isdigit()
        and row.get("cusp_longitude") is not None
    }
    if set(houses) != set(range(1, 13)):
        return None
    for number in range(1, 13):
        start = houses[number]
        end = houses[1 if number == 12 else number + 1]
        span = (end - start) % 360.0
        offset = (target - start) % 360.0
        if offset < span or (span == 0.0 and offset == 0.0):
            return number
    return None


def _turning_point_areas(
    event: Dict[str, Any], natal_chart: Dict[str, Any], *, use_transit_house: bool = False
) -> List[str]:
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    if use_transit_house:
        longitude = details.get("transit_longitude", event.get("transit_longitude"))
        house = _turning_point_house_for_longitude(natal_chart, longitude)
        if house:
            return [f"House {house}: {_TURNING_POINT_HOUSE_THEMES[house]}"]
        sign = details.get("transit_sign") or event.get("transit_sign")
        if natal_chart.get("time_known") is False:
            return [
                f"Transit sign: {sign}; house focus omitted because the birth time is unknown."
            ] if sign else ["House focus omitted because the birth time is unknown."]
        return [f"Transit sign: {sign}. House placement was not available in the chart data."] if sign else [
            "No reliable house area was available in the chart data."
        ]

    target = str(event.get("natal_body") or "").strip()
    target_key = target.casefold()
    time_known = natal_chart.get("time_known") is not False
    if not time_known and target_key in {
        "mc", "midheaven", "asc", "ascendant", "dsc", "descendant", "ic", "imum coeli"
    }:
        return ["Angle-based area omitted because the birth time is unknown."]
    if target_key in {"mc", "midheaven"}:
        return ["Midheaven: public role, direction and reputation"]
    if target_key in {"asc", "ascendant"}:
        return ["Ascendant: approach, presence and self-direction"]
    if target_key in {"dsc", "descendant"}:
        return ["Descendant: one-to-one relationships and agreements"]
    if target_key in {"ic", "imum coeli"}:
        return ["IC: home, family and personal foundations"]

    positions = {
        str(row.get("name") or "").casefold(): row
        for row in natal_chart.get("positions") or []
        if isinstance(row, dict)
    }
    position = positions.get(target_key)
    body_theme = _TURNING_POINT_BODY_THEMES.get(target_key)
    area_parts = []
    if time_known and position and position.get("house") is not None:
        try:
            house = int(position["house"])
        except (TypeError, ValueError):
            house = None
        if house in _TURNING_POINT_HOUSE_THEMES:
            area_parts.append(f"House {house}: {_TURNING_POINT_HOUSE_THEMES[house]}")
    if body_theme:
        area_parts.append(f"Natal {target}: {body_theme}")
    elif target and target not in {"—", "-"}:
        area_parts.append(f"Natal {target}")
    if not time_known and target_key == "moon":
        return ["This contact is omitted because it depends on an unknown birth time."]
    if not area_parts:
        return ["Natal chart area was not available for this contact."]
    if not time_known:
        area_parts.append("House placement omitted because the birth time is unknown")
    return area_parts


def _turning_point_min_strength(raw_result: Dict[str, Any]) -> float:
    """Read the same event cutoff used by the calculation engine."""
    meta = raw_result.get("meta") if isinstance(raw_result.get("meta"), dict) else {}
    options = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    detection = options.get("detection") if isinstance(options.get("detection"), dict) else {}
    try:
        value = float(detection.get("min_strength", 0.6))
    except (TypeError, ValueError, OverflowError):
        return 0.6
    return value if math.isfinite(value) else 0.6


def _turning_point_raw_event_floor(raw_result: Dict[str, Any]) -> float:
    """Return the calculation engine's early-drop floor for non-transit methods."""
    meta = raw_result.get("meta") if isinstance(raw_result.get("meta"), dict) else {}
    options = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    performance = options.get("performance") if isinstance(options.get("performance"), dict) else {}
    try:
        value = float(performance.get("early_drop_below_score", 0.35))
    except (TypeError, ValueError, OverflowError):
        return 0.35
    return value if math.isfinite(value) else 0.35


def _turning_point_window_days(event: Dict[str, Any]) -> Optional[float]:
    """Use only an explicit calculated window or duration for yearly ranking."""
    duration = calculated_event_window_days(event)
    if duration is not None:
        return duration
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    start = (
        event.get("window_start_date") or event.get("window_start")
        or details.get("window_start_date") or details.get("window_start")
    )
    end = (
        event.get("window_end_date") or event.get("window_end")
        or details.get("window_end_date") or details.get("window_end")
    )
    try:
        start_date = dt.date.fromisoformat(str(start)[:10])
        end_date = dt.date.fromisoformat(str(end)[:10])
    except (TypeError, ValueError):
        return None
    return max(0.0, float((end_date - start_date).days))


def _turning_point_annual_importance(
    event: Dict[str, Any],
    interpretation_record: Optional[Dict[str, Any]] = None,
    *,
    exact_pass_count: int = 1,
    natal_chart: Optional[Dict[str, Any]] = None,
) -> float:
    """Rank year-scale importance separately from a contact's orb strength.

    The score favors slower transits, direct natal-house/rulership links,
    meaningful targets, calculated duration, and verified repeat passes. Raw
    contact strength is only a small tie-breaker, so a brief exact contact
    cannot outrank a sustained personal influence solely through orb closeness.
    """
    record = interpretation_record if isinstance(interpretation_record, dict) else {}
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    body = re.sub(r"[^a-z0-9]+", "", str(event.get("transit_body") or "").casefold())
    target = re.sub(r"[^a-z0-9]+", "", str(event.get("natal_body") or "").casefold())
    body_weight = {
        "pluto": 3.5, "uranus": 3.2, "neptune": 3.0, "saturn": 3.0,
        "jupiter": 2.8, "mars": 1.25, "sun": 0.65, "moon": 0.05,
        "venus": 0.65, "mercury": 0.65, "chiron": 1.1,
        "truenode": 0.9, "meannode": 0.85, "northnode": 0.9,
        "southnode": 0.75,
    }.get(body, 0.5)
    aspect = str(event.get("aspect") or "").casefold()
    aspect_weight = {
        "conjunction": 0.8, "opposition": 0.8, "square": 0.8,
        "trine": 0.65, "sextile": 0.65, "quincunx": 0.45,
    }.get(aspect, 0.25)
    angle_targets = {"asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imumcoeli"}
    if target in angle_targets:
        target_weight = 1.8
    elif target in {"sun", "moon"}:
        target_weight = 1.45
    elif target:
        target_weight = 0.55
    else:
        target_weight = 0.0

    # A direct contact to a planet in a consequential natal house deserves a
    # modest year-scale relevance adjustment. This is separate from orb
    # strength and is omitted when houses cannot be trusted (unknown birth
    # time). It helps a verified contact to a career-house occupant compete
    # fairly with a generic angle contact without making the house alone a
    # prediction.
    house_relevance_weight = 0.0
    if isinstance(natal_chart, dict) and natal_chart.get("time_known") is not False and target:
        positions = natal_chart.get("positions") or []
        for position in positions:
            if not isinstance(position, dict):
                continue
            position_name = re.sub(
                r"[^a-z0-9]+", "", str(position.get("name") or "").casefold()
            )
            if position_name != target:
                continue
            try:
                natal_house = int(position.get("house"))
            except (TypeError, ValueError, OverflowError):
                break
            house_relevance_weight = {
                1: 0.45, 2: 0.55, 3: 0.35, 4: 0.45,
                5: 0.35, 6: 0.55, 7: 0.45, 8: 0.55,
                9: 0.40, 10: 0.90, 11: 0.55, 12: 0.30,
            }.get(natal_house, 0.0)
            break

    link_priority = 0
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        try:
            link_priority = max(link_priority, int(link.get("priority_rank") or 0))
        except (TypeError, ValueError, OverflowError):
            continue
    chart_link_weight = {3: 1.0, 2: 0.72, 1: 0.2}.get(link_priority, 0.0)

    duration_days = _turning_point_window_days(event)
    if duration_days is None:
        for source in (details, record):
            for field in ("calculated_window_days", "window_duration_days", "duration_days"):
                try:
                    candidate = float(source.get(field))
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(candidate) and candidate >= 0:
                    duration_days = candidate
                    break
            if duration_days is not None:
                break
    duration_weight = 0.0
    if duration_days is not None and math.isfinite(float(duration_days)) and duration_days > 0:
        duration_weight = min(1.0, math.log1p(float(duration_days)) / math.log1p(180.0))

    repeat_weight = min(0.7, max(0, int(exact_pass_count or 1) - 1) * 0.35)
    try:
        strength = abs(float(event.get("score") or 0.0))
    except (TypeError, ValueError, OverflowError):
        strength = 0.0
    if not math.isfinite(strength):
        strength = 0.0
    strength_weight = min(1.0, strength) * 0.30

    try:
        shortlist_rank = int(record.get("section02_priority_rank") or 0)
    except (TypeError, ValueError, OverflowError):
        shortlist_rank = 0
    shortlist_weight = 0.25 if 1 <= shortlist_rank <= SECTION02_TOP_TRANSIT_LIMIT else 0.0
    event_type = str(event.get("event_type") or event.get("type") or "").casefold()
    eclipse_weight = 0.6 if "eclipse" in event_type and target and target not in {"none", "unknown"} else 0.0

    return (
        body_weight + target_weight + aspect_weight + chart_link_weight
        + house_relevance_weight + duration_weight + repeat_weight + strength_weight + shortlist_weight
        + eclipse_weight
    )


def _turning_point_significance(importance: float) -> str:
    """Translate annual relevance to a reader label, not raw contact strength."""
    # The importance scale is additive and separate from normalized contact
    # strength. 5.2 admitted nearly every selected Section 04 contact, so the
    # label stopped distinguishing year-shaping influences from supporting
    # contacts. Keep "Major" for contacts with several strong relevance factors.
    return "Major" if importance >= 7.0 else "Notable"


def _turning_point_chart_ruler_bridge(natal_chart: Dict[str, Any]) -> str:
    """Describe an ASC-to-career bridge only when the natal chart supports it."""
    if natal_chart.get("time_known") is False:
        return ""
    houses = {
        int(row["number"]): row
        for row in natal_chart.get("houses") or []
        if isinstance(row, dict) and str(row.get("number", "")).isdigit()
    }
    first = houses.get(1) or {}
    asc_sign = str(first.get("cusp_sign") or first.get("sign") or "").strip()
    chart_ruler = str(first.get("ruler") or SIGN_RULERS.get(asc_sign) or "").strip()
    if not chart_ruler:
        return ""
    positions = {
        str(row.get("name") or "").casefold(): row
        for row in natal_chart.get("positions") or []
        if isinstance(row, dict)
    }
    ruler_position = positions.get(chart_ruler.casefold()) or {}
    try:
        ruler_house = int(ruler_position.get("house")) if ruler_position.get("house") is not None else None
    except (TypeError, ValueError, OverflowError):
        ruler_house = None
    ruled_houses = sorted(
        number for number, row in houses.items()
        if str(row.get("ruler") or "").casefold() == chart_ruler.casefold()
    )
    career_link = ruler_house in {6, 10} or bool({6, 10} & set(ruled_houses))
    if not career_link:
        return f"Chart ruler {chart_ruler} is placed in house {ruler_house}." if ruler_house else ""
    location = f"in house {ruler_house}" if ruler_house else ""
    ruled = f" and rules house {', '.join(map(str, ruled_houses))}" if ruled_houses else ""
    return (
        f"Chart ruler {chart_ruler} {location}{ruled}, providing a calculated link between "
        "identity and career or daily work."
    )


def _turning_point_supported_areas(
    event: Dict[str, Any],
    natal_chart: Dict[str, Any],
    interpretation_record: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Keep Section 04 life-area claims tied to direct chart links."""
    record = interpretation_record if isinstance(interpretation_record, dict) else {}
    target = str(event.get("natal_body") or "").strip()
    target_key = re.sub(r"[^a-z0-9]+", "", target.casefold())
    if target_key in {"mc", "midheaven"}:
        if natal_chart.get("time_known") is False:
            return ["Angle-based area omitted because the birth time is unknown."]
        return ["Midheaven: public role, direction and reputation"]
    if target_key in {"asc", "ascendant"}:
        if natal_chart.get("time_known") is False:
            return ["Angle-based area omitted because the birth time is unknown."]
        areas = ["Ascendant: approach, presence and self-direction"]
        bridge = _turning_point_chart_ruler_bridge(natal_chart)
        if bridge:
            areas.append(bridge)
        return areas
    angle_areas = {
        "dsc": "Descendant: one-to-one relationships and agreements",
        "descendant": "Descendant: one-to-one relationships and agreements",
        "ic": "IC: home, family and personal foundations",
        "imumcoeli": "IC: home, family and personal foundations",
    }
    if target_key in angle_areas:
        if natal_chart.get("time_known") is False:
            return ["Angle-based area omitted because the birth time is unknown."]
        return [angle_areas[target_key]]

    positions = {
        str(row.get("name") or "").casefold(): row
        for row in natal_chart.get("positions") or []
        if isinstance(row, dict)
    }
    position = positions.get(target.casefold()) or {}
    areas: List[str] = []
    try:
        house = int(position.get("house")) if position.get("house") is not None else None
    except (TypeError, ValueError, OverflowError):
        house = None
    if natal_chart.get("time_known") is not False and house in _TURNING_POINT_HOUSE_THEMES:
        areas.append(f"House {house}: {_TURNING_POINT_HOUSE_THEMES[house]}")
    body_theme = _TURNING_POINT_BODY_THEMES.get(target_key)
    if body_theme:
        areas.append(f"Natal {target}: {body_theme}")

    title_by_key = {item["key"]: item["title"] for item in _ANNUAL_LIFE_AREAS}
    direct_links = []
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        try:
            priority = int(link.get("priority_rank") or 0)
        except (TypeError, ValueError, OverflowError):
            priority = 0
        # Exclude broad planet-topic associations (priority 1). Retain a life
        # area only when occupancy or rulership supplies a concrete bridge.
        area_key = str(link.get("area") or "")
        if priority >= 2 and area_key:
            direct_links.append(str(link.get("title") or title_by_key.get(area_key) or area_key))
    areas.extend(direct_links)
    return list(dict.fromkeys(areas)) or (["Natal " + target] if target else [])


def _contact_priority_key(
    date_value: Any,
    transit: Any,
    natal: Any,
    aspect: Any,
    *,
    natal_point_type: Any = "",
    midpoint_of: Any = "",
    midpoint_axis: bool = False,
) -> tuple[str, str, str, str]:
    """Normalize a calculated contact identity shared by yearly sections."""
    event = {
        "date": date_value,
        "transit_body": transit,
        "natal_body": natal,
        "canonical_natal_body": midpoint_of or natal,
        "natal_point_type": natal_point_type,
        "midpoint_of": midpoint_of,
        "midpoint_axis": midpoint_axis,
        "event_type": "midpoint" if str(natal_point_type or "").casefold() == "midpoint" or midpoint_of else "transit",
        "aspect": aspect,
    }
    return canonical_event_key(event)


def _section02_profile_rows(
    profile: Dict[str, Any], section_key: str, legacy_key: str,
) -> List[Dict[str, Any]]:
    """Prefer Section 02 rows even when its valid calculated list is empty."""
    rows = profile.get(section_key)
    if isinstance(rows, list):
        return rows
    fallback = profile.get(legacy_key)
    return fallback if isinstance(fallback, list) else []


def _section02_priority_contacts(natal_chart: Dict[str, Any]) -> Dict[tuple[str, str, str, str], int]:
    """Return the Section 02 top-eight contacts with their displayed ranks."""
    profile = natal_chart.get("natal_interpretation_profile") or {}
    result = {}
    # Section 02 now has its own curated annual shortlist. Use its canonical
    # target identity for join keys so a midpoint remains one composite point.
    # Fall back to the legacy field for older cached chart payloads.
    contacts = _section02_profile_rows(profile, "section02_top_transits", "top_transits")
    for rank, item in enumerate(contacts, start=1):
        if rank > SECTION02_TOP_TRANSIT_LIMIT or not isinstance(item, dict):
            break
        key = canonical_event_key(item)
        if all(key):
            result[key] = rank
        # A grouped Section 02 row can represent several distinct exact pass
        # dates. Apply its rank to every source event so later sections retain
        # the same family priority without merging the event records.
        for pass_date in item.get("exact_pass_dates") or []:
            pass_key = canonical_event_key({**item, "date": pass_date})
            if all(pass_key):
                result[pass_key] = rank
    return result


def _mark_section02_priority_contacts(
    natal_chart: Dict[str, Any], interpretation_layer: Dict[tuple, Dict[str, Any]],
) -> None:
    """Attach Section 02 priority to the shared event records used by Sections 04/05."""
    priorities = _section02_priority_contacts(natal_chart)
    if not priorities:
        return
    for key, record in interpretation_layer.items():
        if not isinstance(record, dict):
            continue
        rank = priorities.get(key)
        if rank is not None:
            record["section02_priority_rank"] = rank


def _turning_point_practical_reading(
    category: str,
    aspect: str,
    area: str,
    title: str,
    *,
    transit_body: str = "",
    natal_body: str = "",
    include_linked_area: bool = True,
) -> str:
    area_parts = [part.strip().rstrip(".") for part in area.split(";") if part.strip()]
    area_text = area_parts[0] if area_parts else "the linked chart theme"
    if category == "Eclipse":
        if area_text.casefold().startswith("transit sign:"):
            if "unknown" in area_text.casefold():
                area_message = "No house focus is assigned because the birth time is unknown."
            else:
                area_message = "A reliable house placement was not available in the chart data."
            eclipse_kind = "solar" if "solar eclipse" in title.casefold() else "lunar"
            action = (
                "Review goals and planning choices using current information."
                if eclipse_kind == "solar"
                else "Review recent developments and distinguish immediate reactions from confirmed changes."
            )
            return (
                f"Use this {eclipse_kind} eclipse date as a general review point. {area_message} {action} "
                "Check current circumstances before making a lasting decision; the chart does not predict a specific event."
            )
        if "solar eclipse" in title.casefold():
            return (
                f"Use this date to review goals and planning choices connected with {area_text}. "
                "Check current information before finalizing commitments; the chart does not predict a specific event."
            )
        return (
            f"Use this date to review developments connected with {area_text}. "
            "Separate immediate reactions from confirmed changes and check current circumstances before making a lasting decision."
        )
    if category in {"Retrograde cycle", "Retrograde station", "Station"}:
        planet_theme = _TURNING_POINT_BODY_THEMES.get(transit_body.casefold())
        planet_context = f"Pay particular attention to {planet_theme}. " if planet_theme else ""
        if area_text.casefold().startswith("transit sign:"):
            focus_area = "the transit sign theme"
        elif "no reliable house area" in area_text.casefold():
            focus_area = "the planet's broader chart contacts"
        else:
            focus_area = area_text
        if "retrograde" in title.casefold():
            return (
                f"{planet_context}Revisit decisions connected with {focus_area} during the review phase. "
                "Check the revised details before treating a delay or change as final."
            )
        return (
            f"{planet_context}Identify one next step for {focus_area} and confirm that the supporting information is current. "
            "A station marks a change in apparent motion, not an outcome."
        )

    transit_theme = _TURNING_POINT_BODY_THEMES.get(transit_body.casefold())
    natal_theme = _TURNING_POINT_BODY_THEMES.get(natal_body.casefold())
    aspect_key = aspect.casefold()
    def body_phrase(body: str, theme: Optional[str]) -> str:
        if not body:
            return "the natal chart"
        angle_context = {
            "ascendant": "personal approach and self-direction",
            "descendant": "one-to-one relationships and agreements",
            "midheaven": "public direction and reputation",
            "ic": "home, privacy and foundations",
        }.get(body.casefold())
        if angle_context and not theme:
            return f"the {body}, associated with {angle_context}"
        article = "the " if body.casefold() in {"sun", "moon"} else ""
        possessive = f"{article}{body}'s"
        return f"{possessive} {theme}" if theme else body

    transit_phrase = body_phrase(transit_body, transit_theme) if transit_body else "this contact"
    natal_phrase = body_phrase(natal_body, natal_theme)
    focus_area = area_text if area_parts else ""
    topic_actions = {
        "career and public role": "review professional responsibilities and confirm priorities",
        "income and resources": "check figures and terms before making a financial commitment",
        "relationships and agreements": "clarify expectations and shared responsibilities",
        "home and family": "review practical needs and agree who will handle them",
        "networks and shared goals": "confirm roles, timing and follow-through with collaborators",
        "creativity and self-expression": "test one idea on a manageable scale before expanding it",
        "daily work, routines and service": "review workload and make the next step sustainable",
        "communication and learning": "clarify information, deadlines and what needs to be learned",
        "study, travel and wider perspectives": "check requirements and logistics before committing",
        "reflection and inner work": "allow time to review assumptions before acting",
        "change and experimentation": "test changes in a limited, reversible way",
        "general priorities": "choose one checkable next step and verify it against current facts",
    }
    area_match = re.match(r"house\s+(\d+)\b", focus_area, re.IGNORECASE)
    focus_house: Optional[int] = None
    if area_match:
        focus_house = int(area_match.group(1))
        area_action = _TURNING_POINT_AREA_ACTIONS.get(
            focus_house, "choose one checkable next step and verify it against current facts"
        )
    elif focus_area.casefold().startswith("midheaven"):
        focus_house = 10
        area_action = "clarify how the choice affects public responsibilities and reputation"
    elif focus_area.casefold().startswith("ascendant"):
        focus_house = 1
        area_action = "test the choice against personal priorities and capacity"
    elif focus_area.casefold().startswith("descendant"):
        focus_house = 7
        area_action = "clarify both sides' expectations and responsibilities"
    elif focus_area.casefold().startswith("ic:"):
        focus_house = 4
        area_action = "consider the effect on home and personal foundations"
    else:
        area_action = topic_actions.get(
            area_text.casefold(),
            "choose one checkable next step and verify it against current facts",
        )
    area_action = _turning_point_contact_action(
        focus_house, transit_theme, natal_theme, area_action,
    )
    same_planet = bool(
        transit_body
        and natal_body
        and re.sub(r"[^a-z0-9]+", "", transit_body.casefold())
        == re.sub(r"[^a-z0-9]+", "", natal_body.casefold())
    )
    def action_sentence() -> str:
        action = str(area_action or "choose one checkable next step").strip().rstrip(".")
        return (action[:1].upper() + action[1:] + ".") if action else "Choose one checkable next step."

    linked_area = ""
    if include_linked_area and focus_house:
        house_theme = re.sub(r"^House\s+\d+\s*:?\s*", "", focus_area, flags=re.IGNORECASE).strip()
        house_theme = re.sub(
            r"^(?:ascendant|descendant|midheaven|ic)\s*:\s*",
            "",
            house_theme,
            flags=re.IGNORECASE,
        )
        ordinal = _annual_ordinal_suffix(focus_house)
        if house_theme:
            linked_area = f"It also brings your {focus_house}{ordinal} house themes of {house_theme.casefold()} into focus."
        else:
            linked_area = f"It also brings your {focus_house}{ordinal} house themes into focus."
    elif include_linked_area and focus_area.casefold().startswith("midheaven"):
        linked_area = "It also brings your public-role themes into focus."
    elif include_linked_area and focus_area.casefold().startswith("ascendant"):
        linked_area = "It also brings personal priorities into focus."
    elif include_linked_area and focus_area.casefold().startswith("descendant"):
        linked_area = "It also brings one-to-one expectations into focus."
    elif include_linked_area and focus_area.casefold().startswith("ic:"):
        linked_area = "It also brings home and private-life themes into focus."
    action_text = action_sentence()
    if same_planet:
        planet_name = natal_body.strip()
        planet_theme = natal_theme or "its natal themes"
        if aspect_key in {"trine", "sextile"}:
            core = f"The {aspect_key} links transiting and natal {planet_name}, highlighting {planet_theme}."
            return " ".join(part for part in (core, linked_area, action_text) if part)
        if aspect_key in {"square", "opposition", "quincunx"}:
            core = f"The {aspect_key} puts transiting and natal {planet_name}'s themes in tension."
            return " ".join(part for part in (core, linked_area, action_text) if part)
        if aspect_key == "conjunction":
            core = f"The conjunction brings transiting and natal {planet_name} together around {planet_theme}."
            return " ".join(part for part in (core, linked_area, action_text) if part)
    if aspect_key in {"trine", "sextile"}:
        core = (
            f"The trine links {transit_phrase} with {natal_phrase}."
            if aspect_key == "trine"
            else f"The sextile offers a way to connect {transit_phrase} with {natal_phrase}."
        )
        return " ".join(part for part in (core, linked_area, action_text) if part)
    if aspect_key in {"square", "opposition", "quincunx"}:
        tension = {
            "square": f"sets {transit_phrase} against {natal_phrase}",
            "opposition": f"asks you to balance {transit_phrase} with {natal_phrase}",
            "quincunx": f"calls for adjustment between {transit_phrase} and {natal_phrase}",
        }[aspect_key]
        core = f"The {aspect_key} {tension}."
        return " ".join(part for part in (core, linked_area, action_text) if part)
    if aspect_key == "conjunction":
        core = f"The conjunction brings {transit_phrase} together with {natal_phrase}."
        return " ".join(part for part in (core, linked_area, action_text) if part)
    area_hint = f" in {focus_area}" if focus_area else ""
    return f"Use this contact to review {transit_phrase} in relation to {natal_phrase}{area_hint}, then choose a specific, checkable next step."


def _build_major_turning_points(
    raw_result: Dict[str, Any],
    natal_chart: Dict[str, Any],
    target_year: str,
    heatmap: List[Dict[str, Any]],
    *,
    interpretation_layer: Optional[Dict[tuple, Dict[str, Any]]] = None,
) -> List[MajorTurningPoint]:
    """Rank and deduplicate the most useful Western annual turning points."""
    raw_events = raw_result.get("raw_events") or []
    interpretation_layer = interpretation_layer or {}

    def record_for(event: Dict[str, Any]) -> Dict[str, Any]:
        return interpretation_layer.get(canonical_event_key(event), {})

    def affected_areas(event: Dict[str, Any], *, use_transit_house: bool = False) -> List[str]:
        record = record_for(event)
        if use_transit_house:
            return _turning_point_areas(event, natal_chart, use_transit_house=True)
        return _turning_point_supported_areas(event, natal_chart, record)

    def merge_records(*records: Dict[str, Any]) -> Dict[str, Any]:
        present = [record for record in records if record]
        if not present:
            return {}
        merged = dict(present[0])
        merged["affected_areas"] = list(dict.fromkeys(
            area for record in present for area in record.get("affected_areas") or []
        ))
        merged["focus_links"] = list({
            (item.get("topic"), item.get("role")): item
            for record in present for item in record.get("focus_links") or []
        }.values())
        merged["canonical_interpretation"] = " ".join(
            str(record.get("canonical_interpretation") or "") for record in present
        )
        return merged
    if not raw_events:
        raw_events = [
            event
            for events in (raw_result.get("months") or {}).values()
            for event in (events or [])
            if isinstance(event, dict)
        ]

    top_event_keys = set()
    for event in raw_result.get("top_events") or []:
        if not isinstance(event, dict):
            continue
        event_date = _turning_point_date(event)
        if event_date:
            normalized_top = {**event, "date": event_date.isoformat()}
            top_event_keys.add(canonical_event_key(normalized_top))

    section02_priority_contacts = _section02_priority_contacts(natal_chart)

    by_key: Dict[tuple, Dict[str, Any]] = {}
    stations: Dict[str, List[Dict[str, Any]]] = {}
    supplementary_events: Dict[str, List[Dict[str, Any]]] = {}
    min_strength = _turning_point_min_strength(raw_result)
    raw_event_floor = _turning_point_raw_event_floor(raw_result)
    for event in raw_events:
        if not isinstance(event, dict):
            continue
        event_date = _turning_point_date(event)
        if not event_date or (target_year and str(event_date.year) != str(target_year)):
            continue
        if natal_chart.get("time_known") is False and _event_requires_birth_time(event):
            continue

        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        event_type = str(
            event.get("event_type") or event.get("type") or details.get("event_type") or "transit"
        ).casefold()
        stream = str(event.get("stream") or details.get("stream") or "transit").casefold()
        body = str(event.get("transit_body") or "Planet")
        aspect = str(event.get("aspect") or "").strip()
        try:
            score = abs(float(event.get("score") or 0.0))
        except (TypeError, ValueError, OverflowError):
            score = 0.0
        if not math.isfinite(score):
            score = 0.0
        try:
            ranking_score = abs(float(event.get("ranking_score", score)))
        except (TypeError, ValueError, OverflowError):
            ranking_score = score
        if not math.isfinite(ranking_score):
            ranking_score = score
        tags = {str(value).casefold() for value in event.get("tags") or []}

        method = str(details.get("method") or "").casefold()
        if stream == "progressed" and (event_type == "progression" or method == "secondary_progression"):
            method_label = "Secondary progressed"
        elif stream == "progressed" and (event_type == "solar_arc" or method == "solar_arc_direction"):
            method_label = "Solar-arc directed"
        elif stream == "solar_return" and event_type == "solar_return_aspect":
            method_label = "Solar-return chart"
        else:
            method_label = ""
        if method_label:
            target = str(event.get("natal_body") or details.get("natal_body") or "").strip()
            if (
                aspect.casefold() not in _TURNING_POINT_MAJOR_ASPECTS
                or not target or target.casefold() in {"â€”", "-", "none", "unknown"}
                or score < raw_event_floor
            ):
                continue
            normalized = {
                **event,
                "date": event_date.isoformat(),
                "details": details,
                "event_type": event_type,
                "stream": stream,
                "method_label": method_label,
                "score": score,
                "ranking_score": ranking_score,
                "tags": tags,
            }
            supplementary_events.setdefault(method_label, []).append(normalized)
            continue

        normalized = {
            **event,
            "date": event_date.isoformat(),
            "details": details,
            "event_type": event_type,
            "score": score,
            "ranking_score": ranking_score,
            "tags": tags,
            "canonical_event_id": canonical_event_id(event),
        }
        if "eclipse" in event_type or "eclipse" in tags or "eclipse" in aspect.casefold():
            eclipse_family, eclipse_subtype = _turning_point_eclipse_metadata(normalized)
            # A calendar eclipse and its separately calculated natal contacts
            # have distinct evidence identities even when their dates match.
            key = (
                "eclipse",
                event_date.isoformat(),
                eclipse_family.casefold() or body.casefold(),
                eclipse_subtype.casefold(),
                *canonical_event_key(normalized)[1:],
            )
            previous = by_key.get(key)
            if previous is None or ranking_score > float(previous.get("ranking_score", previous.get("score")) or 0.0):
                by_key[key] = normalized
            continue
        if event_type == "station" or "station" in tags:
            # Lunar nodes are mathematical points with irregular apparent
            # motion; their direction changes are not useful station cards.
            if _is_lunar_node_station(body):
                continue
            stations.setdefault(body, []).append(normalized)
            continue
        if event_type not in {"", "transit", "midpoint"} or aspect.casefold() not in _TURNING_POINT_MAJOR_ASPECTS:
            continue
        # The Moon's rapid transit-to-natal contacts are useful as short-term
        # context, but do not qualify as annual turning points. Keep lunar
        # eclipses and other calendar events above, and keep the natal Moon
        # eligible as a target of slower transits. A Moon contact explicitly
        # chosen for Section 02 remains eligible so the shared evidence list
        # cannot contradict the Section 04 timeline.
        target = str(event.get("natal_body") or details.get("natal_body") or "").strip()
        priority_key = _contact_priority_key(
            event_date.isoformat(), body, target, aspect,
            natal_point_type=event.get("natal_point_type") or details.get("natal_point_type"),
            midpoint_of=event.get("midpoint_of") or details.get("midpoint_of"),
            midpoint_axis=bool(event.get("midpoint_axis") or details.get("midpoint_axis")),
        )
        if body.casefold() == "moon" and priority_key not in section02_priority_contacts:
            continue
        if not target or target.casefold() in {"—", "-", "none"}:
            continue
        key = ("transit", *canonical_event_key(normalized))
        normalized["engine_ranked"] = canonical_event_key(normalized) in top_event_keys
        normalized["section02_priority_rank"] = section02_priority_contacts.get(priority_key)
        previous = by_key.get(key)
        if previous is None or ranking_score > float(previous.get("ranking_score", previous.get("score")) or 0.0):
            by_key[key] = normalized

    points: List[MajorTurningPoint] = []

    for event_key, event in by_key.items():
        if event_key[0] != "eclipse":
            continue
        event_date = _turning_point_date(event)
        if not event_date:
            continue
        try:
            score = abs(float(event.get("score") or 0.0))
        except (TypeError, ValueError, OverflowError):
            score = 0.0
        if not math.isfinite(score):
            score = 0.0
        details = event.get("details") or {}
        nested = details.get("eclipse_info") if isinstance(details.get("eclipse_info"), dict) else {}
        body = str(event.get("transit_body") or "Moon")
        eclipse_family, eclipse_subtype = _turning_point_eclipse_metadata(event)
        transit_sign = details.get("transit_sign") or nested.get("transit_sign") or event.get("transit_sign")
        evidence = str(
            details.get("note")
            or nested.get("description")
            or event.get("note")
            or "Calculated eclipse"
        )
        interpretation_record = record_for(event)
        area_list = affected_areas(event, use_transit_house=True)
        area = area_list[0]
        title = f"{eclipse_subtype.title()} {eclipse_family} Eclipse" if eclipse_family and eclipse_subtype else (
            f"{eclipse_family} Eclipse" if eclipse_family else "Eclipse"
        )
        if transit_sign:
            title += f" in {transit_sign}"
        evidence = f"Calculated event: {title} on {event_date.isoformat()}."
        classification_event = {**event, "interpretation_record": interpretation_record}
        contextual_eclipse = is_contextual_eclipse_event(classification_event)
        if contextual_eclipse:
            eclipse_significance = "Contextual"
            evidence += " No qualifying contact to a named natal point is supplied."
        else:
            eclipse_significance = _turning_point_significance(
                _turning_point_annual_importance(
                    event, interpretation_record, natal_chart=natal_chart,
                )
            )
            target = str(interpretation_record.get("natal_body") or _event_display_target(event)).strip()
            measured_aspect = str(interpretation_record.get("aspect") or event.get("aspect") or "contact")
            measured_aspect = "conjunct" if measured_aspect == "conjunction" else measured_aspect
            orb = interpretation_record.get("orb", event.get("orb", details.get("orb")))
            if target:
                contact_label = f"{body} {measured_aspect} natal {target}"
                title += f": {contact_label}"
                if isinstance(orb, (int, float)) and math.isfinite(float(orb)):
                    evidence += f" Measured contact: {contact_label} (orb {float(orb):.2f} degrees)."
                else:
                    evidence += f" Measured contact: {contact_label}."
        points.append(MajorTurningPoint(
            date=event_date,
            category="Eclipse",
            title=title,
            significance=eclipse_significance,
            timing=f"Calculated eclipse date: {event_date.isoformat()}.",
            evidence=evidence,
            affected_areas=area_list,
            practical_implication=_turning_point_practical_reading("Eclipse", "", area, title),
            monthly_context="",
            interpretation_record=interpretation_record,
            source_event_ids=[canonical_event_id(event)],
        ))

    for body, body_stations in stations.items():
        ordered = sorted(body_stations, key=lambda item: item["date"])
        pending_retro: Optional[Dict[str, Any]] = None
        used: Set[int] = set()
        for event in ordered:
            details = event.get("details") or {}
            phase = str(details.get("station_phase") or "").casefold()
            if phase == "station_retrograde":
                pending_retro = event
                continue
            if phase == "station_direct" and pending_retro:
                retro_date = _turning_point_date(pending_retro)
                direct_date = _turning_point_date(event)
                if not retro_date or not direct_date:
                    continue
                retro_record = record_for(pending_retro)
                direct_record = record_for(event)
                interpretation_record = merge_records(retro_record, direct_record)
                area_list = list(dict.fromkeys(
                    affected_areas(pending_retro, use_transit_house=True)
                    + affected_areas(event, use_transit_house=True)
                ))
                area = "; ".join(area_list)
                title = f"{body} retrograde cycle"
                evidence = (
                    f"{body} turns retrograde on {retro_date.isoformat()} and direct on {direct_date.isoformat()}."
                )
                points.append(MajorTurningPoint(
                    date=retro_date,
                    end_date=direct_date,
                    category="Retrograde cycle",
                    title=title,
                    # A station is a change in apparent motion, not a natal
                    # contact. Keep it as calendar context unless a separate
                    # transit-to-natal contact qualifies on its own.
                    significance="Contextual",
                    timing=evidence,
                    evidence=evidence,
                    affected_areas=area_list,
                    practical_implication=_turning_point_practical_reading(
                        "Retrograde cycle", "", area, title, transit_body=body
                    ),
                    monthly_context="",
                    interpretation_record=interpretation_record,
                    source_event_ids=[
                        canonical_event_id(pending_retro), canonical_event_id(event),
                    ],
                ))
                used.add(id(pending_retro))
                used.add(id(event))
                pending_retro = None

        for event in ordered:
            if id(event) in used:
                continue
            details = event.get("details") or {}
            phase = str(details.get("station_phase") or "station")
            event_date = _turning_point_date(event)
            if not event_date:
                continue
            phase_label = "retrograde" if phase == "station_retrograde" else "direct" if phase == "station_direct" else ""
            title = f"{body} stations {phase_label}".strip()
            interpretation_record = record_for(event)
            area_list = affected_areas(event, use_transit_house=True)
            area = area_list[0]
            category = "Retrograde station" if phase_label == "retrograde" else "Station"
            evidence = f"{body} station {phase_label or 'date'} on {event_date.isoformat()}."
            points.append(MajorTurningPoint(
                date=event_date,
                category=category,
                title=title,
                significance="Contextual",
                timing=f"Calculated station date: {event_date.isoformat()}.",
                evidence=evidence,
                affected_areas=area_list,
                practical_implication=_turning_point_practical_reading(
                    category, "", area, title, transit_body=body
                ),
                monthly_context="",
                interpretation_record=interpretation_record,
                source_event_ids=[canonical_event_id(event)],
            ))

    transit_candidates = []
    transit_points = [event for key, event in by_key.items() if key[0] == "transit"]
    for event in transit_points:
        event_date = _turning_point_date(event)
        if not event_date:
            continue
        score = float(event.get("score") or 0.0)
        interpretation_record = record_for(event)
        try:
            section02_rank = int(interpretation_record.get("section02_priority_rank") or 0)
        except (TypeError, ValueError, OverflowError):
            section02_rank = 0
        # Section 02's selected contacts are a report-wide evidence set. A
        # separate Section 04 strength cutoff must not silently remove them.
        if score < min_strength and not 1 <= section02_rank <= SECTION02_TOP_TRANSIT_LIMIT:
            continue
        body = str(event.get("transit_body") or "Planet")
        target = str(event.get("natal_body") or "")
        target_label = _event_display_target(event)
        aspect = str(event.get("aspect") or "").strip()
        details = event.get("details") or {}
        area_list = affected_areas(event)
        area = "; ".join(area_list)
        priority = _turning_point_annual_importance(
            event, interpretation_record, natal_chart=natal_chart,
        )
        window_days = _turning_point_window_days(event)
        phase = str(details.get("phase") or "").casefold()
        if not phase and details.get("applying") is not None:
            phase = "applying" if details.get("applying") else "separating"
        if phase == "applying":
            priority += 0.03
        orb = details.get("orb", event.get("orb"))
        orb_text = (
            f"; {float(orb):.2f} deg orb"
            if isinstance(orb, (int, float)) and math.isfinite(float(orb))
            else ""
        )
        motion = str(details.get("transit_motion") or "").casefold()
        evidence = f"{body} {aspect} natal {target_label}{orb_text}"
        if phase in {"applying", "separating"}:
            evidence += f"; {phase}"
        if motion == "retrograde" or "retrograde" in event.get("tags", set()):
            evidence += "; transit planet retrograde"
        title = f"{body} {aspect} natal {target_label}"
        exact_contact_time = verified_exact_contact_time(event)
        transit_candidates.append({
            "event": event,
            "date": event_date,
            "exact_contact_verified": exact_contact_time is not None,
            "exact_timestamp": str(event.get("timestamp") or "") if exact_contact_time else "",
            "score": score,
            "priority": priority,
            "window_days": window_days,
            "title": title,
            "evidence": evidence,
            "areas": area_list,
            "aspect": aspect,
            "area": area,
            "interpretation_record": interpretation_record,
            "target_label": target_label,
            "target_type": str(event.get("natal_point_type") or details.get("natal_point_type") or "planet"),
            "midpoint_of": event.get("midpoint_of") or details.get("midpoint_of"),
            "midpoint_axis": bool(event.get("midpoint_axis") or details.get("midpoint_axis")),
        })

    # Consolidate repeat exact passes of one typed transit-to-natal contact
    # before ranking the timeline. Keep every calculated pass date attached to
    # the family so a combined card never implies one continuous event window.
    def contact_family_key(candidate: Dict[str, Any]) -> tuple[str, ...]:
        event = candidate["event"]
        canonical = canonical_event_key(event)
        target = re.sub(
            r"[^a-z0-9]+", "", str(event.get("natal_body") or "").casefold()
        )
        aspect = str(event.get("aspect") or "").casefold()
        opposite_angle = {
            "desc": ("horizon", "ascendant"),
            "descendant": ("horizon", "ascendant"),
            "ic": ("meridian", "midheaven"),
            "imumcoeli": ("meridian", "midheaven"),
        }
        angle_targets = {
            "asc": ("horizon", "ascendant"),
            "ascendant": ("horizon", "ascendant"),
            "mc": ("meridian", "midheaven"),
            "midheaven": ("meridian", "midheaven"),
        }
        axis = angle_targets.get(target)
        if target in opposite_angle:
            axis = opposite_angle[target]
            aspect = {
                "conjunction": "opposition",
                "opposition": "conjunction",
                "trine": "sextile",
                "sextile": "trine",
            }.get(aspect, aspect)
        technique = str(canonical[4]) if len(canonical) > 4 else ""
        if axis:
            return str(canonical[1]), f"angle-axis:{axis[0]}", aspect, technique
        return (
            str(canonical[1]),
            str(canonical[2]),
            str(canonical[3]),
            technique,
        )

    contact_families: Dict[tuple[str, ...], List[Dict[str, Any]]] = {}
    for candidate in transit_candidates:
        family_key = contact_family_key(candidate)
        contact_families.setdefault(family_key, []).append(candidate)

    consolidated_transits: List[Dict[str, Any]] = []
    for family in contact_families.values():
        ordered_family = sorted(family, key=lambda row: (row["date"], row["title"]))
        verified_rows = [row for row in ordered_family if row.get("exact_contact_verified")]
        if verified_rows:
            lead_source = min(verified_rows, key=lambda row: (row["date"], row["title"]))
        else:
            lead_source = min(
                ordered_family,
                key=lambda row: (
                    float((row.get("event") or {}).get("orb", 999.0)),
                    row["date"],
                    row["title"],
                ),
            )
        lead = dict(lead_source)
        ranks = []
        for row in ordered_family:
            try:
                rank = int(row.get("event", {}).get("section02_priority_rank") or 0)
            except (TypeError, ValueError, OverflowError):
                rank = 0
            if 1 <= rank <= SECTION02_TOP_TRANSIT_LIMIT:
                ranks.append(rank)
        lead["section02_priority_rank"] = min(ranks) if ranks else None
        lead["score"] = max(row["score"] for row in ordered_family)
        lead["areas"] = list(dict.fromkeys(
            area for row in ordered_family for area in row.get("areas") or []
        ))
        lead["exact_pass_dates"] = sorted({row["date"] for row in verified_rows})
        lead["exact_pass_timestamps"] = sorted({
            row["exact_timestamp"] for row in verified_rows if row.get("exact_timestamp")
        })
        lead["sampled_contact_dates"] = sorted({
            row["date"] for row in ordered_family if not row.get("exact_contact_verified")
        })
        lead["priority"] = _turning_point_annual_importance(
            lead["event"],
            lead.get("interpretation_record"),
            exact_pass_count=len(lead["exact_pass_dates"]),
            natal_chart=natal_chart,
        )
        lead["window_days"] = max(
            (row.get("window_days") or 0.0 for row in ordered_family),
            default=0.0,
        )
        lead["source_event_ids"] = list(dict.fromkeys(
            event_id
            for row in ordered_family
            for event_id in [canonical_event_id(row["event"])]
        ))
        lead["engine_ranked"] = any(row.get("event", {}).get("engine_ranked") for row in ordered_family)
        consolidated_transits.append(lead)
    transit_candidates = consolidated_transits

    # Rank all contact families by annual significance, not the strength of a
    # single exact sample or their position in Section 02. Do not force
    # calendar-quarter coverage: genuine timing clusters are acceptable when
    # the strongest evidence is concentrated.
    selected_transits: List[Dict[str, Any]] = []
    selected_month_counts: Dict[str, int] = {}
    # Keep a small part of the fixed timeline capacity available for distinct,
    # verified exact personal contacts. Without this reserve, numerous
    # long-duration outer-planet and angle contacts can crowd out exact
    # contacts involving other important natal planets. The reserve is ranked
    # by annual relevance and target diversity; it never invents an event or
    # adds one below the evidence threshold.
    exact_contact_reserve = min(2, SECTION04_MAX_TRANSIT_CONTACTS)
    primary_contact_limit = max(
        0, SECTION04_MAX_TRANSIT_CONTACTS - exact_contact_reserve
    )

    def add_transit(item: Dict[str, Any]) -> bool:
        if item in selected_transits or len(selected_transits) >= SECTION04_MAX_TRANSIT_CONTACTS:
            return False
        month = item["date"].strftime("%Y-%m")
        if selected_month_counts.get(month, 0) >= SECTION04_MAX_TRANSITS_PER_MONTH:
            return False
        selected_transits.append(item)
        selected_month_counts[month] = selected_month_counts.get(month, 0) + 1
        return True

    ranked_transits = sorted(
        transit_candidates,
        key=lambda row: (-row["priority"], row["date"], row["title"]),
    )
    for item in ranked_transits:
        if len(selected_transits) >= primary_contact_limit:
            break
        add_transit(item)

    # Fill the reserved slots only with independently verified exact contacts
    # that have meaningful annual relevance. This improves cross-section
    # coverage while keeping the established Section 04 card limit and
    # monthly cap unchanged.
    def target_diversity_key(item: Dict[str, Any]) -> tuple[str, str]:
        target = re.sub(
            r"[^a-z0-9]+", "", str(item.get("target_label") or "").casefold()
        )
        if target.startswith("natal"):
            target = target[len("natal"):]
        angle_axes = {
            "asc": "horizon", "ascendant": "horizon",
            "desc": "horizon", "descendant": "horizon",
            "mc": "meridian", "midheaven": "meridian",
            "ic": "meridian", "imumcoeli": "meridian",
        }
        axis = angle_axes.get(target)
        return ("angle", axis) if axis else ("planet", target)

    def exact_reserve_target_priority(item: Dict[str, Any]) -> int:
        target = re.sub(
            r"[^a-z0-9]+", "", str(item.get("target_label") or "").casefold()
        )
        if target.startswith("natal"):
            target = target[len("natal"):]
        if target in {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}:
            return 0
        if target in {"uranus", "neptune", "pluto"}:
            return 1
        if target in {"asc", "ascendant", "desc", "descendant", "mc", "midheaven", "ic", "imumcoeli"}:
            return 2
        return 3

    covered_target_keys = {
        target_diversity_key(item) for item in selected_transits
        if target_diversity_key(item)[1]
    }
    exact_reserve_candidates = [
        item for item in ranked_transits
        if item.get("exact_pass_dates") and item["priority"] >= 5.0
    ]
    # Prefer reserve contacts that bring in an otherwise uncovered natal
    # planet or angle axis. This favors a new chart connection over another
    # exact pass to a target already prominent in the main shortlist.
    while (
        exact_reserve_candidates
        and len(selected_transits) < SECTION04_MAX_TRANSIT_CONTACTS
    ):
        # Apply target importance before novelty: an exact contact to a
        # classical planet remains valuable even when that natal planet is
        # already represented by a different transit in the main shortlist.
        # Otherwise a new Chiron/node target could displace a more relevant
        # exact Saturn/Venus or Jupiter/Saturn contact merely by being novel.
        best_target_class = min(
            exact_reserve_target_priority(item)
            for item in exact_reserve_candidates
        )
        target_class_candidates = [
            item for item in exact_reserve_candidates
            if exact_reserve_target_priority(item) == best_target_class
        ]
        uncovered = [
            item for item in target_class_candidates
            if target_diversity_key(item) not in covered_target_keys
        ]
        pool = uncovered or target_class_candidates
        pool.sort(key=lambda item: (
            -item["priority"],
            -item["score"],
            item["date"],
            item["title"],
        ))
        item = pool[0]
        exact_reserve_candidates.remove(item)
        if add_transit(item):
            covered_target_keys.add(target_diversity_key(item))

    # If fewer than the reserved number qualify, use the remaining capacity
    # for the next highest annual-significance contacts as before.
    for item in ranked_transits:
        if len(selected_transits) >= SECTION04_MAX_TRANSIT_CONTACTS:
            break
        add_transit(item)

    for item in selected_transits:
        event = item["event"]
        event_date = item["date"]
        score = item["score"]
        target_label = str(item.get("target_label") or _event_display_target(event))
        category = "Transit contact"
        exact_pass_dates = item.get("exact_pass_dates") or []
        exact_pass_labels = ", ".join(value.isoformat() for value in exact_pass_dates)
        exact_time_labels = [
            _turning_point_time_label(value)
            for value in item.get("exact_pass_timestamps") or []
        ]
        exact_time_labels = [value for value in exact_time_labels if value]
        repeated_passes = len(exact_pass_dates) > 1
        title = item["title"] + (f" ({len(exact_pass_dates)} exact passes)" if repeated_passes else "")
        if exact_pass_dates:
            timing = (
                f"Verified exact passes: {exact_pass_labels}. These are separate contact dates, not one continuous event window."
                if repeated_passes else f"Verified exact contact: {exact_pass_labels}."
            )
            if exact_time_labels:
                timing += " Local exact time(s): " + "; ".join(exact_time_labels) + "."
            evidence = f"{item['evidence']}; verified exact contact date(s): {exact_pass_labels}."
        else:
            timing = f"Sampled within-orb observation: {event_date.isoformat()}; the exact crossing date was not verified."
            event_details = event.get("details") if isinstance(event.get("details"), dict) else {}
            window_start = str(
                event_details.get("window_start_date") or event_details.get("window_start") or ""
            ).strip()
            window_end = str(
                event_details.get("window_end_date") or event_details.get("window_end") or ""
            ).strip()
            if item.get("window_days") and item["window_days"] >= 30:
                timing = "Continuing background influence; " + timing
                if window_start and window_end:
                    timing += f" Calculated observed window: {window_start} to {window_end}."
            evidence = f"{item['evidence']}; sampled within the selected aspect range."

        practical = _turning_point_practical_reading(
            category,
            item["aspect"],
            item["area"],
            title,
            transit_body=str(event.get("transit_body") or ""),
            natal_body=target_label,
        )
        if repeated_passes:
            practical = _turning_point_practical_reading(
                category,
                item["aspect"],
                item["area"],
                title,
                transit_body=str(event.get("transit_body") or ""),
                natal_body=target_label,
                include_linked_area=False,
            )
            first_pass, later_pass = exact_pass_dates[0], exact_pass_dates[-1]
            review_area = (item.get("areas") or ["this chart area"])[0]
            practical = (
                f"On {later_pass.day} {later_pass.strftime('%B')}, revisit this contact in {review_area}. "
                f"Compare what changed since {first_pass.day} {first_pass.strftime('%B')}, "
                f"then update one decision. {practical}"
            )
        if item.get("window_days") and item["window_days"] >= 30 and not exact_pass_dates:
            practical = "Read this as a continuing background influence, not a new event on the sampled date. " + practical
        points.append(MajorTurningPoint(
            date=event_date,
            category=category,
            title=title,
            significance=_turning_point_significance(item["priority"]),
            timing=timing,
            evidence=evidence,
            affected_areas=item["areas"],
            practical_implication=practical,
            monthly_context="",
            interpretation_record=item.get("interpretation_record") or {},
            natal_point_type=str(item.get("target_type") or "planet"),
            midpoint_of=item.get("midpoint_of"),
            midpoint_axis=bool(item.get("midpoint_axis")),
            exact_pass_dates=exact_pass_dates,
            exact_pass_timestamps=item.get("exact_pass_timestamps") or [],
            source_event_ids=item.get("source_event_ids") or [canonical_event_id(event)],
        ))

    # Progressions, solar arcs, and solar-return chart aspects are separate
    # techniques. Keep their own labels and selection limits so they add
    # complementary context without displacing the transit shortlist.
    supplemental_categories = {
        "Secondary progressed": "Secondary progression",
        "Solar-arc directed": "Solar arc direction",
        "Solar-return chart": "Solar return aspect",
    }
    for method_label, method_events in supplementary_events.items():
        ordered = sorted(method_events, key=lambda event: (
            -float(event.get("ranking_score", event.get("score", 0)) or 0),
            -float(event.get("score", 0) or 0),
            abs(float(event.get("orb", (event.get("details") or {}).get("orb", 99)) or 99)),
            str(event.get("date") or ""),
        ))
        selected_method_events = []
        seen_families = set()
        for event in ordered:
            family = (
                str(event.get("transit_body") or "").casefold(),
                str(_event_target(event).get("key") or ""),
                str(event.get("aspect") or "").casefold(),
            )
            if family in seen_families:
                continue
            seen_families.add(family)
            selected_method_events.append(event)
            if len(selected_method_events) >= 2:
                break

        for event in selected_method_events:
            event_date = _turning_point_date(event)
            if not event_date:
                continue
            details = event.get("details") if isinstance(event.get("details"), dict) else {}
            body = str(event.get("transit_body") or "Planet")
            target = str(event.get("natal_body") or "")
            target_label = _event_display_target(event)
            aspect = str(event.get("aspect") or "").strip()
            category = supplemental_categories[method_label]
            if method_label == "Solar-return chart":
                title = f"Solar-return chart: {body} {aspect} natal {target_label}"
            else:
                title = f"{method_label} {body} {aspect} natal {target_label}"
            orb = details.get("orb", event.get("orb"))
            orb_text = f"; {float(orb):.2f} deg orb" if isinstance(orb, (int, float)) and math.isfinite(float(orb)) else ""
            evidence = f"{title}{orb_text}."
            note = str(details.get("note") or event.get("note") or "").strip()
            if note and note.casefold() not in evidence.casefold():
                evidence += f" {note}"

            if method_label == "Solar-return chart":
                timing = (
                    f"Solar-return chart snapshot dated {event_date.isoformat()}{orb_text}; "
                    "this is a chart contact at the return, not a transit pass."
                )
            else:
                contact_timing = str(details.get("contact_timing") or "").casefold()
                window_start = str(details.get("window_start_date") or "").strip()
                window_end = str(details.get("window_end_date") or "").strip()
                if contact_timing == "calculated_exact":
                    timing = f"Calculated exact {category.casefold()} contact: {event_date.isoformat()}."
                else:
                    timing = (
                        f"Continuing background condition; Closest daily approach observed on {event_date.isoformat()} "
                        "within the selected orb; "
                        "the exact contact time was not verified."
                    )
                if window_start and window_end:
                    timing += f" Calculated contact window: {window_start} to {window_end}."

            area_list = affected_areas(event)
            area_text = "; ".join(area_list)
            try:
                score = float(event.get("score") or 0.0)
            except (TypeError, ValueError, OverflowError):
                score = 0.0
            if not math.isfinite(score):
                score = 0.0
            points.append(MajorTurningPoint(
                date=event_date,
                category=category,
                title=title,
                significance=_turning_point_significance(
                    _turning_point_annual_importance(
                        event, record_for(event), natal_chart=natal_chart,
                    )
                ),
                timing=timing,
                evidence=evidence,
                affected_areas=area_list,
                practical_implication=_turning_point_practical_reading(
                    category, aspect, area_text, title,
                    transit_body=body, natal_body=target_label,
                ),
                monthly_context="",
                interpretation_record=record_for(event),
                natal_point_type=str(event.get("natal_point_type") or "planet"),
                midpoint_of=event.get("midpoint_of"),
                midpoint_axis=bool(event.get("midpoint_axis")),
                source_event_ids=[canonical_event_id(event)],
            ))

    # One final stable deduplication guards against source data that repeats a
    # station or eclipse through both a grouped record and a direct record.
    deduped: Dict[tuple, MajorTurningPoint] = {}
    for point in points:
        key = (point.date, point.end_date, point.category.casefold(), point.title.casefold())
        deduped.setdefault(key, point)
    selected = list(deduped.values())
    return sorted(selected, key=lambda point: (point.date, point.category, point.title))


def _decode_json_object(response: str) -> Dict[str, Any]:
    """Decode a JSON object from a structured yearly narrative response."""
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(response or "").strip(), flags=re.IGNORECASE)
    try:
        start = raw.find("{")
        if start < 0:
            return {}
        value, _ = json.JSONDecoder().raw_decode(raw[start:])
        return value if isinstance(value, dict) else {}
    except (ValueError, json.JSONDecodeError, IndexError):
        return {}


async def _generate_western_turning_point_readings(
    points: List[MajorTurningPoint],
) -> str:
    """Generate the Section 04 overview and its source-bound card readings."""
    source_rows = []
    for index, point in enumerate(points, start=1):
        if str(point.significance or "").casefold() == "contextual":
            # Calendar background is presented in a compact date table. It
            # does not need a separate paragraph that competes with personal
            # contacts or repeats generic station/eclipse advice.
            continue
        record = point.interpretation_record if isinstance(point.interpretation_record, dict) else {}
        supported_focus_links = [
            link for link in record.get("focus_links") or []
            if isinstance(link, dict)
            and str(link.get("reason") or "").casefold().startswith("natal ")
        ]
        chart_link_evidence = []
        for link in record.get("annual_area_links") or []:
            if not isinstance(link, dict):
                continue
            try:
                link_priority = int(link.get("priority_rank") or 0)
            except (TypeError, ValueError, OverflowError):
                link_priority = 0
            if link_priority >= 2:
                chart_link_evidence.extend(str(reason) for reason in link.get("reasons") or [] if reason)
        source_rows.append({
            "id": f"P{index:02d}",
            "category": point.category,
            "title": point.title,
            "method_label": (
                point.interpretation_record.get("method_label")
                or point.category
                if point.category in {
                    "Secondary progression", "Solar arc direction", "Solar return aspect",
                }
                else None
            ),
            "calculated_aspect": point.interpretation_record.get("aspect"),
            "date": point.date.isoformat(),
            "end_date": point.end_date.isoformat() if point.end_date else None,
            "timing_qualification": point.timing,
            "exact_pass_dates": [value.isoformat() for value in point.exact_pass_dates or []],
            "exact_pass_timestamps": list(point.exact_pass_timestamps or []),
            "calculated_evidence": point.evidence,
            "affected_areas": point.affected_areas,
            "chart_link_evidence": list(dict.fromkeys(chart_link_evidence)),
            "existing_reading": point.practical_implication,
            "canonical_focus_links": supported_focus_links,
        })
    if not source_rows:
        return "The selected dates below are calendar background. Personal contact cards appear only where a calculated natal link is available."
    prompt = f"""Write reader-friendly practical interpretations for the supplied calculated turning points. Return valid JSON only.

SOURCE RECORDS (authoritative; preserve IDs and dates):
{json.dumps(source_rows, ensure_ascii=False, separators=(',', ':'))}

Return this shape:
{{"summary":"35-55 word overview of this timeline", "items":[{{"id":"P01","interpretation":"35-55 words"}}]}}

Rules:
- Return one item for every supplied ID, in source order.
- P## values are internal JSON join keys only; never include them in the summary or reader-facing interpretations.
- Explain what the specific calculated contact or event can prompt the reader to review in the supplied affected area.
- Distinguish cooperative aspects (trines/sextiles), demanding aspects (squares/oppositions/quincunxes), blended conjunctions, and contextual stations/eclipse dates accurately. Do not label a contact as an assured good or bad outcome.
- If a source row supplies method_label, name that technique explicitly and keep it distinct from transits. A solar-return chart aspect is a chart snapshot, not an exact transit pass; a secondary progression or solar-arc direction is not a transit.
- Use the calculated evidence, affected area, and chart_link_evidence. Do not add placements, houses, aspects, dates, causal claims, or life events that are not in the source record. Connect a transit to a life area only when the supplied chart link supports that connection; a broad topic label alone is not evidence.
- Preserve timing_qualification. For sampled/closest-approach records, describe them as observations or background conditions, not as exact events on that date. For multiple exact_pass_dates, state that the contact returns and suggest reviewing what changed since the earlier pass.
- Keep the reading specific to affected_areas. Do not turn an Ascendant or Sun contact into career advice unless the supplied chart_link_evidence establishes a career or daily-work bridge.
- Do not repeat the date or raw evidence string. Give a distinct practical interpretation for each record, with one concrete action or decision check.
- The summary must explain how to read the selected timeline without implying an event outcome. If the source list is empty, say no event met the report's selection criteria; do not imply that nothing will happen.
- Keep each interpretation to 35-55 words. No generic encouragement and no career, health, finance, or relationship prediction."""
    response = await _call_llm_json(
        prompt,
        max_tokens=min(5200, max(900, len(source_rows) * 115)),
        context="western_turning_point_readings",
    )
    value = _decode_json_object(response)
    summary = re.sub(r"\s+", " ", str(value.get("summary") or "")).strip()
    if not 25 <= len(summary.split()) <= 70 or sentence_quality_issues(summary):
        summary = ""
    shared_sources = [json.dumps(source_rows, ensure_ascii=False)]
    if (
        contains_internal_id(summary)
        or contains_internal_generator_language(summary)
        or unsupported_astrology_facts(summary, shared_sources)
    ):
        summary = ""
    generated = value.get("items")
    if not isinstance(generated, list):
        return summary
    source_by_id = {item["id"]: item for item in source_rows}
    seen = set()
    accepted_copy: List[str] = []
    retry_rows: List[Dict[str, Any]] = []

    def copy_issues(text: str, source: Dict[str, Any]) -> List[str]:
        issues = list(sentence_quality_issues(text))
        if re.search(
            r"\b(?:this|these) (?:demanding|supportive|cooperative|challenging)?\s*"
            r"(?:contact|transit|influence) (?:brings?|puts?|places?) .*? into focus\b|"
            r"\b(?:also part of this review|brings? .{0,45} into focus)\b",
            text, re.IGNORECASE,
        ):
            issues.append("generic_contact_framing")
        if any(_monthly_copy_similarity(text, previous) >= 0.78 for previous in accepted_copy):
            issues.append("repeats_another_turning_point_reading")
        area_text = " ".join(str(item) for item in source.get("affected_areas") or [])
        if area_text and not any(
            token.casefold() in text.casefold()
            for token in re.findall(r"[A-Za-z]{5,}", area_text)
        ):
            issues.append("does_not_explain_affected_chart_area")
        if len(source.get("exact_pass_dates") or []) > 1 and not re.search(
            r"\b(?:revisit|review|return|again|later pass|second pass|compare what changed)\b",
            text,
            re.IGNORECASE,
        ):
            issues.append("does_not_explain_the_returning_pass")
        timing = str(source.get("timing_qualification") or "").casefold()
        if any(marker in timing for marker in ("sampled", "closest daily approach", "not verified")) and re.search(
            r"\b(?:conjoins|squares|trines|sextiles|opposes|quincunxes)\b",
            text,
            re.IGNORECASE,
        ):
            issues.append("treats_a_sampled_observation_as_an_exact_event")
        return list(dict.fromkeys(issues))

    for item in generated:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        source = source_by_id.get(item_id)
        if not source or item_id in seen:
            continue
        text = re.sub(r"\s+", " ", str(item.get("interpretation") or "")).strip()
        word_count = len(text.split())
        if not 24 <= word_count <= 70:
            retry_rows.append({"id": item_id, "text": text, "issues": ["use 35-55 words"]})
            continue
        allowed_sources = [json.dumps(source, ensure_ascii=False)]
        if (
            contains_internal_id(text)
            or contains_internal_generator_language(text)
            or unsupported_astrology_facts(text, allowed_sources)
        ):
            retry_rows.append({"id": item_id, "text": text, "issues": ["use only the supplied evidence"]})
            continue
        if source["category"] in {
            "Transit contact", "Secondary progression", "Solar arc direction", "Solar return aspect",
        }:
            aspect = str(source["title"]).split()[1].casefold() if len(str(source["title"]).split()) > 1 else ""
            if source.get("calculated_aspect"):
                aspect = str(source["calculated_aspect"]).casefold()
            if aspect and aspect not in text.casefold():
                retry_rows.append({"id": item_id, "text": text, "issues": ["name the calculated aspect"]})
                continue
        issues = copy_issues(text, source)
        if issues:
            retry_rows.append({"id": item_id, "text": text, "issues": issues})
            continue
        point_index = int(source.get("point_index", int(item_id[1:]) - 1))
        if not 0 <= point_index < len(points):
            continue
        points[point_index].practical_implication = text
        seen.add(item_id)
        accepted_copy.append(text)

    # Retry only prose that failed sentence-level or semantic checks. The
    # calculated source rows and IDs remain fixed, so the rewrite cannot change
    # an event, date, chart area, or contact target.
    source_by_id = {item["id"]: item for item in source_rows}
    for batch_start in range(0, len(retry_rows), 5):
        batch = retry_rows[batch_start:batch_start + 5]
        retry_payload = [{
            "id": row["id"],
            "calculated_source": source_by_id.get(row["id"], {}),
            "rejected_copy": row.get("text", ""),
            "issues_to_correct": row.get("issues", []),
        } for row in batch]
        retry_prompt = f"""Rewrite only the supplied rejected turning-point readings. Return valid JSON only: {{"items":[{{"id":"P01","interpretation":"35-55 words"}}]}}.

Preserve each ID and every supplied date, contact, target, and affected area. Explain why this specific contact matters to the listed chart area and give one practical check. Write natural, precise English. Avoid generic openings such as “this demanding contact” or “brings the area into focus”; do not repeat the rejected wording or another accepted card. Do not add a placement, house, aspect, event, or outcome. IDs are private join keys and must not appear in prose.

AUTHORITATIVE SOURCES:
{json.dumps(retry_payload, ensure_ascii=False, separators=(',', ':'))}"""
        try:
            retry_response = await _call_llm_json(
                retry_prompt,
                max_tokens=min(1800, 550 + 170 * len(batch)),
                context=f"western_turning_point_copy_retry_{batch_start // 5 + 1}",
            )
        except Exception:
            logger.warning("western_turning_point_copy_retry_unavailable batch=%d", batch_start // 5 + 1)
            continue
        retry_items = _decode_json_object(retry_response).get("items")
        if not isinstance(retry_items, list):
            continue
        for retry_item in retry_items:
            if not isinstance(retry_item, dict):
                continue
            item_id = str(retry_item.get("id") or "")
            source = source_by_id.get(item_id)
            if not source or item_id not in {row["id"] for row in batch}:
                continue
            text = re.sub(r"\s+", " ", str(retry_item.get("interpretation") or "")).strip()
            allowed_sources = [json.dumps(source, ensure_ascii=False)]
            if (
                not 30 <= len(text.split()) <= 60
                or contains_internal_id(text)
                or contains_internal_generator_language(text)
                or unsupported_astrology_facts(text, allowed_sources)
                or sentence_quality_issues(text)
                or copy_issues(text, source)
            ):
                logger.warning("western_turning_point_copy_retry_rejected id=%s", item_id)
                continue
            if source["category"] == "Transit contact":
                aspect = str(source["title"]).split()[1].casefold() if len(str(source["title"]).split()) > 1 else ""
                if aspect and aspect not in text.casefold():
                    continue
            point_index = int(source.get("point_index", int(item_id[1:]) - 1))
            if 0 <= point_index < len(points):
                points[point_index].practical_implication = text
                accepted_copy.append(text)
    return summary


async def _generate_western_methodology_narrative(
    raw_result: Dict[str, Any],
    natal_chart: Dict[str, Any],
) -> str:
    """Generate a personalized plain-language reading guide from exact settings."""
    meta = raw_result.get("meta") or {}
    options = meta.get("options") or {}
    if not isinstance(options, dict):
        options = {}
    aspects = options.get("aspects") or {}
    detection = options.get("detection") or {}
    if not isinstance(aspects, dict):
        aspects = {}
    if not isinstance(detection, dict):
        detection = {}
    orb = (aspects.get("orb") or {}).get("default") if isinstance(aspects.get("orb"), dict) else None
    if orb is None:
        orb = aspects.get("orb_deg", 3.0)
    transit_options = options.get("transits") or {}
    bodies = (
        transit_options.get("bodies_resolved") or transit_options.get("bodies")
        if isinstance(transit_options, dict) else []
    )
    if isinstance(bodies, str):
        bodies = [bodies]
    aspect_types = aspects.get("types") or ["conjunction", "opposition", "square", "trine", "sextile", "quincunx"]
    if isinstance(aspect_types, str):
        aspect_types = [aspect_types]
    source = {
        "year": (meta.get("target_year") or meta.get("year")),
        "chart_convention": meta.get("chart_context") or meta.get("system"),
        "house_system": natal_chart.get("house_system"),
        "birth_time_known": natal_chart.get("time_known", True) is not False,
        "birth_time_precision": natal_chart.get("birth_time_precision"),
        "birth_time_uncertainty_minutes": natal_chart.get("birth_time_uncertainty_minutes"),
        "timezone": (meta.get("timezone") or {}).get("resolved") if isinstance(meta.get("timezone"), dict) else None,
        "transit_bodies": bodies,
        "aspect_types": aspect_types,
        "default_orb_degrees": orb,
        "scan_step_hours": detection.get("scan_step_hours", 6),
        "refine_exact": detection.get("refine_exact", True),
        "minimum_strength": detection.get("min_strength", 0.6),
        "selected_contact_count": len(raw_result.get("raw_events") or []),
    }
    prompt = f"""Write a concise, personalized explanation for the methodology section of a Western yearly astrology report. Return valid JSON only.

CALCULATED SETTINGS (authoritative):
{json.dumps(source, ensure_ascii=False, separators=(',', ':'))}

Return {{"explanation":"80-110 words"}}.
Explain what these settings mean for reading this report: the selected chart convention and house system, the planets/aspects checked, how orb and scan/refinement affect dates, and the limitation of supplied birth-time accuracy. If birth time is unknown, say house/angle interpretation is omitted and date-only positions use local noon. State that contact scores measure selected contact prominence, not favorable outcomes or event probabilities. Do not describe event shortlist rules; the report prints those separately from calculated selection settings. Do not mention optional techniques or software. Use only supplied settings; do not invent settings, techniques, sources, or predictions."""
    response = await _call_llm_json(prompt, max_tokens=300, context="western_methodology_explanation")
    value = _decode_json_object(response)
    text = re.sub(r"\s+", " ", str(value.get("explanation") or "")).strip()
    if not 50 <= len(text.split()) <= 140:
        return ""
    if source["birth_time_known"] is False and not re.search(r"noon|unknown birth time", text, re.IGNORECASE):
        return ""
    if not re.search(r"score|contact prominence", text, re.IGNORECASE):
        return ""
    # Section 07 also has deterministic notes generated from the actual
    # renderer settings. Reject model copy that introduces unsupported chart
    # facts or duplicates/contradicts optional-method and shortlist notes.
    source_text = json.dumps(source, ensure_ascii=False, separators=(",", ":"))
    if (
        contains_internal_id(text)
        or contains_internal_generator_language(text)
        or unsupported_astrology_facts(text, [source_text])
        or re.search(
            r"\b(?:progressions?|solar\s+arcs?|solar\s+returns?|midpoints?|declination(?:\s+aspects?)?)\b",
            text,
            re.IGNORECASE,
        )
        or re.search(
            r"\b(?:quarterly|top\s+eight|eight\s+contacts?|two\s+per\s+month|\d+\s+per\s+month)\b",
            text,
            re.IGNORECASE,
        )
        or (
            not source["refine_exact"]
            and re.search(r"\b(?:refin(?:e|es|ed|ement)|exact\s+(?:hit|contact|date|time))\b", text, re.IGNORECASE)
        )
        # Sampled observations of a long-running contact can fall on
        # different dates in different sections. Exact-pass identity is
        # explained by the deterministic note, so reject broader claims that
        # every appearance must share one date/target/aspect.
        or re.search(
            r"\b(?:wherever|whenever|each time)\b.{0,100}\b(?:appears?|listed|shown)\b"
            r".{0,120}\b(?:same|identical|unchanged)\b.{0,60}\b(?:date|target|aspect)\b"
            r"|\b(?:wherever|whenever|each time)\b.{0,140}\b(?:date|target|aspect)\b"
            r".{0,80}\b(?:stay|remain|are)\s+the\s+same\b"
            r"|\b(?:same|identical|unchanged)\s+(?:calculated\s+)?(?:date|target|aspect)\b"
            r".{0,100}\b(?:sections?|shortlists?|pages?)\b",
            text,
            re.IGNORECASE,
        )
    ):
        logger.warning("western_methodology_narrative_rejected reason=unsupported_or_conflicting_claim")
        return ""
    return text


def _build_annual_synthesis_inputs(
    heatmap: List[Dict[str, Any]],
    months: Dict[str, List[EventSummary]],
    top_events: List[TopEventSummary],
    natal_chart: Dict[str, Any] | None = None,
    target_year: str | int | None = None,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, AnnualEvidence]]:
    """Select annual windows and relevant natal/transit evidence for front matter."""
    natal_chart = natal_chart or {}
    # Keep all annual labels and cited contacts inside the same months that
    # feed the annual heatmap. This also protects callers that pass an
    # unfiltered top-event list containing the prior December.
    if target_year is not None:
        target_year_text = str(target_year)
        months = {
            str(month): events
            for month, events in months.items()
            if str(month).startswith(target_year_text)
        }
        heatmap = [
            item for item in heatmap
            if str(item.get("month") or "").startswith(target_year_text)
        ]
    allowed_months = {str(month) for month in months if re.fullmatch(r"\d{4}-\d{2}", str(month))}
    if allowed_months:
        heatmap = [
            item for item in heatmap
            if str(item.get("month") or "") in allowed_months
        ]
        top_events = [
            event for event in top_events
            if event.date is not None and event.date.strftime("%Y-%m") in allowed_months
        ]
    known_time = natal_chart.get("time_known", True) is not False
    if not known_time:
        # Keep the date-only Moon reference out of this narrative selection.
        months = {
            month: [event for event in events if str(event.natal_body or "").casefold() != "moon"]
            for month, events in months.items()
        }
        heatmap = _build_heatmap(months)
        top_events = [
            event for event in top_events
            if "moon" not in str(event.title or "").casefold()
            and "ascendant" not in str(event.title or "").casefold()
            and "midheaven" not in str(event.title or "").casefold()
        ]
    ranked_heat = sorted(heatmap, key=lambda item: float(item.get("intensity", 0)), reverse=True)
    peak_months = [str(item.get("month")) for item in ranked_heat[:3] if item.get("month")]
    quiet_months = [
        str(item.get("month"))
        for item in sorted(heatmap, key=lambda item: float(item.get("intensity", 0)))[:2]
        if item.get("month")
    ]
    top_event_months = [
        event.date.strftime("%Y-%m")
        for event in top_events[:3]
        if event.date is not None
    ]
    top_events_by_month: Dict[str, List[TopEventSummary]] = {}
    for event in top_events[:5]:
        if event.date is not None:
            top_events_by_month.setdefault(event.date.strftime("%Y-%m"), []).append(event)

    # Keep every month with calculated contacts until evidence ranking runs.
    # Pre-truncating a union of top-event, peak, and quiet months can exclude
    # stronger personal activations before their natal links are considered.
    contact_months = {
        month for month, events in months.items() if events
    } | set(top_events_by_month)
    selected_months = sorted(contact_months)
    labels_by_month: Dict[str, List[str]] = {}
    for month in selected_months:
        if month in peak_months:
            labels_by_month.setdefault(month, []).append("Higher calculated activity")
        if month in quiet_months:
            labels_by_month.setdefault(month, []).append("Comparatively quieter interval")
        if month in top_event_months:
            labels_by_month.setdefault(month, []).append("Contains a top-ranked event")
        if not labels_by_month.get(month):
            labels_by_month.setdefault(month, []).append("Calculated chart contacts")
    labels_by_month = {
        month: list(dict.fromkeys(labels))
        for month, labels in labels_by_month.items()
        if month in allowed_months or not allowed_months
    }

    evidence_by_id: Dict[str, AnnualEvidence] = {}
    evidence_id_by_key: Dict[tuple, str] = {}

    def register_evidence(evidence: AnnualEvidence) -> str:
        key = evidence.canonical_event_id or (
            evidence.date, evidence.contact.casefold(), (evidence.aspect or "").casefold()
        )
        if key in evidence_id_by_key:
            evidence_id = evidence_id_by_key[key]
            existing = evidence_by_id[evidence_id]
            if evidence.interpretation_record:
                existing.interpretation_record = evidence.interpretation_record
                existing.date_qualification = evidence.date_qualification
                canonical = str(evidence.interpretation_record.get("canonical_interpretation") or "").strip()
                if canonical:
                    existing.calculated_context = canonical
            elif (
                not existing.interpretation_record
                and len(evidence.calculated_context or "") > len(existing.calculated_context or "")
            ):
                existing.calculated_context = evidence.calculated_context
            return evidence_id
        evidence_id = f"E{len(evidence_by_id) + 1:03d}"
        evidence_id_by_key[key] = evidence_id
        evidence_by_id[evidence_id] = evidence
        return evidence_id

    evidence_ids_by_month: Dict[str, List[str]] = {}
    for month in sorted(labels_by_month):
        events = months.get(month, [])
        candidates: List[tuple[AnnualEvidence, float]] = []
        for event in events:
            try:
                source_score = abs(float(event.ranking_score if event.ranking_score is not None else event.score or 0.0))
            except (TypeError, ValueError, OverflowError):
                source_score = 0.0
            source_method = _annual_source_method_label(event)
            candidates.append((AnnualEvidence(
                date=event.date.isoformat(),
                contact=_annual_event_contact(event),
                aspect=event.aspect,
                calculated_context=_shared_interpretation_text(event),
                date_qualification=_annual_evidence_date_qualification(AnnualEvidence(
                    date=event.date.isoformat(), contact=_annual_event_contact(event),
                    interpretation_record=event.interpretation_record or {},
                    source_stream=event.stream or "transit",
                    source_event_type=event.event_type or "transit",
                    source_method=source_method,
                )),
                source_stream=event.stream or "transit",
                source_event_type=event.event_type or "transit",
                source_method=source_method,
                interpretation_record=event.interpretation_record or {},
                canonical_event_id=event.canonical_event_id,
            ), source_score))

        for top_event in top_events_by_month.get(month, []):
            event_date = top_event.date.isoformat()
            matching_event = next((
                event for event in events
                if (
                    top_event.canonical_event_id
                    and event.canonical_event_id == top_event.canonical_event_id
                ) or (
                    event.date.isoformat() == event_date
                    and canonical_event_key(event) == canonical_event_key({
                        "date": event_date,
                        "transit_body": top_event.transit_body,
                        "natal_body": top_event.natal_body,
                        "natal_point_type": top_event.natal_point_type,
                        "midpoint_of": top_event.midpoint_of,
                        "midpoint_axis": top_event.midpoint_axis,
                        "event_type": "midpoint" if top_event.natal_point_type == "midpoint" else "transit",
                        "aspect": top_event.aspect,
                    })
                )
            ), None)
            source_event = matching_event or top_event
            source_method = _annual_source_method_label(source_event)
            source_stream = (
                source_event.source_stream if isinstance(source_event, TopEventSummary)
                else source_event.stream
            )
            source_event_type = (
                source_event.source_event_type if isinstance(source_event, TopEventSummary)
                else source_event.event_type
            )
            top_evidence = AnnualEvidence(
                date=event_date,
                contact=_annual_event_contact(matching_event) if matching_event else top_event.title,
                aspect=matching_event.aspect if matching_event else None,
                calculated_context=(
                    _shared_interpretation_text(matching_event)
                    if matching_event else _shared_interpretation_text(top_event)
                ),
                date_qualification=_annual_evidence_date_qualification(AnnualEvidence(
                    date=event_date,
                    contact=_annual_event_contact(matching_event) if matching_event else top_event.title,
                    interpretation_record=(
                        matching_event.interpretation_record or top_event.interpretation_record or {}
                        if matching_event else top_event.interpretation_record or {}
                    ),
                    source_stream=source_stream or "transit",
                    source_event_type=source_event_type or "transit",
                    source_method=source_method,
                )),
                source_stream=source_stream or "transit",
                source_event_type=source_event_type or "transit",
                source_method=source_method,
                interpretation_record=(
                    matching_event.interpretation_record or top_event.interpretation_record or {}
                    if matching_event else top_event.interpretation_record or {}
                ),
                canonical_event_id=(
                    matching_event.canonical_event_id if matching_event else top_event.canonical_event_id
                ),
            )
            try:
                source_score = abs(float(top_event.ranking_score if top_event.ranking_score is not None else top_event.score or 0.0))
            except (TypeError, ValueError, OverflowError):
                source_score = 0.0
            candidates.append((top_evidence, source_score))

        unique_candidates: Dict[tuple[str, str, str], tuple[AnnualEvidence, float]] = {}
        for evidence, source_score in candidates:
            key = evidence.canonical_event_id or (
                evidence.date, evidence.contact.casefold(), (evidence.aspect or "").casefold()
            )
            previous = unique_candidates.get(key)
            if previous is None or bool(evidence.interpretation_record) > bool(previous[0].interpretation_record):
                unique_candidates[key] = (evidence, source_score)

        def evidence_rank(candidate: tuple[AnnualEvidence, float]) -> tuple[Any, ...]:
            evidence, source_score = candidate
            return (
                -_annual_evidence_significance_score(evidence, source_score=source_score),
                evidence.date,
                evidence.contact.casefold(),
            )

        # Prefer distinct contact families inside a month. This keeps a cluster
        # of repeated hits from consuming all three Section 01 evidence slots.
        remaining = sorted(unique_candidates.values(), key=evidence_rank)
        selected_candidates: List[tuple[AnnualEvidence, float]] = []
        selected_families: Set[tuple[str, str, str]] = set()
        selected_bodies: Set[str] = set()
        while remaining and len(selected_candidates) < 3:
            best_index = 0
            best_adjusted = -math.inf
            for index, candidate in enumerate(remaining):
                evidence, source_score = candidate
                parts = _annual_month_contact_parts(evidence)
                family = _annual_contact_family(evidence)
                body = parts[0].casefold() if parts else ""
                score = _annual_evidence_significance_score(evidence, source_score=source_score)
                repeat_verified_pass = (
                    family in selected_families
                    and _annual_evidence_is_verified_exact(evidence)
                )
                if family in selected_families and not repeat_verified_pass:
                    score -= 28.0
                if repeat_verified_pass:
                    # Preserve separate verified passes of a slow contact
                    # family; they are meaningful dates, not duplicate samples.
                    pass
                elif body == "moon" and body in selected_bodies:
                    score -= 14.0
                elif body and body in selected_bodies:
                    score -= 5.0
                if score > best_adjusted:
                    best_index, best_adjusted = index, score
            candidate = remaining.pop(best_index)
            selected_candidates.append(candidate)
            family = _annual_contact_family(candidate[0])
            if family != ("", "", ""):
                selected_families.add(family)
            parts = _annual_month_contact_parts(candidate[0])
            if parts:
                selected_bodies.add(parts[0].casefold())

        selected_evidence = [evidence for evidence, _ in selected_candidates]
        evidence_ids_by_month[month] = [register_evidence(item) for item in selected_evidence]

    month_inputs = []
    for month in sorted(labels_by_month):
        month_inputs.append({
            "month": month,
            "labels": labels_by_month[month],
            "calculated_intensity": next(
                (float(item.get("intensity", 0)) for item in heatmap if item.get("month") == month),
                0.0,
            ),
            "evidence_ids": evidence_ids_by_month.get(month, []),
            "evidence": [
                {
                    "id": evidence_id,
                    **evidence_by_id[evidence_id].model_dump(),
                    "canonical_interpretation": (evidence_by_id[evidence_id].interpretation_record or {}).get("canonical_interpretation", ""),
                    "canonical_focus_links": (evidence_by_id[evidence_id].interpretation_record or {}).get("focus_links", []),
                }
                for evidence_id in evidence_ids_by_month.get(month, [])
            ],
        })

    positions = {
        str(item.get("name") or "").casefold(): item
        for item in natal_chart.get("positions") or []
        if isinstance(item, dict)
    }
    house_rows = {
        int(item.get("number")): item
        for item in natal_chart.get("houses") or []
        if isinstance(item, dict) and str(item.get("number", "")).isdigit()
    }
    natal_house_system = re.sub(
        r"[^a-z]", "", str(natal_chart.get("house_system") or "").casefold(),
    )
    whole_sign_houses = natal_house_system in {"wholesign", "ws"}
    all_events = [event for event_list in months.values() for event in event_list]
    events_missing_shared_context = [
        event for event in all_events if not event.interpretation_record
    ]
    if events_missing_shared_context:
        fallback_layer = build_yearly_interpretation_layer(
            events_missing_shared_context,
            natal_chart,
            _ANNUAL_LIFE_AREAS,
            primary_topic_resolver=lambda event: str(getattr(event, "section", None) or "general"),
        )
        for event in events_missing_shared_context:
            event.interpretation_record = fallback_layer.get(canonical_event_key(event), {})
    area_inputs: List[Dict[str, Any]] = []
    for area in _ANNUAL_LIFE_AREAS:
        area_houses = set(area["houses"]) if known_time else set()
        target_names = {str(name).casefold() for name in area.get("bodies") or set()}
        chart_facts = []
        planet_labels = {
            "sun": "the Sun",
            "moon": "the Moon",
            "truenode": "the North Node",
            "northnode": "the North Node",
            "southnode": "the South Node",
        }
        def ordinal(value: int) -> str:
            suffix = "th" if 10 <= value % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
            return f"{value}{suffix}"

        # Put the primary house for each life area first. This keeps the
        # Section 03 chart basis aligned with the reader's question (for
        # example, the 7th house before the 5th in relationships, and the
        # 10th before the 6th in career), while retaining the same facts.
        house_priority = [
            int(number)
            for number in area.get("house_priority") or []
            if int(number) in area_houses
        ]
        ordered_area_houses = house_priority + sorted(area_houses - set(house_priority))
        for number in ordered_area_houses:
            row = house_rows.get(number)
            if not row:
                continue
            ruler_position = positions.get(str(row.get("ruler") or "").casefold())
            theme = str(row.get("theme") or "its stated life area").strip().rstrip(".")
            theme = theme[:1].lower() + theme[1:] if theme else "its stated life area"
            cusp_sign = str(row.get("cusp_sign") or "not recorded").strip()
            ruler_raw_name = str(row.get("ruler") or "the house ruler").strip()
            ruler_name = planet_labels.get(ruler_raw_name.casefold(), ruler_raw_name)
            if ruler_position:
                ruler_location = f"{ruler_position.get('sign') or 'an unrecorded sign'}"
                if known_time and ruler_position.get("house") is not None:
                    ruler_house = int(ruler_position["house"])
                    ruler_location += f" in your {ordinal(ruler_house)} house"
                ruler_sentence = f"Its ruler, {ruler_name}, is in {ruler_location}."
            else:
                ruler_sentence = f"Its ruler is {ruler_name}; the placement is not available in the chart data."
            natal_planets = [
                planet_labels.get(str(value).strip().casefold(), str(value).strip())
                for value in row.get("planets") or []
                if str(value).strip()
            ]
            if len(natal_planets) == 1:
                planet_sentence = f"This house contains {natal_planets[0]}."
            elif natal_planets:
                planet_names = (
                    " and ".join(natal_planets)
                    if len(natal_planets) == 2
                    else ", ".join(natal_planets[:-1]) + f", and {natal_planets[-1]}"
                )
                planet_sentence = f"This house contains {planet_names}."
            else:
                planet_sentence = "No natal planets are listed in this house."
            house_sign_sentence = (
                f"Its sign is {cusp_sign}."
                if whole_sign_houses else f"Its cusp is in {cusp_sign}."
            )
            chart_facts.append(
                f"Your {ordinal(number)} house covers {theme}. {house_sign_sentence} "
                f"{ruler_sentence} {planet_sentence}"
            )
        for name in sorted(target_names):
            position = positions.get(name)
            if not position:
                continue
            if not known_time and name == "moon":
                continue
            if any(name in fact.casefold() for fact in chart_facts):
                continue
            planet_name = str(position.get("name") or name)
            planet_name = planet_labels.get(planet_name.casefold(), planet_name)
            fact_name = re.sub(r"^the\s+", "", planet_name, flags=re.IGNORECASE)
            placement = str(position.get("sign") or "an unrecorded sign")
            if known_time and position.get("house") is not None:
                placement += f", house {position['house']}"
            chart_facts.append(f"Your natal {fact_name} is in {placement}.")
        if not known_time:
            chart_facts.insert(0, "Birth time unknown; Ascendant and house-based details are unavailable.")

        relevant_events = []
        for event in all_events:
            record = event.interpretation_record or {}
            area_link = next(
                (
                    item for item in record.get("annual_area_links") or []
                    if item.get("area") == area["key"]
                ),
                None,
            )
            if not area_link:
                continue
            if not known_time and str(event.natal_body or "").casefold() in {"moon", "ascendant", "mc", "midheaven"}:
                continue
            try:
                source_score = abs(float(
                    event.ranking_score if event.ranking_score is not None else event.score or 0.0
                ))
            except (TypeError, ValueError, OverflowError):
                source_score = 0.0
            relevant_events.append((
                event,
                int(area_link.get("priority_rank", area_link.get("rank") or 0)),
                "; ".join(area_link.get("reasons") or []),
                source_score,
            ))

        candidates = []
        seen_contacts = set()
        for event, relevance_rank, relevance_note, source_score in relevant_events:
            source_method = _annual_source_method_label(event)
            evidence = AnnualEvidence(
                date=event.date.isoformat(),
                contact=_annual_event_contact(event),
                aspect=event.aspect,
                calculated_context=_shared_interpretation_text(event),
                date_qualification=_annual_evidence_date_qualification(AnnualEvidence(
                    date=event.date.isoformat(), contact=_event_contact(event),
                    interpretation_record=event.interpretation_record or {},
                    source_stream=event.stream or "transit",
                    source_event_type=event.event_type or "transit",
                    source_method=source_method,
                )),
                source_stream=event.stream or "transit",
                source_event_type=event.event_type or "transit",
                source_method=source_method,
                interpretation_record=event.interpretation_record or {},
                canonical_event_id=event.canonical_event_id,
            )
            evidence_key = evidence.canonical_event_id or (
                evidence.date, evidence.contact.casefold(), (evidence.aspect or "").casefold()
            )
            if evidence_key in seen_contacts:
                continue
            seen_contacts.add(evidence_key)
            candidates.append({
                "event": event,
                "evidence": evidence,
                "character": _annual_contact_character(event.aspect),
                "relevance_rank": relevance_rank,
                "relevance_note": relevance_note,
                "source_score": source_score,
            })

        # Preserve a complete chart-linked pool for Section 01, where an
        # important cross-house ruler contact may be more relevant to a theme
        # than it is to the four-contact Section 03 card. Keep the same
        # significance/diversity ordering, but apply the display cap only to
        # Section 03.
        theme_candidates = _rank_annual_area_candidates(
            candidates, area["key"], limit=len(candidates),
        )
        candidates = _rank_annual_area_candidates(candidates, area["key"], limit=4)
        theme_evidence_ids = [
            register_evidence(item["evidence"])
            for item in theme_candidates
            if _annual_evidence_is_personal_contact(item["evidence"])
        ]

        selected_candidates = candidates

        area_evidence = []
        contact_notes = []
        contact_groups = {key: [] for key in ("cooperative", "demanding", "blended", "other")}
        for candidate in selected_candidates:
            event = candidate["event"]
            evidence = candidate["evidence"]
            evidence_id = register_evidence(evidence)
            area_evidence.append((evidence_id, evidence))
            character = candidate["character"]
            contact_groups[character].append(evidence_id)
            contact_notes.append({
                "evidence_id": evidence_id,
                "character": character,
                "date": evidence.date,
                "date_qualification": evidence.date_qualification,
                "method_label": _annual_evidence_method_label(evidence),
                "natal_connection": candidate["relevance_note"],
                "canonical_interpretation": (event.interpretation_record or {}).get("canonical_interpretation", ""),
                "canonical_focus_links": (event.interpretation_record or {}).get("focus_links", []),
                "interpretive_scope": _annual_evidence_interpretive_scope(evidence, area["key"]),
            })
        area_inputs.append({
            "area": area["key"],
            "title": area["title"],
            "focus": area["focus"],
            "chart_facts": chart_facts[:8],
            "evidence_ids": [evidence_id for evidence_id, _ in area_evidence],
            "theme_evidence_ids": list(dict.fromkeys(theme_evidence_ids)),
            "contact_groups": contact_groups,
            "contact_notes": contact_notes,
            "evidence": [
                {"id": evidence_id, **evidence.model_dump()}
                for evidence_id, evidence in area_evidence
            ],
        })
    return month_inputs, area_inputs, evidence_by_id


def _annual_evidence_priority(evidence: AnnualEvidence, area: str | None = None) -> int:
    """Return the strongest explicit natal-link tier for calculated evidence."""
    links = (evidence.interpretation_record or {}).get("annual_area_links") or []
    priorities = []
    for link in links:
        if not isinstance(link, dict) or (area and str(link.get("area") or "") != area):
            continue
        try:
            # ``rank`` is a cumulative legacy score, not an evidence tier.
            # Only the explicit priority_rank field may qualify an event.
            priorities.append(int(link.get("priority_rank") or 0))
        except (TypeError, ValueError, OverflowError):
            continue
    return max(priorities or [0])


def _annual_evidence_linked_houses(evidence: AnnualEvidence, area: str) -> Set[int]:
    """Return only the houses explicitly linked to this event and life area."""
    record = evidence.interpretation_record or {}
    links = record.get("annual_area_links") or []
    linked: Set[int] = set()
    for link in links:
        if not isinstance(link, dict) or str(link.get("area") or "") != area:
            continue
        values = link.get("linked_houses")
        if isinstance(values, (list, tuple, set)):
            for value in values:
                try:
                    linked.add(int(value))
                except (TypeError, ValueError, OverflowError):
                    continue
        # Older serialized records may not carry linked_houses. Recover the
        # house numbers only from the explicit occupied/rulership reasons.
        if not values:
            for reason in link.get("reasons") or []:
                for match in re.finditer(r"\b(?:in|rules) house (\d+)\b", str(reason), re.IGNORECASE):
                    try:
                        linked.add(int(match.group(1)))
                    except (TypeError, ValueError, OverflowError):
                        continue
    return linked


def _annual_evidence_can_support_distinct_themes(
    evidence: AnnualEvidence,
    current_area: str,
    prior_areas: Set[str],
) -> bool:
    """Allow reuse only when the same contact has separate direct house links.

    Some natal planets legitimately connect two life areas, for example a
    planet occupying the 9th house while ruling the 10th. In that case one
    transit can illuminate both themes, but the prose must explain each
    area's own calculated house bridge. Broad topic associations do not allow
    reuse.
    """
    areas = {str(area or "").strip() for area in prior_areas if str(area or "").strip()}
    area = str(current_area or "").strip()
    if not area or not areas or area in areas:
        return False
    areas.add(area)
    return all(
        _annual_evidence_priority(evidence, linked_area) >= 2
        and bool(_annual_evidence_linked_houses(evidence, linked_area))
        for linked_area in areas
    )


def _annual_evidence_area_bridge_is_explained(
    text: str,
    evidence: AnnualEvidence,
    area: str,
) -> bool:
    """Check that prose explains the explicit house link for a theme.

    The target's placement alone is not enough when the same contact is used
    for multiple themes. The prose must also connect the placement or ruler
    relationship to the life area being discussed.
    """
    bridge = _annual_evidence_area_bridge(evidence, area)
    if not bridge:
        return True

    record = evidence.interpretation_record or {}
    area_links = [
        item for item in record.get("annual_area_links") or []
        if isinstance(item, dict) and str(item.get("area") or "") == area
    ]
    parts = _annual_month_contact_parts(evidence)
    if not area_links or not parts:
        return False
    target = _annual_reader_point_name(parts[2]).casefold()
    clean = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold())
    if not re.search(rf"(?<![a-z]){re.escape(target)}(?![a-z])", clean):
        return False

    area_terms = {
        "career": ("career", "public role", "professional"),
        "finance": ("income", "financial", "money", "shared resources"),
        "love": ("relationship", "partnership", "romance", "creative"),
        "family": ("home", "family", "household", "foundation"),
        "health": ("routine", "daily work", "workload", "health", "energy"),
        "personal_growth": ("learning", "wider perspective", "travel", "reflection", "study"),
    }.get(area, (area.replace("_", " "),))
    if not any(term in clean for term in area_terms):
        return False

    for link in area_links:
        if _annual_evidence_priority(evidence, area) < 2:
            continue
        for reason in link.get("reasons") or []:
            reason = str(reason or "")
            ruler = re.match(
                r"^Natal\s+(.+?)\s+rules house (\d+), associated with .+?\.?$",
                reason, flags=re.IGNORECASE,
            )
            occupied = re.match(
                r"^Natal\s+(.+?)\s+is in house (\d+), associated with .+?\.?$",
                reason, flags=re.IGNORECASE,
            )
            relationship = ruler or occupied
            if not relationship:
                continue
            _, house_text = relationship.groups()
            house = int(house_text)
            ordinal = _annual_ordinal_suffix(house)
            house_words = {
                1: "first", 2: "second", 3: "third", 4: "fourth",
                5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth",
                9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth",
            }
            house_named = bool(re.search(
                rf"\b(?:house\s*{house}|{house}{ordinal}\s+house|{house_words.get(house, '')}\s+house)\b",
                clean,
            ))
            if not house_named:
                continue
            if ruler and re.search(r"\b(rule|ruler|govern)\w*\b", clean):
                return True
            if occupied:
                return True
    return False


def _annual_evidence_area_bridge(evidence: AnnualEvidence, area: str) -> str:
    """State the calculated house or rulership path connecting a contact to an area."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return ""
    _, _, natal = parts
    natal_key = re.sub(r"[^a-z0-9]+", "", _annual_reader_point_name(natal).casefold())
    linked_houses = _annual_evidence_linked_houses(evidence, area)
    if not linked_houses:
        return ""
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area), {})
    area_title = str(area_spec.get("title") or area.replace("_", " ")).casefold()
    record = evidence.interpretation_record or {}

    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict) or str(link.get("area") or "") != area:
            continue
        for reason in link.get("reasons") or []:
            reason = str(reason or "").strip()
            occupied = re.match(
                r"^Natal\s+(.+?)\s+is in house (\d+), associated with (.+?)\.?$",
                reason, flags=re.IGNORECASE,
            )
            if occupied:
                planet, house_text, theme = occupied.groups()
                if (re.sub(r"[^a-z0-9]+", "", _annual_reader_point_name(planet).casefold()) == natal_key
                        and int(house_text) in linked_houses):
                    house = int(house_text)
                    return (
                        f"Your natal {_annual_reader_point_name(planet)} is in the {house}{_annual_ordinal_suffix(house)} "
                        f"house of {theme.rstrip('.').casefold()}, giving this contact a direct link to {area_title}."
                    )

            ruler = re.match(
                r"^Natal\s+(.+?)\s+rules house (\d+), associated with (.+?)\.?$",
                reason, flags=re.IGNORECASE,
            )
            if ruler:
                planet, house_text, theme = ruler.groups()
                if (re.sub(r"[^a-z0-9]+", "", _annual_reader_point_name(planet).casefold()) == natal_key
                        and int(house_text) in linked_houses):
                    house = int(house_text)
                    placement = _annual_natal_placement_suffix(
                        str(record.get("natal_context") or ""), natal,
                    )
                    placement = f"; its placement is {placement}" if placement else ""
                    return (
                        f"Your natal {_annual_reader_point_name(planet)} rules the {house}{_annual_ordinal_suffix(house)} "
                        f"house of {theme.rstrip('.').casefold()}{placement}, linking this contact to {area_title}."
                    )
    return ""


def _annual_ordinal_suffix(value: int) -> str:
    if 10 <= value % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")


def _annual_contact_symbolism(
    evidence: AnnualEvidence,
    *,
    area: str = "",
) -> str:
    """Explain the relationship between the two calculated planetary functions."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return "This contact is a prompt to review the chart themes it connects."
    transit, aspect, natal = (_annual_reader_point_name(value) for value in parts)
    themes = {
        "sun": "self-direction", "moon": "emotional needs",
        "mercury": "communication", "venus": "values and connection",
        "mars": "initiative", "jupiter": "growth", "saturn": "responsibility",
        "uranus": "change", "neptune": "ideals", "pluto": "deep change",
        "chiron": "sensitive learning", "northnode": "development",
        "truenode": "development", "meannode": "development",
        "southnode": "familiar patterns", "ascendant": "self-presentation",
        "asc": "self-presentation", "midheaven": "public direction",
        "mc": "public direction", "descendant": "one-to-one agreements",
        "dsc": "one-to-one agreements", "ic": "home foundations",
        "imumcoeli": "home foundations",
    }
    transit_theme = themes.get(re.sub(r"[^a-z0-9]+", "", transit.casefold()), "a current priority")
    natal_theme = themes.get(re.sub(r"[^a-z0-9]+", "", natal.casefold()), "a personal priority")
    same_point = re.sub(r"[^a-z0-9]+", "", transit.casefold()) == re.sub(r"[^a-z0-9]+", "", natal.casefold())
    if same_point:
        return {
            "conjunction": f"It intensifies attention to {natal_theme}; choose what deserves deliberate focus.",
            "square": f"It presses you to adjust how you express {natal_theme}, rather than relying on habit.",
            "opposition": f"It makes balance in how you use {natal_theme} more visible.",
            "trine": f"It offers room to use {natal_theme} with greater ease and intention.",
            "sextile": f"It offers an opening to develop {natal_theme} through a deliberate choice.",
            "quincunx": f"It calls for a practical adjustment in how you use {natal_theme}.",
        }.get(aspect, f"It brings your approach to {natal_theme} into review.")
    normalized_area = str(area or "").casefold().strip()
    if normalized_area:
        if normalized_area == "career":
            area_prompt = "compare the growth you want with the authority and capacity the role provides."
        elif normalized_area == "finance":
            linked_houses = _annual_evidence_linked_houses(evidence, "finance")
            if 8 in linked_houses and not linked_houses.intersection({2, 11}):
                area_prompt = "verify shared costs, responsibilities and terms before changing an arrangement."
            else:
                area_prompt = "check current figures and obligations before committing money or time."
        elif normalized_area == "love":
            if _annual_evidence_is_fifth_house_love_link_only(evidence):
                area_prompt = "choose one creative or enjoyable activity and give it realistic time."
            else:
                area_prompt = "clarify expectations and reciprocity without treating the contact as a relationship outcome."
        elif normalized_area == "family":
            area_prompt = "consider how a decision affects household responsibilities and available support."
        elif normalized_area == "health":
            area_prompt = "use this only to review routines, workload and rest, not to assess health."
        elif normalized_area == "personal_growth":
            area_prompt = "choose a learning or reflection goal that fits the time you can sustain."
        else:
            area_prompt = "identify one practical response that fits the evidence and your circumstances."

        if aspect in {"trine", "sextile"}:
            return (
                f"This {aspect} connects {transit_theme} with {natal_theme}; {area_prompt}"
            )
        if aspect == "square":
            return (
                f"This square puts {transit_theme} in tension with {natal_theme}; {area_prompt}"
            )
        if aspect == "opposition":
            return (
                f"This opposition sets {transit_theme} beside {natal_theme}; {area_prompt}"
            )
        if aspect == "conjunction":
            return (
                f"This conjunction brings {transit_theme} and {natal_theme} together; {area_prompt}"
            )
        if aspect == "quincunx":
            return (
                f"This quincunx calls for adjustment between {transit_theme} and {natal_theme}; {area_prompt}"
            )
    return {
        "conjunction": f"The conjunction brings {transit_theme} and {natal_theme} into one focus; decide what deserves emphasis.",
        "square": f"The square can set {transit_theme} against {natal_theme}; decide which demand needs attention first, then adjust the plan.",
        "opposition": f"The opposition draws {transit_theme} and {natal_theme} into a balancing act. Name what each requires before deciding.",
        "trine": f"The trine can make it easier to bring {transit_theme} into {natal_theme}; use the opening to strengthen one practical choice.",
        "sextile": f"The sextile offers a chance to connect {transit_theme} with {natal_theme}; it calls for an intentional next step.",
        "quincunx": f"The quincunx calls for a practical adjustment between {transit_theme} and {natal_theme}.",
    }.get(aspect, f"This contact brings {transit_theme} and {natal_theme} into the same decision.")


def _annual_evidence_is_fifth_house_love_link_only(evidence: AnnualEvidence) -> bool:
    houses = _annual_evidence_linked_houses(evidence, "love")
    return 5 in houses and 7 not in houses


def _annual_evidence_interpretive_scope(evidence: AnnualEvidence, area: str) -> str:
    """Explain the scope of a calculated life-area link for narrative writers."""
    record = evidence.interpretation_record or {}
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict) or str(link.get("area") or "") != area:
            continue
        supplied = str(link.get("interpretive_scope") or "").strip()
        if supplied:
            return supplied
    if area == "love":
        houses = _annual_evidence_linked_houses(evidence, area)
        if 5 in houses and 7 not in houses:
            return (
                "5th-house romance, creative expression and enjoyment; this does not by itself establish "
                "a 7th-house partnership or agreement theme."
            )
        if 7 in houses and 5 not in houses:
            return "7th-house one-to-one relationship and agreement themes."
        if {5, 7}.issubset(houses):
            return "Both 5th-house romance and 7th-house partnership themes are linked."
    return ""


def _annual_evidence_area_scopes(evidence: AnnualEvidence) -> Dict[str, str]:
    """Return explicit scope notes for all calculated event-area links."""
    record = evidence.interpretation_record or {}
    output: Dict[str, str] = {}
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        area = str(link.get("area") or "").strip()
        scope = _annual_evidence_interpretive_scope(evidence, area)
        if area and scope:
            output[area] = scope
    return output


def _annual_fifth_house_partnership_claim_is_unsupported(
    text: str,
    evidence: Iterable[AnnualEvidence],
) -> bool:
    """Do not turn a 5th-house romance link into a 7th-house agreement claim."""
    if not re.search(
        r"\b(?:partnerships?|agreements?|one-to-one|marriage|shared obligations?)\b",
        str(text or ""),
        re.IGNORECASE,
    ):
        return False
    relevant = list(evidence)
    return bool(relevant) and all(
        _annual_evidence_is_fifth_house_love_link_only(item)
        for item in relevant
    )


def _annual_finance_income_claim_is_unsupported(
    text: str,
    evidence: Iterable[AnnualEvidence],
) -> bool:
    """Keep 8th-house shared-resource contacts from being described as income evidence."""
    if not re.search(
        r"\b(?:income|earnings?|salary|wages?|pay|savings?|spending|budget)\b",
        str(text or ""),
        re.IGNORECASE,
    ):
        return False
    relevant = list(evidence)
    return bool(relevant) and all(
        not (_annual_evidence_linked_houses(item, "finance") & {2, 11})
        for item in relevant
    )


def _annual_evidence_timing_quality(evidence: AnnualEvidence) -> str:
    """Return timing provenance for Section 01 without inferring exactness."""
    record = evidence.interpretation_record or {}
    quality = str(record.get("timing_quality") or "").casefold()
    if quality in {
        "verified_exact", "chart_snapshot", "closest_daily_approach",
        "sampled_within_orb", "unverified",
    }:
        return quality
    contact_timing = str(record.get("contact_timing") or "").casefold()
    source_event_type = str(
        evidence.source_event_type
        or record.get("source_event_type")
        or record.get("event_type")
        or record.get("type")
        or ""
    ).casefold()
    stream = str(evidence.source_stream or record.get("stream") or "").casefold()
    if (
        contact_timing == "calculated_exact"
        and stream == "progressed"
        and source_event_type in {"progression", "solar_arc"}
    ):
        return "verified_exact"
    if contact_timing in {"closest_daily_approach", "sampled_within_orb"}:
        return contact_timing
    if str(record.get("event_type") or "").casefold() in {"solar_return", "solar_return_aspect"}:
        return "chart_snapshot"
    # Evidence is serialized into the report model before the final editorial
    # pass. Internal timing metadata is intentionally excluded there, so retain
    # the already-validated reader-safe qualification as the serialization
    # fallback instead of silently downgrading exact dates to unverified.
    qualification = re.sub(
        r"[^a-z0-9]+", " ", str(evidence.date_qualification or "").casefold(),
    ).strip()
    if "verified exact" in qualification:
        return "verified_exact"
    if "solar return" in qualification and "snapshot" in qualification:
        return "chart_snapshot"
    if "closest daily approach" in qualification:
        return "closest_daily_approach"
    if "sampled within orb" in qualification:
        return "sampled_within_orb"
    return "unverified"


def _annual_evidence_is_verified_exact(evidence: AnnualEvidence) -> bool:
    return _annual_evidence_timing_quality(evidence) == "verified_exact"


def _annual_evidence_date_qualification(evidence: AnnualEvidence) -> str:
    quality = _annual_evidence_timing_quality(evidence)
    if quality == "verified_exact":
        return "verified exact contact date"
    if quality == "chart_snapshot":
        return "solar-return chart snapshot date, not a transit pass"
    if quality == "closest_daily_approach":
        return "closest daily approach; exact contact date not verified"
    if quality == "sampled_within_orb":
        return "sampled within orb; exact contact date not verified"
    return "date supplied by the event record; exactness not verified"


def _annual_evidence_timing_is_respected(text: str, evidence: AnnualEvidence) -> bool:
    """Reject exact-date language when the event record only provides a sample."""
    quality = _annual_evidence_timing_quality(evidence)
    clean = str(text or "").casefold()
    if quality == "verified_exact":
        return True
    if quality == "chart_snapshot":
        return bool(re.search(r"\b(snapshot|solar[- ]return chart)\b", clean))
    return bool(re.search(
        r"\b(sample(?:d)?|closest|approximate(?:ly)?|not verified|not an exact|not exact)\b",
        clean,
    ))


def _annual_evidence_targets_theme(evidence: AnnualEvidence, subjects: Set[str]) -> bool:
    """Require a transit target to be part of the theme's calculated natal pattern."""
    record = evidence.interpretation_record or {}
    point_type = str(record.get("natal_point_type") or "planet").casefold()
    midpoint_of = str(record.get("midpoint_of") or "")
    if point_type == "midpoint" or midpoint_of:
        components = {
            re.sub(r"[^a-z0-9]+", "", part.casefold())
            for part in midpoint_of.split("/")
            if part.strip()
        }
        return len(components) == 2 and components.issubset(subjects)
    parsed_contact = _annual_month_contact_parts(evidence)
    target = re.sub(
        r"[^a-z0-9]+", "",
        str(
            record.get("canonical_natal_body")
            or record.get("natal_body")
            or (parsed_contact[2] if parsed_contact else "")
        ).casefold(),
    )
    point_aliases = {
        "ascendant": "asc", "midheaven": "mc",
        "descendant": "dsc", "imumcoeli": "ic",
    }
    target = point_aliases.get(target, target)
    normalized_subjects = {point_aliases.get(subject, subject) for subject in subjects}
    return bool(target and target in normalized_subjects)


def _annual_evidence_strength(evidence: AnnualEvidence) -> float:
    """Read the calculated contact strength without turning it into a rating."""
    try:
        value = abs(float((evidence.interpretation_record or {}).get("contact_score") or 0))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _annual_evidence_duration_significance(evidence: AnnualEvidence) -> float:
    """Use an explicit calculated active-window duration when supplied."""
    try:
        days = float((evidence.interpretation_record or {}).get("calculated_window_days"))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(days) or days < 0:
        return 0.0
    return min(1.0, math.log1p(days) / math.log1p(90.0))


def _annual_transit_significance(evidence: AnnualEvidence) -> float:
    """Give year-shaping transits more weight than routine fast contacts."""
    parts = _annual_month_contact_parts(evidence)
    body = parts[0].casefold() if parts else ""
    return {
        "pluto": 4.0,
        "uranus": 3.8,
        "neptune": 3.6,
        "saturn": 3.6,
        "jupiter": 3.2,
        "chiron": 2.5,
        "truenode": 2.2,
        "northnode": 2.2,
        "meannode": 2.0,
        "mars": 1.8,
        "sun": 1.4,
        "venus": 1.3,
        "mercury": 1.3,
        "moon": 0.4,
    }.get(body, 0.8)


def _annual_aspect_significance(evidence: AnnualEvidence) -> float:
    """Rank contact geometry for annual relevance, separately from orb strength."""
    parts = _annual_month_contact_parts(evidence)
    aspect = parts[1] if parts else str(evidence.aspect or "").casefold()
    return {
        "conjunction": 1.0,
        "conjunct": 1.0,
        "opposition": 0.95,
        "square": 0.95,
        "trine": 0.85,
        "sextile": 0.8,
        "quincunx": 0.65,
        "inconjunct": 0.65,
    }.get(aspect, 0.5)


def _annual_evidence_significance_score(
    evidence: AnnualEvidence,
    area: str | None = None,
    *,
    source_score: float = 0.0,
) -> float:
    """Score annual relevance using natal linkage and transit scale before orb."""
    personal = 1.0 if _annual_evidence_is_personal_contact(evidence) else 0.0
    priority = _annual_evidence_priority(evidence, area)
    try:
        supplied_strength = abs(float(source_score))
    except (TypeError, ValueError, OverflowError):
        supplied_strength = 0.0
    if not math.isfinite(supplied_strength):
        supplied_strength = 0.0
    strength = min(2.0, max(_annual_evidence_strength(evidence), supplied_strength))
    return (
        personal * 100.0
        + priority * 22.0
        + _annual_transit_significance(evidence) * 12.0
        + _annual_evidence_duration_significance(evidence) * 6.0
        + _annual_aspect_significance(evidence) * 5.0
        + strength * 4.0
    )


def _rank_annual_area_candidates(
    candidates: List[Dict[str, Any]],
    area: str,
    *,
    limit: int = 4,
) -> List[Dict[str, Any]]:
    """Select Section 03 evidence by annual relevance with soft diversity."""
    remaining = []
    for candidate in candidates:
        evidence = candidate.get("evidence")
        if not isinstance(evidence, AnnualEvidence):
            continue
        score = _annual_evidence_significance_score(
            evidence,
            area,
            source_score=candidate.get("source_score") or 0.0,
        )
        remaining.append((score, candidate))

    selected: List[Dict[str, Any]] = []
    selected_families: Dict[tuple[str, str, str], int] = {}
    selected_bodies: Dict[str, int] = {}
    selected_targets: Dict[str, int] = {}
    while remaining and len(selected) < max(0, limit):
        best_index = 0
        best_score = -math.inf
        for index, (base_score, candidate) in enumerate(remaining):
            evidence = candidate["evidence"]
            family = _annual_contact_family(evidence)
            parts = _annual_month_contact_parts(evidence)
            body = parts[0].casefold() if parts else ""
            target = parts[2].casefold() if parts else ""
            repeated_exact_pass = (
                selected_families.get(family, 0) > 0
                and _annual_evidence_is_verified_exact(evidence)
            )
            adjusted = base_score
            if selected_families.get(family, 0):
                # Preserve a second verified pass of a slow campaign, while
                # preventing ordinary repeated samples from filling the card.
                adjusted -= 3.0 if repeated_exact_pass else 14.0
            if body and selected_bodies.get(body, 0):
                adjusted -= 12.0 if body == "moon" else 4.0
            if target and selected_targets.get(target, 0):
                adjusted -= 3.0
            if adjusted > best_score:
                best_index, best_score = index, adjusted

        _, chosen = remaining.pop(best_index)
        selected.append(chosen)
        evidence = chosen["evidence"]
        family = _annual_contact_family(evidence)
        parts = _annual_month_contact_parts(evidence)
        if family != ("", "", ""):
            selected_families[family] = selected_families.get(family, 0) + 1
        if parts:
            body, _, target = parts
            selected_bodies[body.casefold()] = selected_bodies.get(body.casefold(), 0) + 1
            selected_targets[target.casefold()] = selected_targets.get(target.casefold(), 0) + 1

    return selected


def _annual_contact_family(evidence: AnnualEvidence) -> tuple[str, str, str]:
    """Identify repeated hits to the same natal target by the same transit."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return "", "", ""
    transit, aspect, natal = parts

    def point_key(value: str) -> str:
        # Evidence may mix display labels ("Pluto square Mars"), canonical
        # records ("Transiting Pluto" / "natal Mars"), or placement context.
        # Normalize to the calculated point identity so equivalent contacts
        # cannot evade Section 03 diversity checks.
        normalized = _annual_reader_text(str(value or ""))
        normalized = re.sub(
            r"\b(?:transiting|transit|natal)\b", " ", normalized, flags=re.IGNORECASE,
        )
        normalized = re.sub(r"\s+", " ", normalized).strip().casefold()
        point_names = (
            "north node", "south node", "midheaven", "descendant", "ascendant",
            "imum coeli", "sun", "moon", "mercury", "venus", "mars", "jupiter",
            "saturn", "uranus", "neptune", "pluto", "chiron", "mc", "ic", "dsc", "asc",
        )
        for point in point_names:
            if re.search(rf"(?<![a-z0-9]){re.escape(point)}(?![a-z0-9])", normalized):
                return {
                    "mc": "midheaven", "ic": "imum coeli",
                    "dsc": "descendant", "asc": "ascendant",
                }.get(point, point)
        return re.sub(r"[^a-z0-9]+", "", normalized)

    canonical_aspect = _ANNUAL_CONTACT_ASPECTS.get(
        str(aspect).casefold(), str(aspect).casefold(),
    )
    return point_key(transit), canonical_aspect, point_key(natal)


def _annual_contact_families_named_in_text(
    text: str,
    evidence_ids: List[str],
    evidence_by_id: Dict[str, AnnualEvidence],
) -> set[tuple[str, str, str]]:
    """Resolve the contact families a customer-facing paragraph actually names."""
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", str(text or "").strip())
        if part.strip()
    ]
    return {
        _annual_contact_family(evidence_by_id[evidence_id])
        for evidence_id in evidence_ids
        if evidence_id in evidence_by_id
        and any(
            _annual_contact_is_named(
                sentence,
                evidence_by_id[evidence_id].model_copy(update={
                    "contact": _annual_evidence_base_contact(evidence_by_id[evidence_id]),
                }),
            )
            for sentence in sentences
        )
        and _annual_contact_family(evidence_by_id[evidence_id]) != ("", "", "")
    }


def _annual_source_method_label(source: Any) -> str:
    """Resolve the calculated technique from structured event provenance."""
    record = getattr(source, "interpretation_record", None)
    if not isinstance(record, dict):
        record = {}
    label = str(
        getattr(source, "source_method", "")
        or record.get("method_label")
        or record.get("method")
        or record.get("technique")
        or ""
    ).strip()
    if label:
        normalized = re.sub(r"[^a-z0-9]+", "_", label.casefold()).strip("_")
        if "solar_arc" in normalized or "solararc" in normalized:
            return "Solar-arc directed"
        if "secondary_progress" in normalized or "progression" == normalized:
            return "Secondary progressed"
        if "solar_return" in normalized:
            return "Solar-return chart"
    stream = str(
        getattr(source, "source_stream", "")
        or record.get("stream")
        or getattr(source, "stream", "")
    ).casefold()
    event_type = str(
        getattr(source, "source_event_type", "")
        or record.get("source_event_type")
        or record.get("event_type")
        or record.get("type")
        or getattr(source, "event_type", "")
    ).casefold()
    if stream == "progressed" and event_type == "progression":
        return "Secondary progressed"
    if stream == "progressed" and event_type == "solar_arc":
        return "Solar-arc directed"
    if event_type in {"solar_return", "solar_return_aspect"}:
        return "Solar-return chart"
    return ""


def _annual_evidence_method_label(evidence: AnnualEvidence) -> str:
    """Return the calculated technique label when the evidence carries one."""
    label = _annual_source_method_label(evidence)
    if label:
        return label
    record = evidence.interpretation_record or {}
    # Older records sometimes preserve a reader-facing technique prefix only
    # in the contact label. Recognize only the supported, explicit labels.
    prefix = str(evidence.contact or "").split(":", 1)[0].strip().casefold()
    known_prefixes = {
        "secondary progressed": "Secondary progressed",
        "solar-arc directed": "Solar-arc directed",
        "solar-return chart": "Solar-return chart",
    }
    return known_prefixes.get(prefix, "")


def _annual_evidence_base_contact(evidence: AnnualEvidence) -> str:
    """Strip the reader-facing method prefix before matching the contact itself."""
    contact = str(evidence.contact or "").strip()
    method = _annual_evidence_method_label(evidence)
    if method:
        contact = re.sub(rf"^{re.escape(method)}\s*:\s*", "", contact, flags=re.IGNORECASE)
    return contact


def _annual_evidence_method_is_named(text: str, evidence: AnnualEvidence) -> bool:
    """Require complementary techniques to be named in the interpretation."""
    method = _annual_evidence_method_label(evidence).casefold()
    clean = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()
    if not method:
        # An explicitly named complementary technique must not accidentally
        # bind the same sentence to an ordinary transit with an identical
        # planet/aspect/target/date label.
        return not bool(re.search(
            r"\b(?:secondary progressed|secondary progression|solar arc|solar return chart)\b",
            clean,
        ))
    if method == "secondary progressed":
        return "secondary progressed" in clean or "secondary progression" in clean
    if method == "solar-arc directed":
        return "solar arc" in clean and ("directed" in clean or "direction" in clean)
    if method == "solar-return chart":
        return "solar return chart" in clean or "solar return snapshot" in clean
    required = [word for word in re.findall(r"[a-z0-9]+", method) if word not in {"a", "the"}]
    return all(word in clean for word in required)


def _annual_method_sentence(evidence: AnnualEvidence) -> str:
    """Return a concise method phrase for the contact's own sentence."""
    label = _annual_evidence_method_label(evidence).casefold()
    if label == "secondary progressed":
        return "a secondary-progression observation"
    if label == "solar-arc directed":
        return "a solar-arc direction observation"
    if label == "solar-return chart":
        return "a solar-return chart snapshot"
    return ""


def _annual_evidence_sentence_matches(text: str, evidence: AnnualEvidence) -> bool:
    """Bind a displayed Section 03 contact, date, method, and timing claim."""
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", str(text or "").strip())
        if part.strip()
    ]
    base_evidence = evidence.model_copy(update={"contact": _annual_evidence_base_contact(evidence)})
    return any(
        _annual_contact_is_named(sentence, base_evidence)
        and _annual_evidence_date_is_named(sentence, evidence)
        and _annual_evidence_timing_is_respected(sentence, evidence)
        and _annual_evidence_method_is_named(sentence, evidence)
        for sentence in sentences
    )


def _annual_copy_has_unsupported_house_ruler_claim(
    text: str,
    evidence_ids: List[str],
    evidence_by_id: Dict[str, AnnualEvidence],
    natal_chart: Optional[Dict[str, Any]],
) -> bool:
    """Reject Section 03 prose that mistakes a planet's house for its rulership.

    A contact to a planet occupying a house is not automatically a contact to
    that house's ruler. When prose calls a dated contact an activation of a
    numbered house ruler, bind the sentence to the natal target and verify that
    target against the calculated house record.
    """
    if not text or not isinstance(natal_chart, dict):
        return False
    houses = {
        int(item["number"]): item
        for item in natal_chart.get("houses") or []
        if isinstance(item, dict) and str(item.get("number") or "").isdigit()
    }
    ruler_pattern = re.compile(
        r"\b(?:house\s*[- ]?\s*(?P<house_a>\d{1,2})|"
        r"(?P<house_b>\d{1,2})(?:st|nd|rd|th)[ -]+house)\s+(?:ruler|lord)\b|"
        r"\b(?:ruler|lord)\s+of\s+(?:your\s+)?(?:the\s+)?"
        r"(?:house\s*[- ]?\s*)?(?P<house_c>\d{1,2})(?:st|nd|rd|th)?\s+house\b",
        re.IGNORECASE,
    )
    candidate_evidence = [
        evidence_by_id[evidence_id]
        for evidence_id in evidence_ids
        if evidence_id in evidence_by_id
    ]
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", str(text).strip())
        if part.strip()
    ]
    for sentence in sentences:
        for match in ruler_pattern.finditer(sentence):
            house_number = int(match.group("house_a") or match.group("house_b") or match.group("house_c"))
            house = houses.get(house_number)
            expected_ruler = re.sub(
                r"[^a-z0-9]+", "", str((house or {}).get("ruler") or "").casefold()
            )
            if not expected_ruler:
                return True

            bound_contacts = [
                evidence for evidence in candidate_evidence
                if _annual_evidence_sentence_matches(sentence, evidence)
            ]
            if bound_contacts:
                for evidence in bound_contacts:
                    contact_parts = _annual_month_contact_parts(evidence)
                    natal_target = re.sub(
                        r"[^a-z0-9]+", "",
                        str(contact_parts[2] if contact_parts else "").casefold(),
                    )
                    if natal_target != expected_ruler:
                        return True
                continue

            # For a standalone rulership statement, require the chart's actual
            # ruler to be named immediately after the claim. This avoids
            # treating an unrelated planet elsewhere in the sentence as proof.
            tail = sentence[match.end():match.end() + 42]
            expected_names = {
                expected_ruler,
                {"truenode": "northnode", "meannode": "northnode"}.get(expected_ruler, expected_ruler),
            }
            first_planet = re.search(
                r"\b(Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|North Node|South Node)\b",
                tail,
                re.IGNORECASE,
            )
            claimed_ruler = re.sub(
                r"[^a-z0-9]+", "", first_planet.group(1).casefold()
            ) if first_planet else ""
            claimed_ruler = {"northnode": "truenode", "southnode": "southnode"}.get(
                claimed_ruler, claimed_ruler,
            )
            if claimed_ruler not in expected_names:
                return True
    return False


def _fallback_annual_life_area_overview(area: str, evidence: AnnualEvidence) -> str:
    """Write a dated, evidence-bound Section 03 overview when generated prose is incomplete."""
    contact = _annual_natural_contact_sentence(evidence).strip()
    method_phrase = _annual_method_sentence(evidence)
    if method_phrase:
        contact = f"{contact.rstrip('.')} (this is {method_phrase})"
    date_prefix = _annual_evidence_date_prefix(evidence).strip()
    symbolism = _annual_contact_symbolism(evidence, area=area).strip()
    if not contact or not date_prefix or not symbolism:
        return ""
    return re.sub(r"\s+", " ", f"{date_prefix} {contact}. {symbolism}").strip()


def _fallback_annual_natal_background_overview(
    area: str,
    natal_basis: List[str],
) -> str:
    """Write a useful, non-dated synthesis when no distinct annual contact remains."""
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area), {})
    area_title = str(area_spec.get("title") or area.replace("_", " ")).strip().casefold()
    subject = {
        "career": "career direction and public responsibilities",
        "finance": "income and shared resources",
        "love": "relationships and creative enjoyment",
        "family": "home and family life",
        "health": "daily routines and service",
        "personal_growth": "learning and wider perspective",
    }.get(area, area_title)
    house_themes = {
        1: "identity and self-direction", 2: "income and personal resources",
        3: "communication and everyday learning", 4: "home and foundations",
        5: "creativity and enjoyment", 6: "daily routines and service",
        7: "partnerships and agreements", 8: "shared resources and obligations",
        9: "learning and wider perspectives", 10: "career and public responsibilities",
        11: "networks and long-term aims", 12: "reflection and work behind the scenes",
    }
    area_houses = set(area_spec.get("houses") or ())
    priority = list(area_spec.get("house_priority") or sorted(area_houses))
    fact_by_house: Dict[int, tuple[str, str, str, int]] = {}
    source_house_pattern = re.compile(
        r"Your\s+(?P<source>\d{1,2})(?:st|nd|rd|th)\s+house\s+covers\s+"
        r"(?P<theme>[^.]+)",
        re.IGNORECASE,
    )
    ruler_placement_pattern = re.compile(
        r"\b(?:its|the\s+house's)\s+ruler\s*,?\s*(?:the\s+)?"
        r"(?P<ruler>Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|North Node|South Node)\b"
        r"(?:(?!\.)[^.]){0,60}?\b(?:is\s+)?in\s+(?P<sign>[A-Za-z]+)\s+in\s+your\s+"
        r"(?P<placement>\d{1,2})(?:st|nd|rd|th)\s+house",
        re.IGNORECASE,
    )
    for fact in natal_basis or []:
        clean_fact = re.sub(r"\s+", " ", str(fact or "")).strip()
        source_match = source_house_pattern.search(clean_fact)
        ruler_match = ruler_placement_pattern.search(clean_fact)
        if not source_match or not ruler_match:
            continue
        source_house = int(source_match.group("source"))
        fact_by_house[source_house] = (
            source_match.group("theme").strip(),
            _annual_reader_point_name(ruler_match.group("ruler")),
            ruler_match.group("sign").title(),
            int(ruler_match.group("placement")),
        )

    for house in priority:
        parsed = fact_by_house.get(int(house))
        if not parsed:
            continue
        _, ruler, sign, placement_house = parsed
        source_ordinal = f"{int(house)}{_annual_ordinal_suffix(int(house))}"
        placement_ordinal = f"{placement_house}{_annual_ordinal_suffix(placement_house)}"
        bridge = house_themes.get(placement_house, "another area of life")
        ruler_name = f"the {ruler}" if ruler in {"Sun", "Moon"} else ruler
        sentence = (
            f"Your {subject} are linked with {bridge} through the placement of {ruler_name}, "
            f"ruler of your {source_ordinal} house, in {sign} in your {placement_ordinal} house."
        )
        # Keep singular subjects grammatical and avoid presenting natal
        # background as a newly timed event.
        if area == "career":
            sentence = sentence.replace("Your career direction and public responsibilities are", "Your career direction is")
        elif area == "finance":
            sentence = sentence.replace("Your income and shared resources are", "Your financial themes are")
        return (
            f"{sentence} This is natal background, not a dated prediction; "
            f"let it inform how you plan around {subject}."
        )

    basis = next((
        re.sub(r"\s+", " ", str(item or "")).strip()
        for item in natal_basis or [] if str(item or "").strip()
    ), "")
    basis = re.split(r"(?<=[.!?])\s+", basis, maxsplit=1)[0]
    return (
        f"Background reflection for {area_title}: {basis} "
        "This is natal context, not a dated prediction."
    ).strip() if basis else ""


def _ensure_annual_life_overviews_are_evidence_bound(
    forecasts: List[AnnualLifeAreaForecast],
) -> List[AnnualLifeAreaForecast]:
    """Keep Section 03 from showing selected dates beside an unrelated overview."""
    corrected = []
    for forecast in forecasts:
        personal_periods = [
            item for item in forecast.key_periods
            if _annual_evidence_is_personal_contact(item)
        ]
        overview = str(forecast.overview or "").strip()
        basis_openings = [
            re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", str(item or "")).strip(), maxsplit=1)[0]
            for item in forecast.natal_basis if str(item or "").strip()
        ]
        overview_repeats_chart_basis = any(
            opening and opening.casefold() in overview.casefold()
            for opening in basis_openings
        )
        # Section 03 overview, opportunity, and challenge must each add a
        # different dated point. The earlier evidence-binding safeguard only
        # checked whether the overview matched *some* selected period; it
        # could therefore replace an editorially awkward overview with the
        # same contact already used by the challenge.
        period_ids = [f"P{index}" for index in range(len(forecast.key_periods))]
        period_evidence = dict(zip(period_ids, forecast.key_periods))
        aspect_terms = {
            "conjunction": r"\b(?:conjunction|conjunct(?:s)?|conjoins?)\b",
            "square": r"\b(?:square|squares|squared)\b",
            "opposition": r"\b(?:opposition|opposes?|opposite)\b",
            "trine": r"\btrine(?:s)?\b",
            "sextile": r"\bsextile(?:s)?\b",
            "quincunx": r"\b(?:quincunx(?:es)?|inconjunct)\b",
        }
        point_pattern = (
            r"North Node|South Node|True Node|Midheaven|Ascendant|Descendant|Imum Coeli|"
            r"Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|"
            r"MC|ASC|DSC|IC"
        )
        copy_contact_pattern = re.compile(
            # Group the point-name alternatives. Without the inner group,
            # regex alternation binds more loosely than the aspect/date
            # sequence and only the final point names receive the required
            # grammar, so common copy such as "Pluto squares your natal Mars"
            # slips through the duplicate-contact guard.
            rf"(?P<transit>(?:{point_pattern}))(?:['’]s)?\s+"
            r"(?P<aspect>conjunction|conjuncts?|conjoins?|square(?:s|d)?|opposition|"
            r"opposes?|opposite|trines?|sextiles?|quincunx(?:es)?|inconjunct)\s+"
            rf"(?:to\s+)?(?:your\s+)?(?:natal\s+)?(?P<natal>(?:{point_pattern}))\b",
            re.IGNORECASE,
        )

        def copy_contact_families(text: str) -> set[tuple[str, str, str]]:
            families = set()
            for match in copy_contact_pattern.finditer(str(text or "")):
                aspect = _ANNUAL_CONTACT_ASPECTS.get(match.group("aspect").casefold())
                if not aspect:
                    continue
                candidate = AnnualEvidence(
                    date="2000-01-01",
                    contact=f"{match.group('transit')} {aspect} {match.group('natal')}",
                    aspect=aspect,
                )
                family = _annual_contact_family(candidate)
                if family != ("", "", ""):
                    families.add(family)
            return families

        def copy_names_contact_family(text: str, evidence: AnnualEvidence) -> bool:
            parts = _annual_month_contact_parts(evidence)
            if not parts:
                return False
            record = evidence.interpretation_record or {}
            if str(record.get("natal_point_type") or "planet").casefold() == "midpoint":
                return False
            transit, aspect, natal = parts
            clean = re.sub(r"[^a-z0-9]+", " ", _annual_reader_text(text).casefold()).strip()

            def named_point(point: str) -> bool:
                normalized = re.sub(r"[^a-z0-9]+", " ", _annual_reader_point_name(point).casefold()).strip()
                aliases = {
                    "midheaven": ("midheaven", "mc"),
                    "ascendant": ("ascendant", "asc"),
                    "descendant": ("descendant", "dsc"),
                    "imum coeli": ("imum coeli", "ic"),
                    "north node": ("north node", "true node"),
                    "south node": ("south node", "true south node"),
                }
                return any(
                    re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", clean)
                    for alias in aliases.get(normalized, (normalized,))
                )

            aspect_pattern = aspect_terms.get(aspect)
            return bool(
                aspect_pattern
                and named_point(transit)
                and named_point(natal)
                and re.search(aspect_pattern, clean)
            )

        def cited_contact_families(text: str) -> set[tuple[str, str, str]]:
            return {
                _annual_contact_family(item)
                for item in forecast.key_periods
                if (
                    _annual_evidence_sentence_matches(text, item)
                    or copy_names_contact_family(text, item)
                )
                and _annual_contact_family(item) != ("", "", "")
            }

        reserved_families = (
            _annual_contact_families_named_in_text(
                forecast.opportunities, period_ids, period_evidence,
            )
            | _annual_contact_families_named_in_text(
                forecast.challenges, period_ids, period_evidence,
            )
            | cited_contact_families(forecast.opportunities)
            | cited_contact_families(forecast.challenges)
            | copy_contact_families(forecast.opportunities)
            | copy_contact_families(forecast.challenges)
        )
        overview_families = _annual_contact_families_named_in_text(
            overview, period_ids, period_evidence,
        ) | cited_contact_families(overview) | copy_contact_families(overview)
        overview_reuses_another_field = bool(overview_families & reserved_families)
        overview_is_background = bool(re.search(
            r"\bbackground reflection\b|\bnatal background\b",
            overview,
            re.IGNORECASE,
        ))
        copy_needs_rewrite = (
            len(overview.split()) > 58
            or _annual_copy_has_editorial_artifact(overview)
            or overview_reuses_another_field
            or (overview_repeats_chart_basis and not overview_is_background)
            or bool(re.search(
                r"\b(?:the contacted natal|responsibilities, contribution, direction and public work|"
                r"which relates to (?:career|daily work|home|income))\b",
                overview,
                re.IGNORECASE,
            ))
        )
        if (
            overview_is_background
            and bool(forecast.natal_basis)
            and len(overview.split()) <= 58
            and not _annual_copy_has_editorial_artifact(overview)
            and not overview_reuses_another_field
        ):
            # A labeled natal-background paragraph is the intended fallback
            # when dated contacts are reserved for separate opportunity and
            # challenge readings. Do not replace it with one of those same
            # contacts merely because it cannot match a dated period.
            corrected.append(forecast)
            continue
        if not copy_needs_rewrite and (
            not personal_periods
            or any(_annual_evidence_sentence_matches(overview, item) for item in personal_periods)
        ):
            corrected.append(forecast)
            continue
        if personal_periods:
            distinct_periods = [
                item for item in personal_periods
                if _annual_contact_family(item) not in reserved_families
            ]
            # Prefer an already selected, distinct period over the strongest
            # contact if that strongest contact is already explained in a
            # neighboring Section 03 card. With no distinct period, use a
            # clearly natal-background overview instead of repeating a date.
            overview_candidates = distinct_periods
            if not overview_candidates and not overview_reuses_another_field:
                overview_candidates = personal_periods
            if not overview_candidates:
                replacement = _fallback_annual_natal_background_overview(
                    forecast.area, forecast.natal_basis,
                )
                if len(replacement.split()) > 58:
                    replacement = " ".join(replacement.split()[:58]).rstrip(" ,;:") + "."
                if replacement:
                    logger.warning(
                        "annual_life_overview_replaced area=%s reason=contact_reuse_without_distinct_period",
                        forecast.area,
                    )
                    corrected.append(forecast.model_copy(update={"overview": replacement}))
                    continue
                corrected.append(forecast)
                continue
            primary = max(
                overview_candidates,
                key=lambda item: _annual_evidence_significance_score(item, area=forecast.area),
            )
            replacement = _fallback_annual_life_area_overview(forecast.area, primary)
            replacement_is_grounded = bool(
                replacement and _annual_evidence_sentence_matches(replacement, primary)
            )
        else:
            # Sparse-contact areas still get a concise, explicitly natal
            # background sentence; don't preserve an overlong or malformed
            # generated overview just because no dated period is available.
            replacement = _fallback_annual_natal_background_overview(
                forecast.area, forecast.natal_basis,
            )
            if len(replacement.split()) > 58:
                replacement = " ".join(replacement.split()[:58]).rstrip(" ,;:") + "."
            replacement_is_grounded = bool(replacement)
        if replacement_is_grounded:
            logger.warning(
                "annual_life_overview_replaced area=%s reason=%s",
                forecast.area,
                "editorial_quality" if copy_needs_rewrite else "selected_period_not_bound_to_prose",
            )
            corrected.append(forecast.model_copy(update={"overview": replacement}))
        else:
            corrected.append(forecast)
    return corrected


def _annual_evidence_date_prefix(evidence: AnnualEvidence) -> str:
    """Build deterministic fallback wording that preserves timing provenance."""
    date_match = re.match(r"^(\d{4}-\d{2}-\d{2})", str(evidence.date or ""))
    date_text = str(evidence.date or "the recorded date")
    if date_match:
        try:
            date_text = _monthly_full_date_label(dt.date.fromisoformat(date_match.group(1)))
        except ValueError:
            date_text = date_match.group(1)
    quality = _annual_evidence_timing_quality(evidence)
    if quality == "verified_exact":
        return f"On {date_text},"
    if quality == "chart_snapshot":
        return f"In the solar-return chart dated {date_text},"
    if quality == "closest_daily_approach":
        return f"Near {date_text} (closest daily approach; exact timing not verified),"
    if quality == "sampled_within_orb":
        return f"Around {date_text} (sampled within orb; exact date not verified),"
    return f"Around {date_text} (exact timing not verified),"


def _annual_naturalize_customer_dates(text: Any) -> str:
    """Render ISO dates as readable month-day dates in reader-facing prose."""
    value = str(text or "")

    def replace(match: re.Match[str]) -> str:
        try:
            parsed = dt.date.fromisoformat(match.group(0))
        except ValueError:
            return match.group(0)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"

    return re.sub(r"\b20\d{2}-\d{2}-\d{2}\b", replace, value)


def _annual_reader_point_name(value: Any) -> str:
    """Use familiar point names in prose while keeping canonical IDs internal."""
    raw = re.sub(r"\s+", " ", str(value or "")).strip()
    raw = _annual_reader_text(raw)
    raw = re.sub(
        r"\bNorth\s+Node(?:\s+North\s+Node)+\b",
        "North Node",
        raw,
        flags=re.IGNORECASE,
    )
    compact = re.sub(r"[^a-z0-9]+", "", raw.casefold())
    if compact in {"truenode", "meannode", "northnode"}:
        return "North Node"
    if compact == "southnode":
        return "South Node"
    return raw


def _annual_reader_text(value: Any) -> str:
    """Normalize legacy node labels in customer-facing text only."""
    text = str(value or "")
    text = re.sub(
        r"\b(?:True|Mean)\s*Node\b|\b(?:TrueNode|MeanNode)\b",
        "North Node", text, flags=re.IGNORECASE,
    )
    text = re.sub(r"\bNorthNode\b", "North Node", text, flags=re.IGNORECASE)
    text = re.sub(r"\bSouthNode\b", "South Node", text, flags=re.IGNORECASE)
    # Some legacy contact labels already contain the reader-facing node name
    # followed by the canonical Swiss Ephemeris identifier (for example,
    # "North Node TrueNode"). Normalize the alias and collapse that duplicate
    # before any annual narrative or fallback reaches the PDF.
    text = re.sub(
        r"\bNorth\s+Node(?:\s+North\s+Node)+\b",
        "North Node",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\bSouth\s+Node(?:\s+South\s+Node)+\b",
        "South Node",
        text,
        flags=re.IGNORECASE,
    )
    return text


def _annual_evidence_contact_label(evidence: AnnualEvidence) -> str:
    """Keep technique identity visible even for older evidence records."""
    contact = _annual_reader_text(str(evidence.contact or "").strip())
    method = _annual_evidence_method_label(evidence)
    if method and not re.match(rf"^{re.escape(method)}\s*:", contact, flags=re.IGNORECASE):
        return f"{method}: {contact}"
    return contact


def _annual_primary_area_link(evidence: AnnualEvidence) -> Dict[str, Any]:
    """Return the highest-priority calculated life-area link, if available."""
    ranked = []
    for link in (evidence.interpretation_record or {}).get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        try:
            priority = int(link.get("priority_rank") or link.get("rank") or 0)
        except (TypeError, ValueError, OverflowError):
            priority = 0
        ranked.append((priority, str(link.get("area") or ""), link))
    return max(ranked, key=lambda item: (item[0], item[1]), default=(0, "", {}))[2]


def _annual_evidence_is_personal_contact(evidence: AnnualEvidence) -> bool:
    """Distinguish a transit to a natal point from contextual calendar items."""
    record = evidence.interpretation_record or {}
    lunation = (
        str(record.get("event_type") or "").casefold() == "contextual_lunation"
        or str(evidence.aspect or "").casefold() == "lunar_phase"
    )
    return (
        not _is_contextual_eclipse_evidence(evidence)
        and not lunation
        and _annual_month_contact_parts(evidence) is not None
    )


def _annual_copy_has_editorial_artifact(text: Any) -> bool:
    """Reject internal rulership fragments and malformed placement joins."""
    clean = str(text or "")
    planet = r"(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron)"
    if re.search(rf"\b(?P<target>{planet})\s+(?P=target)\s+(?:in|occupies|rules)\b", clean, re.IGNORECASE):
        return True
    if re.search(
        r"\bFor\s+[A-Za-z][A-Za-z &/-]{0,35},\s*(?:What to consider:|$)"
        r"|,\s+The\s+(?:conjunction|square|opposition|trine|sextile|quincunx)\b",
        clean, re.IGNORECASE,
    ):
        return True
    if re.search(r"\bfocus,\s+bringing\b", clean, re.IGNORECASE):
        return True
    # Catch tautological pairings such as "growth and perspective and growth
    # and perspective" before they reach a customer-facing fallback.
    words = re.findall(r"[a-z0-9]+", clean.casefold())
    for size in range(2, 7):
        for start in range(0, len(words) - (2 * size)):
            left = words[start:start + size]
            connector = words[start + size]
            right = words[start + size + 1:start + (2 * size) + 1]
            if connector in {"and", "with"} and left == right:
                return True
    bridge = re.search(
        rf"\bYour natal (?P<planet>{planet}) is in the (?P<house>\d+(?:st|nd|rd|th)) house, which relates to\b",
        clean,
        re.IGNORECASE,
    )
    if bridge:
        earlier_copy = clean[:bridge.start()]
        house_number_match = re.match(r"\d+", bridge.group("house"))
        if house_number_match and re.search(
            rf"\b{re.escape(bridge.group('planet'))}\b", earlier_copy, re.IGNORECASE,
        ):
            house_number = house_number_match.group(0)
            house_reference = rf"(?:\b{re.escape(bridge.group('house'))}\s+house\b|\bhouse\s+{house_number}\b)"
            if re.search(house_reference, earlier_copy, re.IGNORECASE):
                return True
    return bool(re.search(
        r"\bIt connects with\s+(?:your\s+)?Natal\b"
        r"|\bNatal\s+[A-Z][A-Za-z'-]*\s+rules?\s+houses?\s+\d+\b"
        r"|;\s*(?:your\s+)?Natal\b"
        r"|\b(?:aspect style|primary focus|priority rank|contact score)\s*:"
        r"|\bselected by\s+(?:the\s+)?(?:shared\s+)?(?:monthly|annual)\s+(?:topic|selection|ranking)\s+rule\b"
        r"|\b(?:secondary progressed|solar[- ]arc directed)\s*:"
        rf"|\b{planet}\s+(?:conjunction|opposition|square|trine|sextile|quincunx)\s+(?:to\s+)?(?:your\s+)?natal\s+{planet}\b"
        r"|\b(Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto)\s+in\s+\1\s+in\b"
        r"|\bFor\s+[^.!?]{1,90},\s*(?:On|Around|Near)\s+(?:\d{4}-\d{2}-\d{2}|"
        r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
        r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b"
        r"|\b(?:connects?|links?)\s+(?P<linkphrase>.{5,120}?)\s+with\s+(?P=linkphrase)\b"
        r"|\bthrough a chart[- ]linked theme\b"
        r"|\bcooperative symbolic prompt\b"
        r"|\bcan give change in\b"
        r"|\bTogether,\s+their themes of\b"
        r"|[,;](?=[A-Za-z])"
        rf"|\b{planet}(?:in|rules?|conjunction|conjunct|square|opposition|trine|sextile|quincunx)\b"
        rf"|\b{planet}\s+(?:conjunction|conjunct|conjuncts|square|squares|opposition|opposes|opposite|trine|trines|sextile|sextiles|quincunx|quincunxes)\s+(?:natal\s+)?({planet})\s*[,;:]\s+\1\s+(?:in|occupies|rules)\b",
        clean,
        re.IGNORECASE,
    ) or sentence_quality_issues(clean))


def _select_annual_significant_month_inputs(
    month_inputs: List[Dict[str, Any]],
    evidence_by_id: Dict[str, AnnualEvidence],
    limit: int = 6,
) -> List[Dict[str, Any]]:
    """Choose the strongest evidence-backed months, then return them chronologically."""
    ranked = []
    for item in month_inputs:
        evidence = [
            evidence_by_id[evidence_id]
            for evidence_id in item.get("evidence_ids") or []
            if evidence_id in evidence_by_id
        ]
        if not evidence:
            continue
        try:
            intensity = float(item.get("calculated_intensity") or 0)
        except (TypeError, ValueError, OverflowError):
            intensity = 0.0
        if not math.isfinite(intensity):
            intensity = 0.0
        has_top_event = any(
            "top-ranked event" in str(label).casefold()
            for label in item.get("labels") or []
        )
        personal_evidence = [value for value in evidence if _annual_evidence_is_personal_contact(value)]
        ranking_evidence = personal_evidence or evidence
        contact_scores = sorted(
            (_annual_evidence_significance_score(value) for value in ranking_evidence),
            reverse=True,
        )
        ranked.append((
            -max(contact_scores or [0.0]),
            -(sum(contact_scores[:2]) * 0.25),
            -int(has_top_event),
            -min(intensity, 3.0),
            str(item.get("month") or ""),
            item,
        ))

    # Greedily favor distinct transit-contact families and life areas. These
    # are soft preferences only: there is no quarter quota, and a genuinely
    # concentrated year can still produce clustered highlights.
    remaining = sorted(ranked)
    selected_rows = []
    family_counts: Dict[tuple[str, str, str], int] = {}
    body_counts: Dict[str, int] = {}
    area_counts: Dict[str, int] = {}
    for _ in range(max(0, limit)):
        if not remaining:
            break
        best_index = 0
        best_score = -math.inf
        for index, row in enumerate(remaining):
            item = row[-1]
            evidence = [
                evidence_by_id[evidence_id]
                for evidence_id in item.get("evidence_ids") or []
                if evidence_id in evidence_by_id
            ]
            personal_evidence = [
                value for value in evidence
                if _annual_evidence_is_personal_contact(value)
            ]
            primary = max(
                personal_evidence or evidence,
                key=_annual_evidence_significance_score,
                default=None,
            )
            score = -float(row[0]) - float(row[1])
            if primary is not None:
                family = _annual_contact_family(primary)
                parts = _annual_month_contact_parts(primary)
                body = parts[0].casefold() if parts else ""
                primary_area = _annual_primary_area_link(primary)
                area = str(primary_area.get("area") or "")
                repeated_verified_pass = (
                    family_counts.get(family, 0) > 0
                    and _annual_evidence_is_verified_exact(primary)
                )
                if not repeated_verified_pass:
                    score -= family_counts.get(family, 0) * 22.0
                    score -= body_counts.get(body, 0) * (13.0 if body == "moon" else 4.0)
                score -= area_counts.get(area, 0) * 3.0
            if score > best_score:
                best_index, best_score = index, score
        chosen = remaining.pop(best_index)
        selected_rows.append(chosen)
        chosen_evidence = [
            evidence_by_id[evidence_id]
            for evidence_id in chosen[-1].get("evidence_ids") or []
            if evidence_id in evidence_by_id
        ]
        personal_evidence = [
            value for value in chosen_evidence
            if _annual_evidence_is_personal_contact(value)
        ]
        primary = max(
            personal_evidence or chosen_evidence,
            key=_annual_evidence_significance_score,
            default=None,
        )
        if primary is not None:
            family = _annual_contact_family(primary)
            parts = _annual_month_contact_parts(primary)
            body = parts[0].casefold() if parts else ""
            primary_area = _annual_primary_area_link(primary)
            area = str(primary_area.get("area") or "")
            family_counts[family] = family_counts.get(family, 0) + 1
            if body:
                body_counts[body] = body_counts.get(body, 0) + 1
            if area:
                area_counts[area] = area_counts.get(area, 0) + 1
    selected = [row[-1] for row in selected_rows]
    return sorted(selected, key=lambda item: str(item.get("month") or ""))


def _build_annual_theme_candidates(
    area_inputs: List[Dict[str, Any]],
    natal_chart: Dict[str, Any] | None,
    evidence_by_id: Dict[str, AnnualEvidence],
) -> List[Dict[str, Any]]:
    """Select three distinct annual life themes from natal prominence and 2027 links.

    This ranks already-calculated chart and transit evidence; it does not add
    placements, contacts, or timing. One life-area candidate can appear only
    once, and the same transit evidence is assigned to at most one theme.
    """
    chart = natal_chart if isinstance(natal_chart, dict) else {}
    known_time = chart.get("time_known") is not False
    area_specs = {item["key"]: item for item in _ANNUAL_LIFE_AREAS}
    positions = {
        re.sub(r"[^a-z0-9]+", "", str(item.get("name") or "").casefold()): item
        for item in chart.get("positions") or []
        if isinstance(item, dict)
        and item.get("name")
        # A noon-calculated Moon sign is not a reliable natal placement when
        # the birth time is unknown. Do not let it select or describe a theme.
        and not (
            not known_time
            and re.sub(r"[^a-z0-9]+", "", str(item.get("name") or "").casefold()) == "moon"
        )
    }
    for angle in ((chart.get("angles") or {}).values() if known_time else []):
        if not isinstance(angle, dict):
            continue
        angle_name = re.sub(r"[^a-z0-9]+", "", str(angle.get("name") or "").casefold())
        if angle_name:
            positions.setdefault(angle_name, angle)
            if angle_name == "ascendant":
                positions.setdefault("asc", angle)
            elif angle_name == "midheaven":
                positions.setdefault("mc", angle)
    houses = {
        int(item.get("number")): item
        for item in chart.get("houses") or []
        if known_time and isinstance(item, dict) and str(item.get("number") or "").isdigit()
    }
    aspects = [
        item for item in chart.get("aspects") or []
        if isinstance(item, dict)
        and (known_time or not any(
            str(item.get(point) or "").casefold() in {"moon", "asc", "ascendant", "mc", "midheaven"}
            for point in ("p1", "p2")
        ))
    ]
    natal_profile = chart.get("natal_interpretation_profile") or {}
    signatures = natal_profile.get("signatures") or []
    candidates = []

    def norm_name(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

    def planet_weight(value: Any) -> float:
        return float(PLANET_WEIGHTS.get(norm_name(value), 0.8))

    for order, area in enumerate(area_inputs or []):
        key = str(area.get("area") or "")
        spec = area_specs.get(key)
        if not spec:
            continue
        area_houses = set(spec.get("houses") or ()) if known_time else set()
        area_bodies = {norm_name(name) for name in spec.get("bodies") or ()}
        if key == "health":
            # Section 01 must not turn any first-house planet contact into a
            # daily-routine theme. Ground this annual theme in the 6th house:
            # its occupants and its calculated ruler are eligible evidence.
            if not known_time:
                continue
            sixth_house = houses.get(6)
            if not sixth_house:
                continue
            sixth_occupants = {
                norm_name(name) for name in sixth_house.get("planets") or []
                if norm_name(name) in PLANET_WEIGHTS
                and norm_name(name) not in {"truenode", "meannode", "northnode", "southnode"}
            }
            sixth_ruler = norm_name(sixth_house.get("ruler"))
            area_houses = {6}
            area_bodies = set(sixth_occupants)
            if sixth_ruler in positions:
                area_bodies.add(sixth_ruler)
            if not area_bodies:
                continue
        theme_subjects: Set[str] = set()
        basis: List[str] = []
        occupied_weight = 0.0
        ruler_weight = 0.0
        house_priority = [
            number for number in spec.get("house_priority", [])
            if number in area_houses
        ]
        house_order = house_priority + sorted(area_houses - set(house_priority))
        # Keep a short annual theme coherent. Some broad areas (especially
        # personal growth) cover several unlike houses; only expand beyond the
        # primary house when the selected method explicitly treats those
        # houses as one shared topic, such as income and shared resources.
        try:
            theme_house_limit = int(spec.get("theme_house_limit") or 0)
        except (TypeError, ValueError, OverflowError):
            theme_house_limit = 0
        if theme_house_limit > 0:
            house_order = house_order[:theme_house_limit]
        occupied_facts: List[str] = []
        ruler_facts: List[str] = []
        occupied_conjunction_pairs: Set[frozenset[str]] = set()
        for number in house_order:
            row = houses.get(number) or {}
            occupants = [
                str(name).strip() for name in row.get("planets") or []
                if norm_name(name) in PLANET_WEIGHTS
                and norm_name(name) not in {"truenode", "meannode", "northnode", "southnode"}
            ]
            if occupants:
                occupant_names = {norm_name(name) for name in occupants}
                theme_subjects.update(occupant_names)
                conjunction = next((
                    aspect for aspect in aspects
                    if norm_name(aspect.get("p1")) in occupant_names
                    and norm_name(aspect.get("p2")) in occupant_names
                    and str(aspect.get("type") or aspect.get("aspect") or "").casefold() in {"conjunction", "conjunct"}
                ), None)
                if conjunction and norm_name(conjunction.get("p1")) != norm_name(conjunction.get("p2")):
                    try:
                        orb_text = f" (orb {float(conjunction.get('orb')):.2f} degrees)"
                    except (TypeError, ValueError, OverflowError):
                        orb_text = ""
                    occupied_facts.append(
                        f"Natal {conjunction.get('p1')} and {conjunction.get('p2')} are conjunct in house {number}{orb_text}"
                    )
                    occupied_conjunction_pairs.add(frozenset((
                        norm_name(conjunction.get("p1")), norm_name(conjunction.get("p2")),
                    )))
                else:
                    joined = " and ".join(occupants) if len(occupants) == 2 else ", ".join(occupants)
                    verb = "is" if len(occupants) == 1 else "are"
                    occupied_facts.append(f"Natal {joined} {verb} in house {number}")
                occupied_weight += sum(planet_weight(name) for name in occupants)
            ruler = str(row.get("ruler") or "").strip()
            ruler_position = positions.get(norm_name(ruler))
            if ruler and ruler_position and len(basis) < 3:
                ruler_house = ruler_position.get("house") if known_time else None
                ruler_location = str(ruler_position.get("sign") or "")
                if ruler_house is not None:
                    ruler_location += f", house {ruler_house}"
                if ruler_location:
                    ruler_facts.append(f"The ruler of house {number}, {ruler}, is in {ruler_location}.")
                    ruler_weight += planet_weight(ruler)

        # Summarize placements across the selected life area together so the
        # annual theme can show its distinct natal houses (for example, the
        # 2nd and 8th) without spending its entire evidence budget on one.
        if occupied_facts:
            basis.append("; ".join(occupied_facts) + ".")
        if ruler_facts:
            basis.append(ruler_facts[0])
            ruler_subject = re.match(r"The ruler of house \d+,\s*([^,]+),", ruler_facts[0])
            if ruler_subject:
                theme_subjects.add(norm_name(ruler_subject.group(1)))

        # A close, relevant natal aspect is additional prominence when it
        # connects a planet assigned to this life area.
        relevant_aspects = []
        aspect_subjects = theme_subjects or area_bodies
        for aspect in aspects:
            p1 = str(aspect.get("p1") or "").strip()
            p2 = str(aspect.get("p2") or "").strip()
            # An aspect belongs in this theme only when it connects a point
            # already established by the selected house/ruler basis. Broad
            # planet-to-topic associations alone can join unrelated patterns.
            if norm_name(p1) not in aspect_subjects and norm_name(p2) not in aspect_subjects:
                continue
            try:
                orb = float(aspect.get("orb"))
            except (TypeError, ValueError, OverflowError):
                orb = math.inf
            aspect_type = str(aspect.get("type") or aspect.get("aspect") or "").strip().casefold()
            if not math.isfinite(orb) or orb < 0 or not aspect_type:
                continue
            relevant_aspects.append((orb, p1, p2, aspect_type))
        relevant_aspects.sort(key=lambda item: item[0])
        aspect_basis = None
        for orb, p1, p2, aspect_type in relevant_aspects:
            already_in_house_signature = (
                aspect_type in {"conjunction", "conjunct"}
                and frozenset((norm_name(p1), norm_name(p2))) in occupied_conjunction_pairs
            )
            if not already_in_house_signature:
                aspect_basis = (orb, p1, p2, aspect_type)
                break
        if aspect_basis:
            orb, p1, p2, aspect_type = aspect_basis
            theme_subjects.update((norm_name(p1), norm_name(p2)))
            verb = {
                "conjunction": "conjoins", "conjunct": "conjoins",
                "opposition": "opposes", "opposite": "opposes",
                "square": "squares", "trine": "trines", "sextile": "sextiles",
                "quincunx": "forms a quincunx to", "inconjunct": "forms an inconjunct to",
            }.get(aspect_type, f"forms a {aspect_type} aspect to")
            basis.append(f"Natal {p1} {verb} {p2} (orb {orb:.2f} degrees).")

        # Add prominent area planets when house occupancy, rulership, and
        # aspects do not already supply the strongest natal context. Unknown
        # birth times never retain stale house numbers.
        for name in sorted(area_bodies, key=lambda value: -planet_weight(value)):
            # Once a timed-house/ruler or linked-aspect basis exists, do not
            # append a second, unrelated planet merely because its symbolism
            # is broadly associated with this life area.
            if basis:
                break
            position = positions.get(name)
            if not position:
                continue
            planet = str(position.get("name") or name)
            if any(re.search(rf"\b{re.escape(planet)}\b", fact, re.IGNORECASE) for fact in basis):
                continue
            location = str(position.get("sign") or "")
            if known_time and position.get("house") is not None:
                location += f", house {position['house']}"
            if location:
                basis.append(f"Natal {planet} is in {location}.")
                theme_subjects.add(name)
                if len(basis) >= 3:
                    break

        # Existing Section 02 signatures contribute to prominence, while the
        # evidence shown to readers remains tied to the chart data below.
        signature_score = 0.0
        for signature in signatures:
            if not isinstance(signature, dict):
                continue
            source_houses = set(signature.get("source_houses") or ())
            source_bodies = {norm_name(name) for name in signature.get("source_bodies") or []}
            if source_houses & area_houses or source_bodies & area_bodies:
                signature_score += 0.7

        # Section 01 may use any relevant calculated contact, not only the
        # four that Section 03 displays. The target must appear in the natal
        # facts actually shown for this theme; a broad life-area association
        # alone is not enough to connect an unrelated planet to the theme.
        # ``basis`` may contain more facts than the three displayed on the
        # report card. Only visible facts can support a reader-facing contact.
        basis_text = " ".join(basis[:3])
        basis_subjects = {
            norm_name(position.get("name") or key)
            for key, position in positions.items()
            if isinstance(position, dict)
            and (name := str(position.get("name") or key).strip())
            and re.search(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", basis_text, re.IGNORECASE)
        }
        ranked_contacts = []
        available_theme_ids = area.get("theme_evidence_ids") or area.get("evidence_ids") or []
        for evidence_id in available_theme_ids:
            evidence = evidence_by_id.get(evidence_id)
            if evidence is None:
                continue
            if (
                not _annual_evidence_is_personal_contact(evidence)
                or not _annual_evidence_targets_theme(evidence, basis_subjects)
            ):
                continue
            # The legacy ``rank`` is cumulative and can let several weak
            # associations outrank a direct natal-house activation. Only
            # the explicit tier represents the intended evidence order.
            relevance_rank = _annual_evidence_priority(evidence, key)
            contact_score = _annual_evidence_strength(evidence)
            ranked_contacts.append((
                -relevance_rank,
                -_annual_transit_significance(evidence),
                -contact_score,
                -_annual_aspect_significance(evidence),
                evidence.date,
                str(evidence_id),
                relevance_rank,
            ))
        ranked_contacts.sort()
        # Keep the full ranked list until the cross-theme pass assigns unique
        # contacts. Truncating here can discard a theme even when it has other
        # relevant, distinct evidence available.
        evidence_ids = []
        theme_contact_families: Dict[tuple[str, str, str], List[AnnualEvidence]] = {}
        for ranked_contact in ranked_contacts:
            evidence_id = ranked_contact[5]
            evidence = evidence_by_id.get(evidence_id)
            family = _annual_contact_family(evidence) if evidence else ("", "", "")
            if family != ("", "", ""):
                prior_passes = theme_contact_families.get(family, [])
                if prior_passes:
                    # Keep repeat exact passes together as one recurring
                    # activation family. Sampled repeats remain deduplicated.
                    if (
                        len(prior_passes) >= 2
                        or not evidence
                        or not _annual_evidence_is_verified_exact(evidence)
                        or not all(_annual_evidence_is_verified_exact(item) for item in prior_passes)
                        or any(item.date == evidence.date for item in prior_passes)
                    ):
                        continue
                    prior_passes.append(evidence)
                else:
                    theme_contact_families[family] = [evidence] if evidence else []
            evidence_ids.append(evidence_id)

        ranked_evidence_ids = list(evidence_ids)
        if evidence_ids:
            primary_id = evidence_ids[0]
            primary_evidence = evidence_by_id.get(primary_id)
            primary_family = _annual_contact_family(primary_evidence) if primary_evidence else ("", "", "")
            repeated_exact_pass = next((
                evidence_id for evidence_id in evidence_ids[1:]
                if primary_family != ("", "", "")
                and _annual_contact_family(evidence_by_id[evidence_id]) == primary_family
                and _annual_evidence_is_verified_exact(primary_evidence)
                and _annual_evidence_is_verified_exact(evidence_by_id[evidence_id])
            ), None)
            second_id = repeated_exact_pass or next((
                evidence_id for evidence_id in evidence_ids[1:]
                if _annual_contact_family(evidence_by_id[evidence_id]) != primary_family
            ), None)
            evidence_ids = [primary_id] + ([second_id] if second_id else [])

        # Keep the strongest chart-backed candidates, with added weight for
        # distinct, relevant 2027 contacts. Scores are selection-only metadata.
        natal_score = (
            min(3.0, occupied_weight / 4.0)
            + min(1.5, ruler_weight / 5.0)
            + min(1.5, sum(planet_weight(name) for name in area_bodies if name in positions) / 8.0)
            + min(1.4, signature_score)
            + min(0.8, sum(1.0 / (1.0 + orb) for orb, _, _, _ in relevant_aspects))
        )
        transit_score = min(
            2.5,
            sum(item[6] for item in ranked_contacts[:2]) * 0.2
            + sum(-item[1] for item in ranked_contacts[:2]) * 0.08
            + len(ranked_contacts[:2]) * 0.35,
        )
        if not basis:
            continue
        candidates.append({
            "key": key,
            "title": str(area.get("title") or spec.get("title") or key.replace("_", " ").title()),
            "focus": str(area.get("focus") or spec.get("focus") or ""),
            "natal_basis": basis[:3],
            "headline_subjects": [
                str(positions[name].get("name") or name)
                for name in sorted(basis_subjects, key=lambda value: -planet_weight(value))
                if name in positions
            ][:3],
            "evidence_ids": evidence_ids,
            # Retain the other already-ranked, chart-linked contacts until
            # themes are allocated globally. Otherwise two related themes can
            # both claim the same strongest contact while a distinct eligible
            # contact is discarded before the diversity pass.
            "ranked_evidence_ids": ranked_evidence_ids,
            "selection_score": natal_score + transit_score,
            "order": order,
        })

    candidates.sort(key=lambda item: (-item["selection_score"], item["order"], item["key"]))
    selected = []
    deferred_for_natal_diversity: List[Dict[str, Any]] = []
    used_contact_families: Set[tuple[str, str, str]] = set()
    used_natal_targets: Set[str] = set()

    def evidence_target_key(evidence_id: str) -> str:
        evidence = evidence_by_id.get(evidence_id)
        parts = _annual_month_contact_parts(evidence) if evidence else None
        return norm_name(parts[2]) if parts else ""

    def select_candidate(candidate: Dict[str, Any], *, allow_reused_target: bool = False) -> None:
        """Allocate distinct contact evidence while preferring a new natal target."""
        distinct_ids: List[str] = []
        selected_families: Set[tuple[str, str, str]] = set()
        ranked_ids = candidate.get("ranked_evidence_ids") or candidate.get("evidence_ids") or []
        candidate_targets = {
            target for evidence_id in ranked_ids
            if (target := evidence_target_key(evidence_id))
        }
        has_unused_target = bool(candidate_targets - used_natal_targets)
        # Prefer an unused contact family whenever this theme has another
        # eligible activation. If it does not, a shared contact may still be
        # used: the candidate has already passed the chart-area-specific link
        # checks, and separate house/rulership bridges can be valid evidence.
        has_unused_family = any(
            evidence_id in evidence_by_id
            and _annual_evidence_is_personal_contact(evidence_by_id[evidence_id])
            and _annual_contact_family(evidence_by_id[evidence_id]) not in used_contact_families
            for evidence_id in ranked_ids
        )
        for evidence_id in ranked_ids:
            evidence = evidence_by_id.get(evidence_id)
            if evidence is None or not _annual_evidence_is_personal_contact(evidence):
                continue
            target = evidence_target_key(evidence_id)
            if target in used_natal_targets and has_unused_target and not allow_reused_target:
                continue
            family = _annual_contact_family(evidence)
            if family == ("", "", ""):
                continue
            if family in selected_families:
                prior = next((
                    evidence_by_id.get(selected_id) for selected_id in distinct_ids
                    if _annual_contact_family(evidence_by_id.get(selected_id)) == family
                ), None)
                if (
                    len([selected_id for selected_id in distinct_ids
                         if _annual_contact_family(evidence_by_id.get(selected_id)) == family]) < 2
                    and prior is not None
                    and _annual_evidence_is_verified_exact(prior)
                    and _annual_evidence_is_verified_exact(evidence)
                    and prior.date != evidence.date
                ):
                    distinct_ids.append(evidence_id)
                    if target:
                        used_natal_targets.add(target)
                continue
            if family in used_contact_families and has_unused_family:
                continue
            distinct_ids.append(evidence_id)
            selected_families.add(family)
            used_contact_families.add(family)
            if target:
                used_natal_targets.add(target)
            if len(distinct_ids) >= 2:
                break
        candidate = {**candidate, "evidence_ids": distinct_ids[:2]}
        selected.append(candidate)

    for index, candidate in enumerate(candidates):
        ranked_ids = candidate.get("ranked_evidence_ids") or candidate.get("evidence_ids") or []
        candidate_targets = {
            target for evidence_id in ranked_ids
            if (target := evidence_target_key(evidence_id))
        }
        has_new_target = bool(candidate_targets - used_natal_targets)
        future_targets = {
            target
            for other in candidates[index + 1:]
            for other_id in (other.get("ranked_evidence_ids") or other.get("evidence_ids") or [])
            if (target := evidence_target_key(other_id))
        }
        later_distinct_candidate = bool(future_targets - used_natal_targets)
        # Two themes can share an event when each has its own calculated
        # house/rulership bridge, but a second theme anchored to the same natal
        # target should yield to a distinct eligible chart pattern when one is
        # available. Deferred candidates are retained as a fallback for charts
        # whose selected themes genuinely converge on one natal point.
        if candidate_targets and not has_new_target and later_distinct_candidate:
            deferred_for_natal_diversity.append(candidate)
            continue
        select_candidate(candidate)
        if len(selected) == 3:
            break

    for candidate in deferred_for_natal_diversity:
        if len(selected) >= 3:
            break
        select_candidate(candidate, allow_reused_target=True)
    return selected


def build_western_year_overview_prompt(
    year: Any,
    chart_context: Dict[str, Any],
    top_events: List[TopEventSummary],
    month_inputs: List[Dict[str, Any]],
    evidence_by_id: Dict[str, AnnualEvidence],
    natal_chart: Dict[str, Any] | None = None,
    area_inputs: List[Dict[str, Any]] | None = None,
) -> str:
    """Ask for evidence-linked annual themes and include selected peak/lull windows."""
    event_rows = []
    for evidence_id, evidence in list(evidence_by_id.items())[:50]:
        note = re.sub(r"\s+", " ", evidence.calculated_context).strip()
        event_rows.append(
        f"{evidence_id} | {evidence.date} ({_annual_evidence_date_qualification(evidence)}) | "
        f"{evidence.contact} | shared interpretation: {note[:260]}"
        )
    top_event_rows = []
    for event in top_events[:5]:
        event_date = event.date.isoformat() if event.date else "date unavailable"
        evidence = AnnualEvidence(
            date=event_date,
            contact=event.title,
            interpretation_record=event.interpretation_record or {},
            source_stream=event.source_stream or "transit",
            source_event_type=event.source_event_type or "transit",
            source_method=event.source_method or "",
        )
        top_event_rows.append(
            f"{event_date} ({_annual_evidence_date_qualification(evidence)}) | "
            f"{event.title} | {_shared_interpretation_text(event)[:220]}"
        )
    month_rows = []
    for item in month_inputs:
        contacts = [
            {
                "id": row.get("id"),
                "date": row.get("date"),
                "contact": row.get("contact"),
                "reading": row.get("canonical_interpretation") or row.get("calculated_context"),
                "date_qualification": _annual_evidence_date_qualification(
                    evidence_by_id[row.get("id")]
                ) if row.get("id") in evidence_by_id else "date exactness not verified",
            }
            for row in item.get("evidence") or []
            if isinstance(row, dict)
        ]
        month_rows.append({
            "month": item["month"],
            "activity_labels": item["labels"],
            "contacts": contacts,
        })
    chart_details = "; ".join(
        f"{key}: {value}" for key, value in chart_context.items() if value not in (None, "")
    ) or "Western tropical chart; house system not supplied"
    natal_chart = natal_chart or {}
    natal_profile = natal_chart.get("natal_interpretation_profile") or {}
    theme_candidates = _build_annual_theme_candidates(
        area_inputs or [], natal_chart, evidence_by_id,
    )
    theme_candidate_rows = [
        {
            "theme_key": item["key"],
            "life_area": item["title"],
            "focus": item["focus"],
            "natal_basis": item["natal_basis"],
            "natal_signature_subjects": item.get("headline_subjects") or [],
            "contacts": [
                {
                    "id": evidence_id,
                    "date": evidence_by_id[evidence_id].date,
                    "contact": evidence_by_id[evidence_id].contact,
                    "why_relevant": evidence_by_id[evidence_id].calculated_context,
                    "area_bridge": _annual_evidence_area_bridge(
                        evidence_by_id[evidence_id], item["key"],
                    ),
                    "date_qualification": _annual_evidence_date_qualification(evidence_by_id[evidence_id]),
                }
                for evidence_id in item["evidence_ids"]
                if evidence_id in evidence_by_id
            ],
        }
        for item in theme_candidates
    ]

    def ranked_evidence_rows(aspects: Set[str], *, minimum_priority: int = 0) -> List[Dict[str, Any]]:
        rows = []
        for evidence_id, evidence in evidence_by_id.items():
            parts = _annual_month_contact_parts(evidence)
            if (
                not _annual_evidence_is_personal_contact(evidence)
                or not parts
                or parts[1] not in aspects
                or _annual_evidence_priority(evidence) < minimum_priority
            ):
                continue
            rows.append((
                -_annual_evidence_significance_score(evidence),
                evidence.date, str(evidence_id), {
                    "id": evidence_id,
                    "date": evidence.date,
                    "contact": evidence.contact,
                    "aspect": evidence.aspect,
                    "why_relevant": evidence.calculated_context,
                    "date_qualification": _annual_evidence_date_qualification(evidence),
                    "area_scopes": _annual_evidence_area_scopes(evidence),
                },
            ))
        rows.sort(key=lambda item: item[:3])
        return [item[3] for item in rows[:8]]

    opportunity_contacts = ranked_evidence_rows({"trine", "sextile"}, minimum_priority=1)[:1]
    challenge_contacts = ranked_evidence_rows({"square", "opposition", "quincunx", "inconjunct"})[:1]
    section_02_targets = {
        "signatures": [
            {
                "key": f"S{index + 1:02d}",
                "natal_pattern": item.get("natal_pattern", ""),
                "2027_context": item.get("why_it_matters_in_2027", ""),
            }
            for index, item in enumerate(_section02_profile_rows(natal_profile, "section02_signatures", "signatures")[:3])
        ],
        "aspects": [
            {
                "key": f"A{index + 1:02d}",
                "calculated_contact": item.get("title", ""),
                "natal_interpretation": item.get("interpretation", ""),
                "2027_context": item.get("2027_relevance", ""),
            }
            for index, item in enumerate((natal_profile.get("significant_aspects") or [])[:3])
        ],
        "top_transits": [
            {
                "key": f"T{index + 1:02d}",
                "date": item.get("date", ""),
                "date_label": item.get("display_date", ""),
                "date_qualification": item.get("date_qualification", ""),
                "exact_pass_dates": item.get("exact_pass_dates", []),
                "calculated_contact": item.get("contact", ""),
                "calculated_reading": item.get("reading", ""),
            }
            for index, item in enumerate(_section02_profile_rows(natal_profile, "section02_top_transits", "top_transits")[:8])
        ],
    }
    natal_rows = []
    for item in natal_chart.get("positions") or []:
        if not isinstance(item, dict):
            continue
        if natal_chart.get("time_known") is False and str(item.get("name") or "").casefold() == "moon":
            continue
        house = f", house {item['house']}" if item.get("house") is not None else ""
        natal_rows.append(
            f"{item.get('name')} in {item.get('sign')} {item.get('degree')} degrees{house}"
        )
    for item in natal_chart.get("angles", {}).values():
        if isinstance(item, dict):
            natal_rows.append(f"{item.get('name')} in {item.get('sign')} {item.get('degree')} degrees")
    natal_profile = natal_chart.get("natal_interpretation_profile") or {}
    profile_houses = {
        int(item.get("number")): item
        for item in natal_profile.get("houses") or []
        if isinstance(item, dict) and str(item.get("number") or "").isdigit()
    }
    house_rows = []
    for item in natal_chart.get("houses") or []:
        if not isinstance(item, dict):
            continue
        number = int(item.get("number") or 0)
        profile_house = profile_houses.get(number) or {}
        contacts = "; ".join(
            f"{contact.get('date')} {contact.get('contact')} ({contact.get('relationship')})"
            for contact in profile_house.get("selected_contacts") or []
            if isinstance(contact, dict)
        )
        row = (
            f"House {number}: {item.get('theme')}; cusp {item.get('cusp_sign')}; "
            f"ruler {item.get('ruler')} in {item.get('ruler_placement')}; "
            f"planets {', '.join(item.get('planets') or []) or 'none'}"
        )
        if profile_house.get("active_2027") and contacts:
            row += f"; verified house activation basis: {contacts}"
        house_rows.append(row)
    area_rows = []
    for item in area_inputs or []:
        contact_notes = "; ".join(
            f"{note['evidence_id']} [date {note.get('date')}; timing {note.get('date_qualification')}; "
            f"method {note.get('method_label') or 'transit'}; {note['character']}; {note['natal_connection']}; "
            f"scope: {note.get('interpretive_scope') or 'no narrower scope supplied'}; "
            f"shared reading: {note.get('canonical_interpretation', '')}]"
            for note in item.get("contact_notes") or []
        )
        area_rows.append(
            f"{item['area']} ({item.get('focus')}) | chart: {'; '.join(item.get('chart_facts') or []) or 'no specific placement supplied'} "
            f"| 2027 contacts and natal connection: {contact_notes or 'no selected contact'}"
        )
    natal_note = "; ".join(natal_chart.get("warnings") or [])

    return f"""Create the opening annual summary for {year} in valid JSON only, with no markdown fences.

CHART CONVENTION: {chart_details}
CALCULATED NATAL PLACEMENTS AND HOUSE THEMES:
{chr(10).join(natal_rows) or '- Natal positions unavailable'}
{chr(10).join(house_rows) or '- Reliable house placements unavailable'}
Birth-time note: {natal_note or 'No additional time warning supplied.'}
CALCULATED TOP EVENTS:
{chr(10).join(top_event_rows) or '- No top-event records supplied'}

CALCULATED CONTACT EVIDENCE (use only these IDs and facts):
{chr(10).join(event_rows) or '- No event evidence supplied'}

SELECTED MONTHS (up to six calculated months selected by personal relevance, transit scale and distinctness; include these months and their supplied dated contacts):
{json.dumps(month_rows, ensure_ascii=False, separators=(',', ':')) or '[]'}

SECTION 01 DISTINCT ANNUAL THEME CANDIDATES (calculated and ranked from natal prominence and {year} relevance):
{json.dumps(theme_candidate_rows, ensure_ascii=False, separators=(',', ':')) or '[]'}

CALCULATED COOPERATIVE OPPORTUNITY CONTACTS (only personal trine/sextile contacts qualify; conjunctions are blended and do not qualify as a clearly cooperative opportunity):
{json.dumps(opportunity_contacts, ensure_ascii=False, separators=(',', ':')) or '[]'}

CALCULATED CHALLENGE CONTACTS (squares/oppositions/quincunxes call for adjustment):
{json.dumps(challenge_contacts, ensure_ascii=False, separators=(',', ':')) or '[]'}

ANNUAL LIFE-AREA INPUTS (use natal facts and only the linked contact IDs):
{chr(10).join(area_rows) or '- No annual life-area evidence supplied'}

SECTION 02 CALCULATED INTERPRETATION TARGETS:
{json.dumps(section_02_targets, ensure_ascii=False, separators=(',', ':'))}

Return this JSON shape:
{{
  "overview": "A concise 35-48 word synthesis naming only the supplied distinct life areas and how their {year} contacts differ.",
  "defining_themes": [
    {{"theme_key": "career", "title": "distinctive customer-readable headline naming the chart pattern", "natal_basis": "one exact supplied natal basis sentence", "explanation": "2 concise sentences, 34-55 words, explaining the natal foundation and why any supplied dated activation matters; include one practical consideration", "evidence_ids": ["E001", "E002"]}}
  ],
  "opportunities": [{{"title": "specific opportunity supported by a trine or sextile", "explanation": "one distinct, evidence-based interpretation naming the calculated contact", "practical_action": "one specific action", "evidence_ids": ["E001"]}}],
  "challenges": [{{"title": "specific challenge", "explanation": "one distinct, evidence-based interpretation", "practical_action": "one specific action", "evidence_ids": ["E002"]}}],
  "significant_months": [{{"month": "YYYY-MM", "explanation": "one natural sentence, 18-32 words, naming a dated contact, the natal placement it reaches, its relevance, and one practical consideration", "evidence_ids": ["E001"]}}],
  "birth_chart_reading": {{"text": "40-60 word synthesis connecting natal chart structure with selected {year} activations", "natal_basis": ["exact supplied natal fact"], "evidence_ids": ["E001"]}},
  "section_02_readings": {{
        "signatures": [{{"key": "S01", "natal_pattern": "one plain sentence, at most 18 words, explaining this enduring natal pattern", "2027_context": "one plain sentence, at most 18 words, explaining the supplied {year} link"}}],
    "aspects": [{{"key": "A01", "reading": "two concise sentences, at most 42 words total, explaining the natal aspect and supplied {year} relevance"}}],
    "top_transits": [{{"key": "T01", "reading": "one concise, chart-specific sentence, at most 24 words, explaining this dated contact"}}]
  }},
  "planner_overview": "A concise 25-45 word explanation of how to use the year's calculated periods when planning.",
  "house_interpretations": [{{"house": 1, "interpretation": "one concise sentence, under 180 characters, connecting this house to its natal ruler, placements, or {year} contacts where supplied"}}],
  "annual_life_forecasts": [
    {{"area": "career", "natal_basis": ["exact supplied chart fact"], "overview": "annual synthesis that explains how a dated {year} contact activates this natal context", "overview_event_ids": ["E001"], "opportunities": "one evidence-based interpretation naming a qualifying contact and matching date", "opportunity_event_ids": ["E001"], "challenges": "one evidence-based consideration naming a demanding contact and matching date, or empty when none is supported", "challenge_event_ids": ["E002"], "practical_actions": ["specific complete action", "specific complete action"], "key_event_ids": ["E001", "E002"]}},
    {{"area": "finance", "natal_basis": ["exact supplied chart fact"], "overview": "...", "overview_event_ids": ["E001"], "opportunities": "...", "opportunity_event_ids": ["E001"], "challenges": "...", "challenge_event_ids": ["E002"], "practical_actions": ["...", "..."], "key_event_ids": ["E001", "E002"]}},
    {{"area": "love", "natal_basis": ["exact supplied chart fact"], "overview": "...", "overview_event_ids": ["E001"], "opportunities": "...", "opportunity_event_ids": ["E001"], "challenges": "...", "challenge_event_ids": ["E002"], "practical_actions": ["...", "..."], "key_event_ids": ["E001", "E002"]}},
    {{"area": "family", "natal_basis": ["exact supplied chart fact"], "overview": "...", "overview_event_ids": ["E001"], "opportunities": "...", "opportunity_event_ids": ["E001"], "challenges": "...", "challenge_event_ids": ["E002"], "practical_actions": ["...", "..."], "key_event_ids": ["E001", "E002"]}},
    {{"area": "health", "natal_basis": ["exact supplied chart fact"], "overview": "...", "overview_event_ids": ["E001"], "opportunities": "...", "opportunity_event_ids": ["E001"], "challenges": "...", "challenge_event_ids": ["E002"], "practical_actions": ["...", "..."], "key_event_ids": ["E001", "E002"]}},
    {{"area": "personal_growth", "natal_basis": ["exact supplied chart fact"], "overview": "...", "overview_event_ids": ["E001"], "opportunities": "...", "opportunity_event_ids": ["E001"], "challenges": "...", "challenge_event_ids": ["E002"], "practical_actions": ["...", "..."], "key_event_ids": ["E001", "E002"]}}
  ]
}}

Rules:
- Return one defining theme for each supplied candidate, in candidate order. These candidates are distinct life areas selected from calculated natal prominence and {year} contact relevance; do not replace, duplicate, or combine their areas. If fewer than three candidates are supplied, return only those.
- Use readable dates such as "July 15, {year}" in reader-facing prose; do not copy ISO dates such as "{year}-07-15" into a sentence.
- For each defining theme, choose its exact theme_key and preserve its supplied natal_basis in the explanation, but state each placement only once. If the explanation already names the same point and house, continue with the interpretation instead of repeating the placement in a second sentence. If a contact includes a supplied area_bridge, use that explicit house/rulership bridge to explain why it applies to this theme. A contact may support two distinct themes only when each theme has its own supplied direct house bridge; explain those different links instead of repeating one generic meaning. If dated contacts are listed, cite one or two of its IDs, name each contact and its supplied date qualification, explain what the activation adds, and give a practical consideration. Call a date exact only when its qualification says "verified exact contact date". For a closest daily approach or sampled-within-orb observation, write "around" or "near" the date and state that exact timing was not verified. A solar-return chart date is a snapshot, not a transit pass. If no dated contact is listed, use an empty evidence_ids list and present the natal pattern as background rather than a timed {year} activation. Do not invent a date or imply a dated event in that case.
- Keep the three themes distinct in subject and wording. Do not make two themes about the same planet/contact or repeat the same lesson in different words.
- For the Section 01 opportunity, return at most one insight and use only a listed personal trine or sextile; cite exactly one matching contact and include its supplied date using the supplied date qualification, plus a separate practical_action. Do not treat a conjunction as a clearly cooperative opportunity. If this list is empty, return an empty Section 01 opportunities array; code will provide a separate natal-based focus to cultivate. Section 01 challenges may use only listed squares, oppositions, or quincunxes and must state their supplied date with its qualification. Do not reuse one contact for two challenges. A contact used in a theme may be reused only if the insight adds a genuinely different practical implication.
- Respect each contact's supplied interpretive_scope. A 5th-house-only link can support romance, creative expression or enjoyment, but does not by itself support claims about 7th-house partnership agreements, marriage or one-to-one commitments. Use agreement language only when the supplied chart relationship supports the 7th house.
- Do not repeat a theme paragraph as an opportunity/challenge. Each practical action must be distinct, specific to its contact, and complete.
- Return one concise, distinct significant-month summary for each supplied month, in order. Each supplied month has dated contacts: cite one or two IDs for that month and explain the specific natal relevance of at least one contact in 18-32 words; do not restate the activity label as the explanation. Match the date wording to each contact's date qualification; never present a sample or chart snapshot as an exact transit. When the same verified exact contact repeats, distinguish the separate exact dates instead of implying one continuous event. An eclipse without a qualifying natal point is contextual calendar information, never a personal activation. Months without a calculated contact are omitted from this summary.
- Make every month explanation distinct. Avoid repeating the same advice or describing only the software's selection process.
- E### values are internal JSON join keys only; include them only in the designated evidence ID fields, never in reader-facing prose.
- When the same contact appears in multiple outputs, preserve its supplied shared interpretation and primary/secondary chart focus; sections may adapt the practical wording, not reassign the focus.
- For birth_chart_reading, return one or two natal_basis facts copied exactly from the natal placements or house themes above. Cite one or two valid evidence IDs when contacts are supplied; otherwise return an empty evidence_ids list. Do not infer a house, angle, or Moon placement when birth time is unknown.
- For section_02_readings, rewrite only the supplied Section 02 targets. Return one entry for every supplied signature, significant natal aspect, and top transit, keeping its key unchanged. A signature's natal_pattern is permanent natal context only; do not use a transit, month, or date to create that enduring pattern. Its 2027_context must use only the supplied dated activation for that signature. Do not invent factors, houses, contacts, or dates. For top transits, follow date_label/date_qualification exactly: call a date exact only when verified; describe sampled observations as approximate and explicitly unverified; when exact_pass_dates lists several dates, describe separate passes, not one continuous event window. Do not call an unverified date an exact hit. A midpoint is one composite target: keep the word “midpoint” and never describe it as separate contacts to each component planet. For an active-house interpretation, state the supplied relationship (direct contact to a planet in the house, contact to its ruler, a calculated house entry, or contact to an angle located in that house); do not mark a house active from a broad topic association. Keep each reading within the word limits shown in the JSON shape. Keys are internal join values; never copy them into reading text. If a target lacks enough supplied context, return an empty reading for it.
- For planner_overview, give a 25-45 word explanation of how to use the selected periods for planning, without predicting outcomes. Section 06 recommendations are assembled later from the validated month-by-month contacts and actions, with their dates prioritized from Sections 01 and 04.
- Use only supplied contact evidence. Evidence IDs must be copied exactly. Do not invent natal placements, houses, aspects, or dates.
- Connect each of the six annual life-area summaries to one or two supplied natal chart facts. Return those facts verbatim in natal_basis so the reader can see the chart basis. If birth time is unknown, do not use Ascendant, Midheaven, houses, or house rulers; exclude contacts to the natal Moon and note that exact dates to other fast-moving natal planets use a local-noon reference and may shift.
- Make each area distinct: interpret contacts through that area's stated focus and the supplied natal connection for each evidence ID. Do not reuse the same explanation or practical action across areas. Career concerns contribution and responsibilities; finance concerns income, spending and shared resources; love concerns reciprocity and agreements; family concerns home and care responsibilities; health concerns sustainable routines only; personal growth concerns learning, reflection and perspective.
- For the love area, lead the chart basis with the 7th house and its ruler to explain one-to-one relationships. Use the 5th house as additional context for romance, creativity, pleasure or shared interests; do not substitute 5th-house themes for partnership evidence.
- For finance, distinguish personal income and savings (2nd-house or 11th-house evidence) from shared obligations and other people's resources (8th-house evidence). If a cited contact links only to the 8th house, do not describe it as a signal about personal income, earnings, salary, pay, savings, or spending; keep the interpretation to shared costs, obligations, and terms.
- Contact character is supplied per evidence ID: cooperative means trine/sextile, demanding means square/opposition/quincunx, and blended means conjunction. These are symbolic aspect styles, not guaranteed favorable or harmful outcomes. Opportunities may cite only the supplied cooperative contact pool; challenges may cite only the supplied demanding contact pool. Do not describe a conjunction as automatically favorable.
- Each overview should be 1-2 sentences and at most 55 words. Each opportunity and challenge should be area-specific, 1-2 sentences and at most 40 words, and name one selected contact with its matching date in the same sentence. Do not reuse the same contact family across overview, opportunity, and challenge; if no distinct supporting or demanding contact exists, leave that field empty rather than repeat another field. Name the method for a progression, solar arc, or solar-return chart; follow the supplied timing qualification. Return two complete practical actions per area, each at most 25 words; do not use fragments or cut-off phrases.
- When reliable house data is supplied, return one concise sentence of at most 180 characters for each house from 1 through 12. Connect the house theme to its calculated cusp sign, ruler placement, natal planets, or supplied {year} contacts; do not invent missing placements. When birth time is unknown, return an empty house_interpretations list.
- house_interpretations must contain 12 entries when reliable house data is supplied, with house numbers 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, and 12 exactly once.
- Annual life-area forecasts should synthesize the year's pattern, not retell natal_basis. Use a contact in the overview only when it can be distinct from the evidence reserved for opportunities and challenges. If the area has fewer than three distinct contact families, write a concise, clearly labeled natal-background overview and leave overview_event_ids empty; reserve qualifying contacts for separate opportunity/challenge readings. Otherwise, the overview must name one contact and its matching date in the same sentence, explain how it connects to the area's natal basis, name the supplied technique when it is not a natal transit, and return the matching ID in overview_event_ids. Follow the supplied timing qualification; never call a sampled or unverified date exact. If no personal contact qualifies, write a clearly labeled natal-background reflection without inventing an activation. Do not repeat the chart-basis sentence as the overview or reuse one contact family across overview, opportunity, and challenge.
- Name up to two key periods through key_event_ids, and only cite a period if its contact and matching date appear together in the overview, opportunity, or challenge. If both cooperative and demanding evidence are available, use the strongest relevant example of each when appropriate; do not force a weaker contact for balance. Provide an opportunity only when a qualifying cooperative contact is supplied; otherwise return a practical focus-to-cultivate, not a forecasted opportunity. Return an empty challenge when no demanding contact is supplied instead of repeating a no-window disclaimer. Include two complete practical actions.
- Health guidance is limited to routines and general wellbeing; do not diagnose, predict illness, or replace professional care. Finance guidance must not promise gains.
- The supplied month list contains up to six evidence-backed candidates selected by personal natal relevance, the annual scale of the transiting planet, distinctness of contact/focus, and only then contact strength and activity. Return one concise interpretation for each supplied month only; do not substitute other months or invent a contact. No quarter is reserved; genuine timing clusters are acceptable.
- High activity is not automatically beneficial, and a quieter interval is not a promise of rest or success. Separate opportunities from challenges only when the supplied contact descriptions support that distinction.
- Do not make event guarantees, add generic advice, or claim the chart determines outcomes. Keep explanations specific, accessible, and concise."""


def _fallback_annual_life_forecasts(
    area_inputs: List[Dict[str, Any]],
    evidence_by_id: Dict[str, AnnualEvidence],
) -> List[AnnualLifeAreaForecast]:
    """Keep the six annual topics useful if structured LLM output is incomplete."""
    forecasts = []
    area_specs = {item["key"]: item for item in _ANNUAL_LIFE_AREAS}
    for item in area_inputs:
        area = str(item.get("area") or "")
        spec = area_specs.get(area, {})
        focus = str(item.get("focus") or spec.get("focus") or "this area of life")
        facts = [str(value) for value in item.get("chart_facts") or []]
        facts = [value for value in facts if not value.lower().startswith("birth time unknown")]
        background_area = area.replace("_", " ").casefold() or "this area"
        evidence = [
            evidence_by_id[evidence_id]
            for evidence_id in item.get("evidence_ids") or []
            if evidence_id in evidence_by_id
        ][:4]
        evidence = sorted(
            evidence,
            key=lambda value: (
                -_annual_evidence_significance_score(value, area=area),
                value.date,
                value.contact.casefold(),
            ),
        )
        relevance_by_id = {
            note.get("evidence_id"): str(note.get("natal_connection") or "")
            for note in item.get("contact_notes") or []
            if isinstance(note, dict)
        }
        def house_label(value: str) -> str:
            number = int(value)
            suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
            return f"{number}{suffix}"

        def natal_background_anchor() -> str:
            """Summarize one useful house-ruler fact without copying a chart card."""
            for number in spec.get("house_priority") or sorted(spec.get("houses") or []):
                prefix = re.compile(rf"^Your {house_label(int(number))} house\b", re.IGNORECASE)
                fact = next((value for value in facts if prefix.search(value)), "")
                if not fact:
                    continue
                ruler = re.search(
                    r"Its ruler,\s*((?:the\s+)?[^,]+),\s+is in\s+([^.]+)\.",
                    fact,
                    re.IGNORECASE,
                )
                if ruler:
                    name = ruler.group(1).strip()
                    placement = ruler.group(2).strip()
                    return (
                        f"The ruler of your {house_label(int(number))} house, "
                        f"{name}, is in {placement}."
                    )
                first_sentence = re.split(r"(?<=[.!?])\s+", fact, maxsplit=1)[0].strip()
                if first_sentence:
                    return first_sentence
            return facts[0].strip() if facts else "Your natal chart provides the background for this area."

        def shared_target_contact_summary(contact: AnnualEvidence, *, cooperative_contact: bool) -> str:
            """Summarize the aspect's role without repeating its dated card."""
            parts = _annual_month_contact_parts(contact)
            if not parts:
                return ""
            transit, aspect, natal = parts
            transit = _annual_reader_point_name(transit)
            natal = _annual_reader_point_name(natal)
            themes = {
                "sun": "purpose and direction", "moon": "emotional needs",
                "mercury": "thinking and communication", "venus": "values and cooperation",
                "mars": "initiative and effort", "jupiter": "growth and wider aims",
                "saturn": "responsibility and limits", "uranus": "independence and change",
                "neptune": "ideals and imagination", "pluto": "power and deep change",
                "northnode": "developmental direction", "truenode": "developmental direction",
                "meannode": "developmental direction", "node": "developmental direction",
                "ascendant": "self-direction", "midheaven": "public direction",
            }
            transit_theme = themes.get(re.sub(r"[^a-z0-9]+", "", transit.casefold()), "a current priority")
            natal_theme = themes.get(re.sub(r"[^a-z0-9]+", "", natal.casefold()), "a personal priority")
            normalized_aspect = str(aspect or "").casefold()
            if cooperative_contact:
                clause = (
                    f"can help {transit_theme} and {natal_theme} work together"
                    if normalized_aspect == "trine"
                    else f"offers an opening to connect {transit_theme} with {natal_theme}"
                )
            elif normalized_aspect == "square":
                clause = f"puts {transit_theme} in tension with {natal_theme}"
            elif normalized_aspect == "opposition":
                clause = f"asks you to balance {transit_theme} with {natal_theme}"
            else:
                clause = f"calls for adjustment between {transit_theme} and {natal_theme}"
            aspect_label = {
                "conjunction": "conjunction", "square": "square", "opposition": "opposition",
                "trine": "trine", "sextile": "sextile", "quincunx": "quincunx",
            }.get(normalized_aspect, normalized_aspect or "contact")
            point = f"your natal {natal}"
            return f"{transit}'s {aspect_label} to {point} {clause}."

        def natal_link_sentence(contact: AnnualEvidence | None) -> str:
            if not contact:
                return ""
            note = relevance_by_id.get(
                next((key for key in item.get("evidence_ids") or []
                      if evidence_by_id.get(key) == contact), ""),
                "",
            )
            for reason in re.split(r";\s*", note):
                occupied = re.match(
                    r"^Natal\s+(.+?)\s+is in house (\d+), associated with (.+?)\.?$",
                    reason.strip(), flags=re.IGNORECASE,
                )
                if occupied:
                    planet, house_number, theme = occupied.groups()
                    planet = _annual_reader_point_name(planet)
                    return (
                        f"Your natal {planet} is in the {house_label(house_number)} house, "
                        "which relates to " + theme.rstrip(".").casefold() + "."
                    )
                rulership = re.match(
                    r"^Natal\s+(.+?)\s+rules house (\d+), associated with (.+?)\.?$",
                    reason.strip(), flags=re.IGNORECASE,
                )
                if rulership:
                    planet, house_number, theme = rulership.groups()
                    planet = _annual_reader_point_name(planet)
                    return (
                        f"{planet} rules the {house_label(house_number)} house, "
                        "which relates to " + theme.rstrip(".").casefold() + "."
                    )
                association = re.match(
                    r"^The chart calculation also connects (.+?) with (.+?)\.?$",
                    reason.strip(), flags=re.IGNORECASE,
                )
                if association:
                    planet, area_title = association.groups()
                    return f"The chart also links {planet} with {area_title.rstrip('.')}."
            return ""

        def natal_link_is_in_chart_basis(link: str) -> bool:
            """Avoid repeating a house or ruler fact already stated in the chart basis."""
            if not link:
                return False
            rulership = re.search(
                r"\b([A-Z][A-Za-z'-]*)\s+rules\s+the\s+(\d+)(?:st|nd|rd|th)\s+house\b",
                link,
                re.IGNORECASE,
            )
            occupancy = re.search(
                r"\b(?:natal\s+)?([A-Z][A-Za-z'-]*)\s+is\s+in\s+the\s+(\d+)(?:st|nd|rd|th)\s+house\b",
                link,
                re.IGNORECASE,
            )
            match = rulership or occupancy
            if not match:
                return any(link.casefold() in fact.casefold() for fact in facts)
            body, house_number = match.groups()
            for fact in facts:
                fact_lower = fact.casefold()
                has_body = re.search(rf"\b{re.escape(body.casefold())}\b", fact_lower)
                has_house = re.search(
                    rf"\b(?:house\s+{house_number}|{house_number}(?:st|nd|rd|th)\s+house)\b",
                    fact_lower,
                )
                relation = (
                    "ruler" in fact_lower or "rules" in fact_lower
                    if rulership
                    else any(word in fact_lower for word in ("contains", "planet", "in the", "in house"))
                )
                if has_body and has_house and relation:
                    return True
            return False

        def remove_repeated_chart_basis_bridge(text: str) -> str:
            """Remove a redundant annual-link sentence, retaining the contact reading."""
            sentences = [
                sentence.strip()
                for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip())
                if sentence.strip()
            ]
            kept = []
            for sentence in sentences:
                is_bridge = bool(re.search(
                    r"\b(?:giving|linking)\s+this\s+contact\s+(?:a\s+direct\s+)?link\b|"
                    r"\bthis\s+contact\s+(?:is\s+)?directly\s+linked\b",
                    sentence,
                    re.IGNORECASE,
                ))
                if is_bridge and natal_link_is_in_chart_basis(sentence):
                    continue
                kept.append(sentence)
            return " ".join(kept)

        used_area_links: set[str] = set()
        area_action = str((spec.get("actions") or ["choose one practical step for this area"])[0]).strip()
        personal_evidence = [value for value in evidence if _annual_evidence_is_personal_contact(value)]
        area_score = lambda value: _annual_evidence_significance_score(value, area=area)
        cooperative = max(
            (value for value in personal_evidence if _annual_contact_character(value.aspect) == "cooperative"),
            key=area_score,
            default=None,
        )
        demanding = max(
            (value for value in personal_evidence if _annual_contact_character(value.aspect) == "demanding"),
            key=area_score,
            default=None,
        )
        contact_families = {
            _annual_contact_family(value)
            for value in personal_evidence
            if _annual_contact_family(value) != ("", "", "")
        }
        reserved_families = {
            _annual_contact_family(value)
            for value in (cooperative, demanding)
            if value is not None
        }
        overview_candidates = (
            [
                value for value in personal_evidence
                if _annual_contact_family(value) not in reserved_families
            ]
            if cooperative and demanding
            else personal_evidence
        )
        primary = None
        if overview_candidates:
            primary = max(overview_candidates, key=area_score)
            finance_houses = _annual_evidence_linked_houses(primary, "finance") if area == "finance" else set()
            if area == "finance" and not (finance_houses & {2, 11}):
                focus = "shared resources and financial obligations"
                area_action = "Review shared costs and document who is responsible for each recurring obligation."
            record = primary.interpretation_record or {}
            if area == "love" and _annual_evidence_is_fifth_house_love_link_only(primary):
                area_action = (
                    "Make room for affection, shared enjoyment or creative interests without assuming a larger commitment."
                )
            shared_reading = strip_internal_generator_language(
                str(record.get("canonical_interpretation") or primary.calculated_context or "")
            ).strip()
            if shared_reading and (
                len(shared_reading.split()) > 42
                or _annual_copy_has_editorial_artifact(shared_reading)
                or re.search(
                    r"\b(?:brings?|links?)\b[^.!?]{0,90}\binto focus\b|"
                    r"\bchart-linked theme\b|\bwith [^.!?]{1,55} in view\b",
                    shared_reading,
                    re.IGNORECASE,
                )
            ):
                shared_reading = ""
            base_contact = primary.model_copy(update={"contact": _annual_evidence_base_contact(primary)})
            if shared_reading and not _annual_contact_is_named(shared_reading, base_contact):
                shared_reading = ""
            if not shared_reading:
                shared_reading = (
                    f"{_annual_evidence_date_prefix(primary)} "
                    f"{_annual_natural_contact_sentence(primary)}. "
                    f"{_annual_contact_symbolism(primary, area=area)}"
                )
                area_bridge = _annual_evidence_area_bridge(primary, area)
                if area_bridge and not natal_link_is_in_chart_basis(area_bridge):
                    shared_reading = f"{shared_reading.rstrip()} {area_bridge}"
            if not _annual_evidence_date_is_named(shared_reading, primary):
                shared_reading = f"{_annual_evidence_date_prefix(primary)} {shared_reading}"
            if not _annual_evidence_method_is_named(shared_reading, primary):
                method_phrase = _annual_method_sentence(primary)
                if method_phrase:
                    shared_reading = f"{shared_reading.rstrip('.')} (this is {method_phrase})."
            if not _annual_evidence_sentence_matches(shared_reading, primary):
                shared_reading = (
                    f"{_annual_evidence_date_prefix(primary)} "
                    f"{_annual_natural_contact_sentence(primary)}. "
                    f"{_annual_contact_symbolism(primary, area=area)}"
                )
            # Validation fallback can replace the earlier method-aware copy.
            # Re-apply the technique label after that replacement so a
            # progression or direction is never presented as an ordinary transit.
            if not _annual_evidence_method_is_named(shared_reading, primary):
                method_phrase = _annual_method_sentence(primary)
                if method_phrase:
                    shared_reading = f"{shared_reading.rstrip('.')} (this is {method_phrase})."
            if area == "finance" and _annual_finance_income_claim_is_unsupported(shared_reading, [primary]):
                shared_reading = (
                    f"{_annual_evidence_date_prefix(primary)} "
                    f"{_annual_natural_contact_sentence(primary)}. This makes shared costs and responsibilities worth clarifying; "
                    "write down who pays what and when."
                )
            if _annual_copy_has_editorial_artifact(shared_reading):
                shared_reading = (
                    f"{_annual_evidence_date_prefix(primary)} "
                    f"{_annual_natural_contact_sentence(primary)}. This brings {focus} into focus."
                )
            shared_reading = remove_repeated_chart_basis_bridge(shared_reading)
            focus_sentence = f"The relevant focus is {focus}."
            if focus.casefold() not in shared_reading.casefold():
                shared_reading = f"{shared_reading.rstrip()} {focus_sentence}"
            natal_link = natal_link_sentence(primary)
            # The canonical reading often already names the natal placement.
            # Repeat the extra house bridge only when it adds a new fact.
            link_house = re.search(
                r"\b(?:house\s+(\d+)|(\d{1,2})(?:st|nd|rd|th)\s+house)\b",
                natal_link,
                re.IGNORECASE,
            )
            link_planet = re.search(
                r"\b(?:Your\s+natal\s+)?([A-Z][A-Za-z'-]*)\s+(?:is in the|rules the)\b",
                natal_link,
            )
            if link_house and link_planet:
                linked_house_number = int(link_house.group(1) or link_house.group(2))
                house_in_reading = re.search(
                    rf"\b(?:house\s+{linked_house_number}|{linked_house_number}(?:st|nd|rd|th)\s+house)\b",
                    shared_reading,
                    re.IGNORECASE,
                )
                if house_in_reading and re.search(
                    rf"\b{re.escape(link_planet.group(1))}\b",
                    shared_reading,
                    re.IGNORECASE,
                ):
                    natal_link = ""
            if natal_link and natal_link_is_in_chart_basis(natal_link):
                natal_link = ""
            area_bridge = f"{natal_link}" if natal_link else ""
            overview_parts = [part for part in (shared_reading, area_bridge, area_action) if part]
            overview = " ".join(overview_parts).strip()
            if len(overview.split()) > 55 and area_bridge:
                overview = " ".join(part for part in (shared_reading, area_action) if part).strip()
            if len(overview.split()) > 55:
                overview = shared_reading
        elif personal_evidence and cooperative and demanding:
            # Keep this overview at the natal-background level. The cooperative
            # and demanding contacts are reserved for their own fields; naming
            # both here would duplicate the exact evidence on the same page.
            chart_anchor = natal_background_anchor()
            area_closings = {
                "career": "Keep ambition matched to clear authority, practical support and sustainable effort.",
                "finance": "Compare new commitments with the resources and shared obligations already in place.",
                "love": "Balance openness with clear, mutual expectations.",
                "family": "Make changes around home needs at a pace everyone can sustain.",
                "health": "Build routines around realistic time, energy and support.",
                "personal_growth": "Choose a learning direction that fits the time and responsibilities available.",
            }
            overview = (
                f"Background reflection for {background_area}: {chart_anchor} "
                f"{area_closings.get(area, 'Weigh new possibilities against the time and responsibilities already in place.')}"
            )
        elif personal_evidence:
            primary = max(personal_evidence, key=area_score)
            chart_anchor = natal_background_anchor()
            overview = (
                f"Background reflection for {background_area}: {chart_anchor} "
                "Use the selected period as a prompt to consider what is practical for you now."
            )
        else:
            chart_anchor = natal_background_anchor()
            overview = (
                f"Background reflection for {background_area}: {chart_anchor} "
                f"No selected personal contact directly highlights this area, so use it as a steady reference. {area_action}"
            )
        def contact_sentence(contact: AnnualEvidence, *, cooperative_contact: bool) -> str:
            transit, aspect, natal = _annual_month_contact_parts(contact) or ("", "", "")
            transit = _annual_reader_point_name(transit)
            natal = _annual_reader_point_name(natal)
            themes = {
                "sun": "purpose", "moon": "emotional needs", "mercury": "communication",
                "venus": "values and cooperation", "mars": "initiative and effort",
                "jupiter": "growth and perspective", "saturn": "responsibility and structure",
                "uranus": "independence and change", "neptune": "ideals and imagination",
                "pluto": "deep change", "northnode": "developmental direction",
                "truenode": "developmental direction", "meannode": "developmental direction",
                "node": "developmental direction", "southnode": "familiar patterns",
                "ascendant": "self-direction", "asc": "self-direction",
                "midheaven": "public direction", "mc": "public direction",
            }
            transit_theme = themes.get(re.sub(r"[^a-z0-9]+", "", transit.casefold()), "a current priority")
            natal_theme = themes.get(re.sub(r"[^a-z0-9]+", "", natal.casefold()), "a personal priority")
            same_point = (
                re.sub(r"[^a-z0-9]+", "", transit.casefold())
                == re.sub(r"[^a-z0-9]+", "", natal.casefold())
            )
            if same_point:
                self_contact_meanings = {
                    "trine": f"supports a fresh review of how you use {natal_theme}",
                    "sextile": f"offers an opening to develop {natal_theme} deliberately",
                    "square": f"asks you to adjust how you express {natal_theme}",
                    "opposition": f"makes balance in how you use {natal_theme} more important",
                    "quincunx": f"asks for a practical adjustment in how you use {natal_theme}",
                    "conjunction": f"brings your approach to {natal_theme} into sharper focus",
                }
                interpretation = self_contact_meanings.get(
                    aspect, f"brings your approach to {natal_theme} back into focus",
                )
            elif cooperative_contact and aspect == "trine":
                interpretation = f"offers a supportive connection between {transit_theme} and {natal_theme}"
            elif cooperative_contact:
                interpretation = f"opens a practical way to connect {transit_theme} with {natal_theme}"
            elif aspect == "square":
                interpretation = f"puts {transit_theme} in tension with {natal_theme}"
            elif aspect == "opposition":
                interpretation = f"sets {transit_theme} against {natal_theme}"
            else:
                interpretation = f"asks for adjustment between {transit_theme} and {natal_theme}"
            area_lenses = {
                "career": "role scope and shared responsibilities",
                "finance": "income, spending and shared obligations",
                "love": (
                    "creative interests, enjoyment and the time you can invest"
                    if _annual_evidence_is_fifth_house_love_link_only(contact)
                    else "mutual expectations and reciprocity"
                ),
                "family": "home responsibilities and available support",
                "health": "workload and sustainable routines",
                "personal_growth": "learning goals and time for reflection",
            }
            area_lens = area_lenses.get(area)
            if area_lens:
                interpretation += f", with {area_lens} in view"
            date_prefix = _annual_evidence_date_prefix(contact).strip()
            contact_sentence = _annual_natural_contact_sentence(contact).strip()
            sentence = " ".join(part for part in (date_prefix, contact_sentence) if part)
            sentence = f"{sentence}. This {interpretation}."
            area_bridge = natal_link_sentence(contact)
            normalized_bridge = re.sub(r"\s+", " ", area_bridge).strip().casefold()
            if (
                area_bridge
                and not natal_link_is_in_chart_basis(area_bridge)
                and normalized_bridge not in used_area_links
                and area_bridge.casefold() not in sentence.casefold()
            ):
                sentence = f"{sentence} {area_bridge}"
                used_area_links.add(normalized_bridge)
            return sentence

        area_next_step = {
            "career": "turn one role priority into a written milestone, owner and review date.",
            "finance": "verify the figures and terms behind one recurring or shared cost.",
            "love": "state what you can offer and ask what the other person can offer.",
            "family": "agree who will handle one recurring home responsibility.",
            "health": "choose a routine adjustment that fits your actual time and energy.",
            "personal_growth": "choose one learning goal and reserve regular time to pursue it.",
        }
        area_care_step = {
            "career": "if demands expand, agree which existing duty will be paused or reassigned before accepting the change.",
            "finance": "pause a change until costs and shared obligations are clear.",
            "love": "check that a proposed commitment feels mutual and realistic.",
            "family": "confirm available help before adding another responsibility.",
            "health": "reduce a demand if it disrupts a sustainable routine.",
            "personal_growth": "review time and scope before adding another learning goal.",
        }
        love_scope_event = cooperative or demanding or (primary if personal_evidence else None)
        if area == "love" and love_scope_event and _annual_evidence_is_fifth_house_love_link_only(love_scope_event):
            area_next_step["love"] = (
                "make room for a shared interest or creative activity without treating it as a commitment."
            )
            area_care_step["love"] = (
                "keep expectations proportionate and discuss any larger commitment separately."
            )
        if cooperative:
            opportunity_parts = [contact_sentence(cooperative, cooperative_contact=True)]
            opportunity_parts.append(
                f"For {str(item.get('title') or area.replace('_', ' ')).casefold()}, "
                f"{area_next_step.get(area, area_action.rstrip('.'))}"
            )
            opportunity = " ".join(opportunity_parts)
        else:
            opportunity = f"Focus to cultivate: {area_action}"
        challenge = (
            f"{contact_sentence(demanding, cooperative_contact=False)} "
            f"For {str(item.get('title') or area.replace('_', ' ')).casefold()}, "
            f"{area_care_step.get(area, 'set a realistic limit before taking on more.')}"
            if demanding else ""
        )
        key_periods = []
        for value in (primary if personal_evidence else None, cooperative, demanding):
            if value and value not in key_periods:
                key_periods.append(value)
        key_periods.sort(key=lambda value: (value.date, value.contact.casefold()))
        key_periods = [
            value.model_copy(update={"contact": _annual_evidence_contact_label(value)})
            for value in key_periods
        ]
        forecasts.append(AnnualLifeAreaForecast(
            area=area,
            title=str(item.get("title") or area.replace("_", " ").title()),
            natal_basis=facts[:2],
            overview=overview,
            opportunities=opportunity,
            challenges=challenge,
            practical_actions=list(spec.get("actions") or []),
            key_periods=key_periods,
        ))
    return forecasts


def _remove_repeated_narrative_sentences(text: str, earlier_texts: List[str]) -> str:
    """Remove verbatim explanatory sentences already shown in this life-area card.

    Contact names and dates remain in their own sentences and period rows. This
    trims repeated chart explanations, such as the same house-ruler sentence
    appearing under both the opportunity and challenge.
    """
    def sentence_key(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()

    prior = {
        sentence_key(sentence)
        for earlier in earlier_texts
        for sentence in re.split(r"(?<=[.!?])\s+", str(earlier or "").strip())
        if sentence_key(sentence)
    }
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip())
        if sentence.strip()
    ]
    remaining = [sentence for sentence in sentences if sentence_key(sentence) not in prior]
    # Preserve the original if a malformed sentence boundary would otherwise
    # discard the complete interpretation.
    return " ".join(remaining) if remaining else str(text or "").strip()


def _annual_distinct_contact_sentence(
    evidence: AnnualEvidence,
    area: str,
) -> str:
    """Restate a repeated contact with its date and the current area in view."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return ""
    contact_reference = _annual_natural_contact_reference(evidence)
    if not contact_reference:
        return ""
    date_prefix = _annual_evidence_date_prefix(evidence).strip().rstrip(",")
    if not date_prefix:
        return ""
    method = _annual_evidence_method_label(evidence).casefold()
    method_intro = {
        "secondary progressed": "in the secondary progression, ",
        "solar-arc directed": "in the solar-arc direction, ",
        "solar-return chart": "in the solar-return chart snapshot, ",
    }.get(method, "")
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area), {})
    area_title = str(area_spec.get("title") or area.replace("_", " ")).strip().casefold()
    sentence = (
        f"{date_prefix}, {method_intro}{contact_reference} brings "
        f"{area_title} into focus."
    )
    return re.sub(r"\s+", " ", sentence).strip()


def _deduplicate_annual_life_area_prose(
    forecasts: List[AnnualLifeAreaForecast],
) -> None:
    """Remove exact repeated sentences across Section 03 life-area narratives.

    The same calculated contact may legitimately inform more than one area,
    but its full contact sentence should not be copied verbatim into multiple
    cards. If deleting a repeated sentence would remove the only dated contact
    from a field, restate that verified evidence with the current life area in
    view instead of leaving an undated fragment behind.
    """
    seen: List[str] = []
    for forecast in forecasts:
        for field in ("overview", "opportunities", "challenges"):
            original = str(getattr(forecast, field, "") or "").strip()
            if not original:
                continue
            prior = {
                re.sub(r"[^a-z0-9]+", " ", sentence.casefold()).strip()
                for earlier in seen
                for sentence in re.split(r"(?<=[.!?])\s+", str(earlier or "").strip())
                if re.sub(r"[^a-z0-9]+", " ", sentence.casefold()).strip()
            }
            sentences = [
                sentence.strip()
                for sentence in re.split(r"(?<=[.!?])\s+", original)
                if sentence.strip()
            ]
            remaining = []
            for sentence in sentences:
                key = re.sub(r"[^a-z0-9]+", " ", sentence.casefold()).strip()
                if key not in prior:
                    remaining.append(sentence)
                    continue
                matching_evidence = next((
                    item for item in forecast.key_periods
                    if _annual_evidence_sentence_matches(sentence, item)
                ), None)
                replacement = (
                    _annual_distinct_contact_sentence(matching_evidence, forecast.area)
                    if matching_evidence else ""
                )
                if replacement:
                    remaining.append(replacement)
            deduplicated = " ".join(remaining) if remaining else original
            if deduplicated != original and len(deduplicated.split()) >= 8:
                setattr(forecast, field, deduplicated)
                logger.info(
                    "annual_life_area_duplicate_sentence_removed area=%s field=%s",
                    forecast.area, field,
                )
            seen.append(str(getattr(forecast, field, "") or "").strip())


def _fallback_house_interpretations(natal_chart: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build chart-faithful house notes if the LLM does not provide them."""
    if natal_chart.get("time_known") is False:
        return []
    house_system = re.sub(
        r"[^a-z]", "", str(natal_chart.get("house_system") or "").casefold(),
    )
    whole_sign = house_system in {"wholesign", "ws"}
    output = []
    for house in natal_chart.get("houses") or []:
        number = int(house.get("number") or 0)
        ruler_location = str(house.get("ruler_placement") or "placement unavailable")
        planets = ", ".join(house.get("planets") or []) or "no natal planets listed"
        house_sign = str(house.get("cusp_sign") or "the calculated sign")
        sign_and_ruler = (
            f"Its sign is {house_sign}; its ruler, {house.get('ruler')}, is placed at {ruler_location}"
            if whole_sign else
            f"Its {house_sign} cusp ruler, {house.get('ruler')}, is placed at {ruler_location}"
        )
        text = (
            f"This house covers {str(house.get('theme') or 'its stated life area').lower()}. "
            f"{sign_and_ruler}; {planets} are recorded here."
        )
        output.append({"house": number, "interpretation": text})
    return output


def _annual_text_similarity(first: str, second: str) -> float:
    """Return a lightweight lexical similarity score for editorial deduping."""
    stop_words = {
        "about", "after", "also", "and", "are", "around", "before", "between", "both",
        "chart", "could", "from", "into", "make", "may", "more", "one", "over", "that",
        "the", "their", "them", "there", "these", "this", "through", "when", "where",
        "with", "your", "you", "year", "2027",
    }
    a = {word for word in re.findall(r"[a-z]+", str(first or "").casefold()) if len(word) > 2 and word not in stop_words}
    b = {word for word in re.findall(r"[a-z]+", str(second or "").casefold()) if len(word) > 2 and word not in stop_words}
    if len(a) < 5 or len(b) < 5:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _annual_text_is_basis_copy(text: str, basis: str) -> bool:
    """Reject near-copy chart-basis sentences without rejecting added interpretation."""
    stop_words = {
        "about", "after", "also", "and", "are", "around", "before", "between", "both",
        "chart", "could", "from", "into", "make", "may", "more", "one", "over", "that",
        "the", "their", "them", "there", "these", "this", "through", "when", "where",
        "with", "your", "you", "year", "2027",
    }
    text_terms = {
        word for word in re.findall(r"[a-z]+", str(text or "").casefold())
        if len(word) > 2 and word not in stop_words
    }
    basis_terms = {
        word for word in re.findall(r"[a-z]+", str(basis or "").casefold())
        if len(word) > 2 and word not in stop_words
    }
    if not text_terms or not basis_terms:
        return False
    coverage = len(text_terms & basis_terms) / len(basis_terms)
    novel_ratio = len(text_terms - basis_terms) / len(text_terms)
    return coverage >= 0.82 and novel_ratio <= 0.25


def _annual_overview_names_selected_areas(text: str, candidates: List[Dict[str, Any]]) -> bool:
    """Check that the overview names all and only the selected life areas."""
    vocab = {
        "career": {"career", "professional", "work", "public", "responsibility"},
        "finance": {"finance", "financial", "income", "money", "resource", "security"},
        "love": {"love", "relationship", "partnership", "partner", "reciprocity"},
        "family": {"family", "home", "care", "foundation"},
        "health": {"health", "routine", "energy", "wellbeing", "wellness"},
        "personal_growth": {"learning", "study", "education", "growth", "perspective", "values", "travel"},
    }
    words = set(re.findall(r"[a-z]+", str(text or "").casefold()))
    selected_keys = {str(item.get("key") or "") for item in candidates}
    mentioned_keys = {key for key, terms in vocab.items() if words & terms}
    return selected_keys <= mentioned_keys and mentioned_keys <= selected_keys


def _annual_contact_is_named(text: str, evidence: AnnualEvidence) -> bool:
    """Require the interpretation to name the actual calculated transit contact."""
    words = set(re.findall(r"[a-z0-9]+", _annual_reader_text(text).casefold()))
    parts = [
        token for token in re.findall(r"[a-z0-9]+", _annual_reader_text(evidence.contact).casefold())
        if not token.isdigit()
        and token not in {"natal", "your", "the", "to", "at", "in", "house"}
    ]
    if len(parts) < 2:
        return False
    aspect_variants = {
        "conjunction": {"conjunction", "conjunct", "conjoins", "conjoin"},
        "conjunct": {"conjunction", "conjunct", "conjoins", "conjoin"},
        "square": {"square", "squares"},
        "opposition": {"opposition", "opposes", "opposite"},
        "opposes": {"opposition", "opposes", "opposite"},
        "trine": {"trine", "trines"},
        "sextile": {"sextile", "sextiles"},
        "quincunx": {"quincunx", "quincunxes"},
        "inconjunct": {"inconjunct", "inconjuncts"},
        "enters": {"enters", "entering"},
    }
    return all(
        (
            bool(words & aspect_variants[token]) if token in aspect_variants
            else bool(words & {"midheaven", "mc"}) if token == "mc"
            else bool(words & {"ascendant", "asc"}) if token == "asc"
            else token in words
        )
        for token in parts
    )


def _annual_evidence_date_is_named(text: str, evidence: AnnualEvidence) -> bool:
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(evidence.date or ""))
    if not match:
        return False
    try:
        calculated_date = dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return False
    normalized = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", str(text or "").casefold())
    normalized = re.sub(r"[,\.]", " ", normalized)
    month_full = calculated_date.strftime("%B").casefold()
    month_short = calculated_date.strftime("%b").casefold().rstrip(".")
    day = str(calculated_date.day)
    date_forms = (
        calculated_date.isoformat(),
        f"{month_full} {day}", f"{month_short} {day}",
        f"{day} {month_full}", f"{day} {month_short}",
    )
    return any(form in normalized for form in date_forms)


def _is_contextual_eclipse_evidence(evidence: AnnualEvidence) -> bool:
    record = evidence.interpretation_record or {}
    event_type = str(record.get("event_type") or "").casefold().replace("-", "_")
    aspect = str(evidence.aspect or "").casefold()
    contact = str(evidence.contact or "").casefold()
    if event_type == "eclipse_natal_contact":
        return False
    return (
        event_type == "contextual_eclipse"
        or aspect == "eclipse"
        or "eclipse" in contact
    )


def _malformed_eclipse_reader_text(text: Any) -> bool:
    clean = str(text or "").casefold()
    return bool(re.search(r"\b(?:solar|lunar)?\s*eclipse\s+(?:your\s+)?natal\b", clean))


def _annual_month_has_generic_filler(text: Any) -> bool:
    clean = str(text or "").casefold()
    return any(re.search(pattern, clean) for pattern in (
        r"\bpractical choices tied to this chart area\b",
        r"\bthis contact is worth reviewing\b",
        r"\bselected contact(?:s)? (?:show|indicate|are)\b",
        r"\bthe software selected\b",
        r"\bthis is a significant month because\b",
    ))


def _normalize_annual_aspect_grammar(text: Any) -> str:
    """Repair the recurring noun-phrase form 'Saturn opposition your Moon'."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    planet = r"(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|North Node|South Node)"
    aspect = r"(?:conjunction|opposition|square|trine|sextile|quincunx)"
    value = re.sub(
        rf"\b({planet})\s+({aspect})\s+(?=your\s+natal\b)",
        lambda match: f"{match.group(1)}'s {match.group(2)} to ",
        value,
        flags=re.IGNORECASE,
    )
    # A second common Section 03 construction omits "natal" and uses the
    # aspect phrase as the subject of a sentence ("Pluto square Mars is...").
    # Restrict this repair to the predicate form so compact contact labels and
    # calculated evidence strings keep their canonical wording.
    value = re.sub(
        rf"\b({planet})\s+({aspect})\s+((?:your\s+)?(?:natal\s+)?{planet})\s+(?=is\b)",
        lambda match: f"{match.group(1)}'s {match.group(2)} to {match.group(3)} ",
        value,
        flags=re.IGNORECASE,
    )
    return value


def _normalize_annual_life_area_copy(text: Any, natal_basis: Optional[List[str]] = None) -> str:
    """Tidy predictable Section 03 joins without changing cited evidence."""
    value = _normalize_annual_aspect_grammar(text)
    value = re.sub(
        r"\bFor\s+[^.!?]{1,100},\s*(?=(?:On|Around|Near)\s+(?:20\d{2}-\d{2}-\d{2}|"
        r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
        r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b)",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\s*This can bring friction between the themes, so one practical adjustment may help\.?",
        "",
        value,
        flags=re.IGNORECASE,
    )
    basis_text = " ".join(str(item or "") for item in (natal_basis or []))
    bridge = re.compile(
        r"\s*The contacted natal (?P<planet>[A-Z][A-Za-z'-]*) is in house (?P<house>\d{1,2}),\s*"
        r"linking this contact with [^.?!]{2,100} as well\.?",
        re.IGNORECASE,
    )
    match = bridge.search(value)
    if match:
        same_chart_fact = bool(
            re.search(rf"\b{re.escape(match.group('planet'))}\b", basis_text, re.IGNORECASE)
            and re.search(
                rf"\b(?:house\s+{match.group('house')}|{match.group('house')}(?:st|nd|rd|th)\s+house)\b",
                basis_text,
                re.IGNORECASE,
            )
        )
        if same_chart_fact:
            value = bridge.sub("", value, count=1)
    repeated_placement = re.compile(
        r"\s*Your natal (?P<planet>[A-Z][A-Za-z'-]*) is in the (?P<house>\d{1,2})"
        r"(?:st|nd|rd|th) house,\s*which relates to [^.?!]{2,120}\.?",
        re.IGNORECASE,
    )
    match = repeated_placement.search(value)
    if match:
        same_chart_fact = bool(
            re.search(rf"\b{re.escape(match.group('planet'))}\b", basis_text, re.IGNORECASE)
            and re.search(
                rf"\b(?:house\s+{match.group('house')}|{match.group('house')}(?:st|nd|rd|th)\s+house)\b",
                basis_text,
                re.IGNORECASE,
            )
        )
        if same_chart_fact:
            value = re.sub(
                rf"\bFor\s+[^.!?]{{1,100}},\s*(?=Your natal\s+"
                rf"{re.escape(match.group('planet'))} is in the {match.group('house')}"
                rf"(?:st|nd|rd|th) house\b)",
                "",
                value,
                count=1,
                flags=re.IGNORECASE,
            )
            value = repeated_placement.sub("", value, count=1)
    value = re.sub(r"\s+([,.;:!?])", r"\1", value)
    value = re.sub(r"\s{2,}", " ", value)
    return value.strip()


def _normalize_annual_prose_tree(value: Any) -> Any:
    """Normalize customer prose in generated annual JSON without changing evidence."""
    if isinstance(value, str):
        return _normalize_annual_aspect_grammar(value)
    if isinstance(value, list):
        return [_normalize_annual_prose_tree(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_annual_prose_tree(item) for key, item in value.items()}
    return value


def _annual_month_text_is_complete(text: Any) -> bool:
    """Reject month copy with dangling sentence endings or no final punctuation."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    clean = re.sub(r"[\"'\u2019\u201d)\]]+$", "", clean).strip()
    if not clean or clean[-1:] not in {".", "!", "?"}:
        return False
    return not bool(re.search(
        r"\b(?:before|after|because|although|while|whereas|unless|until|if|when|"
        r"and|or|but|to|for|with|without|from|between|among|through|during|"
        r"by|of|on|in|at|as|than|such as|including)\s*[.!?]"
        r"[\"'\u2019\u201d)\]]*(?=\s|$)",
        clean,
        re.IGNORECASE,
    ))


def _annual_month_action_text(text: Any) -> str:
    """Extract the practical clause so repeated advice is caught across months."""
    clauses = re.split(r"(?<=[.!?])\s+|;\s+", str(text or ""))
    action_verbs = (
        "review", "check", "compare", "clarify", "plan", "choose", "set ",
        "confirm", "discuss", "protect", "allow", "keep ", "make ", "use ",
        "consider", "track", "prepare", "identify", "agree", "verify",
    )
    return " ".join(
        clause.strip() for clause in clauses
        if any(re.search(rf"\b{re.escape(verb.strip())}", clause.casefold()) for verb in action_verbs)
    )


def _annual_month_explains_chart_relevance(text: str, evidence: AnnualEvidence) -> bool:
    """Require a month note to explain natal focus beyond naming contact geometry."""
    record = evidence.interpretation_record or {}
    source_parts = [
        str(evidence.calculated_context or ""),
        str(record.get("canonical_interpretation") or ""),
        str(record.get("natal_context") or ""),
    ]
    for link in record.get("annual_area_links") or []:
        if isinstance(link, dict):
            source_parts.extend((str(link.get("title") or ""), " ".join(link.get("reasons") or [])))
            area_spec = next(
                (item for item in _ANNUAL_LIFE_AREAS if item["key"] == str(link.get("area") or "")),
                {},
            )
            source_parts.extend((str(area_spec.get("title") or ""), str(area_spec.get("focus") or "")))
    for link in record.get("focus_links") or []:
        if isinstance(link, dict):
            source_parts.extend((str(link.get("label") or ""), str(link.get("reason") or "")))
    contact_words = set(re.findall(r"[a-z0-9]+", str(evidence.contact or "").casefold()))
    stop_words = {
        "about", "after", "also", "and", "are", "around", "before", "between", "both",
        "brings", "chart", "contact", "could", "from", "into", "its", "may", "more",
        "natal", "one", "period", "that", "the", "their", "them", "there", "these",
        "this", "through", "when", "where", "with", "year", "your", "you",
    }

    def content_words(value: str) -> set[str]:
        words = set(re.findall(r"[a-z]+", value.casefold()))
        normalized = set()
        for word in words:
            if word in stop_words or word in contact_words or len(word) < 4:
                continue
            if word.endswith("ies") and len(word) > 5:
                word = word[:-3] + "y"
            elif word.endswith("s") and len(word) > 4:
                word = word[:-1]
            normalized.add(word)
        return normalized

    relevance_terms = content_words(" ".join(source_parts))
    reader_terms = content_words(str(text or ""))
    return len(relevance_terms & reader_terms) >= 2


def _annual_month_explains_contextual_eclipse(text: str, evidence: AnnualEvidence) -> bool:
    if not _is_contextual_eclipse_evidence(evidence) or _malformed_eclipse_reader_text(text):
        return False
    words = set(re.findall(r"[a-z]+", str(text or "").casefold()))
    return bool(
        "eclipse" in words
        and ("contextual" in words or "calendar" in words)
        and ("no" in words or "without" in words)
        and ("natal" in words or "personal" in words)
    )


_ANNUAL_CONTACT_ASPECTS = {
    "conjunction": "conjunction", "conjunct": "conjunction", "conjoins": "conjunction",
    "square": "square", "squares": "square",
    "opposition": "opposition", "opposes": "opposition", "opposite": "opposition",
    "trine": "trine", "trines": "trine",
    "sextile": "sextile", "sextiles": "sextile",
    "quincunx": "quincunx", "quincunxes": "quincunx", "inconjunct": "quincunx",
}


def _annual_month_contact_parts(evidence: AnnualEvidence) -> tuple[str, str, str] | None:
    """Prefer structured calculated fields; parse both legacy contact label styles."""
    record = evidence.interpretation_record or {}
    transit = str(record.get("transit_body") or "").strip()
    natal = str(record.get("natal_body") or "").strip()
    aspect_raw = str(record.get("aspect") or evidence.aspect or "").strip().casefold()
    aspect = _ANNUAL_CONTACT_ASPECTS.get(aspect_raw)
    if transit and natal and aspect:
        return transit, aspect, natal

    label = str(evidence.contact or "").strip()
    match = re.match(
        r"^(?P<transit>[A-Za-z][A-Za-z ]*?)\s+"
        r"(?P<aspect>conjunction|conjunct|square|opposition|opposes|opposite|trine|sextile|quincunx|inconjunct)\s+"
        r"(?:(?:your|the)\s+)?(?:natal\s+)?(?P<natal>[A-Za-z][A-Za-z ]*)$",
        label,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    normalized_aspect = _ANNUAL_CONTACT_ASPECTS.get(match.group("aspect").casefold())
    if not normalized_aspect:
        return None
    return match.group("transit").strip(), normalized_aspect, match.group("natal").strip()


def _annual_natural_contact_reference(evidence: AnnualEvidence) -> str:
    """Render a directional aspect as a readable noun phrase for a sentence."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return _annual_evidence_base_contact(evidence)
    transit_body, aspect, natal_body = parts
    transit_body = _annual_reader_point_name(transit_body)
    natal_body = _annual_reader_point_name(natal_body)
    nouns = {
        "conjunction": "conjunction", "square": "square", "opposition": "opposition",
        "trine": "trine", "sextile": "sextile", "quincunx": "quincunx",
    }
    placement = _annual_natal_placement_suffix(
        str((evidence.interpretation_record or {}).get("natal_context") or ""),
        natal_body,
    )
    if placement:
        placement = f" {placement}"
    return f"{transit_body}'s {nouns.get(aspect, aspect)} to your natal {natal_body}{placement}"


def _annual_natural_contact_sentence(evidence: AnnualEvidence) -> str:
    """Render a calculated contact as a complete, directionally correct clause."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        contact = _annual_evidence_base_contact(evidence)
        return f"The recorded chart contact is {contact}" if contact else "A chart contact was recorded"

    transit_body, aspect, natal_body = parts
    transit_body = _annual_reader_point_name(transit_body)
    natal_body = _annual_reader_point_name(natal_body)
    verbs = {
        "conjunction": "conjoins", "square": "squares", "opposition": "opposes",
        "trine": "trines", "sextile": "forms a sextile to",
        "quincunx": "forms a quincunx to",
    }
    verb = verbs.get(aspect, "forms an aspect to")
    placement = _annual_natal_placement_suffix(
        str((evidence.interpretation_record or {}).get("natal_context") or ""),
        natal_body,
    )
    placement = f" {placement}" if placement else ""
    method = _annual_evidence_method_label(evidence)
    if method == "Secondary progressed":
        subject = f"Secondary progressed {transit_body}"
    elif method == "Solar-arc directed":
        subject = f"Solar-arc directed {transit_body}"
    elif method == "Solar-return chart":
        subject = f"In the solar-return chart, {transit_body}"
    else:
        subject = f"Transiting {transit_body}"
    return f"{subject} {verb} your natal {natal_body}{placement}"


def _annual_natal_placement_suffix(natal_context: str, natal_target: str) -> str:
    """Remove a repeated target name from either legacy placement format."""
    context_text = re.sub(
        r"^\s*(?:calculated\s+)?natal(?:\s+(?:chart|placement|position|context))?\s*[:,-]?\s*",
        "",
        str(natal_context or "").strip(),
        flags=re.IGNORECASE,
    )
    target = str(natal_target or "").strip()
    if target:
        target_match = re.match(
            rf"^{re.escape(target)}(?=$|\W)",
            context_text,
            flags=re.IGNORECASE,
        )
        if target_match:
            context_text = context_text[target_match.end():]
            context_text = context_text.lstrip(" ,:;-\u2013\u2014")
    return re.sub(r"\s+", " ", context_text).strip()


def _fallback_annual_month_interpretation(evidence: AnnualEvidence) -> str:
    """Write a concise month note from the selected contact and its chart link."""
    if _is_contextual_eclipse_evidence(evidence):
        context_note = strip_internal_generator_language(
            str(evidence.calculated_context or (evidence.interpretation_record or {}).get("canonical_interpretation") or "")
        ).strip()
        if context_note and "not a personal forecast" not in context_note.casefold():
            context_note += " Treat this as broad calendar context, not a personal forecast."
        return context_note

    record = evidence.interpretation_record or {}
    links = [item for item in record.get("annual_area_links") or [] if isinstance(item, dict)]
    link = max(
        links,
        key=lambda item: (
            int(item.get("priority_rank") or 0)
            if str(item.get("priority_rank") or "").lstrip("-").isdigit() else 0
        ),
        default={},
    )
    area_key = str(link.get("area") or "")
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area_key), {})
    actions = area_spec.get("actions") or ["Review the practical commitments connected with this area before making a change."]
    try:
        month_index = int(str(evidence.date)[5:7]) - 1
    except (TypeError, ValueError, OverflowError):
        month_index = 0
    action = str(actions[month_index % len(actions)]).strip()
    if area_key == "love" and _annual_evidence_is_fifth_house_love_link_only(evidence):
        # Fifth-house evidence supports romance, creativity and enjoyment;
        # it does not by itself support partnership-expectation advice.
        action = "Choose one creative or enjoyable commitment and keep its time and cost manageable."

    contact_parts = _annual_month_contact_parts(evidence)
    if contact_parts:
        transit_body, aspect, natal_body = contact_parts
        verbs = {
            "conjunction": "conjoins", "square": "squares",
            "opposition": "opposes", "trine": "trines", "sextile": "forms a sextile to",
            "quincunx": "forms a quincunx to",
        }
        contact_phrase = f"{transit_body} {verbs[aspect]} your natal {natal_body}"
    else:
        transit_body = aspect = natal_body = ""
        contact_phrase = str(evidence.contact or "").strip()

    natal_context = str(record.get("natal_context") or "").strip()
    context_text = _annual_natal_placement_suffix(natal_context, natal_body)
    if context_text:
        placement = f" {context_text}"
    else:
        placement = ""
    if not contact_parts:
        return strip_internal_generator_language(
            str(record.get("canonical_interpretation") or evidence.calculated_context or contact_phrase)
        ).strip()

    planet_themes = {
        "sun": "purpose and agency",
        "moon": "emotional needs",
        "mercury": "thinking and communication",
        "venus": "values and cooperation",
        "mars": "initiative and effort",
        "jupiter": "growth and wider aims",
        "saturn": "responsibility and structure",
        "uranus": "independence and change",
        "neptune": "ideals and imagination",
        "pluto": "deep change and renewal",
        "midheaven": "career direction",
        "mc": "career direction",
        "ascendant": "self-direction",
        "asc": "self-direction",
    }
    transit_theme = planet_themes.get(transit_body.casefold(), "a changing emphasis")
    natal_theme = planet_themes.get(natal_body.casefold(), "this natal theme")
    aspect_meanings = {
        "conjunction": f"bringing {transit_theme} together with {natal_theme}",
        "conjunct": f"bringing {transit_theme} together with {natal_theme}",
        "square": f"setting {transit_theme} against {natal_theme}",
        "opposition": f"putting {transit_theme} and {natal_theme} in tension",
        "opposes": f"putting {transit_theme} and {natal_theme} in tension",
        "trine": f"helping {transit_theme} work with {natal_theme}",
        "sextile": f"offering a way to connect {transit_theme} with {natal_theme}",
        "quincunx": f"calling for adjustments between {transit_theme} and {natal_theme}",
        "inconjunct": f"calling for adjustments between {transit_theme} and {natal_theme}",
    }
    reading = f"{contact_phrase}{placement}, {aspect_meanings.get(aspect, f'connecting {transit_theme} with {natal_theme}')}."
    timing_quality = _annual_evidence_timing_quality(evidence)
    if timing_quality == "verified_exact":
        date_phrase = f"On {evidence.date}, "
    elif timing_quality == "chart_snapshot":
        date_phrase = f"In the chart snapshot dated {evidence.date}, "
    elif timing_quality == "closest_daily_approach":
        date_phrase = f"Around {evidence.date} (the closest daily approach; exact contact date not verified), "
    elif timing_quality == "sampled_within_orb":
        date_phrase = f"Around {evidence.date} (sampled within orb; exact contact date not verified), "
    else:
        date_phrase = f"Near {evidence.date} (the event date is not verified as an exact contact), "
    reading = f"{date_phrase}{reading}"
    reading += f" {action}"
    return re.sub(r"\s+", " ", reading).strip()


def _fallback_annual_challenge_insight(
    evidence_by_id: Dict[str, AnnualEvidence],
    *,
    exclude: Set[tuple[str, str, str]] | None = None,
) -> YearlyInsight | None:
    """Select and explain one demanding natal contact when LLM prose is absent."""
    excluded = exclude or set()
    candidates = []
    for evidence in evidence_by_id.values():
        record = evidence.interpretation_record or {}
        if _is_contextual_eclipse_evidence(evidence):
            continue
        if not _annual_evidence_is_personal_contact(evidence):
            continue
        parts = _annual_month_contact_parts(evidence)
        if not parts or parts[1] not in {"square", "opposition", "quincunx"}:
            continue
        identity = (evidence.date, evidence.contact.casefold(), (evidence.aspect or "").casefold())
        if identity in excluded:
            continue
        candidates.append((
            -_annual_evidence_significance_score(evidence),
            evidence.date,
            evidence,
            parts,
        ))
    if not candidates:
        return None

    _, _, evidence, parts = sorted(candidates, key=lambda item: item[:2])[0]
    transit, aspect, natal = parts
    record = evidence.interpretation_record or {}
    context = str(record.get("natal_context") or "").strip()
    context = _natal_context_without_target(context, natal)
    placement = f" {context}" if context else ""
    planet_themes = {
        "sun": "confidence", "moon": "emotional needs", "mercury": "communication",
        "venus": "values", "mars": "effort", "jupiter": "growth",
        "saturn": "responsibility", "uranus": "change", "neptune": "ideals",
        "pluto": "deep change", "chiron": "learning",
    }
    transit_theme = planet_themes.get(transit.casefold(), "changing priorities")
    natal_theme = planet_themes.get(natal.casefold(), "established patterns")
    if aspect == "square":
        title = f"{transit_theme.capitalize()} versus {natal_theme}"
        sentence = (
            f"{transit}'s square to your natal {natal}{placement} can put "
            f"{transit_theme} in tension with {natal_theme}."
        )
    elif aspect == "opposition":
        title = f"Balance {transit_theme} and {natal_theme}"
        sentence = (
            f"{transit}'s opposition to your natal {natal}{placement} may ask you "
            f"to balance {transit_theme} with {natal_theme}."
        )
    else:
        title = f"Adjust {transit_theme} and {natal_theme}"
        sentence = (
            f"{transit}'s quincunx to your natal {natal}{placement} may call for "
            f"adjustments between {transit_theme} and {natal_theme}."
        )

    links = [item for item in record.get("annual_area_links") or [] if isinstance(item, dict)]
    link = max(links, key=lambda item: _annual_evidence_priority(evidence, str(item.get("area") or "")), default={})
    area_key = str(link.get("area") or "")
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area_key), {})
    actions = {
        "career": "Compare new responsibilities with your available time, current duties, and support.",
        "finance": "Review income, shared costs, and agreed responsibilities before changing financial plans.",
        "love": "Clarify expectations and boundaries before making a new commitment.",
        "family": "Agree who will handle home responsibilities before adding another obligation.",
        "health": "Keep routine changes manageable and use qualified care for health concerns.",
        "personal_growth": "Check the time and cost of new learning before expanding the plan.",
    }
    action = actions.get(area_key, "Review the responsibilities and resources involved before committing to a change.")
    area_title = str(link.get("title") or area_spec.get("title") or "this area of life").casefold()
    timing_quality = _annual_evidence_timing_quality(evidence)
    if timing_quality == "verified_exact":
        timing = f"On {evidence.date}, "
    elif timing_quality == "chart_snapshot":
        timing = f"In the chart snapshot dated {evidence.date}, "
    elif timing_quality == "closest_daily_approach":
        timing = f"Around {evidence.date} (closest daily approach; exact date not verified), "
    elif timing_quality == "sampled_within_orb":
        timing = f"Around {evidence.date} (sampled within orb; exact date not verified), "
    else:
        timing = f"Near {evidence.date} (exact date not verified), "
    # The renderer separates this marker into its own practical-step line.
    # Do not put an area label before it: the previous "For career, What to
    # consider" form left a dangling fragment in the body after that split.
    explanation = f"{timing}{sentence} What to consider: {action}"
    return YearlyInsight(title=title, explanation=explanation, evidence=[evidence])


def _fallback_annual_cooperative_insight(
    evidence_by_id: Dict[str, AnnualEvidence],
) -> YearlyInsight | None:
    """Create a supported Section 01 opportunity from a personal trine/sextile."""
    candidates = [
        evidence for evidence in evidence_by_id.values()
        if _annual_evidence_is_personal_contact(evidence)
        and _annual_evidence_priority(evidence) >= 1
        and (_annual_month_contact_parts(evidence) or ("", "", ""))[1] in {"trine", "sextile"}
    ]
    if not candidates:
        return None
    evidence = max(candidates, key=_annual_evidence_significance_score)
    transit, aspect, natal = _annual_month_contact_parts(evidence) or ("", "", "")
    record = evidence.interpretation_record or {}
    context = str(record.get("natal_context") or "").strip()
    context = _natal_context_without_target(context, natal)
    placement = f" {context}" if context else ""
    planet_themes = {
        "sun": "purpose and agency", "moon": "emotional needs",
        "mercury": "thinking and communication", "venus": "values and cooperation",
        "mars": "initiative and effort", "jupiter": "growth and wider aims",
        "saturn": "responsibility and structure", "uranus": "independence and change",
        "neptune": "ideals and imagination", "pluto": "deep change and renewal",
        "northnode": "developmental direction", "truenode": "developmental direction",
        "meannode": "developmental direction", "node": "developmental direction",
        "southnode": "familiar patterns and release",
        "midheaven": "career direction", "mc": "career direction",
        "ascendant": "self-direction", "asc": "self-direction",
    }
    transit_key = re.sub(r"[^a-z0-9]+", "", transit.casefold())
    natal_key = re.sub(r"[^a-z0-9]+", "", natal.casefold())
    transit_theme = planet_themes.get(transit_key, "a developing priority")
    natal_theme = planet_themes.get(natal_key, "a developmental theme")
    verb = "trines" if aspect == "trine" else "forms a sextile to"
    links = (record.get("annual_area_links") or [])
    link = max(
        (item for item in links if isinstance(item, dict)),
        key=lambda item: _annual_evidence_priority(evidence, str(item.get("area") or "")),
        default={},
    )
    area_key = str(link.get("area") or "")
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area_key), {})
    area_title = str(link.get("title") or area_spec.get("title") or "this area of life").casefold()
    action = str((area_spec.get("actions") or ["Choose one manageable step that uses this opening well."])[0]).strip()
    fifth_house_love_only = (
        area_key == "love" and _annual_evidence_is_fifth_house_love_link_only(evidence)
    )
    if fifth_house_love_only:
        action = "Choose one shared or creative activity and keep expectations simple."
    area_focus = {
        "career": "career priorities", "finance": "financial plans",
        "love": "relationship agreements", "family": "home arrangements",
        "health": "daily routines", "personal_growth": "learning goals",
    }.get(area_key, "the related priority")
    if fifth_house_love_only:
        area_focus = "romantic interests, creativity and shared enjoyment"
    headline_by_transit = {
        "saturn": f"Give {area_focus} more structure",
        "jupiter": f"Make room for considered growth in {area_focus}",
        "venus": f"Strengthen cooperation around {area_focus}",
        "mars": f"Put initiative behind {area_focus}",
        "sun": f"Clarify direction in {area_focus}",
        "uranus": f"Test a more flexible approach to {area_focus}",
        "neptune": f"Check assumptions around {area_focus}",
        "pluto": f"Review how responsibility is shared in {area_focus}",
    }
    bridge = ""
    for reason in link.get("reasons") or []:
        reason = str(reason or "").strip()
        occupied = re.match(
            r"^Natal\s+(.+?)\s+is in house (\d+), associated with (.+?)\.?$",
            reason, flags=re.IGNORECASE,
        )
        if occupied:
            target_name, house_number, house_theme = occupied.groups()
            bridge = (
                f"The chart links this with {area_title} through your natal {target_name}'s "
                f"placement in house {house_number}, associated with {house_theme.rstrip('.').casefold()}."
            )
            break
        ruled = re.match(
            r"^Natal\s+(.+?)\s+rules house (\d+), associated with (.+?)\.?$",
            reason, flags=re.IGNORECASE,
        )
        if ruled:
            target_name, house_number, house_theme = ruled.groups()
            bridge = (
                f"The chart connects this area through {target_name}'s rulership of house {house_number}, "
                f"associated with {house_theme.rstrip('.').casefold()}."
            )
            break
        association = re.match(
            r"^The chart calculation also connects (.+?) with (.+?)\.?$",
            reason, flags=re.IGNORECASE,
        )
        if association:
            bridge = (
                f"The chart also connects {association.group(1)} with "
                f"{association.group(2).rstrip('.')}."
            )
            break
    timing_quality = _annual_evidence_timing_quality(evidence)
    if timing_quality == "verified_exact":
        timing = f"On {evidence.date}, "
    elif timing_quality == "chart_snapshot":
        timing = f"In the chart snapshot dated {evidence.date}, "
    elif timing_quality == "closest_daily_approach":
        timing = f"Around {evidence.date} (closest daily approach; exact date not verified), "
    elif timing_quality == "sampled_within_orb":
        timing = f"Around {evidence.date} (sampled within orb; exact date not verified), "
    else:
        timing = f"Near {evidence.date} (exact date not verified), "
    if fifth_house_love_only:
        area_title = "romance, creativity and shared enjoyment"
        bridge = (
            "This is a fifth-house link to romantic interests, creative expression and enjoyment; "
            "it does not by itself describe a partnership agreement."
        )
    explanation = " ".join(part for part in (
        f"{timing}{transit} {verb} your natal {natal}{placement}, linking {transit_theme} with {natal_theme}.",
        bridge,
        f"For {area_title}, use this as a planning prompt, not a promised outcome.",
        f"What to consider: {action}",
    ) if part)
    title = headline_by_transit.get(
        transit_key, f"Use {transit_theme} thoughtfully in {area_focus}"
    )
    if fifth_house_love_only:
        title = "Make room for romance, creativity and shared enjoyment"
    return YearlyInsight(title=title, explanation=explanation, evidence=[evidence])


def _fallback_annual_focus_to_cultivate(
    theme_candidates: List[Dict[str, Any]],
    natal_chart: Dict[str, Any] | None,
) -> YearlyInsight:
    """Offer a clearly natal-based reflection when no cooperative contact qualifies."""
    candidate = theme_candidates[0] if theme_candidates else {}
    area_title = str(candidate.get("title") or "").strip().casefold()
    basis = str((candidate.get("natal_basis") or [""])[0]).strip()
    area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == candidate.get("key")), {})
    focus = str(candidate.get("focus") or area_spec.get("focus") or "your stated priorities").strip()
    focus = focus.split(",", 1)[0].strip()
    action = str((area_spec.get("actions") or ["Choose one small step and review how it works in practice."])[0]).strip()
    if not basis:
        chart = natal_chart if isinstance(natal_chart, dict) else {}
        signatures = (chart.get("natal_interpretation_profile") or {}).get("signatures") or []
        if signatures and isinstance(signatures[0], dict):
            basis = str(signatures[0].get("natal_pattern") or "").strip()
    explanation = " ".join(part for part in (
        basis,
        f"Use this natal pattern to develop {focus} deliberately.",
        "This is reflection, not a forecasted opening.",
        f"What to consider: {action}",
    ) if part)
    return YearlyInsight(
        title=f"Apply your {area_title} themes" if area_title else "Apply your strongest natal themes",
        explanation=explanation,
        evidence=[],
    )


def _fallback_annual_theme_title(candidate: Dict[str, Any]) -> str:
    """Build a customer-facing theme title from its area and natal focus."""
    area_key = str(candidate.get("key") or "")
    area_title = {
        "career": "Career direction",
        "finance": "Financial choices",
        "love": "Relationship expectations",
        "family": "Home and family",
        "health": "Daily routines",
        "personal_growth": "Learning and perspective",
    }.get(area_key, str(candidate.get("title") or "Life priorities").strip())
    # The fallback explanation uses the first natal basis. Name only bodies
    # actually present there; the wider area subject list can include planets
    # that the rendered explanation never mentions.
    basis = str((candidate.get("natal_basis") or [""])[0])
    subjects = [
        str(value).strip() for value in candidate.get("headline_subjects") or []
        if str(value).strip()
        and re.search(rf"\b{re.escape(str(value).strip())}\b", basis, re.IGNORECASE)
    ][:3]
    if not subjects:
        subjects = [
            str(value).strip() for value in candidate.get("headline_subjects") or []
            if str(value).strip()
        ][:3]
    themes = {
        "sun": "self-direction", "moon": "emotional needs",
        "mercury": "communication", "venus": "values and connection",
        "mars": "initiative", "jupiter": "growth", "saturn": "responsibility",
        "uranus": "change", "neptune": "ideals", "pluto": "deep change",
        "chiron": "sensitive learning", "northnode": "development",
        "truenode": "development", "meannode": "development",
        "southnode": "familiar patterns",
    }
    focus = next((
        themes.get(re.sub(r"[^a-z0-9]+", "", value.casefold()))
        for value in subjects
        if themes.get(re.sub(r"[^a-z0-9]+", "", value.casefold()))
    ), "")
    if area_key == "love" and focus == "self-direction":
        return "Relationship expectations and self-direction"
    if area_key == "career" and focus:
        return f"Career direction through {focus}"
    if area_key == "finance" and focus:
        return f"Financial choices shaped by {focus}"
    if area_key == "family" and focus:
        return f"Home foundations and {focus}"
    if area_key == "health" and focus:
        return f"Daily routines and {focus}"
    if area_key == "personal_growth" and focus:
        return f"Learning shaped by {focus}"
    return area_title


def _annual_compact_theme_area_bridge(evidence: AnnualEvidence, area: str) -> str:
    """State the shortest calculated house link that makes a theme relevant."""
    parts = _annual_month_contact_parts(evidence)
    if not parts:
        return ""
    natal = _annual_reader_point_name(parts[2])
    natal_key = re.sub(r"[^a-z0-9]+", "", natal.casefold())
    linked_houses = _annual_evidence_linked_houses(evidence, area)
    if not linked_houses:
        return ""
    record = evidence.interpretation_record or {}
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict) or str(link.get("area") or "") != area:
            continue
        for reason in link.get("reasons") or []:
            reason = str(reason or "").strip()
            occupied = re.match(
                r"^Natal\s+(.+?)\s+is in house (\d+), associated with (.+?)\.?$",
                reason, flags=re.IGNORECASE,
            )
            ruler = re.match(
                r"^Natal\s+(.+?)\s+rules house (\d+), associated with (.+?)\.?$",
                reason, flags=re.IGNORECASE,
            )
            relationship = occupied or ruler
            if not relationship:
                continue
            planet, house_text, theme = relationship.groups()
            if (re.sub(r"[^a-z0-9]+", "", _annual_reader_point_name(planet).casefold()) != natal_key
                    or int(house_text) not in linked_houses):
                continue
            house = int(house_text)
            context = str(record.get("natal_context") or "")
            sign_match = re.search(
                r"\b(?:in\s+)?(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
                context, re.IGNORECASE,
            )
            placement_house_match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
            placement = None
            if sign_match and placement_house_match:
                placement = f"{sign_match.group(1)}, house {int(placement_house_match.group(1))}"
            elif sign_match:
                placement = sign_match.group(1)
            elif placement_house_match:
                placement = f"house {int(placement_house_match.group(1))}"
            if ruler:
                text = (
                    f"Your natal {natal} rules the {house}{_annual_ordinal_suffix(house)} house of "
                    f"{theme.rstrip('.').casefold()}"
                )
                if placement:
                    text += f"; it is in {placement}"
                return text + "."
            sign_phrase = f" in {sign_match.group(1)}" if sign_match else ""
            return (
                f"Your natal {natal}{sign_phrase} occupies the {house}{_annual_ordinal_suffix(house)} house of "
                f"{theme.rstrip('.').casefold()}"
            )
    return ""


def _annual_theme_has_interpretation_and_action(text: str) -> bool:
    """Ensure a theme explains the pattern and offers a practical consideration."""
    clean = str(text or "").casefold()
    connects = re.search(
        r"\b(together|connects?|links?|combines?|brings?|shapes?|highlights?|"
        r"emphasizes?|frames?|centers?|activates?|while|because|may ask|can support|can make|means)\b",
        clean,
    )
    action = re.search(
        r"\b(consider|review|check|compare|clarify|choose|define|balance|plan|set|"
        r"protect|prioritize|keep|make|use|build|prepare|decide|notice|allow|focus)\b",
        clean,
    )
    return bool(connects and action)


def _annual_basis_is_naturally_present(basis: str, prose: str) -> bool:
    """Check whether prose already states a basis's key natal placement facts.

    A strict sentence substring check can prepend a supplied placement even
    when the writer has already paraphrased it, leading to repeated copy such
    as ``Natal Chiron is in house 4. Chiron in the 4th house...``.
    """
    basis_text = str(basis or "").strip()
    prose_text = str(prose or "").strip()
    if not basis_text or not prose_text:
        return False
    normalized_prose = re.sub(r"[^a-z0-9]+", " ", prose_text.casefold()).strip()
    point_names = (
        "north node", "south node", "true node", "mean node", "midheaven",
        "ascendant", "descendant", "sun", "moon", "mercury", "venus",
        "mars", "jupiter", "saturn", "uranus", "neptune", "pluto", "chiron",
    )
    required_points = [
        point for point in point_names
        if re.search(rf"\b{re.escape(point)}\b", basis_text, re.IGNORECASE)
    ]
    if not required_points:
        return " ".join(basis_text.casefold().split()) in " ".join(prose_text.casefold().split())
    if any(not re.search(rf"\b{re.escape(point)}\b", normalized_prose) for point in required_points):
        return False

    ordinal_values = {
        "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
        "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
        "eleventh": 11, "twelfth": 12,
    }

    def house_numbers(value: str) -> set[int]:
        found = {
            int(match.group(1))
            for match in re.finditer(r"\bhouse\s*(\d{1,2})\b", value, re.IGNORECASE)
        }
        for match in re.finditer(
            r"\b(\d{1,2})(?:st|nd|rd|th)\s+house\b|\b(first|second|third|fourth|fifth|"
            r"sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)\s+house\b",
            value,
            re.IGNORECASE,
        ):
            if match.group(1):
                found.add(int(match.group(1)))
            elif match.group(2):
                found.add(ordinal_values[match.group(2).casefold()])
        return found

    return house_numbers(basis_text).issubset(house_numbers(prose_text))


def _fallback_annual_theme(
    candidate: Dict[str, Any],
    evidence_by_id: Dict[str, AnnualEvidence],
) -> YearlyInsight:
    """Keep a selected theme chart-specific if its LLM prose is rejected."""
    basis = str((candidate.get("natal_basis") or [""])[0]).strip()
    evidence = [
        evidence_by_id[item]
        for item in candidate.get("evidence_ids") or []
        if item in evidence_by_id
    ][:2]
    area_title = str(candidate.get("title") or "This life area").strip()
    if evidence:
        primary = evidence[0]
        area_key = str(candidate.get("key") or "")
        timing = _annual_evidence_date_prefix(primary)
        repeated_pass = next((
            item for item in evidence[1:]
            if _annual_contact_family(item) == _annual_contact_family(primary)
            and _annual_evidence_is_verified_exact(item)
            and _annual_evidence_is_verified_exact(primary)
        ), None)
        area_bridge = _annual_compact_theme_area_bridge(primary, area_key)
        foundation = area_bridge or basis
        contact_parts = _annual_month_contact_parts(primary)
        if contact_parts:
            transit, aspect, natal = (_annual_reader_point_name(value) for value in contact_parts)
            verbs = {
                "conjunction": "conjoins", "square": "squares", "opposition": "opposes",
                "trine": "trines", "sextile": "forms a sextile to", "quincunx": "forms a quincunx to",
            }
            method = _annual_evidence_method_label(primary)
            if method == "Secondary progressed":
                subject = f"Secondary progressed {transit}"
            elif method == "Solar-arc directed":
                subject = f"Solar-arc directed {transit}"
            elif method == "Solar-return chart":
                subject = f"In the solar-return chart, {transit}"
            else:
                subject = f"Transiting {transit}"
            contact = f"{subject} {verbs.get(str(aspect).casefold(), 'aspects')} your natal {natal}."
        else:
            contact = f"{_annual_natural_contact_sentence(primary)}."

        # Keep verified repeat dates together when they fit, instead of
        # adding a separate sentence that could crowd out the natal bridge.
        if repeated_pass and primary.date and repeated_pass.date:
            try:
                first = dt.date.fromisoformat(primary.date[:10])
                second = dt.date.fromisoformat(repeated_pass.date[:10])
                if first.year == second.year:
                    timing = (
                        f"On {first.strftime('%B')} {first.day} and "
                        f"{second.strftime('%B')} {second.day}, {first.year},"
                    )
            except ValueError:
                pass
        symbolism = _annual_contact_symbolism(primary, area=area_key)
        explanation = " ".join(
            part.strip() for part in (f"{foundation.rstrip('.')}.", f"{timing} {contact}", symbolism) if part.strip()
        )
        if len(explanation.split()) > 55 and repeated_pass:
            # Preserve the natal relationship and practical reading if both
            # pass dates would make the fallback exceed the renderer's limit.
            timing = _annual_evidence_date_prefix(primary)
            explanation = " ".join(
                part.strip() for part in (f"{foundation.rstrip('.')}.", f"{timing} {contact}", symbolism) if part.strip()
            )
        if len(explanation.split()) > 55:
            # The renderer limits these cards to 55 words. Prefer the complete
            # timing and interpretation over extra placement qualifiers; the
            # area bridge or natal basis already provides the key chart link.
            compact_contact = re.sub(
                r"\s+in\s+(?:Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)"
                r"(?:,?\s+(?:house\s+\d+|the\s+\d+(?:st|nd|rd|th)\s+house))?",
                "", contact, flags=re.IGNORECASE,
            )
            explanation = " ".join(
                part.strip() for part in (f"{foundation.rstrip('.')}.", f"{timing} {compact_contact}", symbolism) if part.strip()
            )
    else:
        area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == candidate.get("key")), {})
        focus = str(candidate.get("focus") or area_spec.get("focus") or "this area of life").strip()
        focus = focus.split(",", 1)[0].strip()
        action = str((area_spec.get("actions") or ["Choose one manageable step and review how it works in practice."])[0]).strip()
        explanation = (
            f"{basis} This natal pattern centers {focus}. No selected direct contact supports a timed reading for this area, "
            f"so treat it as background rather than a forecast. Consider this practical step: {action}"
        )
        if len(explanation.split()) > 55:
            explanation = f"{basis} This remains a natal background theme, not a dated forecast. {action}"
    title = _fallback_annual_theme_title(candidate)
    return YearlyInsight(title=title, explanation=explanation, evidence=evidence)


def _house_interpretation_names_basis(
    text: str,
    profile_house: Dict[str, Any],
    house_number: int,
) -> bool:
    """Require active-house LLM prose to identify its calculated link."""
    clean = re.sub(r"\s+", " ", str(text or "")).casefold()
    contacts = profile_house.get("selected_contacts") or []
    if not contacts:
        return False
    selected = contacts[0]
    if not isinstance(selected, dict):
        return False
    basis = str(selected.get("basis") or "")
    transit = str(selected.get("transit_body") or "").strip().casefold()
    target = str(selected.get("natal_body") or "").strip().casefold()
    target_names = {
        "mc": {"mc", "midheaven"},
        "midheaven": {"mc", "midheaven"},
        "asc": {"asc", "ascendant"},
        "ascendant": {"asc", "ascendant"},
    }.get(target, {target})
    if basis == "transit_house_entry":
        return "enter" in clean and f"house {house_number}" in clean
    if not transit or not target or transit not in clean or not any(name in clean for name in target_names):
        return False
    if f"house {house_number}" not in clean:
        return False
    if basis == "house_ruler" and "ruler" not in clean:
        return False
    return basis in {"direct_natal_planet", "house_ruler", "natal_angle"}


def _decode_annual_synthesis(
    response: str,
    month_inputs: List[Dict[str, Any]],
    area_inputs: List[Dict[str, Any]],
    evidence_by_id: Dict[str, AnnualEvidence],
    fallback_commentary: str,
    natal_chart: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Validate LLM JSON and resolve every cited item back to calculated evidence."""
    raw = (response or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    try:
        start = raw.find("{")
        value, _ = json.JSONDecoder().raw_decode(raw[start:])
        if not isinstance(value, dict):
            raise ValueError("annual synthesis response is not an object")
        value = _normalize_annual_prose_tree(value)
    except (ValueError, json.JSONDecodeError, IndexError):
        value = {}

    def evidence_for(ids: Any) -> List[AnnualEvidence]:
        if not isinstance(ids, list):
            return []
        return [evidence_by_id[item] for item in ids if isinstance(item, str) and item in evidence_by_id][:3]

    def evidence_sources(ids: Any) -> List[str]:
        sources = []
        for evidence in evidence_for(ids):
            record = evidence.interpretation_record or {}
            moving = str(record.get("transit_body") or "").strip()
            target = str(record.get("canonical_natal_body") or record.get("natal_body") or "").strip()
            directional_contact = (
                f"transiting {moving} {evidence.aspect} natal {target}"
                if moving and target and evidence.aspect else ""
            )
            sources.append(" ".join((
                evidence.date,
                directional_contact,
                evidence.contact,
                evidence.aspect or "",
                evidence.calculated_context or "",
                json.dumps(record, ensure_ascii=False),
            )))
        return sources

    natal_chart = natal_chart if isinstance(natal_chart, dict) else {}
    known_time = natal_chart.get("time_known") is not False
    natal_source_facts = []
    natal_source_facts.extend(
        f"forecast month {str(item.get('month') or '')}"
        for item in month_inputs
        if str(item.get("month") or "")
    )
    for position in natal_chart.get("positions") or []:
        if not isinstance(position, dict):
            continue
        name = str(position.get("name") or "").strip()
        if not known_time and name.casefold() in {"moon", "ascendant", "midheaven", "asc", "mc"}:
            continue
        house = position.get("house")
        placement = f"{name} in {position.get('sign')}"
        if house is not None and known_time:
            placement += f", house {house}"
        natal_source_facts.append(placement)
    if known_time:
        for angle in (natal_chart.get("angles") or {}).values():
            if isinstance(angle, dict):
                natal_source_facts.append(f"{angle.get('name')} in {angle.get('sign')}")
        for house in natal_chart.get("houses") or []:
            if not isinstance(house, dict):
                continue
            natal_source_facts.append(
                f"house {house.get('number')} {house.get('theme')} cusp {house.get('cusp_sign')} "
                f"ruler {house.get('ruler')} in {house.get('ruler_placement')} "
                f"planets {' '.join(house.get('planets') or [])}; "
                f"{house.get('ruler')} rules house {house.get('number')}"
            )
    for aspect in natal_chart.get("aspects") or []:
        if isinstance(aspect, dict):
            if not known_time and any(
                str(aspect.get(point) or "").casefold() == "moon"
                for point in ("p1", "p2")
            ):
                continue
            natal_source_facts.append(
                f"{aspect.get('p1')} {aspect.get('aspect')} {aspect.get('p2')} {aspect.get('orb')}"
            )
    natal_source = " ".join(str(value or "") for value in natal_source_facts)
    all_evidence_sources = [natal_source] + [
        source
        for evidence_id in evidence_by_id
        for source in evidence_sources([evidence_id])
    ]

    def grounded_text(text: Any, sources: List[str]) -> bool:
        clean = str(text or "").strip()
        return (
            bool(clean)
            and not _annual_copy_has_editorial_artifact(clean)
            and not _malformed_eclipse_reader_text(clean)
            and not contains_internal_id(clean)
            and not contains_internal_generator_language(clean)
            and not unsupported_astrology_facts(clean, sources)
        )

    theme_candidates = _build_annual_theme_candidates(
        area_inputs, natal_chart, evidence_by_id,
    )
    retry_targets: List[Dict[str, Any]] = []
    raw_themes = value.get("defining_themes")
    generated_themes = {
        str(item.get("theme_key") or "").strip(): item
        for item in raw_themes
        if isinstance(item, dict) and item.get("theme_key")
    } if isinstance(raw_themes, list) else {}
    themes: List[YearlyInsight] = []
    theme_area_titles: List[str] = []
    used_theme_evidence_areas: Dict[str, Set[str]] = {}
    theme_titles = set()
    for candidate in theme_candidates:
        key = candidate["key"]
        generated = generated_themes.get(key) or {}
        title = re.sub(r"\s+", " ", str(generated.get("title") or "")).strip()[:90]
        basis = re.sub(r"\s+", " ", str(generated.get("natal_basis") or "")).strip()
        explanation = _annual_naturalize_customer_dates(
            re.sub(r"\s+", " ", str(generated.get("explanation") or "")).strip()
        )[:500]
        allowed_ids = set(candidate.get("evidence_ids") or [])
        requested_ids = generated.get("evidence_ids") if isinstance(generated.get("evidence_ids"), list) else []
        def can_cite_for_candidate(evidence_id: str) -> bool:
            prior_areas = used_theme_evidence_areas.get(evidence_id, set())
            evidence = evidence_by_id.get(evidence_id)
            return (
                not prior_areas
                or (
                    evidence is not None
                    and _annual_evidence_can_support_distinct_themes(
                        evidence, key, prior_areas,
                    )
                )
            )

        cited_ids = list(dict.fromkeys(
            evidence_id for evidence_id in requested_ids
            if isinstance(evidence_id, str)
            and evidence_id in allowed_ids
            and can_cite_for_candidate(evidence_id)
        ))[:2]
        if allowed_ids and not cited_ids:
            cited_ids = [
                evidence_id for evidence_id in candidate["evidence_ids"]
                if can_cite_for_candidate(evidence_id)
            ][:2]
        selected_evidence = [evidence_by_id[item] for item in cited_ids if item in evidence_by_id]
        exact_basis = next(
            (item for item in candidate.get("natal_basis") or []
             if " ".join(item.split()).casefold() == " ".join(basis.split()).casefold()),
            "",
        )
        if exact_basis and not _annual_basis_is_naturally_present(exact_basis, explanation):
            explanation = f"{exact_basis} {explanation}".strip()
        source_facts = list(candidate.get("natal_basis") or []) + evidence_sources(cited_ids)
        theme_reasons = []
        focus_prefix = str(candidate.get("focus") or "").split(",")[0].strip()
        generic_titles = {
            " ".join(f"{candidate.get('title', '')}: {focus_prefix}".split()).casefold(),
            " ".join(str(candidate.get("title") or "").split()).casefold(),
            " ".join(focus_prefix.split()).casefold(),
        }
        if not exact_basis:
            theme_reasons.append("natal basis was not copied exactly")
        if not title:
            theme_reasons.append("title was missing")
        elif " ".join(title.split()).casefold() in generic_titles:
            theme_reasons.append("headline was only a generic life-area label")
        if not 34 <= len(explanation.split()) <= 55:
            theme_reasons.append("explanation was outside the 34-55 word range")
        if not _annual_theme_has_interpretation_and_action(explanation):
            theme_reasons.append("explanation lacked a clear synthesis or practical consideration")
        if not grounded_text(title, source_facts) or not grounded_text(explanation, source_facts):
            theme_reasons.append("prose contained unsupported facts or internal language")
        if not all(_annual_contact_is_named(explanation, item) for item in selected_evidence):
            theme_reasons.append("explanation did not identify every cited calculated contact")
        if not all(_annual_evidence_date_is_named(explanation, item) for item in selected_evidence):
            theme_reasons.append("explanation did not state the calculated date for every cited contact")
        if not all(_annual_evidence_timing_is_respected(explanation, item) for item in selected_evidence):
            theme_reasons.append("explanation treated a sampled or snapshot date as an exact transit")
        if any(
            _annual_evidence_area_bridge(item, key)
            and not _annual_evidence_area_bridge_is_explained(explanation, item, key)
            for item in selected_evidence
        ):
            theme_reasons.append("explanation omitted the calculated house or rulership bridge to this theme")
        if not selected_evidence and re.search(r"\b20\d{2}[-/]\d{1,2}(?:[-/]\d{1,2})?\b", explanation):
            theme_reasons.append("a dated activation was stated without selected calculated evidence")
        if any(_annual_text_similarity(explanation, old.explanation) >= 0.70 for old in themes):
            theme_reasons.append("explanation repeated an earlier theme")
        if title and title.casefold() in theme_titles:
            theme_reasons.append("title repeated an earlier theme")
        valid_text = not theme_reasons
        if theme_reasons and selected_evidence:
            logger.warning(
                "annual_synthesis_interpretation_rejected kind=theme key=%s reasons=%s",
                key, "; ".join(theme_reasons),
            )
            retry_targets.append({
                "kind": "theme",
                "identity": key,
                "title": candidate.get("title") or key.replace("_", " ").title(),
                "focus": candidate.get("focus") or "",
                "natal_basis": exact_basis or str((candidate.get("natal_basis") or [""])[0]),
                "evidence_ids": [item for item in candidate.get("evidence_ids") or [] if item in evidence_by_id][:2],
                "area_bridges": [
                    _annual_evidence_area_bridge(evidence_by_id[item], key)
                    for item in candidate.get("evidence_ids") or []
                    if item in evidence_by_id and _annual_evidence_area_bridge(evidence_by_id[item], key)
                ][:2],
                "rejection_reasons": theme_reasons,
            })
        insight = (
            YearlyInsight(title=title, explanation=explanation, evidence=selected_evidence)
            if valid_text else _fallback_annual_theme(candidate, evidence_by_id)
        )
        if any(_annual_text_similarity(insight.explanation, old.explanation) >= 0.82 for old in themes):
            continue
        themes.append(insight)
        theme_area_titles.append(str(candidate.get("title") or candidate.get("key") or "chart theme"))
        theme_titles.add(insight.title.casefold())
        for item_id in cited_ids:
            used_theme_evidence_areas.setdefault(item_id, set()).add(key)

    def decode_action_insights(
        key: str,
        allowed_aspects: Set[str],
        prior_insights: Optional[List[YearlyInsight]] = None,
    ) -> List[YearlyInsight]:
        raw_items = value.get(key)
        if not isinstance(raw_items, list):
            return []
        result: List[YearlyInsight] = []
        used_ids = set()
        used_titles = set()
        prior_insights = prior_insights or []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:90]
            explanation = _annual_naturalize_customer_dates(
                re.sub(r"\s+", " ", str(item.get("explanation") or "")).strip()
            )
            action = _annual_naturalize_customer_dates(
                re.sub(r"\s+", " ", str(item.get("practical_action") or "")).strip()
            )
            candidate_ids = item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else []
            evidence_id = next((
                entry for entry in candidate_ids
                if isinstance(entry, str)
                and entry in evidence_by_id
                and entry not in used_ids
                and _annual_evidence_is_personal_contact(evidence_by_id[entry])
                and (_annual_month_contact_parts(evidence_by_id[entry]) or ("", "", ""))[1] in allowed_aspects
                and (key != "opportunities" or _annual_evidence_priority(evidence_by_id[entry]) >= 1)
            ), None)
            if not evidence_id:
                continue
            evidence = evidence_by_id[evidence_id]
            body = f"{explanation} What to consider: {action}".strip()
            sources = [natal_source] + evidence_sources([evidence_id])
            if (
                not title or len(explanation.split()) < 10 or len(action.split()) < 6
                or len(action.split()) > 28
                or not grounded_text(title, sources)
                or not grounded_text(body, sources)
                or not _annual_contact_is_named(explanation, evidence)
                or not _annual_evidence_date_is_named(explanation, evidence)
                or not _annual_evidence_timing_is_respected(explanation, evidence)
                or _annual_fifth_house_partnership_claim_is_unsupported(
                    f"{title} {body}", [evidence],
                )
                or title.casefold() in used_titles
                or any(title.casefold() == old.title.casefold() for old in prior_insights)
                or any(_annual_text_similarity(body, old.explanation) >= 0.72 for old in themes + prior_insights + result)
                or any(_annual_text_similarity(action, old.explanation) >= 0.78 for old in prior_insights + result)
            ):
                continue
            result.append(YearlyInsight(title=title, explanation=body, evidence=[evidence]))
            used_ids.add(evidence_id)
            used_titles.add(title.casefold())
            if len(result) == 1:
                break
        return result

    opportunities = decode_action_insights(
        "opportunities", {"trine", "sextile"},
    )
    if not opportunities:
        cooperative_fallback = _fallback_annual_cooperative_insight(evidence_by_id)
        if cooperative_fallback:
            opportunities.append(cooperative_fallback)
        else:
            opportunities.append(_fallback_annual_focus_to_cultivate(theme_candidates, natal_chart))
    challenges = decode_action_insights(
        "challenges", {"square", "opposition", "quincunx", "inconjunct"},
        prior_insights=opportunities,
    )
    if not challenges:
        used_opportunity_contacts = {
            (item.date, item.contact.casefold(), (item.aspect or "").casefold())
            for insight in opportunities
            for item in insight.evidence
        }
        fallback_challenge = _fallback_annual_challenge_insight(
            evidence_by_id, exclude=used_opportunity_contacts,
        )
        if fallback_challenge:
            challenges.append(fallback_challenge)
    allowed_month_keys = {str(item.get("month") or "") for item in month_inputs}
    month_explanations = {}
    seen_month_ids = set()
    seen_month_text = []
    seen_month_actions = []
    rejected_month_reasons: Dict[str, List[str]] = {}
    if isinstance(value.get("significant_months"), list):
        for item in value["significant_months"]:
            if not isinstance(item, dict):
                continue
            month_key = str(item.get("month") or "")
            month_input = next((month for month in month_inputs if month.get("month") == month_key), {})
            allowed_ids = set(month_input.get("evidence_ids") or [])
            cited_ids = [
                value for value in item.get("evidence_ids", [])
                if isinstance(value, str) and value in allowed_ids and value not in seen_month_ids
            ] if isinstance(item.get("evidence_ids"), list) else []
            cited_ids = list(dict.fromkeys(cited_ids))[:2]
            explanation = re.sub(r"\s+", " ", str(item.get("explanation") or "")).strip()
            cited_evidence = [evidence_by_id[value] for value in cited_ids if value in evidence_by_id]
            word_count = len(explanation.split())
            clear_chart_relevance = any(
                _annual_month_explains_chart_relevance(explanation, evidence)
                for evidence in cited_evidence
            )
            clear_contextual_eclipse = any(
                _annual_month_explains_contextual_eclipse(explanation, evidence)
                for evidence in cited_evidence
            )
            action_text = _annual_month_action_text(explanation)
            repeated_action = bool(action_text) and any(
                _annual_text_similarity(action_text, previous) >= 0.78
                for previous in seen_month_actions
            )
            valid_month = (
                month_key in allowed_month_keys and cited_ids
                and 18 <= word_count <= 32
                and _annual_month_text_is_complete(explanation)
                and not _annual_month_has_generic_filler(explanation)
                and grounded_text(explanation, [natal_source] + evidence_sources(cited_ids))
                and all(_annual_contact_is_named(explanation, evidence) for evidence in cited_evidence)
                and all(_annual_evidence_date_is_named(explanation, evidence) for evidence in cited_evidence)
                and all(_annual_evidence_timing_is_respected(explanation, evidence) for evidence in cited_evidence)
                and (clear_chart_relevance or clear_contextual_eclipse)
                and (bool(action_text) or clear_contextual_eclipse)
                and not repeated_action
                and not any(_annual_text_similarity(explanation, previous) >= 0.72 for previous in seen_month_text)
            )
            if valid_month:
                month_explanations.setdefault(month_key, {
                    "explanation": explanation,
                    "evidence_ids": cited_ids,
                })
                seen_month_ids.update(cited_ids)
                seen_month_text.append(explanation)
                if action_text:
                    seen_month_actions.append(action_text)
            elif month_key in allowed_month_keys:
                reasons = []
                if not cited_ids:
                    reasons.append("no allowed calculated contact was cited")
                if not 18 <= word_count <= 32:
                    reasons.append("explanation was outside the 18-32 word range")
                if not _annual_month_text_is_complete(explanation):
                    reasons.append("explanation ended with an incomplete clause or lacked final punctuation")
                if _annual_month_has_generic_filler(explanation):
                    reasons.append("explanation used generic selection or filler language")
                if not grounded_text(explanation, [natal_source] + evidence_sources(cited_ids)):
                    reasons.append("prose contained unsupported facts, internal language, or malformed eclipse wording")
                if cited_evidence and not all(_annual_contact_is_named(explanation, evidence) for evidence in cited_evidence):
                    reasons.append("explanation did not name its cited contact")
                if cited_evidence and not all(_annual_evidence_date_is_named(explanation, evidence) for evidence in cited_evidence):
                    reasons.append("explanation did not state the calculated date of its cited contact")
                if cited_evidence and not all(_annual_evidence_timing_is_respected(explanation, evidence) for evidence in cited_evidence):
                    reasons.append("explanation overstated a sampled or snapshot date as exact")
                if cited_evidence and not (clear_chart_relevance or clear_contextual_eclipse):
                    reasons.append("explanation omitted natal relevance or the contextual eclipse limitation")
                if cited_evidence and not action_text and not clear_contextual_eclipse:
                    reasons.append("explanation omitted a practical consideration")
                if repeated_action:
                    reasons.append("practical advice repeated a previous month")
                if any(_annual_text_similarity(explanation, previous) >= 0.72 for previous in seen_month_text):
                    reasons.append("explanation repeated an earlier significant month")
                rejected_month_reasons[month_key] = reasons
                logger.warning(
                    "annual_synthesis_interpretation_rejected kind=month key=%s reasons=%s",
                    month_key, "; ".join(reasons) or "missing or invalid month text",
                )

    # A missing or rejected sentence can be retried once as a focused rewrite.
    # The evidence IDs are fixed here and cannot be changed by the retry model.
    existing_retry_months = {
        str(item.get("identity") or "") for item in retry_targets if item.get("kind") == "month"
    }
    for month_input in month_inputs:
        month_key = str(month_input.get("month") or "")
        if month_key in month_explanations or month_key in existing_retry_months:
            continue
        month_ids = [
            evidence_id for evidence_id in month_input.get("evidence_ids") or []
            if evidence_id in evidence_by_id
        ]
        if month_ids:
            retry_targets.append({
                "kind": "month",
                "identity": month_key,
                "evidence_ids": month_ids[:2],
                "rejection_reasons": rejected_month_reasons.get(month_key, ["month interpretation was missing"]),
            })

    significant_months = []
    # Track summaries as they are emitted. Preloading every accepted LLM
    # sentence here would compare each sentence with itself and replace good
    # personalized copy with a fallback.
    month_fallback_texts: List[str] = []
    for month_input in month_inputs:
        month = str(month_input["month"])
        generated = month_explanations.get(month, {})
        explanation = _annual_naturalize_customer_dates(
            re.sub(r"\s+", " ", str(generated.get("explanation") or "")).strip()
        )[:400]
        generated_ids = generated.get("evidence_ids") if isinstance(generated, dict) else []
        month_allowed_ids = set(month_input.get("evidence_ids") or [])
        month_cited_ids = [
            value for value in generated_ids
            if isinstance(value, str) and value in month_allowed_ids
        ] if isinstance(generated_ids, list) else []
        if (
            not _annual_month_text_is_complete(explanation)
            or not grounded_text(explanation, [natal_source] + evidence_sources(month_cited_ids))
            or any(
                _annual_text_similarity(explanation, previous) >= 0.72
                for previous in month_fallback_texts if explanation
            )
        ):
            explanation = ""
        if not explanation:
            month_cited_ids = [
                evidence_id for evidence_id in month_input.get("evidence_ids") or []
                if evidence_id in evidence_by_id
            ][:2]
            if month_cited_ids:
                lead_id = month_cited_ids[0]
                lead = evidence_by_id[lead_id]
                month_cited_ids = [lead_id]
                explanation = _fallback_annual_month_interpretation(lead)
                if (
                    len(explanation.split()) < 10
                    or not _annual_month_text_is_complete(explanation)
                    or not _annual_contact_is_named(explanation, lead)
                    or not (
                        _annual_month_explains_chart_relevance(explanation, lead)
                        or _annual_month_explains_contextual_eclipse(explanation, lead)
                    )
                ):
                    explanation = ""
            else:
                # Without dated evidence, this is not a significant-month
                # interpretation. Do not fill the report with generic copy.
                continue
        if not explanation:
            continue
        if any(_annual_text_similarity(explanation, previous) >= 0.72 for previous in month_fallback_texts):
            # Preserve distinct calculated context rather than echoing a prior month.
            month_events_for_fallback = [
                (evidence_id, evidence_by_id[evidence_id])
                for evidence_id in month_input.get("evidence_ids") or []
                if evidence_id in evidence_by_id
            ]
            alternate = None
            for evidence_id, event in month_events_for_fallback[1:]:
                if not event.calculated_context and not _is_contextual_eclipse_evidence(event):
                    continue
                alternate_text = _fallback_annual_month_interpretation(event)
                if (
                    _annual_contact_is_named(alternate_text, event)
                    and _annual_month_text_is_complete(alternate_text)
                    and (
                        _annual_month_explains_chart_relevance(alternate_text, event)
                        or _annual_month_explains_contextual_eclipse(alternate_text, event)
                    )
                    and not any(
                        _annual_text_similarity(alternate_text, previous) >= 0.72
                        for previous in month_fallback_texts
                    )
                ):
                    alternate = (evidence_id, alternate_text)
                    break
            if alternate:
                month_cited_ids = [alternate[0]]
                explanation = re.sub(r"\s+", " ", alternate[1])
            else:
                # If all calculated readings repeat an earlier month, omit the
                # duplicate summary instead of inventing a new interpretation.
                continue
        month_fallback_texts.append(explanation)
        if any(_annual_text_similarity(explanation, previous) >= 0.72 for previous in month_fallback_texts[:-1]):
            # Repeated contacts with the same supplied reading do not need a
            # second summary row; the full monthly forecast still lists them.
            month_fallback_texts.pop()
            continue
        month_events = [
            evidence_by_id[evidence_id]
            for evidence_id in month_cited_ids
            if evidence_id in evidence_by_id
        ]
        significant_months.append(SignificantMonth(
            month=month,
            labels=list(month_input["labels"]),
            explanation=explanation,
            events=month_events,
        ))

    fallback_life_areas = {
        item.area: item
        for item in _fallback_annual_life_forecasts(area_inputs, evidence_by_id)
    }
    generated_life_areas = {
        str(item.get("area") or ""): item
        for item in value.get("annual_life_forecasts", [])
        if isinstance(item, dict)
    } if isinstance(value.get("annual_life_forecasts"), list) else {}
    annual_life_forecasts = []
    seen_area_overviews = set()
    seen_area_opportunities = set()
    seen_area_challenges = set()
    seen_area_actions = set()
    for area_input in area_inputs:
        area = str(area_input.get("area") or "")
        fallback = fallback_life_areas.get(area)
        generated = generated_life_areas.get(area, {})
        allowed_facts = [str(value) for value in area_input.get("chart_facts") or []]
        requested_basis = generated.get("natal_basis")
        valid_basis = []
        if isinstance(requested_basis, list):
            allowed_by_normalized = {" ".join(value.split()).casefold(): value for value in allowed_facts}
            for basis in requested_basis:
                normalized = " ".join(str(basis).split()).casefold()
                if normalized in allowed_by_normalized and allowed_by_normalized[normalized] not in valid_basis:
                    valid_basis.append(allowed_by_normalized[normalized])
                if len(valid_basis) >= 2:
                    break
        # Use the configured life-area house priority for the visible basis,
        # even if generated prose selected a secondary house first. The facts
        # are already ordered by house_priority in the input builder.
        if natal_chart.get("time_known") is not False:
            prioritized_house_facts = [
                fact for fact in allowed_facts
                if re.match(r"^Your \d+(?:st|nd|rd|th) house\b", fact, re.IGNORECASE)
            ]
            if prioritized_house_facts:
                valid_basis = prioritized_house_facts[:2]
        allowed_ids = set(area_input.get("evidence_ids") or [])
        area_sources = [natal_source] + [str(fact) for fact in allowed_facts]
        area_sources.extend(evidence_sources(list(allowed_ids)))
        contact_groups = area_input.get("contact_groups") or {}
        group_ids = {
            group: [
                evidence_id for evidence_id in contact_groups.get(group, [])
                if evidence_id in allowed_ids and evidence_id in evidence_by_id
            ]
            for group in ("cooperative", "demanding", "blended", "other")
        }

        def requested_ids(field: str, valid_ids: List[str]) -> List[str]:
            candidate_ids = generated.get(field)
            if not isinstance(candidate_ids, list):
                return []
            return list(dict.fromkeys(
                evidence_id for evidence_id in candidate_ids
                if isinstance(evidence_id, str) and evidence_id in valid_ids
            ))

        ordered_area_ids = [item for item in area_input.get("evidence_ids") or [] if item in allowed_ids]
        requested_key_ids = requested_ids("key_event_ids", ordered_area_ids)

        def evidence_ids_bound_to_text(text: str, candidate_ids: List[str]) -> List[str]:
            return [
                evidence_id for evidence_id in candidate_ids
                if evidence_id in evidence_by_id
                and _annual_evidence_sentence_matches(text, evidence_by_id[evidence_id])
            ]

        def evidence_ids_named_in_text(text: str, candidate_ids: List[str]) -> List[str]:
            """Find every supplied contact named, even when its date is missing."""
            sentences = [
                part.strip()
                for part in re.split(r"(?<=[.!?])\s+", str(text or "").strip())
                if part.strip()
            ]
            return [
                evidence_id for evidence_id in candidate_ids
                if evidence_id in evidence_by_id
                and any(
                    _annual_contact_is_named(
                        sentence,
                        evidence_by_id[evidence_id].model_copy(update={
                            "contact": _annual_evidence_base_contact(evidence_by_id[evidence_id]),
                        }),
                    )
                    and _annual_evidence_method_is_named(sentence, evidence_by_id[evidence_id])
                    for sentence in sentences
                )
            ]

        actions = generated.get("practical_actions")
        if not isinstance(actions, list):
            actions = []
        actions = [
            _normalize_annual_life_area_copy(action, valid_basis)
            for action in actions
            if (
                str(action).strip()
                and 4 <= len(str(action).split()) <= 25
                and not sentence_quality_issues(str(action))
                and grounded_text(action, area_sources)
            )
        ][:2]
        actions = [action if action.endswith((".", "!", "?")) else f"{action}." for action in actions]
        action_keys = [re.sub(r"\W+", " ", action).strip().casefold() for action in actions]
        if not actions or any(key in seen_area_actions for key in action_keys):
            actions = list(fallback.practical_actions if fallback else [])
            action_keys = [re.sub(r"\W+", " ", action).strip().casefold() for action in actions]
        seen_area_actions.update(action_keys)

        overview = _normalize_annual_life_area_copy(
            generated.get("overview") or "", valid_basis,
        )
        overview_ids = requested_ids("overview_event_ids", ordered_area_ids)
        overview_named_ids = evidence_ids_named_in_text(overview, ordered_area_ids)
        overview_source_ids = evidence_ids_bound_to_text(overview, ordered_area_ids)
        overview_evidence = [evidence_by_id[evidence_id] for evidence_id in overview_source_ids]
        has_personal_area_evidence = any(
            evidence_id in evidence_by_id
            and _annual_evidence_is_personal_contact(evidence_by_id[evidence_id])
            for evidence_id in ordered_area_ids
        )
        cited_personal_overview = any(
            _annual_evidence_is_personal_contact(item) for item in overview_evidence
        )
        background_labeled = bool(re.search(
            r"\bbackground reflection\b|\bnatal background\b",
            overview,
            flags=re.IGNORECASE,
        ))
        overview_sources = (
            [natal_source] + allowed_facts
            + evidence_sources(overview_source_ids)
        )
        # Give the overview, opportunity, and challenge distinct dated
        # evidence when the chart supplies alternatives. Reusing one contact
        # in every card makes the life-area section feel like repetition.
        basis_text = " ".join(valid_basis or (fallback.natal_basis if fallback else []))
        basis_copy = _annual_text_is_basis_copy(overview, basis_text)
        overview_reasons = []
        personal_area_ids = [
            evidence_id for evidence_id in ordered_area_ids
            if evidence_id in evidence_by_id
            and _annual_evidence_is_personal_contact(evidence_by_id[evidence_id])
        ]
        personal_area_families = {
            _annual_contact_family(evidence_by_id[evidence_id])
            for evidence_id in personal_area_ids
            if _annual_contact_family(evidence_by_id[evidence_id]) != ("", "", "")
        }
        reserved_area_families = set()
        for group in ("cooperative", "demanding"):
            eligible_ids = [
                evidence_id for evidence_id in group_ids[group]
                if evidence_id in evidence_by_id
            ]
            if eligible_ids:
                selected_id = max(
                    eligible_ids,
                    key=lambda evidence_id: (
                        _annual_evidence_significance_score(
                            evidence_by_id[evidence_id], area=area,
                        ),
                        evidence_by_id[evidence_id].date,
                        evidence_by_id[evidence_id].contact.casefold(),
                    ),
                )
                selected_family = _annual_contact_family(evidence_by_id[selected_id])
                if selected_family != ("", "", ""):
                    reserved_area_families.add(selected_family)
        overview_area_families = {
            _annual_contact_family(evidence_by_id[evidence_id])
            for evidence_id in overview_source_ids
            if evidence_id in evidence_by_id
            and _annual_contact_family(evidence_by_id[evidence_id]) != ("", "", "")
        }
        if not grounded_text(overview, overview_sources):
            overview_reasons.append("overview was empty, unsupported, or contained internal language")
        if len(overview.split()) > 55:
            overview_reasons.append("overview exceeded the 55-word reader limit")
        if _annual_copy_has_editorial_artifact(overview):
            overview_reasons.append("overview contained awkward or duplicated chart language")
        if has_personal_area_evidence and not cited_personal_overview:
            overview_reasons.append("overview did not bind a personal contact to its date, technique, and timing qualification")
        if set(overview_named_ids) != set(overview_source_ids):
            overview_reasons.append("overview named a contact without binding that contact to its date, technique, and timing qualification")
        if set(overview_ids) != set(overview_source_ids):
            overview_reasons.append("overview evidence IDs did not match the contacts and dates in its prose")
        if _annual_copy_has_unsupported_house_ruler_claim(
            overview, overview_source_ids, evidence_by_id, natal_chart,
        ):
            overview_reasons.append("overview treated a contacted planet as the ruler of a house it only occupies")
        if len(overview_source_ids) > 1:
            # Section 03 renders at most three periods per life area. One
            # overview contact plus one opportunity and one challenge keeps
            # every narrated period visible alongside the interpretation.
            overview_reasons.append("overview named multiple dated contacts that cannot all be surfaced with the selected periods")
        has_cooperative_area_contact = bool(group_ids["cooperative"])
        has_demanding_area_contact = bool(group_ids["demanding"])
        if (
            cited_personal_overview
            and has_cooperative_area_contact and has_demanding_area_contact
            and len(personal_area_families) < 3
        ):
            overview_reasons.append(
                "overview used a dated contact even though fewer than three distinct contacts are available alongside cooperative and demanding evidence; reserve those contacts for opportunity and challenge"
            )
        elif (
            cited_personal_overview
            and has_cooperative_area_contact and has_demanding_area_contact
            and overview_area_families & reserved_area_families
        ):
            overview_reasons.append(
                "overview reused the strongest cooperative or demanding contact reserved for its dedicated interpretation"
            )
        if not cited_personal_overview and not background_labeled:
            overview_reasons.append("natal-only overview was not labeled as background")
        if overview_evidence and not any(
            _annual_month_explains_chart_relevance(overview, item)
            for item in overview_evidence
            if _annual_evidence_is_personal_contact(item)
        ) and cited_personal_overview:
            overview_reasons.append("overview named a contact without explaining its chart relevance")
        if area == "love" and _annual_fifth_house_partnership_claim_is_unsupported(overview, overview_evidence):
            overview_reasons.append("5th-house-only evidence was described as a 7th-house partnership or agreement")
        if area == "finance" and _annual_finance_income_claim_is_unsupported(overview, overview_evidence):
            overview_reasons.append("8th-house shared-resource evidence was described as personal income or savings evidence")
        if basis_copy:
            overview_reasons.append("overview repeated the natal chart-basis text instead of interpreting the year")
        if overview.casefold() in seen_area_overviews:
            overview_reasons.append("overview exactly repeated an earlier life-area reading")
        if any(_annual_text_similarity(overview, previous) >= 0.80 for previous in seen_area_overviews):
            overview_reasons.append("overview substantially repeated an earlier life-area reading")
        if overview_reasons:
            logger.warning(
                "annual_synthesis_interpretation_rejected kind=life_area identity=%s reasons=%s",
                area, "; ".join(overview_reasons),
            )
            # Retry only customer-facing prose. Evidence IDs and natal facts stay
            # fixed to the calculated area profile, including for natal-only areas.
            retry_evidence_ids = overview_source_ids[:1]
            if not retry_evidence_ids and has_personal_area_evidence:
                retry_evidence_ids = [
                    evidence_id for evidence_id in ordered_area_ids
                    if evidence_id in evidence_by_id
                    and _annual_evidence_is_personal_contact(evidence_by_id[evidence_id])
                ][:1]
            if overview:
                retry_targets.append({
                    "kind": "life_area",
                    "identity": area,
                    "title": str(area_input.get("title") or area.replace("_", " ").title()),
                    "focus": str(area_input.get("focus") or ""),
                    "natal_basis": valid_basis or (fallback.natal_basis if fallback else []),
                    "evidence_ids": retry_evidence_ids,
                    "rejection_reasons": overview_reasons,
                })
            overview = fallback.overview if fallback else ""
        if _annual_copy_has_unsupported_house_ruler_claim(
            overview, ordered_area_ids, evidence_by_id, natal_chart,
        ):
            # Keep the dated contact and its chart symbolism, but do not let a
            # fallback reintroduce a house-ruler claim based only on occupancy.
            safe_evidence = next((
                evidence_by_id[evidence_id]
                for evidence_id in ordered_area_ids
                if evidence_id in evidence_by_id
                and _annual_evidence_is_personal_contact(evidence_by_id[evidence_id])
            ), None)
            overview = _fallback_annual_life_area_overview(area, safe_evidence) if safe_evidence else ""
        overview = _normalize_annual_life_area_copy(
            overview, valid_basis or (fallback.natal_basis if fallback else []),
        )
        seen_area_overviews.add(overview.casefold())
        overview_bound_ids = evidence_ids_bound_to_text(overview, ordered_area_ids)

        overview_families = {
            _annual_contact_family(evidence_by_id[evidence_id])
            for evidence_id in overview_bound_ids
            if evidence_id in evidence_by_id
            and _annual_contact_family(evidence_by_id[evidence_id]) != ("", "", "")
        }
        opportunity_candidate_ids = [
            evidence_id for evidence_id in group_ids["cooperative"]
            if evidence_id not in overview_bound_ids
            and _annual_contact_family(evidence_by_id[evidence_id]) not in overview_families
        ]
        opportunity_ids = requested_ids("opportunity_event_ids", opportunity_candidate_ids)

        opportunity = _normalize_annual_life_area_copy(
            generated.get("opportunities") or "", valid_basis,
        )
        opportunity_named_ids = evidence_ids_named_in_text(opportunity, ordered_area_ids)
        opportunity_all_bound_ids = evidence_ids_bound_to_text(opportunity, ordered_area_ids)
        opportunity_bound_ids = evidence_ids_bound_to_text(opportunity, opportunity_candidate_ids)
        opportunity_sources = [natal_source] + allowed_facts + evidence_sources(opportunity_bound_ids)
        if (
            len(opportunity_bound_ids) != 1
            or not 12 <= len(opportunity.split()) <= 40
            or _annual_copy_has_editorial_artifact(opportunity)
            or set(opportunity_named_ids) != set(opportunity_bound_ids)
            or set(opportunity_all_bound_ids) != set(opportunity_bound_ids)
            or set(opportunity_ids) != set(opportunity_bound_ids)
            or not grounded_text(opportunity, opportunity_sources)
            or _annual_copy_has_unsupported_house_ruler_claim(
                opportunity, opportunity_bound_ids, evidence_by_id, natal_chart,
            )
            or (
                area == "love"
                and _annual_fifth_house_partnership_claim_is_unsupported(
                    opportunity,
                    [evidence_by_id[item] for item in opportunity_bound_ids if item in evidence_by_id],
                )
            )
            or (
                area == "finance"
                and _annual_finance_income_claim_is_unsupported(
                    opportunity,
                    [evidence_by_id[item] for item in opportunity_bound_ids if item in evidence_by_id],
                )
            )
            or opportunity.casefold() in seen_area_opportunities
            or any(_annual_text_similarity(opportunity, previous) >= 0.80 for previous in seen_area_opportunities)
        ):
            opportunity = fallback.opportunities if fallback else ""
            opportunity_bound_ids = evidence_ids_bound_to_text(opportunity, opportunity_candidate_ids)
        if _annual_copy_has_unsupported_house_ruler_claim(
            opportunity, opportunity_bound_ids, evidence_by_id, natal_chart,
        ):
            opportunity = ""
            opportunity_bound_ids = []
        if not opportunity_bound_ids:
            # Sparse evidence gets a practical focus, never a fabricated event.
            area_spec = next((item for item in _ANNUAL_LIFE_AREAS if item["key"] == area), {})
            focus_actions = area_spec.get("actions") or ["choose one practical step for this area"]
            opportunity = f"Focus to cultivate: {str(focus_actions[0])}"
        opportunity = _normalize_annual_life_area_copy(opportunity, valid_basis)
        if opportunity:
            seen_area_opportunities.add(opportunity.casefold())

        challenge = _normalize_annual_life_area_copy(
            generated.get("challenges") or "", valid_basis,
        )
        challenge_candidate_ids = [
            evidence_id for evidence_id in group_ids["demanding"]
            if evidence_id not in overview_bound_ids
            and evidence_id not in opportunity_bound_ids
            and _annual_contact_family(evidence_by_id[evidence_id]) not in overview_families
            and _annual_contact_family(evidence_by_id[evidence_id]) not in {
                _annual_contact_family(evidence_by_id[item])
                for item in opportunity_bound_ids if item in evidence_by_id
            }
        ]
        challenge_ids = requested_ids("challenge_event_ids", challenge_candidate_ids)
        challenge_named_ids = evidence_ids_named_in_text(challenge, ordered_area_ids)
        challenge_all_bound_ids = evidence_ids_bound_to_text(challenge, ordered_area_ids)
        challenge_bound_ids = evidence_ids_bound_to_text(challenge, challenge_candidate_ids)
        challenge_sources = [natal_source] + allowed_facts + evidence_sources(challenge_bound_ids)
        if (
            len(challenge_bound_ids) != 1
            or not 12 <= len(challenge.split()) <= 40
            or _annual_copy_has_editorial_artifact(challenge)
            or set(challenge_named_ids) != set(challenge_bound_ids)
            or set(challenge_all_bound_ids) != set(challenge_bound_ids)
            or set(challenge_ids) != set(challenge_bound_ids)
            or not grounded_text(challenge, challenge_sources)
            or _annual_copy_has_unsupported_house_ruler_claim(
                challenge, challenge_bound_ids, evidence_by_id, natal_chart,
            )
            or (
                area == "love"
                and _annual_fifth_house_partnership_claim_is_unsupported(
                    challenge,
                    [evidence_by_id[item] for item in challenge_bound_ids if item in evidence_by_id],
                )
            )
            or (
                area == "finance"
                and _annual_finance_income_claim_is_unsupported(
                    challenge,
                    [evidence_by_id[item] for item in challenge_bound_ids if item in evidence_by_id],
                )
            )
            or challenge.casefold() in seen_area_challenges
            or any(_annual_text_similarity(challenge, previous) >= 0.80 for previous in seen_area_challenges)
        ):
            challenge = fallback.challenges if fallback else ""
            challenge_bound_ids = evidence_ids_bound_to_text(challenge, challenge_candidate_ids)
        if _annual_copy_has_unsupported_house_ruler_claim(
            challenge, challenge_bound_ids, evidence_by_id, natal_chart,
        ):
            challenge = ""
            challenge_bound_ids = []
        if not challenge_bound_ids:
            challenge = ""
        challenge = _normalize_annual_life_area_copy(challenge, valid_basis)
        overview_text_families = _annual_contact_families_named_in_text(
            overview, ordered_area_ids, evidence_by_id,
        )
        opportunity_text_families = _annual_contact_families_named_in_text(
            opportunity, ordered_area_ids, evidence_by_id,
        )
        challenge_text_families = _annual_contact_families_named_in_text(
            challenge, ordered_area_ids, evidence_by_id,
        )
        if challenge_text_families & (overview_text_families | opportunity_text_families):
            # A final customer-copy guard complements ID validation: two
            # differently serialized event records can still describe the
            # same visible transit/aspect/natal target. Do not repeat that
            # contact as a second forecast point; sparse evidence is better
            # represented by no challenge paragraph than by duplicated prose.
            logger.warning(
                "annual_synthesis_contact_reuse_suppressed area=%s field=challenge",
                area,
            )
            challenge = ""
            challenge_bound_ids = []
        if challenge:
            seen_area_challenges.add(challenge.casefold())

        # An area may use two different contacts with the same natal ruler or
        # occupied house. Keep the chart explanation once, then let the second
        # paragraph explain its own contact and practical implication.
        if challenge and opportunity:
            concise_challenge = _remove_repeated_narrative_sentences(
                challenge, [overview, opportunity],
            )
            concise_challenge_ids = evidence_ids_named_in_text(
                concise_challenge, challenge_candidate_ids,
            )
            if (
                12 <= len(concise_challenge.split()) <= 40
                and set(concise_challenge_ids) == set(challenge_bound_ids)
            ):
                challenge = concise_challenge

        # Periods shown beside the narrative are derived only from contacts
        # that the accepted overview, opportunity, or challenge actually names
        # with its matching date, timing qualification, and technique.
        displayed_ids = []
        for evidence_id in [*overview_bound_ids, *opportunity_bound_ids, *challenge_bound_ids]:
            if evidence_id in ordered_area_ids and evidence_id not in displayed_ids:
                displayed_ids.append(evidence_id)
        # key_event_ids may rank periods, but it cannot introduce a period that
        # the reader-facing prose does not explain.
        displayed_ids.sort(key=lambda evidence_id: (
            evidence_id not in requested_key_ids,
            evidence_by_id[evidence_id].date,
            evidence_by_id[evidence_id].contact.casefold(),
        ))
        key_periods = sorted(
            [evidence_by_id[evidence_id] for evidence_id in displayed_ids[:3]],
            key=lambda value: (value.date, value.contact.casefold()),
        )
        # Keep technique prefixes local to the Section 03 period cards. The
        # same evidence object also feeds Sections 01 and 02, whose contact
        # identity and ranking must remain based on the unprefixed label.
        key_periods = [
            item.model_copy(update={"contact": _annual_evidence_contact_label(item)})
            for item in key_periods
        ]

        annual_life_forecasts.append(AnnualLifeAreaForecast(
            area=area,
            title=str(area_input.get("title") or area.replace("_", " ").title()),
            natal_basis=valid_basis or (fallback.natal_basis if fallback else []),
            overview=overview,
            opportunities=opportunity,
            challenges=challenge,
            practical_actions=actions,
            key_periods=key_periods,
        ))

    house_interpretations = []
    llm_house_interpretations = []
    generated_houses = {
        int(item.get("house")): item
        for item in value.get("house_interpretations", [])
        if isinstance(item, dict) and str(item.get("house", "")).isdigit()
    } if isinstance(value.get("house_interpretations"), list) else {}
    natal_positions = {
        str(item.get("name") or "").casefold(): item
        for item in natal_chart.get("positions") or []
        if isinstance(item, dict) and item.get("name")
    }
    for house in natal_chart.get("houses") or []:
        number = int(house.get("number") or 0)
        generated = generated_houses.get(number) or {}
        house_source = [
            f"house {number} {house.get('theme')} cusp {house.get('cusp_sign')} "
            f"ruler {house.get('ruler')} in {house.get('ruler_placement')}"
        ]
        for planet_name in house.get("planets") or []:
            position = natal_positions.get(str(planet_name).casefold()) or {}
            house_source.append(
                f"{planet_name} in {position.get('sign')} house {number}"
            )
        ruler_position = natal_positions.get(str(house.get("ruler") or "").casefold())
        if ruler_position:
            house_source.append(
                f"{ruler_position.get('name')} in {ruler_position.get('sign')} house {ruler_position.get('house')}"
            )
        if number == 10 and known_time:
            house_source.extend(
                f"{angle.get('name')} in {angle.get('sign')}"
                for angle in (natal_chart.get("angles") or {}).values()
                if isinstance(angle, dict) and str(angle.get("name") or "").casefold() in {"mc", "midheaven"}
            )
        profile = natal_chart.get("natal_interpretation_profile") or {}
        profile_house = next(
            (
                item for item in profile.get("houses") or []
                if isinstance(item, dict) and str(item.get("number") or "") == str(number)
            ),
            {},
        )
        for activation in profile_house.get("selected_contacts") or []:
            if not isinstance(activation, dict):
                continue
            house_source.append(" ".join(
                str(activation.get(key) or "")
                for key in ("date", "contact", "basis", "relationship")
                if activation.get(key) not in (None, "")
            ))
        text = re.sub(r"\s+", " ", str(generated.get("interpretation") or "")).strip()[:180]
        if (
            text and (
                not 8 <= len(text.split()) <= 34
                or not grounded_text(text, house_source)
                or (
                    profile_house.get("active_2027")
                    and profile_house.get("selected_contacts")
                    and not _house_interpretation_names_basis(text, profile_house, number)
                )
            )
        ):
            text = ""
        if text:
            llm_house_interpretations.append({"house": number, "interpretation": text})
        if not text:
            fallback = next(
                (item["interpretation"] for item in _fallback_house_interpretations(natal_chart)
                 if item["house"] == number),
                "",
            )
            text = fallback
        house_interpretations.append({"house": number, "interpretation": text})

    def valid_profile_reading(text: Any, sources: List[str], key: str, limit: int) -> str:
        clean = re.sub(r"\s+", " ", str(text or "")).strip()
        words = clean.split()
        if (
            not clean
            or len(words) > limit
            or re.search(rf"(?<![\w]){re.escape(key)}(?![\w])", clean, re.IGNORECASE)
            or contains_internal_id(clean)
            or contains_internal_generator_language(clean)
            or _annual_copy_has_editorial_artifact(clean)
            or unsupported_astrology_facts(clean, sources)
        ):
            return ""
        return clean

    raw_section_02 = value.get("section_02_readings")
    raw_section_02 = raw_section_02 if isinstance(raw_section_02, dict) else {}
    profile = natal_chart.get("natal_interpretation_profile") or {}
    profile_readings: Dict[str, List[Dict[str, Any]]] = {
        "signatures": [], "aspects": [], "top_transits": [],
        "houses": llm_house_interpretations,
    }

    def generated_by_key(name: str) -> Dict[str, Dict[str, Any]]:
        rows = raw_section_02.get(name)
        if not isinstance(rows, list):
            return {}
        result = {}
        for row in rows:
            if isinstance(row, dict) and str(row.get("key") or "").strip():
                result.setdefault(str(row["key"]).strip(), row)
        return result

    generated_signatures = generated_by_key("signatures")
    section02_signatures = _section02_profile_rows(profile, "section02_signatures", "signatures")
    for index, item in enumerate(section02_signatures):
        key = f"S{index + 1:02d}"
        generated = generated_signatures.get(key) or {}
        sources = [
            str(item.get("natal_pattern") or ""),
            str(item.get("why_it_matters_in_2027") or ""),
        ]
        natal_reading = valid_profile_reading(
            generated.get("natal_pattern"), sources, key, 22,
        )
        if natal_reading:
            # The general fact validator can accept a planet mentioned in a
            # different Section 02 target. Bind this paragraph to its own
            # natal signature so a conjunction cannot acquire another
            # signature's quincunx prose.
            planet_names = (
                "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter",
                "Saturn", "Uranus", "Neptune", "Pluto", "Chiron",
            )
            source_pattern = str(item.get("natal_pattern") or "")
            mentioned = {
                name for name in planet_names
                if re.search(rf"\b{re.escape(name)}\b", natal_reading, re.IGNORECASE)
            }
            supported = {
                name for name in planet_names
                if re.search(rf"\b{re.escape(name)}\b", source_pattern, re.IGNORECASE)
            }
            if mentioned - supported:
                natal_reading = ""
            if str(item.get("key") or "") == "natal_relationship":
                title = str(item.get("title") or "").casefold()
                aspect_words = {
                    "conjunction": r"\bconjunct(?:ion)?\b",
                    "quincunx": r"\bquincunx\b",
                    "square": r"\bsquare\b",
                    "trine": r"\btrine\b",
                    "sextile": r"\bsextile\b",
                    "opposition": r"\boppos(?:ition|es?)\b",
                }
                if any(
                    aspect not in title and re.search(pattern, natal_reading, re.IGNORECASE)
                    for aspect, pattern in aspect_words.items()
                ):
                    natal_reading = ""
        if natal_reading and re.search(r"\b(?:20\d{2}|transit(?:ing)?|forecast-year|this year)\b", natal_reading, re.IGNORECASE):
            natal_reading = ""
        year_reading = valid_profile_reading(generated.get("2027_context"), sources, key, 22)
        dated_source = str(item.get("why_it_matters_in_2027") or "")
        expected_date = re.search(r"\b\d{1,2}\s+[A-Z][a-z]{2}\s+20\d{2}\b", dated_source)
        if year_reading and expected_date and expected_date.group(0).casefold() not in year_reading.casefold():
            year_reading = ""
        if natal_reading or year_reading:
            profile_readings["signatures"].append({
                "key": str(item.get("key") or ""),
                "signature_index": index,
                "natal_pattern": natal_reading,
                "why_it_matters_in_2027": year_reading,
            })

    generated_aspects = generated_by_key("aspects")
    for index, item in enumerate(profile.get("significant_aspects") or []):
        key = f"A{index + 1:02d}"
        generated = generated_aspects.get(key) or {}
        sources = [
            str(item.get("title") or ""),
            str(item.get("interpretation") or ""),
            str(item.get("2027_relevance") or ""),
        ]
        reading = valid_profile_reading(generated.get("reading"), sources, key, 48)
        if reading:
            profile_readings["aspects"].append({
                "title": str(item.get("title") or ""), "interpretation": reading,
            })

    generated_transits = generated_by_key("top_transits")
    section02_top_transits = _section02_profile_rows(profile, "section02_top_transits", "top_transits")
    for index, item in enumerate(section02_top_transits):
        key = f"T{index + 1:02d}"
        generated = generated_transits.get(key) or {}
        sources = [
            str(item.get("date") or ""),
            str(item.get("display_date") or ""),
            str(item.get("date_qualification") or ""),
            ", ".join(str(value) for value in item.get("exact_pass_dates") or []),
            str(item.get("contact") or ""),
            str(item.get("reading") or ""),
        ]
        reading = valid_profile_reading(generated.get("reading"), sources, key, 28)
        if reading:
            exact_claim = re.search(
                r"\b(?:verified\s+)?exact\s+(?:contact|pass|hit|date)\b",
                reading,
                re.IGNORECASE,
            )
            if item.get("timing_quality") != "verified_exact" and exact_claim:
                reading = ""
            elif item.get("timing_quality") == "verified_exact" and re.search(
                r"\bsampled\s+(?:within\s+orb|observation)\b", reading, re.IGNORECASE,
            ):
                reading = ""
        if item.get("natal_point_type") == "midpoint" and reading:
            midpoint_pair = str(item.get("midpoint_of") or "").casefold()
            if "midpoint" not in reading.casefold() or (
                midpoint_pair and not all(
                    token.strip() and token.strip().casefold() in reading.casefold()
                    for token in midpoint_pair.split("/")
                )
            ):
                reading = ""
            elif item.get("midpoint_axis") and "midpoint axis" not in reading.casefold():
                reading = ""
            elif midpoint_pair and re.search(
                rf"\b(?:conjunct(?:s)?|conjunction to|square(?:s)?|opposes?|opposition to|trines?|sextiles?|contacts?)\s+(?:your\s+)?natal\s+(?:{'|'.join(re.escape(part.strip()) for part in midpoint_pair.split('/') if part.strip())})\b",
                reading,
                re.IGNORECASE,
            ):
                reading = ""
        if reading:
            profile_readings["top_transits"].append({
                "date": str(item.get("date") or ""),
                "contact": str(item.get("contact") or ""),
                "reading": reading,
            })

    overview = _annual_naturalize_customer_dates(
        re.sub(r"\s+", " ", str(value.get("overview") or "")).strip()
    )
    if (
        not 35 <= len(overview.split()) <= 48
        or not grounded_text(overview, all_evidence_sources)
        or not _annual_overview_names_selected_areas(overview, theme_candidates)
    ):
        overview = ""
    if not overview and themes:
        names = [str(name or "life area").strip().casefold() for name in theme_area_titles]
        if len(names) == 1:
            count_label = "one distinct theme"
            theme_list = names[0]
        elif len(names) == 2:
            count_label = "two distinct themes"
            theme_list = f"{names[0]} and {names[1]}"
        else:
            count_label = f"{len(names)} distinct themes"
            theme_list = f"{', '.join(names[:-1])}, and {names[-1]}"
        overview = (
            f"This year's overview draws on {count_label}: {theme_list}. "
            "Each theme connects a natal pattern with selected dates. Use those periods to review practical choices; they do not promise outcomes."
        )
    elif not overview:
        overview = (
            "The available natal and dated-contact evidence did not support a distinct annual theme set. "
            "The report therefore keeps its summary to the calculated contacts that can be tied to your chart."
        )
    birth_reading = value.get("birth_chart_reading")
    birth_reading = birth_reading if isinstance(birth_reading, dict) else {}
    allowed_natal_basis = set()
    for position in natal_chart.get("positions") or []:
        if not isinstance(position, dict):
            continue
        if natal_chart.get("time_known") is False and str(position.get("name") or "").casefold() == "moon":
            continue
        house = f", house {position['house']}" if position.get("house") is not None else ""
        allowed_natal_basis.add(
            f"{position.get('name')} in {position.get('sign')} {position.get('degree')} degrees{house}"
        )
    if natal_chart.get("time_known") is not False:
        for angle in (natal_chart.get("angles") or {}).values():
            if isinstance(angle, dict):
                allowed_natal_basis.add(
                    f"{angle.get('name')} in {angle.get('sign')} {angle.get('degree')} degrees"
                )
        for house in natal_chart.get("houses") or []:
            if isinstance(house, dict):
                allowed_natal_basis.add(
                    f"House {house.get('number')}: {house.get('theme')}; cusp {house.get('cusp_sign')}; "
                    f"ruler {house.get('ruler')} in {house.get('ruler_placement')}; "
                    f"planets {', '.join(house.get('planets') or []) or 'none'}"
                )
    requested_basis = birth_reading.get("natal_basis")
    valid_birth_basis = []
    if isinstance(requested_basis, list):
        normalized_allowed = {" ".join(item.split()).casefold(): item for item in allowed_natal_basis}
        for item in requested_basis:
            normalized = " ".join(str(item).split()).casefold()
            if normalized in normalized_allowed:
                valid_birth_basis.append(normalized_allowed[normalized])
            if len(valid_birth_basis) >= 2:
                break
    birth_evidence_ids = [
        item for item in birth_reading.get("evidence_ids", [])
        if isinstance(item, str) and item in evidence_by_id
    ] if isinstance(birth_reading.get("evidence_ids"), list) else []
    birth_text = re.sub(r"\s+", " ", str(birth_reading.get("text") or "")).strip()
    if (
        not valid_birth_basis
        or (evidence_by_id and not birth_evidence_ids)
        or not 20 <= len(birth_text.split()) <= 80
        or not grounded_text(birth_text, [natal_source] + evidence_sources(birth_evidence_ids))
    ):
        birth_text = ""

    planner_overview = re.sub(r"\s+", " ", str(value.get("planner_overview") or "")).strip()
    if not grounded_text(planner_overview, all_evidence_sources):
        planner_overview = ""
    raw_planner_recommendations = value.get("planner_recommendations")
    planner_recommendations: List[AnnualPlannerRecommendation] = []
    seen_planner_actions = set()
    if isinstance(raw_planner_recommendations, list):
        for item in raw_planner_recommendations:
            if not isinstance(item, dict):
                continue
            title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:70]
            action = re.sub(r"\s+", " ", str(item.get("action") or "")).strip()
            basis_ids = item.get("evidence_ids")
            valid_ids = (
                [entry for entry in basis_ids if isinstance(entry, str) and entry in evidence_by_id]
                if isinstance(basis_ids, list) else []
            )
            action_key = re.sub(r"\W+", " ", action).strip().casefold()
            if (
                title and 8 <= len(action.split()) <= 35
                and (valid_ids or not evidence_by_id)
                and action_key not in seen_planner_actions
                and grounded_text(title, [natal_source] + evidence_sources(valid_ids))
                and grounded_text(action, [natal_source] + evidence_sources(valid_ids))
            ):
                seen_planner_actions.add(action_key)
                planner_recommendations.append(
                    AnnualPlannerRecommendation(title=title, action=action)
                )
            if len(planner_recommendations) >= 5:
                break
    if len(planner_recommendations) != 5:
        planner_recommendations = []
    if not 15 <= len(planner_overview.split()) <= 65:
        planner_overview = ""

    _deduplicate_annual_life_area_prose(annual_life_forecasts)
    # Validate after deduplication: editorial cleanup must not remove the only
    # sentence that binds a Section 03 outlook to its selected dated contact.
    annual_life_forecasts = _ensure_annual_life_overviews_are_evidence_bound(
        annual_life_forecasts,
    )

    return {
        "commentary": overview or fallback_commentary,
        "defining_themes": themes[:3],
        "opportunities": opportunities,
        "challenges": challenges,
        "significant_months": significant_months,
        "house_interpretations": house_interpretations,
        "natal_profile_readings": profile_readings,
        "annual_life_forecasts": annual_life_forecasts,
        "birth_chart_reading": birth_text,
        "birth_chart_basis": valid_birth_basis,
        "planner_overview": planner_overview,
        "planner_recommendations": planner_recommendations,
        "_retry_targets": retry_targets,
    }


def _decode_json_object(response: str) -> Dict[str, Any]:
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(response or "").strip(), flags=re.IGNORECASE)
    try:
        start = raw.find("{")
        value, _ = json.JSONDecoder().raw_decode(raw[start:])
        return value if isinstance(value, dict) else {}
    except (ValueError, json.JSONDecodeError, IndexError):
        return {}


def _build_annual_retry_prompt(
    retry_targets: List[Dict[str, Any]],
    evidence_by_id: Dict[str, AnnualEvidence],
) -> str:
    """Ask the LLM to rewrite only rejected Section 01 items from fixed inputs."""
    rows = []
    for target in retry_targets:
        evidence_rows = []
        for evidence_id in target.get("evidence_ids") or []:
            evidence = evidence_by_id.get(evidence_id)
            if not evidence:
                continue
            record = evidence.interpretation_record or {}
            evidence_rows.append({
                "id": evidence_id,
                "date": evidence.date,
                "contact": evidence.contact,
                "aspect": evidence.aspect,
                "natal_context": record.get("natal_context") or "",
                "interpretation": evidence.calculated_context,
                "event_type": record.get("event_type") or "",
            })
        rows.append({
            "kind": target.get("kind"),
            "identity": target.get("identity"),
            "title": target.get("title"),
            "focus": target.get("focus"),
            "natal_basis": target.get("natal_basis"),
            "area_bridges": target.get("area_bridges") or [],
            "evidence": evidence_rows,
            "rejection_reasons": target.get("rejection_reasons") or [],
        })
    return f"""Rewrite only the rejected annual interpretations below. Return valid JSON only:
{{"items":[{{"kind":"theme|month|life_area","identity":"unchanged key","title":"theme or life-area title when applicable","natal_basis":"supplied basis when kind=theme or life_area","explanation":"reader-facing prose","evidence_ids":["supplied ID"]}}]}}

Rules:
- Return exactly one item per supplied target, in the same order, with kind and identity unchanged.
- These are targeted retries. Correct only the listed rejection reason; do not rewrite other report sections.
- Use only the supplied calculated contacts, dates, and natal context. Do not invent placements, houses, aspects, or outcomes.
- For themes, preserve the supplied natal_basis exactly. Write 34-55 words in two natural sentences: state the natal pattern, name the natural-language date and contact for each cited item, explain what they add in 2027, and give one practical consideration.
- When area_bridges are supplied for a theme, explain the relevant house or rulership link in natural language so the reader can see why the contact applies to that life area. If the same contact supports another theme, state this theme's distinct bridge and meaning rather than reusing the other theme's interpretation.
- For month summaries, write 18-32 words: name the supplied transit contact, relate it to the supplied natal placement, explain why it matters for the listed focus, and give one practical consideration.
- For life_area items, write 30-55 words that add a forecast-year interpretation beyond the natal_basis. When evidence is supplied, name its exact date and contact, explain the connection to the listed life area, and give one practical consideration. With no event evidence, describe only a lasting natal background reflection and explicitly say it is not a dated activation or prediction.
- A contextual eclipse without a qualifying natal point must be described only as broad calendar context, explicitly saying it is not a personal natal activation.
- Do not include internal IDs in prose. Copy evidence IDs only into evidence_ids.
- Keep interpretations symbolic and non-deterministic. Avoid repeated wording across the supplied targets.

REJECTED TARGETS:
{json.dumps(rows, ensure_ascii=False, separators=(',', ':'))}"""


def _merge_annual_retry_response(
    original_response: str,
    retry_response: str,
    retry_targets: List[Dict[str, Any]],
) -> str:
    """Merge rewritten prose while retaining the original calculated evidence IDs."""
    original = _decode_json_object(original_response)
    retry = _decode_json_object(retry_response)
    returned = {
        (str(item.get("kind") or ""), str(item.get("identity") or "")): item
        for item in retry.get("items") or []
        if isinstance(item, dict)
    }
    themes = [item for item in original.get("defining_themes") or [] if isinstance(item, dict)]
    months = [item for item in original.get("significant_months") or [] if isinstance(item, dict)]
    life_areas = [item for item in original.get("annual_life_forecasts") or [] if isinstance(item, dict)]
    for target in retry_targets:
        kind = str(target.get("kind") or "")
        identity = str(target.get("identity") or "")
        generated = returned.get((kind, identity))
        if not generated:
            continue
        explanation = re.sub(r"\s+", " ", str(generated.get("explanation") or "")).strip()
        if not explanation:
            continue
        if kind == "month" and not _annual_month_text_is_complete(explanation):
            # Never let a malformed deterministic fallback reach the PDF.
            continue
        fixed_ids = [str(value) for value in target.get("evidence_ids") or []]
        if kind == "theme":
            replacement = {
                "theme_key": identity,
                "title": generated.get("title") or target.get("title"),
                "natal_basis": target.get("natal_basis") or "",
                "explanation": explanation,
                "evidence_ids": fixed_ids,
            }
            replaced = False
            for index, item in enumerate(themes):
                if str(item.get("theme_key") or "") == identity:
                    themes[index] = replacement
                    replaced = True
                    break
            if not replaced:
                themes.append(replacement)
        elif kind == "month":
            replacement = {
                "month": identity,
                "explanation": explanation,
                "evidence_ids": fixed_ids,
            }
            replaced = False
            for index, item in enumerate(months):
                if str(item.get("month") or "") == identity:
                    months[index] = replacement
                    replaced = True
                    break
            if not replaced:
                months.append(replacement)
        elif kind == "life_area":
            replacement = None
            for item in life_areas:
                if str(item.get("area") or "") == identity:
                    replacement = {
                        **item,
                        "natal_basis": target.get("natal_basis") or item.get("natal_basis") or [],
                        "overview": explanation,
                        "overview_event_ids": fixed_ids,
                    }
                    break
            if replacement is None:
                replacement = {
                    "area": identity,
                    "natal_basis": target.get("natal_basis") or [],
                    "overview": explanation,
                    "overview_event_ids": fixed_ids,
                }
            for index, item in enumerate(life_areas):
                if str(item.get("area") or "") == identity:
                    life_areas[index] = replacement
                    break
            else:
                life_areas.append(replacement)
    original["defining_themes"] = themes
    original["significant_months"] = months
    original["annual_life_forecasts"] = life_areas
    return json.dumps(original, ensure_ascii=False)


def _apply_natal_profile_llm_readings(
    natal_chart: Dict[str, Any], readings: Dict[str, Any] | None,
) -> None:
    """Attach validated LLM prose to calculated Section 02 records by stable identity."""
    profile = natal_chart.get("natal_interpretation_profile")
    if not isinstance(profile, dict) or not isinstance(readings, dict):
        return
    signature_profile_key = "section02_signatures" if isinstance(profile.get("section02_signatures"), list) else "signatures"
    transit_profile_key = "section02_top_transits" if isinstance(profile.get("section02_top_transits"), list) else "top_transits"
    # Several distinct aspects legitimately have key="natal_relationship".
    # Match generated S01/S02/S03 prose by its validated target index, never
    # by that non-unique category key.
    signature_targets = profile.get(signature_profile_key) or []
    for item in readings.get("signatures") or []:
        if not isinstance(item, dict):
            continue
        index = item.get("signature_index")
        if not isinstance(index, int) or not 0 <= index < len(signature_targets):
            continue
        target = signature_targets[index]
        if str(item.get("key") or "") != str(target.get("key") or ""):
            continue
        for field in ("natal_pattern", "why_it_matters_in_2027"):
            value = str(item.get(field) or "").strip()
            if value:
                target[f"llm_{field}"] = value
    for profile_key, reading_key, identity_key, fields in (
        ("significant_aspects", "aspects", "title", ("interpretation",)),
    ):
        allowed = {
            str(item.get(identity_key) or ""): item
            for item in profile.get(profile_key) or []
            if isinstance(item, dict) and item.get(identity_key)
        }
        for item in readings.get(reading_key) or []:
            if not isinstance(item, dict):
                continue
            target = allowed.get(str(item.get(identity_key) or ""))
            if target is None:
                continue
            for field in fields:
                value = str(item.get(field) or "").strip()
                if value:
                    target[f"llm_{field}"] = value
    transit_targets = {
        (str(item.get("date") or ""), str(item.get("contact") or "")): item
        for item in profile.get(transit_profile_key) or []
        if isinstance(item, dict)
    }
    for item in readings.get("top_transits") or []:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("date") or ""), str(item.get("contact") or ""))
        target = transit_targets.get(key)
        reading = str(item.get("reading") or "").strip()
        if target is not None and reading:
            target["llm_reading"] = reading
    houses = {
        int(item.get("number")): item
        for item in profile.get("houses") or []
        if isinstance(item, dict) and str(item.get("number") or "").isdigit()
    }
    for item in readings.get("houses") or []:
        if not isinstance(item, dict) or not str(item.get("house") or "").isdigit():
            continue
        target = houses.get(int(item["house"]))
        interpretation = str(item.get("interpretation") or "").strip()
        if target is not None and interpretation:
            target["llm_interpretation"] = interpretation


def build_month_overview_prompt(month_key: str, month_events: List[EventSummary], themes: Set[str]) -> str:
    top_events = [
        "- " + "; ".join(part for part in (
            f"{ev.transit_body} {ev.aspect} natal {ev.natal_body}".strip(),
            ev.natal_context,
            f"chart interpretation: {_shared_interpretation_text(ev)[:180]}" if _shared_interpretation_text(ev) else "",
            f"contact strength: {abs(ev.score):.2f}",
        ) if part)
        for ev in sorted(
            month_events,
            key=lambda item: -abs(item.ranking_score if item.ranking_score is not None else item.score),
        )[:5]
    ]

    # Extract year from month_key (format: "YYYY-MM")
    year = month_key.split('-')[0] if '-' in month_key else "this year"
    month_num = month_key.split('-')[1] if '-' in month_key else ""
    is_december = month_num == "12"

    # Year guidance: Always reference the target year, special wording for December
    if is_december:
        year_guidance = f"\n- This is December {year} - the final month of {year}. Naturally reference closing out {year} and looking ahead to next year"
    else:
        year_guidance = f"\n- This is {month_key}. Always reference {year} as the current year (NEVER mention {int(year)-1} or other years)"

    return f"""Write a concise monthly overview for {month_key}. This opens the reusable monthly forecast template.

KEY THEMES: {', '.join(sorted(themes))}

TOP 5 TRANSITS:
{chr(10).join(top_events)}

INSTRUCTIONS:
- Summarize the month's two or three main themes in 70-100 words
- Explain how the supplied contacts shape the overview without listing dates; exact dates appear in the contact cards
- Make the interpretation chart-specific: name the supplied natal planet or point, its house when supplied, and the concrete bridge from that placement to the monthly theme
- Explain what changes or becomes more salient this month; do not restate the natal placement as if it were itself a forecast
- When contacts concern different natal points or life areas, explain their distinct roles instead of saying they merely make both themes relevant
- Treat intensity as contact strength, not as a positive/negative score
- Preserve the supplied shared chart reading; do not reassign its primary or secondary focus
- Avoid generic constructions such as "makes both themes relevant at once," "contacts touch two areas separately," or advice that could fit any month
- Use only supplied chart and transit facts; do not invent events or outcomes
- Any prompt reference IDs are internal join keys and must not appear in reader-facing prose
- Reference relevant themes: {', '.join(sorted(themes))}{year_guidance}
- Use plain prose without headings or markdown
- End with one practical planning emphasis"""


def build_section_prompt(month_key: str, theme: str, events_for_theme: List[EventSummary]) -> str:
    if not events_for_theme:
        return f"""Write a brief {theme} section for {month_key}.

INSTRUCTIONS:
- State plainly that no distinct calculated transit was assigned to this area this month
- Do not invent an astrological influence or imply that no event means a guaranteed quiet period
- Give one grounded baseline check the reader can make using current facts
- Keep to 25-40 words; avoid generic encouragement"""

    event_details = [
        "- " + "; ".join(part for part in (
            f"{ev.date.isoformat()}: {ev.transit_body} {ev.aspect} natal {ev.natal_body}".strip(),
            ev.natal_context,
            f"chart interpretation: {_shared_interpretation_text(ev)[:180]}" if _shared_interpretation_text(ev) else "",
            f"contact strength: {abs(ev.score):.2f}",
        ) if part)
        for ev in sorted(
            events_for_theme,
            key=lambda item: -abs(item.ranking_score if item.ranking_score is not None else item.score),
        )[:4]
    ]

    theme_guidance = {
        "career and finance": "Professional growth, work achievements, public reputation, income, financial decisions, resources, and money matters",
        "love and romance": "Dating, attraction, romantic partnerships, intimacy, commitment. Address both singles (meeting someone) and couples (deepening bonds)",
        "home and family": "Home life, family dynamics, living situation, roots, parents, property, domestic matters, and community connections",
        "health and routines": "Physical health, wellness, daily routines, work habits, service, diet, exercise, and vitality",
        "growth and learning": "Education, travel, creativity, communication, personal development, communities, networks, and longer-term aims",
        "inner work and innovation": "Spirituality, inner work, subconscious patterns, meditation, intuition, and innovative breakthroughs or unexpected changes"
    }

    return f"""Write guidance for {theme} in {month_key}.

THEME FOCUS: {theme_guidance.get(theme, "Focus on this life area")}

RELEVANT TRANSITS:
{chr(10).join(event_details)}

INSTRUCTIONS:
- Give a concise interpretation of how the supplied contact(s) relate to this life area
- Anchor each event-based section in at least one supplied contact and its natal placement when available
- Explain the specific chart bridge: the natal point's house or rulership and how the contact engages it; do not infer a life-area link from the topic label alone
- If a contact is only indirect evidence for this area, state the bridge plainly and keep the claim proportionate
- Distinguish the chart's symbolic link from a prediction; do not claim an outcome
- Make the practical suggestion specific to this life area and different from the other monthly areas
- Do not repeat exact dates; the date cards above already show them
- Include one specific, practical suggestion grounded in the supplied contacts
- Do not treat contact intensity as positive or negative; describe aspect geometry accurately
- Preserve the supplied shared chart reading; do not reassign its primary or secondary focus
- Any prompt reference IDs are internal join keys and must not appear in reader-facing prose
- Keep total length to 40-65 words
- Be practical and empowering"""


def build_eclipse_guide_prompt(eclipse_events: List[EclipseSummary]) -> str:
    """Generate comprehensive eclipse guidance with markdown formatting."""
    if not eclipse_events:
        # Fallback if no eclipses detected
        return (
            "Create a guide to eclipses and lunations for the year. "
            "Explain how eclipses accelerate endings and beginnings, and how lunations (New/Full Moons) "
            "mark monthly cycles of intention-setting and release. "
            "Include: ### Full Moons (culmination/release), ### New Moons (fresh starts), "
            "### Eclipses (3-6x more potent). Add practical rituals for each. 200-300 words."
        )

    # Format eclipse dates for the prompt
    eclipse_dates = ", ".join([f"{e.date.strftime('%B %d')}" for e in eclipse_events[:6]])

    return (
        f"Write a comprehensive guide to eclipses and lunations for this year. "
        f"Key eclipse dates include: {eclipse_dates}. "
        "Structure your response with markdown:\n\n"
        "### Full Moons: Culmination and Release\n"
        "Explain how Full Moons illuminate what's been building. Add 3-4 practical rituals.\n\n"
        "### New Moons: Fresh Starts\n"
        "Explain how New Moons are ideal for intention-setting. Add 3-4 practical rituals.\n\n"
        "### Eclipses: Accelerated Change\n"
        "Explain how eclipses are 3-6x more potent than regular lunations. Add specific guidance.\n\n"
        "Use **bold** for key dates and concepts. Keep tone empowering, not fatalistic. 250-350 words total."
    )


def build_rituals_prompt(month_key: str, key_themes: Set[str], hot_days: List[EventSummary], caution_days: List[EventSummary]) -> str:
    return (
        f"Suggest simple, practical rituals and journal prompts for {month_key}."
        f" Themes: {sorted(key_themes)}. Strongest contacts: "
        f"{[e.date.isoformat() for e in hot_days[:3]]}. Demanding contacts: "
        f"{[e.date.isoformat() for e in caution_days[:3]]}. "
        "Keep the suggestions optional, grounded, and non-predictive."
    )


def build_eclipse_rephrase_prompt(eclipse: EclipseSummary) -> str:
    """Rephrase our calculated eclipse guidance for better readability.

    IMPORTANT: The LLM does NOT generate astrological content.
    It only REPHRASES our calculated guidance (from the engine) to make it more user-friendly.
    """
    date_str = eclipse.date.strftime("%B %d, %Y")
    kind = eclipse.kind.replace("_", " ").title()

    # Build context string
    context_parts = []
    if eclipse.sign:
        context_parts.append(f"in {eclipse.sign}")
    if eclipse.house:
        house_name = eclipse.house.replace("_", " ").title()
        context_parts.append(f"(affects {house_name})")

    context = " ".join(context_parts) if context_parts else ""

    # Our calculated guidance from the engine (TRUTH)
    original_guidance = eclipse.guidance

    return f"""Rephrase the following astrological interpretation to make it more readable and actionable for users.

EVENT: {kind} on {date_str} {context}
ORIGINAL INTERPRETATION (from astrological calculation):
"{original_guidance}"

YOUR TASK:
- Rephrase the above interpretation in 50-80 words
- Keep ALL astrological facts from the original (planets, aspects, houses, dates)
- Make it warm, personal, and actionable (use "you", add 1-2 action suggestions)
- Use plain text only (NO markdown: no **, no ###, no formatting)
- DO NOT add new astrological interpretations - only rephrase what's given

EXAMPLE:
Original: "Solar Eclipse conjunction Midheaven. Career reset. Structure change possible."
Rephrased: "This Solar Eclipse activates your career sector, bringing a powerful reset to your professional path. Old job structures may shift, making room for new opportunities. Use this energy to clarify your long-term goals and take one concrete step toward your true calling."

Now rephrase the above interpretation:"""


def build_planner_actions_prompt(month_key: str, high_score_days: List[EventSummary], caution_days: List[EventSummary]) -> str:
    """Generate exactly three concise, date-grounded planner actions."""
    high_dates = [f"{e.date.strftime('%B %d')} ({e.transit_body} {e.aspect or 'contact'})" for e in high_score_days[:4]]
    caution_dates = [f"{e.date.strftime('%B %d')} ({e.transit_body} {e.aspect or 'contact'})" for e in caution_days[:3]]

    return f"""Generate exactly 3 specific action items for {month_key} calendar planning.

STRONGEST CONTACTS BY CALCULATED INTENSITY (not a positive/negative score): {', '.join(high_dates) if high_dates else 'None'}
DEMANDING CONTACTS BY ASPECT TYPE: {', '.join(caution_dates) if caution_dates else 'None'}

REQUIREMENTS:
- Each action must be one concise line
- Use an exact date only when it appears in the supplied contact lists; otherwise start with "This month:"
- Make the action practical, specific, and distinct from the other two
- Do not call a high-intensity contact favorable unless its aspect type supports that wording
- NO markdown formatting (no ###, no **, no blank lines)
- NO section headers or labels
- NO explanations or descriptions
- Just the action items, one per line

EXAMPLE FORMAT:
January 3: Review the details of an important plan before confirming it
This month: Set one realistic priority and schedule the first step
This month: Review commitments and adjust one routine that is not working

Now generate exactly 3 actions for {month_key}:"""


async def _call_llm(user_prompt: str, max_tokens: int = 800, context: str = "") -> str:
    """Call LLM with rate limiting and return markdown-formatted response.

    Rate limiting ensures:
    - No more than MAX_CONCURRENT_LLM_CALLS active at once on this event loop
    - Prevents OpenAI rate limit errors (429)
    - Controls costs during high-traffic periods

    Markdown will be parsed and formatted by the PDF renderer:
    - **bold** → bold text
    - ### heading → H3 style
    - #### heading → H4 style
    - Newlines preserved for paragraph breaks
    """
    async with _llm_semaphore_for_running_loop():
        try:
            # LOG INPUT PROMPT
            logger.info(f"LLM_PROMPT [{context}]: len={len(user_prompt)} max_tokens={max_tokens}")
            logger.debug(f"LLM_PROMPT_FULL [{context}]: {user_prompt}")

            response = await generate_section_text(SYSTEM_PROMPT, user_prompt, max_tokens=max_tokens)

            # LOG OUTPUT RESPONSE
            logger.info(f"LLM_RESPONSE [{context}]: len={len(response)} words={len(response.split())}")
            logger.debug(f"LLM_RESPONSE_FULL [{context}]: {response}")

            return response
        except LLMUnavailableError as e:
            # Log the actual error reason
            logger.error(f"❌ LLM_FAILED [{context}]: {str(e)}")
            logger.error(f"LLM failure reason: {type(e).__name__}: {str(e)}")
            return ""
        except Exception as e:
            # Catch any other unexpected errors
            logger.error(f"LLM_UNEXPECTED_ERROR [{context}]: {type(e).__name__}: {str(e)}")
            return ""


async def _call_llm_json(user_prompt: str, max_tokens: int = 1200, context: str = "") -> str:
    """Call the shared LLM client in JSON mode for validated yearly narratives.

    This deliberately reuses only the generic client/structured-output interface
    also used by career reports. Yearly prompts and validators stay isolated from
    the career-report narrative pipeline.
    """
    async with _llm_semaphore_for_running_loop():
        try:
            logger.info("LLM_JSON_PROMPT [%s]: len=%s max_tokens=%s", context, len(user_prompt), max_tokens)
            response, model = await generate_section_text_with_metadata(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
            )
            logger.info("LLM_JSON_RESPONSE [%s]: model=%s len=%s", context, model, len(response))
            return response
        except LLMUnavailableError as exc:
            logger.error("LLM_JSON_FAILED [%s]: %s", context, exc)
            return ""
        except Exception as exc:
            logger.exception("LLM_JSON_UNEXPECTED_ERROR [%s]: %s", context, exc)
            return ""


def _fallback_paragraph(title: str, month_key: Optional[str] = None) -> str:
    if month_key:
        return f"{month_key}: Use current information to set one manageable priority and review it before adding commitments."
    return f"{title}: Stay curious, grounded, and avoid drastic decisions without reflection."


_MONTHLY_PLANET_SHORT_THEMES = {
    "sun": "self-direction", "moon": "emotional needs", "mercury": "communication",
    "venus": "values", "mars": "initiative", "jupiter": "growth",
    "saturn": "responsibility", "uranus": "independence", "neptune": "ideals",
    "pluto": "shared power", "chiron": "confidence", "northnode": "new directions",
    "truenode": "new directions", "southnode": "familiar patterns",
    "asc": "self-presentation", "ascendant": "self-presentation",
    "mc": "public role", "midheaven": "public role",
    "dsc": "agreements", "descendant": "agreements",
    "ic": "home and foundations", "imumcoeli": "home and foundations",
}

_MONTHLY_HOUSE_THEMES = {
    1: "identity and personal approach",
    2: "income, possessions and personal priorities",
    3: "communication, learning and nearby connections",
    4: "home, family and personal foundations",
    5: "creativity, enjoyment and self-expression",
    6: "daily work, service and routines",
    7: "partnerships and one-to-one agreements",
    8: "shared resources, obligations and significant changes",
    9: "learning, travel and wider perspectives",
    10: "career direction and public responsibilities",
    11: "teams, networks and longer-term aims",
    12: "private work, rest and matters handled behind the scenes",
}

_MONTHLY_AREA_ACTIONS = {
    "career and finances": (
        "check capacity and written terms before accepting more responsibility",
        "compare scope, deadlines and resources before agreeing to more",
        "clarify who owns decisions and what support is available",
        "review workload and deadlines before committing to a new task",
        "write down the conditions you need clarified before agreeing",
        "identify which responsibility deserves your attention first",
        "check whether the available time matches the expected result",
        "confirm who can help if a deadline or scope changes",
        "compare this month's priorities with your longer-term work goals",
        "keep a brief record of decisions and agreed follow-up dates",
        "separate urgent requests from work that can be scheduled later",
        "review one work arrangement and note what would make it sustainable",
    ),
    "love and relationships": (
        "clarify expectations and confirm that plans are mutual",
        "state one need plainly and listen to the other person's view",
        "confirm shared plans before making a commitment",
        "ask what each person expects before changing a shared plan",
        "make time for a conversation that has been put off",
        "check that practical arrangements feel fair to everyone involved",
        "say what you can offer and where you need a boundary",
        "confirm important details instead of relying on assumptions",
        "listen for the concern behind a disagreement before responding",
        "review how time and responsibilities are shared",
        "agree on one realistic next step together",
        "leave room for a calm conversation before reaching a decision",
    ),
    "home and family": (
        "agree who will handle each practical responsibility",
        "check timing and costs before confirming a household plan",
        "ask which task needs support before taking on more",
        "list the household details that need a decision this month",
        "check whether a planned change fits everyone's schedule",
        "share a clear update before making a family arrangement",
        "confirm the budget and timing for one home-related task",
        "decide which responsibility can be shared or simplified",
        "make space to discuss a practical need without rushing",
        "write down the next step for an unfinished household matter",
        "ask what kind of support would make a family task manageable",
        "review one home routine and agree on a workable adjustment",
    ),
    "health and routines": (
        "adjust one routine to fit your available energy",
        "review workload and protect time for rest between tasks",
        "use qualified guidance for health concerns or treatment choices",
        "choose a steady daily rhythm that leaves time to recover",
        "notice which routine is helping and which needs adjustment",
        "break a demanding task into manageable steps and pauses",
        "make one small change to support a more consistent routine",
        "protect a regular break when planning a busy day",
        "review sleep and work habits without making extreme changes",
        "ask a qualified professional about medical questions or symptoms",
        "keep essential appointments and practical self-care on the calendar",
        "reduce one avoidable demand if your schedule feels overloaded",
    ),
    "growth and learning": (
        "schedule one realistic first learning step",
        "check the time and cost before expanding a study plan",
        "ask for feedback on one skill you are developing",
        "choose a small skill-building task and set a date to begin",
        "compare course requirements with the time you can set aside",
        "write down one question to explore before choosing a direction",
        "share a draft or practice task with someone who can give feedback",
        "review what you learned and decide what to try next",
        "set a manageable reading or practice target for the week",
        "check travel or study arrangements before confirming a commitment",
        "identify one useful conversation that could broaden your perspective",
        "reserve time to practice rather than only planning to learn",
        "compare two learning options against your current priorities",
    ),
    "inner work and innovation": (
        "test one approach while keeping familiar support",
        "write down an assumption and check it against current facts",
        "make room for reflection before taking on another obligation",
        "try a small change first and note what you learn from it",
        "record one concern and separate known facts from assumptions",
        "set aside quiet time to review a decision before acting",
        "ask what evidence would help you assess a new idea",
        "keep a familiar routine while experimenting with one adjustment",
        "identify which part of a plan remains uncertain",
        "write down what you want to preserve as circumstances change",
        "discuss an untested idea with someone who can challenge it constructively",
        "choose a time to revisit a question after gathering more information",
        "pause before adding another commitment to an already full schedule",
    ),
}

_MONTHLY_GENERAL_REVIEW_STEPS = (
    "choose one priority and schedule a realistic first step",
    "review current commitments before adding another",
    "list the information you still need before deciding",
    "clarify expectations with anyone directly involved",
    "set aside time for one task you have postponed",
    "identify one responsibility you can simplify or share",
    "compare your plan with the time and resources available",
    "ask for clarity wherever an expectation is uncertain",
    "record progress and choose one manageable adjustment",
    "check costs, timing and practical requirements",
    "complete one open task before starting another",
    "decide what can wait and set a date to review it",
)

_MONTHLY_NETWORK_ACTIONS = (
    "agree roles and decision points before expanding a group or long-term goal",
    "name who owns the next step in a shared project",
    "check that the people involved share the same timing and expectations",
    "identify which contact or resource would make a longer-term aim practical",
    "set one clear milestone for a group commitment",
    "ask what support is available before widening the plan",
    "confirm responsibilities before relying on a network or referral",
    "choose one collaboration to develop and define its next step",
    "review whether a shared goal still fits everyone's capacity",
    "write down the roles and follow-up date for a team decision",
    "separate a promising connection from a commitment that needs more review",
    "decide which longer-term aim deserves attention first",
)


def _section05_overview_action(area_label: str, month_key: str) -> str:
    """Choose a month-specific action that remains grounded in its chart area."""
    month_number, _, _ = _monthly_period_labels(month_key)
    normalized = re.sub(r"\s+", " ", str(area_label or "").casefold()).strip()
    if normalized == "networks and longer-term aims":
        choices = _MONTHLY_NETWORK_ACTIONS
    else:
        choices = _MONTHLY_AREA_ACTIONS.get(normalized)
    if not choices:
        return "Choose one practical step that fits your current circumstances."
    area_offsets = {
        "career and finances": 0,
        "love and relationships": 2,
        "home and family": 4,
        "health and routines": 6,
        "growth and learning": 8,
        "inner work and innovation": 10,
        "networks and longer-term aims": 3,
    }
    index = (month_number - 1 + area_offsets.get(normalized, 0)) % len(choices)
    action = choices[index]
    return action[:1].upper() + action[1:] + "."


def _monthly_period_labels(month_key: str) -> tuple[int, str, str]:
    try:
        parsed = dt.date.fromisoformat(f"{str(month_key)[:7]}-01")
        return parsed.month, parsed.strftime("%B %Y"), parsed.strftime("%b %d").replace(" 0", " ")
    except (TypeError, ValueError):
        return 1, str(month_key or "this month"), ""


def _monthly_general_review_step(month_key: str, area: str = "") -> str:
    month_number, _, _ = _monthly_period_labels(month_key)
    area_offsets = {
        "career and finances": 0, "love and relationships": 2, "home and family": 4,
        "health and routines": 6, "growth and learning": 8,
        "inner work and innovation": 10,
    }
    area_offset = area_offsets.get(str(area or "").casefold(), 0)
    return _MONTHLY_GENERAL_REVIEW_STEPS[
        (month_number - 1 + area_offset) % len(_MONTHLY_GENERAL_REVIEW_STEPS)
    ]


def _monthly_clean_point(value: Any) -> str:
    point = re.sub(r"\s+", " ", str(value or "")).strip()
    compact_point = re.sub(r"[^a-z0-9]+", "", point.casefold())
    if compact_point in {"truenode", "meannode", "northnode"}:
        return "North Node"
    if compact_point == "southnode":
        return "South Node"
    return "" if re.sub(r"[^a-z0-9]+", "", point.casefold()) in {"", "none", "null", "—", "-"} else point


def _natal_context_without_target(context: Any, target: Any) -> str:
    """Remove a natal target label even when its displayed and raw names differ."""
    text = re.sub(r"\s+", " ", str(context or "")).strip()
    target_text = re.sub(r"\s+", " ", str(target or "")).strip()
    if not text or not target_text:
        return text

    compact = re.sub(r"[^a-z0-9]+", "", target_text.casefold())
    aliases = {target_text}
    if compact in {"truenode", "meannode", "northnode"}:
        aliases.update({"True Node", "TrueNode", "Mean Node", "MeanNode", "North Node", "NorthNode"})
    elif compact in {"southnode", "ketu"}:
        aliases.update({"South Node", "SouthNode", "Ketu"})
    alternatives = "|".join(sorted((re.escape(item) for item in aliases), key=len, reverse=True))
    text = re.sub(
        rf"^Natal\s+(?:{alternatives})(?=\s|,|$)[\s,]*",
        "", text, flags=re.IGNORECASE,
    )
    return text.strip(" ,")


def _monthly_direct_angle_area_key(event: EventSummary) -> Optional[str]:
    """Return the life area directly represented by a natal angle contact."""
    angle_target = re.sub(r"[^a-z0-9]+", "", str(event.natal_body or "").casefold())
    angle_area = {
        "asc": "inner_work", "ascendant": "inner_work",
        "mc": "career_and_finance", "midheaven": "career_and_finance",
        "dsc": "love_and_romance", "descendant": "love_and_romance",
        "ic": "home_and_family", "imumcoeli": "home_and_family",
    }.get(angle_target)
    point_type = str(getattr(event, "natal_point_type", "") or "").casefold()
    if angle_area and (point_type == "angle" or angle_target in {
        "asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imumcoeli",
    }):
        return angle_area
    return None


def _monthly_is_eclipse(event: EventSummary) -> bool:
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    event_type = str(record.get("event_type") or "").casefold()
    return (
        "eclipse" in str(event.aspect or "").casefold()
        or "eclipse" in str(event.raw_note or "").casefold()
        or "eclipse" in event_type
    )


def _monthly_eclipse_label(event: EventSummary) -> str:
    source = " ".join((str(event.raw_note or ""), str(event.transit_body or ""))).casefold()
    if "lunar" in source or str(event.transit_body or "").casefold() == "moon":
        return "lunar eclipse"
    if "solar" in source or str(event.transit_body or "").casefold() == "sun":
        return "solar eclipse"
    return "eclipse"


def _monthly_has_natal_aspect(event: EventSummary) -> bool:
    aspect = re.sub(r"[^a-z]", "", str(event.aspect or "").casefold())
    return aspect in {
        "conjunction", "opposition", "square", "trine", "sextile", "quincunx",
    } and bool(_monthly_clean_point(event.natal_body))


def _monthly_is_contextual_eclipse(event: EventSummary) -> bool:
    return is_contextual_eclipse_event(event)


def _monthly_is_contextual_calendar(event: EventSummary) -> bool:
    return is_contextual_calendar_event(event)


def _monthly_calendar_label(event: EventSummary) -> str:
    if _monthly_is_contextual_eclipse(event):
        return _monthly_eclipse_label(event)
    note = str(event.raw_note or "").casefold()
    for phrase in ("new moon", "full moon", "first quarter", "last quarter"):
        if phrase in note:
            return phrase if phrase.endswith("moon") else f"{phrase} moon"
    return "lunar phase"


def _monthly_area_label(value: str) -> str:
    normalized = str(value or "").casefold().replace("&", "and")
    aliases = {
        "career": "Career and finances", "money": "Career and finances",
        "love": "Love and relationships", "home_family": "Home and family",
        "health_routines": "Health and routines", "study_travel": "Growth and learning",
        "mindset_communication": "Growth and learning", "creativity_children": "Growth and learning",
        "community_goals": "Growth and learning", "inner_spiritual": "Inner work and innovation",
        "innovation": "Inner work and innovation", "general": "general priorities",
    }
    return aliases.get(normalized, str(value or "general priorities").replace("_", " "))


_MONTHLY_HOUSE_AREA = {
    2: "career_and_finance", 3: "growth_and_learning", 4: "home_and_family",
    5: "growth_and_learning", 6: "health_and_routines", 7: "love_and_romance",
    8: "career_and_finance", 9: "growth_and_learning", 10: "career_and_finance",
    11: "growth_and_learning", 12: "inner_work",
}

_MONTHLY_TOPIC_AREA = {
    "career": "career_and_finance", "money": "career_and_finance",
    "love": "love_and_romance", "home_family": "home_and_family",
    "health_routines": "health_and_routines", "study_travel": "growth_and_learning",
    "mindset_communication": "growth_and_learning", "creativity_children": "growth_and_learning",
    "community_goals": "growth_and_learning", "inner_spiritual": "inner_work",
    "innovation": "inner_work",
}


def _monthly_event_areas(event: EventSummary) -> set[str]:
    """Return areas supported by the event's calculated primary and focus links."""
    # A calendar-only eclipse or lunation has no personal natal contact to
    # support a life-area interpretation. Keep it in date cards.
    if _monthly_is_contextual_calendar(event):
        return set()
    # A direct angle contact has a specific natal subject. Do not let a broad
    # legacy topic label (for example, "career" on an IC contact) route it to
    # an unrelated life-area card.
    angle_area = _monthly_direct_angle_area_key(event)
    if angle_area:
        return {angle_area}
    areas: set[str] = set()
    primary = str(event.section or "").casefold()
    if primary in _MONTHLY_TOPIC_AREA:
        areas.add(_MONTHLY_TOPIC_AREA[primary])
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    for link in record.get("focus_links") or []:
        if not isinstance(link, dict):
            continue
        topic = str(link.get("topic") or "").casefold().strip()
        if topic in _MONTHLY_TOPIC_AREA:
            areas.add(_MONTHLY_TOPIC_AREA[topic])
        house = re.fullmatch(r"house[_\s-]*(\d{1,2})", topic)
        if house:
            area = _MONTHLY_HOUSE_AREA.get(int(house.group(1)))
            if area:
                areas.add(area)
    return areas


def _monthly_general_area_guidance(theme: str, month_key: str) -> str:
    """Short, practical copy for an area with no selected direct natal contact."""
    normalized = str(theme or "").casefold().replace("&", "and")
    area_key = next((key for key in _MONTHLY_AREA_ACTIONS if key == normalized), "")
    actions = _MONTHLY_AREA_ACTIONS.get(area_key)
    if not actions:
        return "Review the relevant facts and choose one manageable next step."
    month_number, _, _ = _monthly_period_labels(month_key)
    area_offset = {
        "career and finances": 0, "love and relationships": 1, "home and family": 2,
        "health and routines": 0, "growth and learning": 1,
        "inner work and innovation": 2,
    }.get(area_key, 0)
    action = actions[(month_number - 1 + area_offset) % len(actions)]
    return action[:1].upper() + action[1:] + "."


def _fallback_unlinked_month_area(theme: str, month_key: str) -> str:
    """Give a concise, non-astrological reflection for an unlinked area."""
    title = str(theme or "this area").casefold()
    guidance = _monthly_general_area_guidance(title, month_key).rstrip(".")
    return guidance[:1].upper() + guidance[1:] + "."


def _fallback_monthly_contact_reading(
    event: EventSummary,
    area_title: str = "",
    *,
    include_date: bool = False,
    repeated: bool = False,
    prior_date: Optional[dt.date] = None,
) -> str:
    """Create a reader-facing, chart-specific fallback from calculated event facts."""
    direct_angle_area = _monthly_direct_angle_area_key(event)
    area = (
        _SECTION05_AREA_TITLES[direct_angle_area]
        if direct_angle_area
        else area_title or _monthly_area_label(str(event.section or "general"))
    )
    area_key = area.casefold().replace("&", "and")
    action_options = _MONTHLY_AREA_ACTIONS.get(
        area_key,
        ("check the relevant details and choose one manageable next step",),
    )
    if area_key in {"love and relationships", "love and romance"} and _section05_love_is_fifth_house_only(event):
        # Fifth-house evidence can describe romance, attraction, creativity,
        # pleasure, or shared interests. It does not by itself establish a
        # seventh-house partnership or agreement theme.
        action_options = (
            "make time for a shared interest without treating it as a commitment",
            "choose a creative or enjoyable activity that fits the time available",
            "notice what you enjoy together before making larger plans",
            "leave space for affection and enjoyment without forcing a decision",
        )
    # Use a stable month slot so the same area does not keep receiving the
    # same action when its contact recurs later in the year. Contacts in one
    # area and month share that month's practical prompt by design.
    date_variant = (
        event.date.month % len(action_options)
        if event.date else 0
    )
    action = action_options[date_variant]
    if _monthly_is_contextual_eclipse(event):
        date_prefix = ""
        if include_date and event.date:
            date_prefix = f"On {_monthly_full_date_label(event.date)}, "
        return (
            f"{date_prefix}this {_monthly_eclipse_label(event)} is a broad calendar marker, not a close contact "
            f"to a named natal point. For {area.casefold()}, {action}."
        )
    if _monthly_is_contextual_calendar(event):
        return (
            f"The {_monthly_calendar_label(event)} is a calendar marker, without a calculated "
            f"contact to a named natal point. For {area.casefold()}, {action}."
        )

    transit = _monthly_clean_point(event.transit_body) or "The transit"
    natal = _monthly_clean_point(event.natal_body)
    method = _monthly_event_method(event)
    aspect = str(event.aspect or "contact").casefold().strip()
    context = _natal_context_without_target(event.natal_context, natal)
    context = re.sub(r"^in\s+", "", context, flags=re.IGNORECASE).strip(" ,")
    placement = ""
    natal_house_number: Optional[int] = None
    provisional_house = False
    if context:
        sign_match = re.match(r"([^,]+)", context)
        sign = sign_match.group(1).strip() if sign_match else ""
        house_match = re.search(r"house\s+(\d+)", context, re.IGNORECASE)
        if house_match:
            natal_house_number = int(house_match.group(1))
        provisional_house = bool(re.search(r"\bprovisional\b", context, re.IGNORECASE))
        house = f" in the {_ordinal(natal_house_number)} house" if natal_house_number else ""
        house_theme = _MONTHLY_HOUSE_THEMES.get(natal_house_number) if natal_house_number else ""
        if house_theme:
            short_house_themes = {
                1: "self-direction", 2: "resources", 3: "communication", 4: "home and foundations",
                5: "creative expression", 6: "work and routines", 7: "partnerships", 8: "shared obligations",
                9: "learning and wider horizons", 10: "career and public duties", 11: "teams and networks",
                12: "private or behind-the-scenes work",
            }
            house += f" of {short_house_themes.get(natal_house_number, house_theme)}"
        if provisional_house:
            house += " (provisional)"
        placement = (f" in {sign}" if sign else "") + house

    if natal:
        transit_theme = _MONTHLY_PLANET_SHORT_THEMES.get(re.sub(r"[^a-z]", "", transit.casefold()), "a changing emphasis")
        natal_theme = _MONTHLY_PLANET_SHORT_THEMES.get(re.sub(r"[^a-z]", "", natal.casefold()), "a personal priority")
        if transit_theme == natal_theme:
            same_theme_variants = {
                "trine": (f"can support a more constructive expression of {natal_theme}",),
                "sextile": (f"offers room to put {natal_theme} to practical use",),
                "square": (f"can make your existing focus on {natal_theme} more demanding",),
                "opposition": (f"can bring {natal_theme} into sharper focus and call for balance",),
                "quincunx": (f"may ask you to adjust how you approach {natal_theme}",),
                "conjunction": (f"intensifies attention to {natal_theme}",),
            }
            variants = same_theme_variants.get(
                aspect, (f"brings {natal_theme} into this month's reading",),
            )
        else:
            aspect_variants = {
                "trine": (
                    f"can support {natal_theme} through {transit_theme}; choose one useful step to put the idea into practice",
                    f"offers room to combine {natal_theme} with {transit_theme}; check what would make the plan workable",
                ),
                "sextile": (
                    f"offers a practical opening to use {transit_theme} in support of {natal_theme}; identify one next step",
                    f"can bring {transit_theme} and {natal_theme} into useful conversation; decide what you can test first",
                ),
                "square": (
                    f"can bring {transit_theme} into conflict with {natal_theme}; decide which expectation needs a clear limit",
                    f"may create friction between {transit_theme} and {natal_theme}; check where more time or support is needed",
                ),
                "opposition": (
                    f"can make it harder to balance {transit_theme} with {natal_theme}; decide what needs priority now",
                    f"brings {transit_theme} and {natal_theme} into contrast; check where a compromise is practical",
                ),
                "quincunx": (
                    f"may call for a practical adjustment between {transit_theme} and {natal_theme}; check what is not fitting",
                    f"can reveal a mismatch between {transit_theme} and {natal_theme}; adjust the plan rather than forcing it",
                ),
                "conjunction": (
                    f"concentrates attention on {natal_theme} alongside {transit_theme}; decide where the overlap matters most",
                    f"brings {transit_theme} close to {natal_theme}; review what needs a deliberate choice",
                ),
            }
            if (
                aspect == "square"
                and re.sub(r"[^a-z]", "", transit.casefold()) == "saturn"
                and re.sub(r"[^a-z]", "", natal.casefold()) == "moon"
            ):
                variants = (
                    "can create tension between responsibility and emotional needs; clarify what is expected before committing to more",
                )
            else:
                variants = aspect_variants.get(aspect, (f"brings {natal_theme} into this month's reading",))
        aspect_meaning = variants[(event.date.month + event.date.day) % len(variants)] if event.date else variants[0]
        house_specific_meaning = False
        if natal_house_number and not provisional_house:
            # When the calculated natal placement is available, use its actual
            # house to explain what the contact touches. If the life-area card
            # is connected through a documented rulership rather than direct
            # occupancy, name that bridge instead of implying a direct house
            # activation.
            house_meaning = _monthly_natal_house_bridge(
                natal, natal_house_number, event,
            )
            if house_meaning:
                aspect_meaning = house_meaning
                house_specific_meaning = True
                area_key = next((
                    key for key, title in _SECTION05_AREA_TITLES.items()
                    if title.casefold() == area.casefold()
                ), "")
                area_bridge = _section05_area_rulership_bridge(event, area_key) if area_key else ""
                if area_bridge:
                    aspect_meaning = f"{aspect_meaning} {area_bridge}"
        if repeated:
            aspect_meaning = _monthly_repeated_contact_meaning(
                event, prior_date=prior_date, area=area,
            )
        if _monthly_is_eclipse(event):
            opening = f"The {_monthly_eclipse_label(event)}'s {aspect} to your natal {natal}{placement}"
        elif repeated:
            opening = (
                f"{transit}'s recurring {aspect} to your natal {natal}{placement} is back in view"
            )
        else:
            opening = f"{transit}'s {aspect} to your natal {natal}{placement}"
        date_prefix = ""
        if include_date and event.date:
            date_label = _monthly_full_date_label(event.date)
            date_prefix = {
                "verified_exact": f"At the verified contact on {date_label}, ",
                "closest_daily_approach": f"Around the closest daily approach on {date_label}, ",
                "sampled_within_orb": f"Around the sampled observation on {date_label}, ",
                "chart_snapshot": f"In the chart snapshot dated {date_label}, ",
                "unverified": f"Around the recorded observation on {date_label}, ",
            }[_monthly_event_timing_quality(event)]
        method_phrase = _monthly_method_phrase(method)
        if method_phrase:
            if date_prefix:
                date_prefix = f"{date_prefix.rstrip(', ')}, in {method_phrase}, "
            else:
                opening = f"In {method_phrase}, {opening}"
        if repeated:
            reading = (
                f"{date_prefix}{opening}. {aspect_meaning.rstrip('. ')}. "
                f"For {area.casefold()}, {action}."
            )
        elif house_specific_meaning:
            reading = (
                f"{date_prefix}{opening}. {aspect_meaning.rstrip('. ')}. "
                f"For {area.casefold()}, {action}."
            )
        else:
            reading = f"{date_prefix}{opening} {aspect_meaning}. For {area.casefold()}, {action}."
        # The repeated-contact sentence already compares this occurrence with
        # its earlier date. Appending the generic recurrence note would repeat
        # that instruction in the same card and across later sampled passes.
        recurrence_note = (
            "" if repeated and prior_date
            else _monthly_recurrence_review_note(event, prior_date)
        )
        return f"{reading} {recurrence_note}".strip()

    if _monthly_is_eclipse(event):
        return (
            f"This {_monthly_eclipse_label(event)} is a broad timing marker; no close contact to a named natal point "
            f"is listed. For {area.casefold()}, {action}."
        )
    return (
        f"The {transit} contact is included as general timing context, without a named natal target. "
        f"For {area.casefold()}, {action}."
    )


def _ordinal(value: int) -> str:
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def _monthly_natal_house_bridge(
    natal_body: str,
    house_number: int,
    event: Optional[EventSummary] = None,
) -> str:
    """Explain how the specific contact connects its natal point with its house."""
    natal = _monthly_clean_point(natal_body)
    house_theme = _MONTHLY_HOUSE_THEMES.get(int(house_number))
    if not natal or not house_theme:
        return ""
    planet_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
        re.sub(r"[^a-z]", "", natal.casefold()), "personal priorities",
    )
    house_focus = {
        1: "identity", 2: "resources and values", 3: "communication",
        4: "home and foundations", 5: "creative expression", 6: "daily routines",
        7: "partnerships", 8: "shared obligations", 9: "wider plans",
        10: "public responsibilities", 11: "networks", 12: "private work",
    }.get(int(house_number), house_theme)
    if event is None:
        return (
            f"House {int(house_number)} links your natal {natal}'s {planet_theme} "
            f"with {house_focus}."
        )

    transit = _monthly_clean_point(event.transit_body)
    aspect = str(event.aspect or "").casefold().strip()
    if not transit or not aspect:
        return (
            f"Your natal {natal}'s {planet_theme} belongs to the {int(house_number)}th-house "
            f"themes of {house_focus}."
        )

    transit_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
        re.sub(r"[^a-z]", "", transit.casefold()), "current priorities",
    )
    same_theme = transit_theme.casefold() == planet_theme.casefold()

    def monthly_variant(options: tuple[str, ...]) -> str:
        # Vary the phrasing by the actual observation date, not just the
        # month number. Month-only cycling repeats the same sentence every
        # four months (for example, February and June), even when the contact
        # is a different dated activation. Keep the choice deterministic.
        if event.date:
            date_index = event.date.timetuple().tm_yday
        else:
            date_index = 0
        family = "|".join((transit.casefold(), natal.casefold(), aspect))
        family_index = sum(ord(character) for character in family)
        return options[(date_index + family_index) % len(options)]

    if same_theme:
        # Avoid subject/verb errors such as "emotional needs joins" when both
        # chart points map to the same plural theme (notably Moon-to-Moon).
        if aspect == "conjunction":
            return f"This conjunction intensifies {planet_theme} around {house_focus}."
        if aspect in {"trine", "sextile"}:
            return monthly_variant((
                f"This {aspect} can make {planet_theme} easier to use around {house_focus}.",
                f"The {aspect} offers a smoother way to express {planet_theme} around {house_focus}.",
                f"This {aspect} supports a more considered use of {planet_theme} around {house_focus}.",
                f"The {aspect} helps you bring {planet_theme} into steadier practice around {house_focus}.",
            ))
        if aspect == "quincunx":
            return monthly_variant((
                f"This quincunx asks for an adjustment in how you approach {planet_theme} around {house_focus}.",
                f"The quincunx highlights a mismatch in how {planet_theme} is handled around {house_focus}.",
                f"This quincunx invites a practical adjustment to {planet_theme} around {house_focus}.",
                f"The quincunx suggests changing one approach to {planet_theme} around {house_focus}.",
            ))
        if aspect in {"square", "opposition"}:
            return monthly_variant((
                f"This {aspect} makes competing expressions of {planet_theme} more visible around {house_focus}.",
                f"The {aspect} brings a tension within {planet_theme} into clearer view around {house_focus}.",
                f"This {aspect} asks you to balance competing needs within {planet_theme} around {house_focus}.",
                f"The {aspect} draws attention to competing priorities within {planet_theme} around {house_focus}.",
            ))

    if aspect in {"trine", "sextile"}:
        if aspect == "trine":
            return monthly_variant((
                f"The trine helps {transit_theme} and {planet_theme} work together around {house_focus}.",
                f"The trine offers a smoother way to bring {transit_theme} and {planet_theme} together around {house_focus}.",
                f"The trine can support cooperation between {transit_theme} and {planet_theme} around {house_focus}.",
                f"The trine makes it easier to apply {transit_theme} in support of {planet_theme} around {house_focus}.",
            ))
        return monthly_variant((
            f"The sextile connects {transit_theme} with {planet_theme} around {house_focus}.",
            f"The sextile creates room to use {transit_theme} alongside {planet_theme} around {house_focus}.",
            f"The sextile offers a practical opening between {transit_theme} and {planet_theme} around {house_focus}.",
            f"The sextile helps connect {transit_theme} to a useful expression of {planet_theme} around {house_focus}.",
        ))
    if aspect in {"square", "opposition", "quincunx"}:
        if aspect == "quincunx":
            return monthly_variant((
                f"The quincunx points to a mismatch between {transit_theme} and {planet_theme} around {house_focus}.",
                f"The quincunx highlights where {transit_theme} and {planet_theme} need adjustment around {house_focus}.",
                f"The quincunx asks you to adapt how {transit_theme} and {planet_theme} meet around {house_focus}.",
                f"The quincunx calls for a more workable balance between {transit_theme} and {planet_theme} around {house_focus}.",
            ))
        return monthly_variant((
            f"The {aspect} puts {transit_theme} and {planet_theme} in tension around {house_focus}.",
            f"The {aspect} highlights friction between {transit_theme} and {planet_theme} around {house_focus}.",
            f"The {aspect} asks you to balance {transit_theme} with {planet_theme} around {house_focus}.",
            f"The {aspect} brings the difference between {transit_theme} and {planet_theme} into focus around {house_focus}.",
        ))
    if aspect == "conjunction":
        return monthly_variant((
            f"The conjunction brings {transit_theme} and {planet_theme} together around {house_focus}.",
            f"The conjunction concentrates both {transit_theme} and {planet_theme} around {house_focus}.",
            f"The conjunction blends {transit_theme} with {planet_theme} around {house_focus}.",
            f"The conjunction gives {transit_theme} and {planet_theme} a shared focus around {house_focus}.",
        ))
    return (
        f"This contact links your natal {natal}'s {planet_theme} with the {_ordinal(int(house_number))}-house "
        f"themes of {house_focus}."
    )


def _fallback_western_month_overview(month_key: str, events: List[EventSummary]) -> str:
    _, month_label, _ = _monthly_period_labels(month_key)
    personal_events = [event for event in events if not _monthly_is_contextual_calendar(event)]
    groups = _section05_contact_groups(personal_events)
    ranked_groups = _section05_rank_contact_groups(groups, limit=2)
    ranked = [group["event"] for group in ranked_groups]
    if not ranked:
        contextual = next((event for event in events if _monthly_is_contextual_calendar(event)), None)
        if contextual:
            return (
                f"{month_label} has no selected close transit to a named natal point. "
                f"The {_monthly_calendar_label(contextual)} is a broad calendar marker, not a personal contact. "
                f"As a general planning prompt, {_monthly_general_review_step(month_key)}."
            )
        return (
            f"No close transit to a named natal point stands out for {month_label}. "
            f"That limits chart-specific timing, not your options. As a general planning prompt, "
            f"{_monthly_general_review_step(month_key)}."
        )

    def event_area(event: EventSummary) -> str:
        # Prefer an explicit direct angle/topic mapping. If none is available,
        # use the strongest chart-derived area link attached to the event.
        areas = sorted(_monthly_event_areas(event))
        context = str(event.natal_context or "")
        house_match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
        if house_match and int(house_match.group(1)) == 11:
            record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
            explicit_links = [
                _SECTION05_ANNUAL_AREA_TO_MONTHLY.get(str(link.get("area") or "").casefold())
                for link in record.get("annual_area_links") or []
                if isinstance(link, dict)
            ]
            explicit_links = [key for key in explicit_links if key and key != "growth_and_learning"]
            if not explicit_links:
                # House 11 describes networks and long-term aims. Calling that
                # "learning" can send readers toward courses without evidence.
                return "networks and longer-term aims"
        if areas:
            key = max(areas, key=lambda item: (_section05_area_relevance(event, item), item))
            return _SECTION05_AREA_TITLES.get(key, _monthly_area_label(key))
        scored = [
            (_section05_area_relevance(event, key), key)
            for key in _SECTION05_AREA_TITLES
        ]
        scored = [(score, key) for score, key in scored if score > 0]
        if scored:
            _, key = max(scored, key=lambda item: (item[0], item[1]))
            return _SECTION05_AREA_TITLES[key]
        return _monthly_area_label(str(event.section or "general"))

    def date_list(values: List[str]) -> str:
        labels = []
        for value in values:
            try:
                labels.append(_monthly_full_date_label(dt.date.fromisoformat(value)))
            except (TypeError, ValueError):
                continue
        if not labels:
            return ""
        if len(labels) == 1:
            return labels[0]
        if len(labels) == 2:
            return f"{labels[0]} and {labels[1]}"
        return f"{', '.join(labels[:-1])}, and {labels[-1]}"

    def contact_reference(group: Dict[str, Any], *, lead: bool) -> str:
        event = group["event"]
        quality = str(group.get("timing_quality") or "unverified")
        exact_dates = list(group.get("exact_pass_dates") or [])
        observed_dates = list(group.get("observed_dates") or [])
        dates = list(group.get("dates") or [])
        if exact_dates:
            date_text = date_list(exact_dates)
            timing_text = (
                f"On {date_text} (verified exact)"
                if len(exact_dates) == 1
                else f"At the verified exact passes on {date_text}"
            )
        elif quality == "sampled_within_orb":
            date_text = date_list(observed_dates or dates)
            if len(observed_dates or dates) > 1:
                first = date_list((observed_dates or dates)[:1])
                last = date_list((observed_dates or dates)[-1:])
                timing_text = f"At sampled within-orb observations from {first} to {last}"
            else:
                timing_text = f"At a sampled within-orb observation on {date_text}" if date_text else "At a sampled within-orb observation"
        elif quality == "closest_daily_approach":
            date_text = date_list(dates[:1])
            timing_text = f"Near the closest daily approach on {date_text} (exact timing not verified)" if date_text else "Near the closest daily approach (exact timing not verified)"
        elif quality == "chart_snapshot":
            date_text = date_list(dates[:1])
            timing_text = f"In the chart snapshot dated {date_text}" if date_text else "In the chart snapshot"
        else:
            date_text = date_list(dates[:1])
            timing_text = f"Around the recorded observation on {date_text} (exact timing not verified)" if date_text else "Around the recorded observation (exact timing not verified)"

        transit = _annual_reader_point_name(_monthly_clean_point(event.transit_body) or "the transit")
        natal = _annual_reader_point_name(_monthly_clean_point(event.natal_body))
        aspect = str(event.aspect or "contact").casefold().strip()
        aspect_nouns = {
            "conjunction": "conjunction", "opposition": "opposition", "square": "square",
            "trine": "trine", "sextile": "sextile", "quincunx": "quincunx",
        }
        aspect_noun = aspect_nouns.get(aspect, aspect or "contact")
        recurrence = "recurring " if len(exact_dates) > 1 else ""
        if natal:
            target = f"{transit}'s {recurrence}{aspect_noun} to your natal {natal}"
        else:
            target = f"{transit} {aspect_noun}"
        context = _annual_reader_text(str(event.natal_context or "").strip())
        if natal:
            context = _natal_context_without_target(context, natal)
            context = re.sub(r"^in\s+", "", context, flags=re.IGNORECASE).strip(" ,")
        sign = ""
        house_match = None
        house_number = None
        house_is_provisional = False
        if context:
            sign_match = re.match(
                r"(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
                context, re.IGNORECASE,
            )
            house_match = re.search(r"house\s+(\d+)", context, re.IGNORECASE)
            if sign_match:
                sign = sign_match.group(1)
            if house_match:
                house_number = int(house_match.group(1))
                house_is_provisional = bool(re.search(r"\bprovisional\b", context, re.IGNORECASE))
        placement_parts = []
        if sign:
            placement_parts.append(f"in {sign}")
        if house_number is not None:
            house_text = f"in your {_ordinal(house_number)} house"
            if house_is_provisional:
                house_text += " (provisional)"
            placement_parts.append(house_text)
        if placement_parts:
            target += " " + " ".join(placement_parts)

        method = _monthly_event_method(event)
        area_label = event_area(event).casefold()
        transit_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
            re.sub(r"[^a-z]", "", transit.casefold()), "current priorities",
        )
        natal_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
            re.sub(r"[^a-z]", "", natal.casefold()), "a personal priority",
        )
        transit_key = re.sub(r"[^a-z0-9]+", "", transit.casefold())
        natal_key = re.sub(r"[^a-z0-9]+", "", natal.casefold())
        same_point = bool(transit_key and transit_key == natal_key)
        angle = natal_key
        aspect_relation = {
            "trine": f"may help you combine {transit_theme} with {natal_theme}",
            "sextile": f"offers an opening to connect {transit_theme} with {natal_theme}",
            "square": f"can expose friction between {transit_theme} and {natal_theme}",
            "opposition": f"can bring competing demands around {transit_theme} and {natal_theme} into view",
            "quincunx": f"can point to a mismatch between {transit_theme} and {natal_theme} that needs adjustment",
            "conjunction": f"brings {transit_theme} and {natal_theme} into the same decision",
        }.get(aspect, f"brings {transit_theme} and {natal_theme} into the same decision")
        if same_point and transit_key in {"jupiter", "saturn", "sun", "moon", "mercury", "venus", "mars", "uranus", "neptune", "pluto"}:
            aspect_relation = {
                "trine": f"can make {natal_theme} easier to apply with confidence",
                "sextile": f"offers a useful opening to develop {natal_theme}",
                "square": f"asks you to change one habit in how you use {natal_theme}",
                "opposition": f"makes competing needs within {natal_theme} harder to ignore",
                "quincunx": f"calls for a small, practical adjustment in {natal_theme}",
                "conjunction": f"concentrates attention on {natal_theme}",
            }.get(aspect, f"brings your approach to {natal_theme} into review")
        practical_action = _section05_overview_action(area_label, month_key)

        try:
            month_number = dt.date.fromisoformat(f"{month_key[:7]}-01").month
        except (TypeError, ValueError):
            month_number = event.date.month if event.date else 1
        # Lead with the calculated contact and its timing. Rotating generic
        # month-name openers made otherwise distinct evidence read like a
        # template and obscured the actual chart link.
        lead_phrase = "" if lead else "Also, "
        method_opening = {
            "secondary progression": "In the secondary progression, ",
            "solar arc": "By solar-arc direction, ",
            "solar-return chart": "",
        }.get(method.casefold(), f"Using {method.casefold()}, " if method else "")
        timing_opening = timing_text.rstrip(":")
        if method_opening and timing_opening:
            timing_opening = method_opening + timing_opening[0].lower() + timing_opening[1:]
        if not lead and timing_opening:
            timing_opening = timing_opening[0].lower() + timing_opening[1:]

        if not natal:
            return f"{lead_phrase}{timing_opening}: {target}. {practical_action}"

        aspect_verbs = {
            "conjunction": "forms a conjunction with",
            "square": "squares",
            "opposition": "opposes",
            "trine": "trines",
            "sextile": "forms a sextile to",
            "quincunx": "forms a quincunx to",
        }
        verb = aspect_verbs.get(aspect, f"makes a {aspect} contact with")
        contact_clause = f"{transit} {verb} your natal {natal}"
        if placement_parts:
            contact_clause += " " + " ".join(placement_parts)
        area_key = {
            "career and finances": "career_and_finance",
            "love and relationships": "love_and_romance",
            "home and family": "home_and_family",
            "health and routines": "health_and_routines",
            "growth and learning": "growth_and_learning",
            "inner work and innovation": "inner_work",
        }.get(area_label)
        area_bridge = _section05_area_rulership_bridge(event, area_key) if area_key else ""
        relation_sentence = f"For {area_label}, the contact {aspect_relation}."
        direct_house = re.search(
            r"\bin your (\d{1,2})(?:st|nd|rd|th) house\b",
            " ".join(placement_parts), re.IGNORECASE,
        )
        if direct_house and area_key and _section05_house_directly_supports_area(
            int(direct_house.group(1)), area_key,
        ):
            # The monthly overview synthesizes the chart link instead of
            # reusing the sentence rendered on the individual contact card.
            # This keeps the overview useful when the LLM paragraph is rejected.
            house_number = int(direct_house.group(1))
            focus = {
                1: "identity and personal direction",
                2: "income and personal priorities",
                3: "communication and everyday decisions",
                4: "home and family foundations",
                5: "creative expression and enjoyment",
                6: "daily work and routines",
                7: "partnerships and agreements",
                8: "shared resources and obligations",
                9: "learning and wider plans",
                10: "career direction and public responsibilities",
                11: "teams and longer-term aims",
                12: "private work and behind-the-scenes priorities",
            }.get(house_number, "the relevant life area")
            if str(event.natal_point_type or "planet").casefold() in {"planet", "angle"}:
                aspect_review = {
                    "square": "check whether the plan fits your available capacity",
                    "opposition": "weigh the competing demands before agreeing to more",
                    "trine": "build on what is working without overcommitting",
                    "sextile": "take one manageable step while the opening is available",
                    "conjunction": "choose one priority for the combined focus",
                    "quincunx": "adjust the timing or method where the plan does not fit",
                }.get(aspect, "review what needs attention before acting")
                house_consequence = {
                    1: "self-direction and how you present your priorities",
                    2: "income, spending and personal security",
                    3: "communication, paperwork and everyday decisions",
                    4: "home responsibilities and family arrangements",
                    5: "creative interests, enjoyment and self-expression",
                    6: "workload and daily routines",
                    7: "agreements and one-to-one expectations",
                    8: "shared costs and obligations",
                    9: "study, travel and longer-term plans",
                    10: "career direction and public responsibilities",
                    11: "teams, networks and longer-term aims",
                    12: "private work and commitments others may not see",
                }.get(house_number, focus)
                if same_point:
                    relation_sentence = (
                        f"For {area_label}, your natal {natal} in the {_ordinal(house_number)} house "
                        f"puts {house_consequence} directly in view. {aspect_review.capitalize()}."
                    )
                else:
                    relation_sentence = (
                        f"For {area_label}, your natal {natal} in the {_ordinal(house_number)} house "
                        f"puts {house_consequence} directly in view. {aspect_review.capitalize()}."
                    )
        elif area_bridge:
            # Preserve a documented rulership link when there is no direct
            # house connection, while keeping the overview distinct from the
            # contact-card interpretation.
            relation_sentence = (
                f"For {area_label}, {area_bridge} The {aspect} asks you to balance "
                f"{transit_theme} and {natal_theme} in that area."
            )
        if not lead:
            practical_action = ""
        return (
            f"{lead_phrase}{timing_opening}, {contact_clause}. "
            f"{relation_sentence} {practical_action}"
        )

    return " ".join(
        contact_reference(group, lead=(index == 0))
        for index, group in enumerate(ranked_groups)
    ).strip()


def _fallback_month_overview(month_key: str, events: List[EventSummary]) -> str:
    """Keep the legacy cross-tradition fallback used outside Western LLM copy."""
    month_label = month_key
    try:
        month_label = dt.date.fromisoformat(f"{month_key[:7]}-01").strftime("%B %Y")
    except (TypeError, ValueError):
        pass
    ranked = sorted(
        events,
        key=lambda event: abs(event.ranking_score if event.ranking_score is not None else event.score),
        reverse=True,
    )[:2]
    if not ranked:
        return (
            f"No dated natal contact was selected for {month_label}. That does not establish a quiet month. "
            "Use current circumstances and verified information to set priorities; no event outcome is predicted."
        )
    contacts = "; ".join(_monthly_contact_label(event) for event in ranked)
    return (
        f"The selected calculated contacts for {month_label} include {contacts}. "
        "Their intensity indicates contact strength, while the aspect names describe geometry. "
        "Use the linked life-area notes and exact-date cards to choose one practical point to review; these contacts do not predict an outcome."
    )


def _monthly_contact_label(event: EventSummary) -> str:
    transit_body = str(event.transit_body or "Transit").strip()
    if transit_body.casefold() in {"truenode", "true_node"}:
        transit_body = "True Node"
    aspect = str(event.aspect or "contact").strip().casefold()
    aspect_label = {
        "conjunction": "conjunct",
        "opposition": "opposite",
    }.get(aspect, aspect)
    parts = [transit_body, aspect_label]
    natal = str(event.natal_body or "").strip()
    if re.sub(r"[^a-z0-9]+", "", natal.casefold()) not in {"", "none", "null"}:
        parts.extend(("natal", natal))
    return " ".join(part for part in parts if part)


def _fallback_month_area(
    theme: str,
    events: Optional[List[EventSummary]] = None,
    *,
    month_key: str = "",
    western_reader_friendly: bool = False,
    area_key: str = "",
    prior_date: Optional[dt.date] = None,
) -> str:
    ranked = sorted(
        events or [],
        key=lambda event: abs(event.ranking_score if event.ranking_score is not None else event.score),
        reverse=True,
    )
    if ranked:
        event = ranked[0]
        if western_reader_friendly:
            return _fallback_monthly_area_interpretation(
                event, theme, month_key, area_key=area_key, prior_date=prior_date,
            )
        aspect = (event.aspect or "").casefold()
        natal_body = str(event.natal_body or "").strip().casefold()
        has_natal_body = natal_body not in {"", "none", "null"}
        if aspect == "eclipse":
            eclipse_type = _monthly_eclipse_label(event)
            lead = f"This {eclipse_type} is a broad calendar marker, not a close contact to a named natal point."
            note = "Use it as general timing context, not a personal prediction."
        else:
            contact = _monthly_contact_label(event)
            lead = f"The clearest selected contact for {theme} is {contact}."
            note = {
                "trine": "This is a cooperative aspect in the report's symbolic framework, not a promised result.",
                "sextile": "This is a cooperative aspect in the report's symbolic framework, not a promised result.",
                "square": "This aspect may call for adjustment; it does not predict a negative outcome.",
                "opposition": "This aspect may call for balance; it does not predict a negative outcome.",
                "quincunx": "This aspect may call for adjustment; it does not predict a negative outcome.",
                "conjunction": "This conjunction blends themes in the symbolic reading; it does not promise an outcome.",
            }.get(aspect, "This selected factor is symbolic context, not a prediction.")
        context = ""
        if has_natal_body and event.natal_context:
            context = str(event.natal_context).strip()
            if context and context[-1] not in ".!?":
                context += "."
        actions = {
            "career and finances": "Set one work or money priority, then check responsibilities and written terms.",
            "love and relationships": "State expectations plainly and confirm that agreements are mutual.",
            "home and family": "Agree on responsibilities before making household decisions.",
            "health and routines": "Review routines; use qualified medical guidance for health questions.",
            "growth and learning": "Choose one learning or communication task and schedule a first step.",
            "inner work": "Set aside reflection time and verify assumptions before acting.",
        }
        action = actions.get(theme.casefold(), "Choose one relevant next step and check it against current facts.")
        return " ".join(part for part in (lead, context, note, action) if part)
    if western_reader_friendly:
        return _fallback_unlinked_month_area(theme, month_key)
    return (
        f"No distinct calculated transit was assigned to {theme} this month. "
        "Use current facts, routines, and available options to guide decisions; "
        "this note does not imply that no events will occur."
    )


def _fallback_monthly_area_interpretation(
    event: EventSummary,
    area_title: str,
    month_key: str = "",
    *,
    area_key: str = "",
    prior_date: Optional[dt.date] = None,
) -> str:
    """Write a concise area-specific link without repeating the contact-card prose."""
    area = str(area_title or "this area").casefold()
    transit = _monthly_clean_point(event.transit_body) or "This transit"
    natal = _monthly_clean_point(event.natal_body)
    aspect = str(event.aspect or "contact").casefold().strip()
    context = _natal_context_without_target(event.natal_context, natal)
    context = re.sub(r"^in\s+", "", context, flags=re.IGNORECASE).strip(" ,")
    sign_match = re.match(
        r"(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)",
        context, re.IGNORECASE,
    )
    house_match = re.search(r"\bhouse\s+(\d+)\b", context, re.IGNORECASE)
    placement = ""
    if sign_match:
        placement += f" in {sign_match.group(1)}"
    if house_match:
        placement += f" in the {_ordinal(int(house_match.group(1)))} house"
        house_theme = _MONTHLY_HOUSE_THEMES.get(int(house_match.group(1)))
        if house_theme:
            placement += f" of {house_theme}"
    if "provisional" in context.casefold():
        placement += " (provisional)"

    fifth_house_love_only = (
        area_key == "love_and_romance" and _section05_love_is_fifth_house_only(event)
    )
    transit_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
        re.sub(r"[^a-z]", "", transit.casefold()), "current priorities",
    )
    natal_theme = _MONTHLY_PLANET_SHORT_THEMES.get(
        re.sub(r"[^a-z]", "", natal.casefold()), "a personal priority",
    )
    same_point = bool(natal and transit.casefold() == natal.casefold())
    if same_point:
        relation = {
            "trine": f"can make {natal_theme} easier to use constructively",
            "sextile": f"offers an opening to develop {natal_theme}",
            "square": f"highlights where {natal_theme} needs adjustment",
            "opposition": f"asks you to balance competing expressions of {natal_theme}",
            "quincunx": f"calls for a practical adjustment in how you use {natal_theme}",
            "conjunction": f"brings {natal_theme} into sharper focus",
        }.get(aspect, f"brings your approach to {natal_theme} into review")
    else:
        relation = {
            "trine": f"can help {transit_theme} and {natal_theme} work together",
            "sextile": f"offers a way to connect {transit_theme} with {natal_theme}",
            "square": f"sets {transit_theme} and {natal_theme} in tension",
            "opposition": f"asks you to balance {transit_theme} with {natal_theme}",
            "quincunx": f"calls for adjustment between {transit_theme} and {natal_theme}",
            "conjunction": f"brings {transit_theme} together with {natal_theme}",
        }.get(aspect, f"brings {transit_theme} and {natal_theme} into the same decision")
    event_label = (
        f"{transit}'s {aspect} to your natal {natal}{placement}"
        if natal else "this selected contact"
    )
    bridge = _section05_area_rulership_bridge(event, area_key) if area_key else ""
    if fifth_house_love_only:
        if bridge:
            return (
                f"{bridge} {event_label} {relation}. Use this as a prompt to make room for romance, "
                "creative interests, or shared enjoyment; a fifth-house link does not by itself establish "
                "a partnership commitment."
            )
        return (
            f"For romance, creative expression and shared enjoyment, {event_label} {relation}. "
            "Choose one low-pressure activity or personal project that fits your time; this fifth-house "
            "link does not by itself establish a partnership commitment."
        )
    short_area = {
        "career and finances": "work",
        "love and relationships": "relationships",
        "home and family": "home life",
        "health and routines": "daily routines",
        "growth and learning": "learning",
        "inner work and innovation": "private reflection",
    }.get(area, area)
    adjustment_needed = aspect in {"square", "opposition", "quincunx"}
    area_actions = {
        "career and finances": (
            "Before changing a work or money commitment, compare role expectations with the workload, costs, and support available."
            if adjustment_needed else
            "Choose one professional or financial priority and define the support and next step it needs."
        ),
        "love and relationships": (
            "Name one expectation that needs discussion, then check how the other person sees it."
            if adjustment_needed else
            "Use the easier exchange to clarify expectations or agree on one small shared plan."
        ),
        "home and family": (
            "Agree who will handle the household task, what can wait, and when to review the arrangement."
            if adjustment_needed else
            "Use the opening to divide one household responsibility more clearly."
        ),
        "health and routines": (
            "Review workload, rest, and routine demands; adjust the schedule where possible."
            if adjustment_needed else
            "Make one small routine change that fits the time and energy available."
        ),
        "growth and learning": (
            "Compare the learning goal with current time and responsibilities before adding another commitment."
            if adjustment_needed else
            "Choose one learning goal and schedule a manageable first step."
        ),
        "inner work and innovation": (
            "Write down the assumption or private concern that needs review, and note what information would clarify it."
            if adjustment_needed else
            "Set aside a defined period to reflect on one idea before deciding what to do next."
        ),
    }
    practical_step = area_actions.get(
        area,
        "Name the decision this contact brings to mind and identify one practical point to check before acting.",
    )
    # When a month is available, use that area's existing month-specific
    # action bank instead of repeating the same demanding/supportive sentence
    # for every contact. Tie the practical prompt back to the actual natal
    # target so the action remains connected to this chart evidence.
    action_area = {
        "career_and_finance": "career and finances",
        "career_and_finances": "career and finances",
        "love_and_romance": "love and relationships",
        "love_and_relationships": "love and relationships",
        "home_and_family": "home and family",
        "health_and_routines": "health and routines",
        "growth_and_learning": "growth and learning",
        "inner_work": "inner work and innovation",
        "inner_work_and_innovation": "inner work and innovation",
    }.get(str(area_key or "").casefold(), area)
    if month_key and _MONTHLY_AREA_ACTIONS.get(action_area):
        # Keep this prompt distinct across months and matched to the life area;
        # the preceding sentence already names the actual contact and natal
        # theme, so avoid repeating that same theme in a generic tag line.
        month_number, _, _ = _monthly_period_labels(month_key)
        if action_area == "career and finances" and month_number == 1:
            practical_step = (
                "Compare role expectations with your available time, written terms, "
                "and support before taking on more responsibility."
            )
        else:
            practical_step = _section05_overview_action(action_area, month_key)
    recurrence_note = _monthly_recurrence_review_note(event, prior_date)
    if bridge:
        # The placement is already in event_label, while bridge explains why
        # the contacted planet connects to this life area through rulership.
        # A second house-bridge sentence would paraphrase the same aspect again.
        return f"{bridge} {event_label} {relation}. {practical_step} {recurrence_note}".strip()
    # Technique and timing are already identified in the card title/date line;
    # the body should explain why this chart contact matters to this life area.
    interpretation = f"For {short_area}, {event_label} {relation}. {practical_step}"
    return f"{interpretation} {recurrence_note}".strip()


def _month_text_mentions_contact(text: str, events: List[EventSummary]) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold())
    aspect_forms = {
        "trine": ("trine",), "sextile": ("sextile",),
        "square": ("square",), "opposition": ("opposition", "opposes"),
        "quincunx": ("quincunx",), "conjunction": ("conjunction", "conjunct"),
    }
    for event in events:
        transit = str(event.transit_body or "").casefold().strip()
        natal = str(event.natal_body or "").casefold().strip()
        if not transit or re.sub(r"[^a-z0-9]+", "", natal) in {"", "none", "null"}:
            continue
        aspect = str(event.aspect or "").casefold().strip()
        aspect_tokens = aspect_forms.get(aspect, (aspect,))
        contact_present = (
            transit in normalized
            and natal in normalized
            and any(token and token in normalized for token in aspect_tokens)
        )
        if contact_present and _monthly_text_mentions_natal_context(text, event):
            return True
    return False


def _monthly_text_mentions_event(text: str, event: EventSummary) -> bool:
    if _monthly_is_contextual_eclipse(event):
        label = _monthly_eclipse_label(event)
        return "eclipse" in str(text or "").casefold() and (
            label == "eclipse" or label in str(text or "").casefold()
        )
    if _monthly_is_contextual_calendar(event):
        return _monthly_calendar_label(event) in str(text or "").casefold()
    if not _month_text_mentions_contact(text, [event]):
        return False
    return not _monthly_is_eclipse(event) or "eclipse" in str(text or "").casefold()


def _monthly_contact_mention_count(text: str, event: EventSummary) -> int:
    """Count how often one transit-to-natal contact is described in a paragraph."""
    transit = _monthly_clean_point(event.transit_body)
    natal = _monthly_clean_point(event.natal_body)
    aspect = str(event.aspect or "").casefold().strip()
    if not transit or not natal or not aspect:
        return 0
    aspect_forms = {
        "conjunction": r"conjunction|conjunct",
        "opposition": r"opposition|opposes?|opposed",
        "square": r"square|squares",
        "trine": r"trine|trines",
        "sextile": r"sextile|sextiles",
        "quincunx": r"quincunx",
    }.get(aspect, re.escape(aspect))
    value = str(text or "")
    count = 0
    for match in re.finditer(rf"\b{re.escape(transit)}\b", value, re.IGNORECASE):
        window = value[max(0, match.start() - 70):min(len(value), match.end() + 140)]
        if (
            re.search(rf"\b{re.escape(natal)}\b", window, re.IGNORECASE)
            and re.search(rf"\b(?:{aspect_forms})\b", window, re.IGNORECASE)
        ):
            count += 1
    return count


def _monthly_text_mentions_natal_context(text: str, event: EventSummary) -> bool:
    """Reject conflicting supplied natal placements without requiring every detail in prose.

    Requiring a sign and house to be repeated made otherwise sound LLM copy fail
    validation.  The event identity still has to match (planet, aspect, target),
    and unsupported facts are checked separately; this helper only rejects a
    sign or house when the prose actually states one and it conflicts with the
    calculated context.
    """
    context = str(event.natal_context or "")
    if not context:
        return True
    natal = _monthly_clean_point(event.natal_body)
    if not natal:
        return True
    text_value = str(text or "")
    target = rf"(?:your\s+)?(?:natal\s+)?{re.escape(natal)}\b"
    placement_window = rf"{target}[^.!?]{{0,60}}"

    actual_sign_match = re.search(
        r"\b(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
        context, re.IGNORECASE,
    )
    stated_signs = re.findall(
        placement_window + r"\b(?:in|from)\s+(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
        text_value, re.IGNORECASE,
    )
    if stated_signs and actual_sign_match and any(
        sign.casefold() != actual_sign_match.group(1).casefold() for sign in stated_signs
    ):
        return False

    actual_house = re.search(r"\bhouse\s+(\d+)\b", context, re.IGNORECASE)
    house_words = {
        "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
        "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
    }
    stated_houses = re.findall(
        placement_window + r"\b(?:in\s+the\s+)?(?:(\d{1,2})(?:st|nd|rd|th)|"
        r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth))\s+house\b",
        text_value, re.IGNORECASE,
    )
    if stated_houses and not actual_house:
        return False
    if stated_houses and actual_house:
        for numeric, word in stated_houses:
            stated = int(numeric) if numeric else house_words[word.casefold()]
            if stated != int(actual_house.group(1)):
                return False
    if stated_houses and re.search(r"\b(?:provisional|approximate|estimated)\b", context, re.IGNORECASE):
        if not re.search(r"\b(?:provisional(?:ly)?|approximate(?:ly)?|estimated)\b", text_value, re.IGNORECASE):
            return False
    return True


def _monthly_text_uses_supplied_natal_detail(text: str, event: EventSummary) -> bool:
    """Require a supplied sign or house in chart-specific monthly prose when available."""
    context = str(event.natal_context or "")
    natal = _monthly_clean_point(event.natal_body)
    if not context or not natal:
        return True
    target = rf"(?:your\s+)?(?:natal\s+)?{re.escape(natal)}\b"
    placement_window = rf"{target}[^.!?]{{0,70}}"
    actual_sign = re.search(
        r"\b(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
        context, re.IGNORECASE,
    )
    actual_house = re.search(r"\bhouse\s+(\d+)\b", context, re.IGNORECASE)
    if not actual_sign and not actual_house:
        return True

    if actual_sign and re.search(
        placement_window + r"\b(?:in|from)\s+" + re.escape(actual_sign.group(1)) + r"\b",
        str(text or ""), re.IGNORECASE,
    ):
        return True

    if actual_house:
        house_words = {
            1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
            7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth",
        }
        number = int(actual_house.group(1))
        ordinal = re.escape(house_words.get(number, str(number)))
        number_pattern = rf"(?:{number}(?:st|nd|rd|th)?|{ordinal})"
        if re.search(
            placement_window + rf"\b(?:in\s+the\s+)?{number_pattern}\s+house\b",
            str(text or ""), re.IGNORECASE,
        ):
            return True
    return False


_MONTHLY_AREA_RELEVANCE = {
    "career_and_finance": r"\b(?:career|work|workload|profession|role|responsibilit\w*|public|income|money|resource\w*|spend\w*|pay|budget|financial|scope|deadline\w*|task\w*|commitment\w*|capacity|team|manager)\b",
    "love_and_romance": r"\b(?:relationship\w*|partner\w*|agreement\w*|mutual|expectation\w*|affection|trust|conversation|plan\w*|shared|romance|creative|enjoyment|pleasure)\b",
    "home_and_family": r"\b(?:home|household|family|living|domestic|relative\w*|parent\w*)\b",
    "health_and_routines": r"\b(?:routine\w*|daily|schedule|rest|sleep|health|energy|service|workday)\b",
    "growth_and_learning": r"\b(?:learn\w*|study|skill\w*|course\w*|communicat\w*|travel|perspective\w*|practice|feedback)\b",
    "inner_work": r"\b(?:reflect\w*|private|behind the scenes|assumption\w*|boundar\w*|inner|change|experiment\w*|quiet|question\w*|uncertain\w*|idea\w*)\b",
}

_MONTHLY_ACTION_RELEVANCE = {
    "career_and_finance": r"\b(?:role|workload|responsibilit\w*|deadline\w*|scope|income|pay|budget|task|support|manager|team|work arrangement)\b",
    "love_and_romance": r"\b(?:expectation\w*|agreement\w*|partner|conversation|boundary|listen|shared plan|commitment|romance|creative\w*|enjoyment|pleasure|shared interest|activity)\b",
    "home_and_family": r"\b(?:household|family|home|task|family arrangement|home routine|cost|schedule)\b",
    "health_and_routines": r"\b(?:routine|schedule|rest|sleep|energy|break|workload|appointment|recovery|health)\b",
    "growth_and_learning": r"\b(?:skill|course|study|practice|feedback|learning|reading|lesson|travel)\b",
    "inner_work": r"\b(?:assumption|evidence|reflect\w*|boundary|private|belief|decision|idea|uncertain\w*)\b",
}


def _monthly_general_area_text_is_specific(text: str, key: str) -> bool:
    pattern = _MONTHLY_AREA_RELEVANCE.get(key)
    return bool(pattern and re.search(pattern, str(text or ""), re.IGNORECASE))


def _monthly_action_is_area_specific(text: str, key: str) -> bool:
    """Require an action to name an object the reader can actually check in that area."""
    pattern = _MONTHLY_ACTION_RELEVANCE.get(key)
    return bool(pattern and re.search(pattern, str(text or ""), re.IGNORECASE))


def _monthly_area_prose_is_interpretive(text: str, key: str, event: EventSummary) -> bool:
    """Reject contact-name plus generic-advice copy that never interprets the chart link."""
    value = str(text or "")
    if not _monthly_text_uses_supplied_natal_detail(value, event):
        return False
    area_pattern = _MONTHLY_AREA_RELEVANCE.get(key)
    if key == "love_and_romance" and _section05_love_is_fifth_house_only(event):
        area_pattern = r"\b(?:romance|affection|creative\w*|enjoyment|pleasure|shared interest|love|attraction)\b"
    if area_pattern and not re.search(area_pattern, value, re.IGNORECASE):
        return False
    relation_pattern = (
        r"\b(?:connect\w*|link\w*|bring\w*|put\w*|ask\w*|call\w*|highlight\w*|"
        r"balance\w*|contrast\w*|support\w*|test\w*|press\w*|require\w*|"
        r"mean\w*|show\w*|make\w*|create\w*|expose\w*|combine\w*|shape\w*)\b"
    )
    return bool(re.search(relation_pattern, value, re.IGNORECASE))


def _monthly_cited_events(
    text: str,
    ids: Any,
    by_id: Dict[str, EventSummary],
    allowed_ids: Optional[set[str]] = None,
) -> set[str]:
    cited = {
        str(event_id) for event_id in ids
        if isinstance(event_id, str) and event_id in by_id
        and (allowed_ids is None or event_id in allowed_ids)
    } if isinstance(ids, list) else set()
    mentioned = {
        event_id for event_id in cited
        if _monthly_text_mentions_event(text, by_id[event_id])
        and _monthly_text_mentions_natal_context(text, by_id[event_id])
    }
    return mentioned if cited and mentioned == cited else set()


def _monthly_has_false_eclipse_activation(text: str, events: List[EventSummary]) -> bool:
    contextual = [event for event in events if _monthly_is_contextual_eclipse(event)]
    if not contextual:
        return False
    value = str(text or "")
    patterns = (
        r"\beclipse\s+your\s+natal\b",
        r"\beclipse(?:'s)?\s+(?:conjunct|conjunction|square|trine|sextile|opposes?|opposition|quincunx)\s+(?:your\s+)?natal\s+(?:sun|moon|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|chiron|ascendant|midheaven)\b",
        r"\beclipse\s+in\s+(?:your\s+)?natal\s+house\s+\d+\b",
    )
    return any(re.search(pattern, value, re.IGNORECASE) for pattern in patterns)


def _monthly_contextual_eclipse_is_unlabeled(text: str, events: List[EventSummary]) -> bool:
    """Require a calendar-context caveat when prose discusses an eclipse without a natal contact."""
    if not any(_monthly_is_contextual_eclipse(event) for event in events):
        return False
    value = str(text or "")
    if not re.search(r"\beclips(?:e|es)\b", value, re.IGNORECASE):
        return False
    context_label = re.search(
        r"\b(?:broad calendar (?:marker|context)|calendar (?:marker|context)|"
        r"not (?:a )?(?:selected )?(?:close )?(?:direct )?(?:natal )?(?:activation|contact)|"
        r"no close contact to a named natal point)\b",
        value,
        re.IGNORECASE,
    )
    return context_label is None


def _monthly_has_grammar_artifact(text: str) -> bool:
    value = str(text or "")
    if "\ufffd" in value or "**" in value:
        return True
    if sentence_quality_issues(value):
        return True
    if re.search(r"[,;](?=[A-Za-z])", value):
        return True
    # Catch LLM joins where an area lead is concatenated to a new sentence,
    # e.g. "For career and finances, The square ..." or "A separate For love...".
    # These passed the prior sentence-level checks and were visible in PDFs.
    if re.search(r"\bA\s+separate\s+For\b", value, re.IGNORECASE) or re.search(
        r",\s+The\s+(?:conjunction|opposition|square|trine|sextile|quincunx)\b",
        value,
    ):
        return True
    # Reject accidental mid-word capitalization (for example, "expressiOn")
    # and run-on aspect clauses where a second predicate follows a complete
    # "forms a square to ..." clause without punctuation or a connector.
    if re.search(r"\b[a-z]{4,}[A-Z][a-z]{1,}\b", value) or re.search(
        r"\bforms?\s+(?:an?\s+)?(?:conjunction|opposition|square|trine|sextile|quincunx)\s+to\b"
        r"[^.!?]{8,180}\s+\b(?:sets?|links?|brings?|asks?|offers?|supports?)\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        r"\bthe\s+(?:Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto)\b",
        value,
    ):
        return True
    # Avoid constructions that repeat the same focus in one sentence, e.g.
    # "brings emotional needs into sharper focus, bringing study plans into
    # focus". They are grammatical fragments but read like generated filler.
    if re.search(r"\bfocus,\s+bringing\b", value, re.IGNORECASE):
        return True
    if re.search(
        r"\bcompeting needs within emotional needs around wider plans\b|"
        r"\bfriction between growth and home and foundations\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(r"\b([A-Za-z]+)(?:\s+\1)+\b", value, re.IGNORECASE):
        return True
    planet = r"(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron)"
    if re.search(
        rf"\b{planet}\s+in\s+{planet}\b|\b(?:solar|lunar)\s+eclipse\s+your\s+natal\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        rf"\b{planet}(?:in|rules?|conjunction|conjunct|square|opposition|trine|sextile|quincunx)\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        r"\b(?:secondary progressed|solar[- ]arc directed)\s*:|"
        r"\b(?:the\s+)?secondary progression\s+of\b|"
        r"\b(?:the\s+)?solar[- ]arc\s+of\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        rf"\b{planet}\s+(?:conjunction|opposition|square|trine|sextile|quincunx)\s+(?:to\s+)?(?:your\s+)?natal\s+{planet}\b"
        r"|\bYour\s+(?:secondary progression|solar[- ]arc direction|solar[- ]return chart)\s+of\b",
        value,
        re.IGNORECASE,
    ):
        return True

    # Planet themes and area names can themselves contain "and". Reject the
    # concatenations that read like joined internal labels, e.g. "self-direction
    # and duties and limits" or "career and finances and growth and learning".
    if re.search(
        r"\b(?:self-direction|emotional needs|communication|initiative|growth|"
        r"independence|ideals|confidence|shared power|a personal priority)\s+and\s+"
        r"(?:duties and limits|values and agreements)\b|"
        r"\b(?:duties and limits|values and agreements)\s+and\s+"
        r"(?:self-direction|emotional needs|communication|initiative|growth|"
        r"independence|ideals|confidence|shared power|a personal priority)\b|"
        r"\b(?:duties and limits|values and agreements)\s+and\s+"
        r"(?:emotional needs|initiative|communication|confidence|a personal priority)\b|"
        r"\b(?:both\s+)?values and agreements and\b|"
        r"\b(?:both\s+)?duties and limits and\b",
        value,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        r"\b(self-direction|emotional needs|communication|initiative|growth|"
        r"independence|ideals|confidence|shared power)\s+and\s+\1\b",
        value,
        re.IGNORECASE,
    ):
        return True
    compound_areas = (
        r"career and finances|love and relationships|home and family|"
        r"health and routines|growth and learning|inner work and innovation"
    )
    return bool(re.search(
        rf"\b(?:{compound_areas})\s+and\s+(?:{compound_areas})\b",
        value,
        re.IGNORECASE,
    ))


def _monthly_has_formulaic_area_bridge(text: str) -> bool:
    """Catch area-first house summaries that state a generic link without interpreting it."""
    value = str(text or "")
    return bool(re.search(
        r"\bFor\s+[^,]{2,55},\s+(?:your\s+)?"
        r"(?:\d{1,2}(?:st|nd|rd|th)\s+house|house\s+\d{1,2})"
        r"\b[^.!?]{0,110}\bconnects?\b[^.!?]{0,90}\bwith\b",
        value,
        re.IGNORECASE,
    ))


def _monthly_has_generic_filler(text: str) -> bool:
    """Reject placeholder advice that adds no month- or area-specific value."""
    return bool(re.search(
        r"\breview the related plans and commitments before making changes\b|"
        r"\breview the related plans and commitments\b|"
        r"\bchoose one manageable next step\b|"
        r"\bcentral emphasis is\b|"
        r"\btogether, these contacts put\b|"
        r"\btogether, they link\b|"
        r"\buse this symbolic link to review one practical choice\b|"
        r"\bthis (?:demanding|supportive|cooperative|challenging) contact\b|"
        r"\bthis contact (?:may|can) (?:bring|place|put) .*? into focus\b|"
        r"\bmakes both .{3,100} relevant at once\b|"
        r"\bselected contacts touch .{3,120} separately\b|"
        r"\binto the same decision\b|"
        r"\bconsider how a choice in one area affects the time or resources available for the other\b|"
        r"\btaken together, these contacts connect\b|"
        r"\bgive .{2,80} a clear first step, then schedule a separate check for .{2,100}\b|"
        r"\bkeep the two decisions distinct so one does not crowd out the other\b|"
        r"\btogether, the selected contacts return attention to .{2,100} from two directions\b|"
        r"\bcompare what has changed between the dates before adjusting your next step\b|"
        r"\bspecific point to consider\b|"
        r"\ba separate focus follows for\b|"
        r"\buse the two threads to choose one decision to clarify\b|"
        r"\bone practical condition to check before committing\b|"
        r"\bcheck which assumptions need checking before you act\b|"
        r"\b(?:can|could|may) help a personal priority work with\b|"
        r"\buse this link when weighing\b|"
        r"\bmakes the connection between .{3,120} more noticeable\b|"
        r"\bbrings (?:the )?connection between .{3,120} into focus\b",
        str(text or ""),
        re.IGNORECASE,
    ))


def _monthly_normalize_editorial_artifacts(text: Any) -> str:
    """Repair short editorial artifacts that can survive generated-copy QA."""
    value = str(text or "")
    # LLM output can leak markdown emphasis into a ReportLab paragraph. Strip
    # only the marker characters and retain the customer's words.
    value = value.replace("**", "")
    # Repair Unicode replacement characters introduced in possessives (for
    # example ``Jupiter�s``) and punctuation joins (``matter�such as``).
    value = re.sub(r"(?<=[A-Za-z])\ufffd(?=[sS]\b)", "'", value)
    value = re.sub(r"\s*\ufffd\s*", ", ", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"([,;])(?=[A-Za-z])", r"\1 ", value)
    value = re.sub(
        r"\bFor\s+[^,]{2,48},\s+(?=In\s+(?:the\s+)?(?:secondary progression|solar[- ]arc direction))",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\b(?:Before acting,\s*)?check which assumptions need checking before you act\b",
        lambda match: (
            "Review the assumptions against current information before acting"
            if match.group(0)[:1].isupper()
            else "review the assumptions against current information before acting"
        ),
        value,
        flags=re.IGNORECASE,
    )
    # Repair two awkward area-bridge constructions seen in generated monthly
    # prose. Keep the underlying symbolic point, but express it in plain terms.
    value = re.sub(
        r"\bbalance competing needs within emotional needs around wider plans\b",
        "balance wider plans with your emotional needs",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\bfriction between growth and home and foundations\b",
        "tension between growth and the needs of home and family",
        value,
        flags=re.IGNORECASE,
    )
    # This boilerplate was repeated in nearly every monthly overview. Remove
    # the low-information wrap-up while retaining the preceding chart-specific
    # contacts and life-area explanations.
    value = re.sub(
        r"\s*The selected contacts touch\b[^.!?]{3,180}\bseparately\s*\.\s*"
        r"Set a priority for each, then check which deadline or commitment comes first\s*\.?",
        "",
        value,
        flags=re.IGNORECASE,
    )
    # Remove a repeated two-sentence wrap-up that adds no chart-specific
    # interpretation after the dated contacts have already been explained.
    # The same wording appeared in many month overviews and made the chapters
    # feel templated even when their evidence differed.
    value = re.sub(
        r"\s*Taken together, these contacts connect\b[^.!?]{3,260}[.!?]\s*"
        r"Consider how a choice in one area affects the time or resources available for the other\s*[.!?]?",
        "",
        value,
        flags=re.IGNORECASE,
    )

    # Repair noun-phrase fragments produced when a timing lead-in is followed
    # by a possessive aspect label and a period (for example, "At the verified
    # contact on March 15, Saturn's sextile to your natal North Node."). Keep
    # the timing qualification and chart target, but make the relation a full
    # sentence. Sampled dates remain explicitly observations, not exact hits.
    aspect_phrases = {
        "conjunction": ("a conjunction with", "a conjunction with"),
        "opposition": ("an opposition to", "an opposition to"),
        "square": ("a square to", "a square to"),
        "trine": ("a trine to", "a trine to"),
        "sextile": ("a sextile to", "a sextile to"),
        "quincunx": ("a quincunx to", "a quincunx to"),
    }
    fragment = re.compile(
        r"(?<![A-Za-z])(?P<lead>At the verified contact on|Around the sampled observation on|"
        r"Around the closest daily approach on|Near the closest daily approach on|On)\s+"
        r"(?P<date>[^,]+),\s*"
        r"(?P<method>in (?:the )?(?:secondary progression|solar[- ]arc direction),\s*)?"
        r"(?P<body>(?:(?:secondary progressed|solar[- ]arc directed)\s+)?"
        r"(?:North Node|South Node|[A-Za-z][A-Za-z-]*))"
        r"['’]s\s+(?P<aspect>conjunction|opposition|square|trine|sextile|quincunx)\s+"
        r"to your natal (?P<target>"
        r"(?:North Node|South Node|Midheaven|Descendant|Ascendant|Sun|Moon|Mercury|Venus|Mars|"
        r"Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|IC|MC)"
        r"(?:\s+in\s+(?:Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces))?"
        r"(?:,?\s+(?:in\s+)?(?:the\s+|your\s+)?\d+(?:st|nd|rd|th)\s+house"
        r"(?:\s+of\s+[A-Za-z][A-Za-z ,&-]*)?)?)"
        r"(?![^.!?]*\b(?:can|could|may|might|will|would|offers?|supports?|brings?|creates?|asks?|"
        r"highlights?|points?|helps?|emphasizes?|requires?)\b)\.",
        re.IGNORECASE,
    )

    def repair_timed_fragment(match: re.Match[str]) -> str:
        lead = match.group("lead")
        date = match.group("date").strip()
        method = (match.group("method") or "").strip()
        body = match.group("body").strip()
        aspect = match.group("aspect").casefold()
        target = match.group("target").strip()
        phrase = aspect_phrases[aspect][0]
        if lead.casefold().startswith("at the verified"):
            timing = f"At the verified contact on {date}, "
            predicate = f"forms {phrase}"
        elif lead.casefold().startswith("around the sampled"):
            timing = f"At a sampled observation on {date}, "
            predicate = f"was observed within orb of {phrase}"
        elif "closest daily approach" in lead.casefold():
            timing = f"Near the closest daily approach on {date}, "
            predicate = f"was near {phrase}"
        else:
            timing = f"On {date}, "
            predicate = f"forms {phrase}"
        method_prefix = f"{method} " if method else ""
        return f"{timing}{method_prefix}{body} {predicate} your natal {target}."

    value = fragment.sub(repair_timed_fragment, value)

    # Replace a legacy progression lead-in that reads like a data label rather
    # than prose. Keep the method, body, aspect, angle, and approximate timing.
    progression_overview = re.compile(
        r"A\s+(?P<method>secondary progression|solar[- ]arc direction),\s*"
        r"(?P<body>Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron)\s+"
        r"(?P<aspect>conjunction|opposition|square|trine|sextile|quincunx)\s+"
        r"your\s+(?P<sign>Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\s+"
        r"(?P<angle>Midheaven|Ascendant|Descendant|IC),\s*is observed near\s+"
        r"(?P<date>[^;,.]+);\s*treat it as a longer-term career-development signal,\s*not a transit pass\.",
        re.IGNORECASE,
    )
    value = progression_overview.sub(
        lambda match: (
            f"The {match.group('method').casefold()} places the {match.group('body')} in a "
            f"{match.group('aspect').casefold()} to your {match.group('sign')} "
            f"{match.group('angle')}; its closest daily approach was observed near "
            f"{match.group('date').strip()}, with exact timing unverified. Read it as "
            "long-term context, not a transit pass."
        ),
        value,
    )
    value = re.sub(
        r"\b(?:A separate chart link|Another chart-linked contact)\s*:\s*",
        "Also, ",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\bAlso,\s+(On|At|Around|Near|In|By)\b",
        lambda match: f"Also, {match.group(1).casefold()}",
        value,
    )

    # A legacy progression fallback described the method as a possessive
    # subject ("Your Secondary progression of Jupiter conjunct natal Mercury
    # ... is closest by daily observation"). State the calculated method and
    # its approximate timing directly, without turning it into an exact date.
    progression_fragment = re.compile(
        r"Your secondary progression of (?P<body>[A-Za-z][A-Za-z-]*)\s+"
        r"(?P<aspect>conjunct|opposite|square|trined|sextiled|quincunx)\s+natal\s+"
        r"(?P<target>[^,]+),\s*in your (?P<house>\d+(?:st|nd|rd|th)) house,\s*"
        r"is closest by daily observation on (?P<date>[^.!?]+)\.",
        re.IGNORECASE,
    )
    progression_aspects = {
        "conjunct": "a conjunction with", "opposite": "an opposition to",
        "square": "a square to", "trined": "a trine to",
        "sextiled": "a sextile to", "quincunx": "a quincunx to",
    }
    value = progression_fragment.sub(
        lambda match: (
            f"The secondary progressed {match.group('body')} was near "
            f"{progression_aspects[match.group('aspect').casefold()]} your natal "
            f"{match.group('target').strip()} in your {match.group('house')} house "
            f"at the closest daily approach on {match.group('date').strip()}; exact contact timing was not verified."
        ),
        value,
    )
    return re.sub(r"\s+([,.;:!?])", r"\1", value).strip()


def _normalize_monthly_reader_story_copy(month: MonthlySection) -> None:
    """Apply safe editorial cleanup to every displayed Section 05 narrative."""
    month.overview = _monthly_normalize_editorial_artifacts(month.overview)
    for field in (
        "career_and_finance", "love_and_romance", "home_and_family",
        "health_and_routines", "growth_and_learning", "inner_work",
        "rituals_and_journal", "reflection_prompt",
    ):
        current = getattr(month, field, None)
        if isinstance(current, str) and current:
            setattr(month, field, _monthly_normalize_editorial_artifacts(current))
    story = month.reader_story
    if not story:
        return
    revised_primary = [
        activation.model_copy(update={
            "interpretation": _monthly_normalize_editorial_artifacts(activation.interpretation),
            "evidence": activation.evidence.model_copy(update={
                "interpretation": _monthly_normalize_editorial_artifacts(activation.interpretation),
            }),
        })
        for activation in story.primary_activations or []
    ]
    revised_secondary = [
        activation.model_copy(update={
            "interpretation": _monthly_normalize_editorial_artifacts(activation.interpretation),
            "evidence": activation.evidence.model_copy(update={
                "interpretation": _monthly_normalize_editorial_artifacts(activation.interpretation),
            }),
        })
        for activation in story.secondary_dates or []
    ]
    revised_areas = [
        area.model_copy(update={
            "interpretation": _monthly_normalize_editorial_artifacts(area.interpretation),
            "practical_action": _monthly_normalize_editorial_artifacts(area.practical_action),
        })
        for area in story.life_areas or []
    ]
    revised_actions = [
        action.model_copy(update={"text": _monthly_normalize_editorial_artifacts(action.text)})
        for action in story.practical_actions or []
    ]
    month.reader_story = story.model_copy(update={
        "headline": _monthly_normalize_editorial_artifacts(story.headline),
        "opportunity": _monthly_normalize_editorial_artifacts(story.opportunity),
        "area_for_care": _monthly_normalize_editorial_artifacts(story.area_for_care),
        "primary_activations": revised_primary,
        "secondary_dates": revised_secondary,
        "life_areas": revised_areas,
        "practical_actions": revised_actions,
    })


def _monthly_action_mentions_event(text: str, event: EventSummary) -> bool:
    value = str(text or "")
    if _monthly_text_mentions_event(value, event):
        return True
    if any(re.search(pattern, value, re.IGNORECASE) for pattern in (
        rf"\b{event.date.year}-{event.date.month:02d}-{event.date.day:02d}\b",
        rf"\b{event.date.strftime('%b')}\.?\s+0?{event.date.day}(?:,?\s+{event.date.year})?\b",
        rf"\b{event.date.strftime('%B')}\s+0?{event.date.day}(?:,?\s+{event.date.year})?\b",
    )):
        return True
    if _monthly_is_contextual_eclipse(event):
        label = _monthly_eclipse_label(event)
        return label == "eclipse" or label in value.casefold()
    if _monthly_is_contextual_calendar(event):
        return _monthly_calendar_label(event) in value.casefold()
    transit = _monthly_clean_point(event.transit_body)
    aspect = str(event.aspect or "").strip()
    return bool(
        transit and aspect and transit.casefold() in value.casefold()
        and aspect.casefold() in value.casefold()
    )


def _monthly_action_has_unselected_date(text: str, events: List[EventSummary]) -> bool:
    value = str(text or "")
    date_pattern = re.compile(
        r"\b(?:(?P<iso>\d{4}-\d{2}-\d{2})|"
        r"(?P<month>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?\s+(?P<day>\d{1,2})(?:,?\s+(?P<year>\d{4}))?)\b",
        re.IGNORECASE,
    )
    matches = list(date_pattern.finditer(value))
    if not matches:
        return False
    allowed = {(event.date.month, event.date.day, event.date.year) for event in events}
    for match in matches:
        if match.group("iso"):
            try:
                cited = dt.date.fromisoformat(match.group("iso"))
            except ValueError:
                return True
            if (cited.month, cited.day, cited.year) not in allowed:
                return True
            continue
        try:
            month_number = dt.datetime.strptime(match.group("month")[:3].title(), "%b").month
            day_number = int(match.group("day"))
            year_value = int(match.group("year")) if match.group("year") else None
            dt.date(year_value or events[0].date.year, month_number, day_number)
        except (TypeError, ValueError, IndexError):
            return True
        if not any(
            month == month_number and day == day_number and (year_value is None or year == year_value)
            for month, day, year in allowed
        ):
            return True
    return False


def _monthly_event_sources(events: List[EventSummary], month_key: str = "") -> List[str]:
    sources = []
    for event in events:
        record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        area_facts = [
            str(reason)
            for link in record.get("annual_area_links") or [] if isinstance(link, dict)
            for reason in link.get("reasons") or [] if reason
        ]
        directional_contact = ""
        if event.transit_body and event.natal_body and event.aspect:
            directional_contact = (
                f"transiting {_annual_reader_point_name(event.transit_body)} {event.aspect} "
                f"natal {_annual_reader_point_name(event.natal_body)}"
            )
        sources.append(" ".join((
            f"{event.date.isoformat()}:", directional_contact,
            _annual_reader_text(event.natal_context), _annual_reader_text(event.raw_note),
            *area_facts,
        )))
    if month_key:
        sources.append(str(month_key))
    return sources


def _monthly_prose_is_grounded(
    text: str, events: List[EventSummary], month_key: str = ""
) -> bool:
    clean = str(text or "").strip()
    return (
        bool(clean)
        and not contains_internal_id(clean)
        and not unsupported_astrology_facts(clean, _monthly_event_sources(events, month_key))
    )


def _evidence_linked_month_area(
    text: str,
    theme: str,
    events: List[EventSummary],
    *,
    overview: bool = False,
    month_key: str = "",
    western_reader_friendly: bool = False,
) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if not events:
        if overview:
            return (
                _fallback_western_month_overview(month_key, events)
                if western_reader_friendly else _fallback_month_overview(month_key, events)
            )
        return _fallback_month_area(
            theme, month_key=month_key, western_reader_friendly=western_reader_friendly,
        )
    evidence_linked = (
        not _month_text_mentions_contact(clean, events)
        or not _monthly_prose_is_grounded(clean, events, month_key)
    )
    area_key = ""
    if western_reader_friendly:
        if overview:
            evidence_linked = evidence_linked or not any(
                not _monthly_is_contextual_calendar(event)
                and _monthly_text_uses_supplied_natal_detail(clean, event)
                for event in events
            )
        else:
            area_key_by_title = {
                "career and finances": "career_and_finance",
                "love and relationships": "love_and_romance",
                "home and family": "home_and_family",
                "health and routines": "health_and_routines",
                "growth and learning": "growth_and_learning",
                "inner work": "inner_work",
            }
            area_key = area_key_by_title.get(str(theme or "").casefold())
            evidence_linked = evidence_linked or (
                not area_key or not any(
                    _monthly_area_prose_is_interpretive(clean, area_key, event)
                    for event in events
                    if not _monthly_is_contextual_calendar(event)
                )
            )
    if evidence_linked:
        if overview:
            return (
                _fallback_western_month_overview(month_key, events)
                if western_reader_friendly else _fallback_month_overview(month_key, events)
            )
        return _fallback_month_area(
            theme, events, month_key=month_key,
            western_reader_friendly=western_reader_friendly, area_key=area_key,
        )
    return clean


def _monthly_theme_labels(events: List[EventSummary]) -> List[str]:
    labels = {
        "career": "Career and public life",
        "money": "Money and resources",
        "love": "Relationships",
        "home_family": "Home and family",
        "community_goals": "Friends and future goals",
        "creativity_children": "Creativity and self-expression",
        "health_routines": "Health and routines",
        "mindset_communication": "Communication and mindset",
        "study_travel": "Learning and travel",
        "inner_spiritual": "Inner growth",
        "innovation": "Change and innovation",
        "general": "General priorities",
    }
    counts: Dict[str, int] = {}
    for event in events:
        if _monthly_is_contextual_calendar(event):
            continue
        key = (event.section or "general").casefold()
        label = labels.get(key, key.replace("_", " ").title())
        counts[label] = counts.get(label, 0) + 1
    return [label for label, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:4]]


_SECTION05_AREA_TITLES = {
    "career_and_finance": "Career and finances",
    "love_and_romance": "Love and relationships",
    "home_and_family": "Home and family",
    "health_and_routines": "Health and routines",
    "growth_and_learning": "Growth and learning",
    "inner_work": "Inner work and innovation",
}

_SECTION05_TOPIC_TO_AREA = {
    "career": "career_and_finance", "money": "career_and_finance",
    "love": "love_and_romance", "home_family": "home_and_family",
    "health_routines": "health_and_routines", "study_travel": "growth_and_learning",
    "mindset_communication": "growth_and_learning", "creativity_children": "growth_and_learning",
    "community_goals": "growth_and_learning", "inner_spiritual": "inner_work",
    "innovation": "inner_work",
}

_SECTION05_ANNUAL_AREA_TO_MONTHLY = {
    "career": "career_and_finance", "finance": "career_and_finance",
    "love": "love_and_romance", "family": "home_and_family",
    "health": "health_and_routines", "personal_growth": "growth_and_learning",
}


def _section05_fallback_action_area_key(event: EventSummary) -> str:
    """Choose fallback action wording that stays aligned with the event reading.

    The event's primary topic is an editorial focus already attached to the
    calculated event. Use it to choose the action vocabulary, while leaving
    chart-evidence scoring and life-area eligibility to
    ``_section05_area_relevance``. Direct contacts to chart angles keep their
    defined subject even if a broad topic label differs.
    """
    angle_area = _monthly_direct_angle_area_key(event)
    if angle_area:
        return angle_area

    topic = re.sub(r"[^a-z0-9]+", "_", str(event.section or "").casefold()).strip("_")
    mapped_topic = _SECTION05_TOPIC_TO_AREA.get(topic)
    if mapped_topic:
        return mapped_topic
    if topic in _SECTION05_AREA_TITLES:
        return topic

    return max(
        _SECTION05_AREA_TITLES,
        key=lambda key: _section05_area_relevance(event, key),
    )


def _section05_house_directly_supports_area(house_number: int, area: str) -> bool:
    # The sixth house covers both daily employment/service and health routines.
    if house_number == 6 and area in {"career_and_finance", "health_and_routines"}:
        return True
    # An 11th-house contact can describe networks, groups, gains, or long-term
    # aims. It does not by itself establish a learning/course activation.
    if house_number == 11 and area == "growth_and_learning":
        return False
    return _MONTHLY_HOUSE_AREA.get(house_number) == area


def _section05_annual_link_houses(event: EventSummary, annual_area: str) -> set[int]:
    """Return house numbers explicitly backing an annual-to-monthly area link."""
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    houses: set[int] = set()
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict) or str(link.get("area") or "").casefold() != annual_area:
            continue
        linked = link.get("linked_houses")
        if isinstance(linked, (list, tuple, set)):
            for value in linked:
                try:
                    houses.add(int(value))
                except (TypeError, ValueError, OverflowError):
                    continue
        # Older evidence records do not have the normalized field. Recover
        # only houses stated in their calculated occupation/rulership reasons.
        if not linked:
            for reason in link.get("reasons") or []:
                for match in re.finditer(r"\b(?:in|rules) house (\d{1,2})\b", str(reason), re.IGNORECASE):
                    try:
                        houses.add(int(match.group(1)))
                    except (TypeError, ValueError, OverflowError):
                        continue
    return houses


def _section05_love_is_fifth_house_only(event: EventSummary) -> bool:
    houses = _section05_annual_link_houses(event, "love")
    context_house = re.search(r"\bhouse\s+(\d{1,2})\b", str(event.natal_context or ""), re.IGNORECASE)
    if context_house:
        houses.add(int(context_house.group(1)))
    if 5 not in houses or 7 in houses:
        return False
    point = re.sub(r"[^a-z0-9]+", "", str(event.natal_body or "").casefold())
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    has_seventh_house_topic = any(
        re.fullmatch(r"house[_\s-]*7", str(link.get("topic") or ""), re.IGNORECASE)
        for link in record.get("focus_links") or [] if isinstance(link, dict)
    )
    return not (
        (context_house and int(context_house.group(1)) == 7)
        or point in {"descendant", "dsc"}
        or has_seventh_house_topic
    )


def _section05_fifth_house_love_claim_is_qualified(text: str) -> bool:
    """Reject 5th-house-only links written as 7th-house partnership evidence."""
    value = str(text or "")
    if not re.search(
        r"\b(?:agreement|partnership|one-to-one|client|relationship|partner|commitment|shared responsibility)\w*\b",
        value, re.IGNORECASE,
    ):
        return False
    return not bool(re.search(
        r"\b(?:not|without|doesn['’]?t|does\s+not|rather\s+than|separate(?:ly)?)\b"
        r"[^.!?]{0,110}\b(?:agreement|partnership|one-to-one|client|relationship|partner|commitment|shared responsibility)\w*\b",
        value,
        re.IGNORECASE,
    ))


def _section05_area_relevance(event: EventSummary, area: str) -> int:
    """Rank a contact's chart-derived connection to one life area.

    The score is an internal relevance tier, not a forecast-strength or outcome
    score. Direct house/angle links outrank broad topic and planet associations.
    """
    if _monthly_is_contextual_calendar(event):
        return 0
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    natal_point = re.sub(r"[^a-z]", "", str(event.natal_body or "").casefold())
    angle_area = {
        "midheaven": "career_and_finance", "mc": "career_and_finance",
        "descendant": "love_and_romance", "dsc": "love_and_romance",
        "imumcoeli": "home_and_family", "ic": "home_and_family",
    }.get(natal_point)
    if angle_area:
        # A contact to an angle has a defined direct subject. Do not let a
        # broad legacy topic or unrelated area-link tag reclassify an IC/MC
        # contact in a life-area card.
        return 4 if angle_area == area else 0

    score = 0
    house_match = re.search(r"\bhouse\s+(\d{1,2})\b", str(event.natal_context or ""), re.IGNORECASE)
    if house_match:
        house_number = int(house_match.group(1))
        if _section05_house_directly_supports_area(house_number, area):
            score = max(score, 2 if "provisional" in str(event.natal_context).casefold() else 4)

    for link in record.get("focus_links") or []:
        if not isinstance(link, dict):
            continue
        topic = str(link.get("topic") or "").casefold().strip()
        # Primary topic labels are broad event classifications and can be
        # driven by generic planet keywords. They are not sufficient evidence
        # to assign a life-area card. A calculated natal-house link below is.
        house_link = re.fullmatch(r"house[_\s-]*(\d{1,2})", topic)
        if house_link and _section05_house_directly_supports_area(int(house_link.group(1)), area):
            score = max(score, 2)

    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        linked_area = _SECTION05_ANNUAL_AREA_TO_MONTHLY.get(
            str(link.get("area") or "").casefold()
        )
        if linked_area == area:
            try:
                link_rank = int(link.get("priority_rank") or 0)
            except (TypeError, ValueError, OverflowError):
                link_rank = 0
            score = max(score, min(3, max(1, link_rank)))
    return score


def _section05_area_basis_links(event: EventSummary, area: str) -> List[Dict[str, Any]]:
    """Return direct natal house/rulership links supporting a monthly area."""
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    links = []
    for link in record.get("annual_area_links") or []:
        if not isinstance(link, dict):
            continue
        monthly_area = _SECTION05_ANNUAL_AREA_TO_MONTHLY.get(
            str(link.get("area") or "").casefold()
        )
        try:
            priority = int(link.get("priority_rank") or 0)
        except (TypeError, ValueError, OverflowError):
            priority = 0
        if monthly_area == area and priority >= 2:
            links.append({
                "priority_rank": priority,
                "linked_houses": sorted(_section05_annual_link_houses(event, str(link.get("area") or ""))),
                "reasons": [str(reason) for reason in link.get("reasons") or [] if reason],
            })
    return links


def _section05_area_rulership_bridge(event: EventSummary, area: str) -> str:
    """Explain an indirect house-ruler link when the contacted planet is elsewhere."""
    if not area:
        return ""
    context = str(event.natal_context or "")
    natal_house_match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
    if natal_house_match and _section05_house_directly_supports_area(int(natal_house_match.group(1)), area):
        return ""
    target = _monthly_clean_point(event.natal_body)
    for link in _section05_area_basis_links(event, area):
        for reason in link.get("reasons") or []:
            match = re.search(
                r"\bNatal\s+([A-Za-z]+)\s+rules\s+house\s+(\d{1,2})\b",
                str(reason), re.IGNORECASE,
            )
            if not match or _monthly_clean_point(match.group(1)).casefold() != target.casefold():
                continue
            house_number = int(match.group(2))
            if house_number not in _MONTHLY_HOUSE_THEMES:
                continue
            natal_house = int(natal_house_match.group(1)) if natal_house_match else None
            ruled_house_focus = {
                2: "income", 3: "communication", 4: "home life",
                5: "romance, creativity and enjoyment", 6: "work routines", 7: "partnerships",
                8: "shared resources", 9: "learning", 10: "career",
                11: "networks", 12: "private work",
            }.get(house_number, _MONTHLY_HOUSE_THEMES[house_number])
            area_bridge = {
                "health_and_routines": "daily routines",
                "love_and_romance": "relationship agreements",
                "home_and_family": "home responsibilities",
                "growth_and_learning": "learning plans",
                "inner_work": "private priorities",
            }.get(area)
            if area == "love_and_romance" and _section05_love_is_fifth_house_only(event):
                area_bridge = "romance, affection and shared enjoyment"
            if area == "career_and_finance":
                area_bridge = {
                    2: "income and personal resources",
                    6: "daily work and service",
                    8: "shared resources and financial obligations",
                    10: "career responsibilities and public role",
                    11: "professional networks and gains",
                }.get(house_number, "work and financial priorities")
            area_bridge = area_bridge or "this area of life"
            source_house = f"{_ordinal(natal_house)}-house " if natal_house is not None else ""
            ruler_subject = f"the {target}" if target.casefold() in {"sun", "moon"} else target
            compact_source = {
                1: "self-direction", 2: "resources and values",
                3: "communication themes", 4: "home concerns",
                5: "creative expression", 6: "work routines",
                7: "relationship agreements", 8: "shared obligations",
                9: "learning and wider aims", 10: "career responsibilities",
                11: "networks and longer-term aims", 12: "private work and behind-the-scenes commitments",
            }.get(natal_house, "natal themes")
            house_label = f"{_ordinal(house_number)} house"
            source = f"{source_house}{compact_source}"
            templates = (
                f"{ruler_subject} also rules the {house_label} of {ruled_house_focus}, connecting its {source} to {area_bridge}.",
                f"{ruler_subject} rules the {house_label} of {ruled_house_focus}, and that rulership links its {source} with {area_bridge}.",
                f"Through its rulership of the {house_label} of {ruled_house_focus}, {ruler_subject} links its {source} with {area_bridge}.",
                f"The {area_bridge} theme connects with {ruler_subject}'s {source} because {ruler_subject} rules the {house_label} of {ruled_house_focus}.",
                f"Because {ruler_subject} rules the {house_label} of {ruled_house_focus}, consider its {source} alongside {area_bridge}.",
                f"{ruler_subject} rules the {house_label} of {ruled_house_focus}; that link ties its {source} to {area_bridge}.",
            )
            try:
                month_index = (event.date.month - 1) if event.date else 0
            except (AttributeError, TypeError, ValueError):
                month_index = 0
            area_offsets = {
                "career_and_finance": 0, "love_and_romance": 1,
                "home_and_family": 2, "health_and_routines": 3,
                "growth_and_learning": 4, "inner_work": 5,
            }
            template_index = (month_index + area_offsets.get(area, 0)) % len(templates)
            return templates[template_index]
    return ""


def _monthly_area_explains_rulership_bridge(text: str, event: EventSummary, area: str) -> bool:
    bridge = _section05_area_rulership_bridge(event, area)
    if not bridge:
        return True
    target = _monthly_clean_point(event.natal_body)
    rulership_house = None
    for link in _section05_area_basis_links(event, area):
        for reason in link.get("reasons") or []:
            match = re.search(
                r"\bNatal\s+([A-Za-z]+)\s+rules\s+house\s+(\d{1,2})\b",
                str(reason), re.IGNORECASE,
            )
            if match and _monthly_clean_point(match.group(1)).casefold() == target.casefold():
                rulership_house = int(match.group(2))
                break
        if rulership_house is not None:
            break
    if rulership_house is None:
        return True
    house_forms = rf"(?:{rulership_house}(?:st|nd|rd|th)?|{_ordinal(rulership_house)})"
    natal_context = str(event.natal_context or "")
    natal_house_match = re.search(r"\bhouse\s+(\d{1,2})\b", natal_context, re.IGNORECASE)
    natal_house = int(natal_house_match.group(1)) if natal_house_match else None
    source_terms = {
        1: r"self.direction|personal approach|identity",
        2: r"income|resources|values",
        3: r"communication|learning|exchange",
        4: r"home|family|foundations",
        5: r"creativ|self.expression|pleasure",
        6: r"daily work|routines|service|workday",
        7: r"partnership|agreement|client",
        8: r"shared resources|obligations|significant change",
        9: r"learning|travel|wider perspective",
        10: r"career|public role|responsibilit|reputation",
        11: r"network|team|longer.term aim",
        12: r"private work|behind the scenes|reflection",
    }.get(natal_house, r"natal themes|chart themes")
    area_terms = {
        "career_and_finance": r"career|work|workload|employment|role|daily dut|routine|income|resource|pay|cost|budget|shared financ|financial obligation|network|gain",
        "health_and_routines": r"health|routine|schedule|rest|recovery|daily work",
        "love_and_romance": r"relationship|agreement|partner|expectation|mutual",
        "home_and_family": r"home|family|household|domestic",
        "growth_and_learning": r"learning|communication|course|study|skill",
        "inner_work": r"private|reflection|assumption|personal",
    }.get(area, r"practical|life area")
    if area == "love_and_romance" and _section05_love_is_fifth_house_only(event):
        area_terms = r"romance|affection|creativ\w*|enjoyment|pleasure|shared interest|love|attraction"
    return bool(
        target
        and re.search(rf"\b{re.escape(target)}\b", text, re.IGNORECASE)
        and re.search(rf"\b{house_forms}\s+house\b", text, re.IGNORECASE)
        and re.search(r"\b(?:rule|rules|ruler|link\w*|connect\w*|bridge|because|through)\b", text, re.IGNORECASE)
        and re.search(source_terms, text, re.IGNORECASE)
        and re.search(area_terms, text, re.IGNORECASE)
    )


def _monthly_event_orb(event: EventSummary) -> Optional[float]:
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    value = record.get("orb_degrees", record.get("orb"))
    if value is None:
        match = re.search(
            r"\borb(?:\s+of)?\s*[:=]?\s*(\d+(?:\.\d+)?)",
            str(event.raw_note or ""), re.IGNORECASE,
        )
        value = match.group(1) if match else None
    try:
        orb = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(0.0, orb) if math.isfinite(orb) else None


def _monthly_event_timing_quality(event: EventSummary) -> str:
    """Return timing provenance without treating a close orb as an exact pass."""
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    quality = str(record.get("timing_quality") or "").casefold()
    allowed = {
        "verified_exact", "chart_snapshot", "closest_daily_approach",
        "sampled_within_orb", "unverified",
    }
    if quality in allowed:
        return quality
    event_type = str(
        record.get("source_event_type") or record.get("event_type") or event.event_type or ""
    ).casefold()
    if event_type in {"solar_return", "solar_return_aspect"}:
        return "chart_snapshot"
    if record.get("exact_contact_verified") is True:
        return "verified_exact"
    contact_timing = str(record.get("contact_timing") or "").casefold()
    if contact_timing in {"closest_daily_approach", "sampled_within_orb"}:
        return contact_timing
    if record.get("exact_contact_verified") is False:
        return "sampled_within_orb"
    return "unverified"


def _monthly_recurrence_review_note(
    event: EventSummary,
    prior_date: Optional[dt.date],
) -> str:
    """Make a later selected occurrence useful without overstating its timing."""
    if not prior_date or not event.date or prior_date >= event.date:
        return ""
    earlier = _monthly_full_date_label(prior_date)
    if _monthly_event_timing_quality(event) == "verified_exact":
        return (
            f"This verified contact is a review point after the earlier selected timing on {earlier}; "
            "compare what has changed before revising the plan."
        )
    return (
        f"This later selected timing point follows the one on {earlier}; compare what has changed "
        "before revising the plan."
    )


def _monthly_repeated_contact_meaning(
    event: EventSummary,
    *,
    prior_date: Optional[dt.date],
    area: str = "",
) -> str:
    """Explain a later contact as a dated review, not a duplicate forecast."""
    house_match = re.search(
        r"\bhouse\s+(\d{1,2})\b", str(event.natal_context or ""), re.IGNORECASE,
    )
    house_number = int(house_match.group(1)) if house_match else None
    focus_by_house = {
        1: "your priorities, confidence, and sense of direction",
        2: "the resources and values behind your choices",
        3: "communication and the decisions that need follow-through",
        4: "home responsibilities and the support available there",
        5: "creative interests and the time you can give them",
        6: "daily workload and the routines you can sustain",
        7: "shared expectations and the agreements involved",
        8: "shared costs, obligations, and decision rights",
        9: "learning or wider plans and the time they require",
        10: "career authority, decision rights, and workload",
        11: "team commitments and the goals you share",
        12: "private priorities and the work happening behind the scenes",
    }
    focus_by_area = {
        "career and finances": "career scope, decision rights, and workload",
        "love and relationships": "the expectations and flexibility in a shared plan",
        "love and romance": "the expectations and flexibility in a shared plan",
        "home and family": "home responsibilities and the support available there",
        "health and routines": "daily workload and the routines you can sustain",
        "growth and learning": "learning plans and the time they require",
        "inner work and innovation": "private priorities and the work happening behind the scenes",
    }
    focus = focus_by_house.get(house_number) or focus_by_area.get(
        str(area or "").casefold(), "the practical choices connected with this contact",
    )
    current = _monthly_full_date_label(event.date)
    earlier = _monthly_full_date_label(prior_date)
    timing_quality = _monthly_event_timing_quality(event)
    if timing_quality == "verified_exact" and prior_date and event.date:
        current_month = event.date.strftime("%B")
        return (
            f"Use the {current_month} return to compare what has changed in {focus} since "
            f"the earlier contact on {earlier}; revise one boundary only if current conditions call for it."
        )
    if timing_quality != "verified_exact" and prior_date and event.date:
        return (
            f"This {current} observation remains within orb, not a verified exact pass. Compare what has "
            f"changed in {focus} since the earlier contact on {earlier} before revising the plan."
        )
    return (
        f"This recurring contact revisits {focus}; compare the current circumstances with your earlier review "
        "before changing course."
    )


def _monthly_full_date_label(value: Optional[dt.date]) -> str:
    """Return a readable month-and-day label for customer-facing Section 05 prose."""
    if not value:
        return ""
    return f"{value.strftime('%B')} {value.day}"


def _monthly_event_method(event: EventSummary) -> str:
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    explicit = str(record.get("method_label") or "").strip()
    stream = str(event.stream or record.get("stream") or "").casefold().replace("-", "_")
    event_type = str(
        record.get("source_event_type") or record.get("event_type") or event.event_type or ""
    ).casefold().replace("-", "_")
    method_tokens = f"{explicit} {stream} {event_type}".casefold().replace("-", "_")
    compact = re.sub(r"[^a-z0-9]+", "", method_tokens)
    if "solararc" in compact or "solar_arc" in method_tokens:
        return "Solar arc"
    if "progress" in compact:
        return "Secondary progression"
    if "solarreturn" in compact or "solar_return" in method_tokens:
        return "Solar-return chart"
    if compact and any(token in compact for token in ("nataltransit", "transitaspect")):
        return ""
    if explicit and explicit.casefold() not in {"transit", "natal transit", "natal_transit"}:
        return explicit
    return ""


def _monthly_method_phrase(method: str) -> str:
    """Return a grammatical noun phrase for a complementary timing method."""
    normalized = re.sub(r"[^a-z0-9]+", "", str(method or "").casefold())
    if normalized in {"secondaryprogression", "secondaryprogressed"}:
        return "the secondary progression"
    if normalized in {"solararc", "solararcdirection", "solararcdirected"}:
        return "the solar-arc direction"
    if normalized in {"solarreturn", "solarreturnchart"}:
        return "the solar-return chart"
    return ""


def _monthly_event_technique_identity(event: EventSummary) -> tuple[str, ...]:
    """Keep otherwise similar contacts from different techniques distinct."""
    record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
    source_type = str(
        record.get("source_event_type") or record.get("event_type") or event.event_type or "transit"
    ).casefold()
    return (
        str(event.stream or record.get("stream") or "transit").casefold(),
        source_type,
        _monthly_event_method(event).casefold(),
        str(event.natal_point_type or "planet").casefold(),
        str(event.midpoint_of or "").casefold(),
        "axis" if event.midpoint_axis else "point",
    )


def _monthly_timing_claim_is_respected(text: str, events: List[EventSummary]) -> bool:
    """Check date-specific exactness claims against each selected event's source."""
    prose = str(text or "")
    if not prose.strip():
        return True
    exact_claim = re.compile(
        r"\b(?:exact(?:ly)?|verified exact|exact pass|exact contact|reaches exactness|"
        r"becomes exact|exactly conjuncts|exactly squares|exactly opposes|exactly trines)\b",
        re.IGNORECASE,
    )
    verification_claim = re.compile(r"\bverified\b", re.IGNORECASE)
    explicit_qualification = re.compile(
        r"\b(?:not verified|not an exact|not exact|exact date not verified|"
        r"exact contact date not verified)\b", re.IGNORECASE,
    )
    date_pattern = re.compile(
        r"\b(?:(?:\d{4}-\d{2}-\d{2})|"
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?\s+\d{1,2}(?:,?\s+\d{4})?)\b",
        re.IGNORECASE,
    )
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", prose) if part.strip()]
    timing_qualifier = re.compile(
        r"\b(?:around|near|by|observed|sampled|closest|approximate(?:ly)?|"
        r"within orb|not verified|not exact|background|active window)\b",
        re.IGNORECASE,
    )
    for event in events:
        quality = _monthly_event_timing_quality(event)
        method = _monthly_event_method(event).casefold()
        event_type = str(event.event_type or "").casefold()
        record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        event_dates = {event.date} if event.date else set()
        exact_dates = set()
        if quality == "verified_exact" and event.date:
            exact_dates.add(event.date)
        for value in (
            *(record.get("section05_related_dates") or []),
        ):
            try:
                parsed_date = dt.date.fromisoformat(str(value)[:10])
                event_dates.add(parsed_date)
            except (TypeError, ValueError):
                continue
        for value in record.get("section05_exact_pass_dates") or []:
            try:
                parsed_date = dt.date.fromisoformat(str(value)[:10])
                event_dates.add(parsed_date)
                exact_dates.add(parsed_date)
            except (TypeError, ValueError):
                continue
        for sentence in sentences:
            if not _monthly_text_mentions_event(sentence, event):
                continue
            if method and method not in {"transit", "natal transit"} and method not in sentence.casefold():
                return False
            exact_claim_in_sentence = bool(exact_claim.search(sentence))
            explicitly_qualified = bool(explicit_qualification.search(sentence))
            if quality != "verified_exact" and (
                (exact_claim_in_sentence or verification_claim.search(sentence))
                and not explicitly_qualified
            ):
                return False
            mentioned_dates = []
            for match in date_pattern.finditer(sentence):
                token = match.group(0)
                try:
                    cited = dt.date.fromisoformat(token) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", token) else None
                    if cited is None:
                        month_match = re.match(r"([A-Za-z.]+)\s+(\d{1,2})", token)
                        if not month_match:
                            continue
                        month_number = dt.datetime.strptime(month_match.group(1)[:3].title(), "%b").month
                        cited = dt.date(event.date.year, month_number, int(month_match.group(2))) if event.date else None
                except (TypeError, ValueError, AttributeError):
                    continue
                if cited is not None:
                    mentioned_dates.append(cited)
            if any(cited not in event_dates for cited in mentioned_dates):
                return False
            if exact_claim_in_sentence and mentioned_dates and any(cited not in exact_dates for cited in mentioned_dates):
                return False
            if quality == "verified_exact":
                continue
            if quality == "chart_snapshot" and re.search(
                r"\b(?:transit|transiting|passes?|hits?|crosses?)\b", sentence, re.IGNORECASE,
            ):
                return False
            if mentioned_dates and not timing_qualifier.search(sentence):
                return False
        if quality == "chart_snapshot" and "eclipse" in event_type:
            continue
    return True


def _section05_contact_groups(events: List[EventSummary]) -> List[Dict[str, Any]]:
    """Cluster repeated passes of one transit-to-natal contact within a month."""
    grouped: Dict[tuple[str, ...], List[EventSummary]] = {}
    for event in events:
        technique = _monthly_event_technique_identity(event)
        if _monthly_is_contextual_calendar(event):
            identity = (
                "context", _monthly_calendar_label(event),
                event.date.isoformat() if event.date else "", *technique,
            )
        else:
            identity = (
                "personal", str(event.transit_body or "").casefold(),
                str(event.natal_body or "").casefold(),
                str(event.aspect or "").casefold(),
                *technique,
            )
        grouped.setdefault(identity, []).append(event)

    groups = []
    for identity, grouped_events in grouped.items():
        ordered = sorted(grouped_events, key=lambda item: item.date or dt.date.min)
        exact_events = [
            item for item in ordered
            if _monthly_event_timing_quality(item) == "verified_exact"
        ]
        # Preserve the exact contact date selected in Section 02 when this is
        # one of its eight headline contacts. Otherwise use the closest
        # calculated pass; other dates are only dates in the active window.
        priority_events = []
        for item in ordered:
            record = item.interpretation_record if isinstance(item.interpretation_record, dict) else {}
            try:
                rank = int(record.get("section02_priority_rank") or 0)
            except (TypeError, ValueError, OverflowError):
                rank = 0
            if 1 <= rank <= 8:
                priority_events.append((rank, item))
        exact_priority_events = [
            pair for pair in priority_events
            if _monthly_event_timing_quality(pair[1]) == "verified_exact"
        ]
        if exact_priority_events:
            representative = min(
                exact_priority_events,
                key=lambda pair: (pair[0], pair[1].date or dt.date.max),
            )[1]
        elif exact_events:
            representative = min(
                exact_events,
                key=lambda item: (
                    _monthly_event_orb(item) if _monthly_event_orb(item) is not None else math.inf,
                    item.date or dt.date.max,
                ),
            )
        elif priority_events:
            representative = min(
                priority_events,
                key=lambda pair: (pair[0], pair[1].date or dt.date.max),
            )[1]
        else:
            known_orbs = [(_monthly_event_orb(item), item) for item in ordered]
            with_orb = [(orb, item) for orb, item in known_orbs if orb is not None]
            if with_orb:
                representative = min(
                    with_orb,
                    key=lambda pair: (
                        pair[0],
                        -abs(float(pair[1].ranking_score if pair[1].ranking_score is not None else pair[1].score or 0)),
                        pair[1].date or dt.date.max,
                    ),
                )[1]
            else:
                representative = max(
                    ordered,
                    key=lambda item: (
                        abs(float(item.ranking_score if item.ranking_score is not None else item.score or 0)),
                        -(item.date.toordinal() if item.date else 0),
                    ),
                )
        group_dates = list(dict.fromkeys(
            item.date.isoformat() for item in ordered if item.date
        ))
        exact_pass_dates = list(dict.fromkeys(
            item.date.isoformat() for item in exact_events if item.date
        ))
        observed_dates = list(dict.fromkeys(
            item.date.isoformat() for item in ordered
            if item.date and _monthly_event_timing_quality(item) != "verified_exact"
        ))
        representative_record = dict(representative.interpretation_record or {})
        representative_record["section05_related_dates"] = group_dates
        representative_record["section05_exact_pass_dates"] = exact_pass_dates
        representative.interpretation_record = representative_record
        groups.append({
            "identity": identity,
            "event": representative,
            "events": ordered,
            "dates": group_dates,
            "exact_pass_dates": exact_pass_dates,
            "observed_dates": observed_dates,
            "timing_quality": _monthly_event_timing_quality(representative),
            "method_label": _monthly_event_method(representative),
            "window_start_date": representative_record.get("window_start_date"),
            "window_end_date": representative_record.get("window_end_date"),
            "contextual": all(_monthly_is_contextual_calendar(item) for item in ordered),
        })
    return sorted(groups, key=lambda item: (
        item["dates"][0] if item["dates"] else "",
        str(item["event"].transit_body or "").casefold(),
        str(item["event"].natal_body or "").casefold(),
        str(item["event"].aspect or "").casefold(),
    ))


def _section05_group_area_relevance(group: Dict[str, Any], area: str) -> int:
    return max(
        (_section05_area_relevance(event, area) for event in group.get("events") or []),
        default=0,
    )


def _section05_area_contact_groups(
    groups: List[Dict[str, Any]], area: str,
) -> List[Dict[str, Any]]:
    """Choose the strongest chart-linked contact for one monthly life area.

    The monthly chapter already has primary-activation and date cards for the
    full selected contact set. Repeating every eligible contact in several
    life-area cards made the same aspect read like a generic forecast for
    unrelated topics. Keep each area card focused on its strongest calculated
    house/rulership/angle link; if no link qualifies, the area remains a natal
    background or general planning note.
    """
    ranked = [
        (relevance, group)
        for group in groups
        if not group.get("contextual")
        and (relevance := _section05_group_area_relevance(group, area)) >= 2
    ]
    if not ranked:
        return []
    best_relevance = max(relevance for relevance, _ in ranked)
    # Input order is already the report-wide relevance/significance order, so
    # it provides a deterministic tie-break after chart-link strength.
    winner = next(group for relevance, group in ranked if relevance == best_relevance)
    return [winner]


def _section05_rank_contact_groups(
    groups: List[Dict[str, Any]], *, limit: int = 5,
) -> List[Dict[str, Any]]:
    """Select contacts by annual relevance and monthly chart connection.

    Orb/contact strength is a small tie-breaker. The same annual-importance
    model used by the turning-point section supplies the year-scale signal,
    so exact fast contacts cannot crowd out more consequential influences.
    """
    personal = [group for group in groups if not group.get("contextual")]
    contextual = [group for group in groups if group.get("contextual")]
    remaining = []
    selected: List[Dict[str, Any]] = []
    used_areas: set[str] = set()
    used_natal_targets: set[str] = set()

    def report_wide_priority(group: Dict[str, Any]) -> Optional[int]:
        ranks = []
        for event in group.get("events") or []:
            record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
            try:
                rank = int(record.get("section02_priority_rank"))
            except (TypeError, ValueError, OverflowError):
                continue
            if 1 <= rank <= 8:
                ranks.append(rank)
        return min(ranks) if ranks else None

    def group_relevance(group: Dict[str, Any]) -> int:
        return max(
            (_section05_group_area_relevance(group, area) for area in _SECTION05_AREA_TITLES),
            default=0,
        )

    # A broad planetary association alone is not enough to earn a monthly
    # contact card. Retain a contact when it has a calculated house/area link
    # or was explicitly selected as a report-wide headline contact.
    remaining = [
        group for group in personal
        if group_relevance(group) >= 2 or report_wide_priority(group) is not None
    ]

    # Keep Section 02's highest-ranked personal contacts visible in their
    # corresponding monthly chapters before filling the remaining slots with
    # the month-specific relevance ranking.
    def group_annual_importance(group: Dict[str, Any]) -> float:
        event = group["event"]
        record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        score = event.ranking_score if event.ranking_score is not None else event.score
        details = {
            key: record.get(key)
            for key in (
                "window_start_date", "window_end_date", "calculated_window_days",
                "window_duration_days", "duration_days",
            )
            if record.get(key) is not None
        }
        annual_event = {
            "transit_body": event.transit_body,
            "natal_body": event.natal_body,
            "aspect": event.aspect,
            "event_type": record.get("source_event_type") or record.get("event_type") or event.event_type,
            "score": score,
            "details": details,
        }
        exact_pass_count = max(1, len(group.get("exact_pass_dates") or []))
        return _turning_point_annual_importance(
            annual_event, record, exact_pass_count=exact_pass_count,
        )

    def base_rank(group: Dict[str, Any]) -> tuple[float, float, float, float, float, float]:
        event = group["event"]
        record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        area_scores = {
            area: _section05_group_area_relevance(group, area)
            for area in _SECTION05_AREA_TITLES
        }
        relevance = max(area_scores.values(), default=0)
        transit = str(event.transit_body or "").casefold()
        transit_priority = {
            "saturn": 4, "jupiter": 3, "uranus": 2, "neptune": 2,
            "pluto": 2, "mars": 1, "venus": 0, "mercury": 0, "sun": 0, "moon": 0,
        }.get(transit, 0)
        natal = str(event.natal_body or "").casefold()
        target_priority = {
            "sun": 2.5, "moon": 2.5, "ascendant": 2.5, "asc": 2.5,
            "midheaven": 2.5, "mc": 2.5, "saturn": 1.5, "jupiter": 1.5,
            "mars": 1.0, "venus": 1.0, "mercury": 0.75,
        }.get(natal, 0.0)
        try:
            strength = abs(float(event.ranking_score if event.ranking_score is not None else event.score or 0))
        except (TypeError, ValueError, OverflowError):
            strength = 0.0
        orb = record.get("orb_degrees", record.get("orb"))
        if orb is None:
            orb_match = re.search(r"\borb(?:\s+of)?\s*[:=]?\s*(\d+(?:\.\d+)?)", str(event.raw_note or ""), re.IGNORECASE)
            orb = orb_match.group(1) if orb_match else None
        try:
            orb_value = max(0.0, float(orb)) if orb is not None else None
        except (TypeError, ValueError, OverflowError):
            orb_value = None
        # Exactness does not determine annual significance. Keep it only as a
        # restrained tie-breaker within comparable contacts.
        exactness = max(0.0, 1.0 - min(orb_value, 1.0)) if orb_value is not None else 0.0
        annual_importance = group_annual_importance(group)
        shortlist_rank = report_wide_priority(group)
        shortlist_bonus = (
            max(0.0, 1.0 - (shortlist_rank - 1) * 0.12)
            if shortlist_rank is not None else 0.0
        )
        return (
            float(relevance), float(transit_priority), float(target_priority),
            strength, exactness, annual_importance + shortlist_bonus,
        )

    while remaining and len(selected) < limit:
        scored = []
        for group in remaining:
            event = group["event"]
            relevance, transit_priority, target_priority, strength, exactness, annual_importance = base_rank(group)
            group_areas = {
                area for area in _SECTION05_AREA_TITLES
                if _section05_group_area_relevance(group, area) >= 2
            }
            new_area_bonus = 1.0 if group_areas - used_areas else 0.0
            same_theme_bonus = 0.75 if group_areas & used_areas else 0.0
            target = str(event.natal_body or "").casefold()
            repeated_target_penalty = 0.75 if target and target in used_natal_targets else 0.0
            score = (
                annual_importance * 1.45 + relevance * 2.0
                + transit_priority * 0.12 + target_priority * 0.10
                + strength * 0.18 + exactness * 0.10
                + new_area_bonus * 0.7 + same_theme_bonus * 0.25
                - repeated_target_penalty * 0.65
            )
            scored.append((score, annual_importance, relevance, strength, exactness, group))
        scored.sort(
            key=lambda item: (
                -item[0], -item[1], -item[2], -item[3], -item[4],
                item[5]["dates"][0] if item[5]["dates"] else "",
            )
        )
        winner = scored[0][5]
        selected.append(winner)
        used_areas.update(
            area for area in _SECTION05_AREA_TITLES
            if _section05_group_area_relevance(winner, area) >= 2
        )
        used_natal_targets.add(str(winner["event"].natal_body or "").casefold())
        remaining.remove(winner)

    for group in selected:
        rank = report_wide_priority(group)
        group["reader_tier"] = (
            "primary" if group_relevance(group) >= 3 or (rank is not None and rank <= 3)
            else "secondary"
        )

    # Keep at most one calendar-only marker, and only if there is room after
    # all eligible personal contacts. It is never treated as a personal tier.
    if len(selected) < limit and contextual:
        contextual[0]["reader_tier"] = "contextual"
        selected.append(contextual[0])
    return selected


def _section05_rank_life_areas(
    contact_groups: List[Dict[str, Any]], *, limit: int = 6,
    natal_chart: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Rank transit-linked areas, then add only areas with calculated natal context."""
    ranked = []
    for area, title in _SECTION05_AREA_TITLES.items():
        event_scores = [
            _section05_group_area_relevance(group, area)
            for group in contact_groups if not group.get("contextual")
        ]
        if not event_scores:
            continue
        directness = max(event_scores)
        if directness < 2:
            continue
        score = directness * 4 + sum(1 for value in event_scores if value >= 2)
        ranked.append({
            "key": area,
            "title": title,
            "priority": "primary" if directness >= 3 else "secondary",
            "score": score,
            "directness": directness,
        })
    ranked.sort(key=lambda item: (-item["score"], -item["directness"], item["key"]))
    selected = ranked[:max(0, limit)]
    selected_keys = {item["key"] for item in selected}
    for area, title in _SECTION05_AREA_TITLES.items():
        if area not in selected_keys and len(selected) < max(0, limit):
            natal_basis = _section05_natal_area_basis(area, natal_chart or {})
            if not natal_basis:
                continue
            selected.append({
                "key": area,
                "title": title,
                "priority": "natal background",
                "score": 0,
                "directness": 0,
                "natal_basis": natal_basis,
            })
    return selected


_SECTION05_BACKGROUND_HOUSES = {
    "career_and_finance": (10, 6, 2, 11),
    "love_and_romance": (7, 5, 8),
    "home_and_family": (4,),
    "health_and_routines": (6, 1, 12),
    "growth_and_learning": (3, 9, 5),
    "inner_work": (12, 8),
}

_SECTION05_HOUSE_BACKGROUNDS = {
    1: "identity and self-direction", 2: "income and personal resources",
    3: "communication and everyday learning", 4: "home and family foundations",
    5: "creative work and self-expression", 6: "daily work, routines and service",
    7: "partnerships and agreements", 8: "shared resources and obligations",
    9: "learning and wider aims", 10: "career and public responsibility",
    11: "networks and longer-term goals", 12: "private work and reflection",
}


def _section05_natal_area_basis(area: str, natal_chart: Dict[str, Any]) -> List[str]:
    """Return calculated natal facts that support an undated background card."""
    if not isinstance(natal_chart, dict) or natal_chart.get("time_known") is False:
        return []
    relevant_houses = _SECTION05_BACKGROUND_HOUSES.get(area, ())
    if not relevant_houses:
        return []
    approximate = _birth_time_is_approximate(natal_chart)
    house_rows = {
        int(row.get("number")): row
        for row in natal_chart.get("houses") or []
        if isinstance(row, dict) and str(row.get("number") or "").isdigit()
    }
    positions = [row for row in natal_chart.get("positions") or [] if isinstance(row, dict)]
    positions_by_name = {
        str(row.get("name") or "").casefold(): row for row in positions if row.get("name")
    }
    facts: List[str] = []
    suffix = " (provisional)" if approximate else ""
    for house_number in relevant_houses:
        house = house_rows.get(house_number) or {}
        theme = str(house.get("theme") or _SECTION05_HOUSE_BACKGROUNDS.get(house_number) or "").strip()
        if theme:
            # House theme labels are often title-cased for headings. Here they
            # appear inside a sentence, so lowercase only the initial letter.
            theme = theme.lower()
        occupants = []
        for position in positions:
            try:
                position_house = int(position.get("house"))
            except (TypeError, ValueError, OverflowError):
                continue
            if position_house == house_number:
                name = str(position.get("name") or "").strip()
                sign = str(position.get("sign") or "").strip()
                if name:
                    placement = f" in {sign}" if sign else ""
                    occupants.append(f"Natal {name}{placement}, house {house_number}{suffix}")
        if occupants:
            facts.extend(
                f"{placement}; this house relates to {theme}." if theme else f"{placement}."
                for placement in occupants[:2]
            )
            continue

        ruler = str(house.get("ruler") or "").strip()
        if not ruler:
            continue
        ruler_position = positions_by_name.get(ruler.casefold()) or {}
        ruler_sign = str(ruler_position.get("sign") or "").strip()
        try:
            ruler_house = int(ruler_position.get("house"))
        except (TypeError, ValueError, OverflowError):
            ruler_house = None
        placement = f" in {ruler_sign}" if ruler_sign else ""
        if ruler_house is not None:
            placement += f", house {ruler_house}{suffix}"
        elif house.get("ruler_placement"):
            placement = f" in {str(house['ruler_placement']).strip()}{suffix}"
        if placement:
            facts.append(
                f"House {house_number} ({theme}) is ruled by {ruler}{placement}."
                if theme else f"House {house_number} is ruled by {ruler}{placement}."
            )
    return list(dict.fromkeys(facts))[:2]


async def _generate_bullets(prompt: str, fallback: List[str], context: str = "bullets") -> List[str]:
    """Generate bullet points from LLM, stripping any markdown formatting."""
    raw = await _call_llm(prompt, max_tokens=300, context=context)
    if not raw:
        return fallback

    # Split into lines and clean
    lines = raw.splitlines()
    bullets = []

    for line in lines:
        line = line.strip()

        # Skip empty lines, markdown headers, and formatting instructions
        if not line:
            continue
        if line.startswith("#"):  # Skip markdown headers
            continue
        if "(blank line)" in line.lower():  # Skip formatting instructions
            continue
        if line.startswith("**") and line.endswith("**"):  # Skip bold-only lines (likely headers)
            continue

        # Strip bullet markers and markdown
        line = line.strip("-•* ")
        line = line.replace("**", "")  # Strip bold markers
        line = line.replace("__", "")  # Strip underline markers

        # Only include if it's substantial (not just whitespace or very short)
        if len(line) > 15:
            bullets.append(line.strip())

    return bullets[:8] if bullets else fallback


def _western_month_selection_profile(
    events: List[EventSummary], natal_chart: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return the calculated Section 05 selections shared by planning and writing."""
    groups = _section05_contact_groups(events)
    ranked = _section05_rank_contact_groups(groups, limit=5)
    personal = [group for group in ranked if not group["contextual"]]
    contextual = [group for group in ranked if group["contextual"]]
    primary = [group for group in personal if group.get("reader_tier") == "primary"]
    secondary = [group for group in personal if group.get("reader_tier") == "secondary"]
    secondary.extend(contextual[:1])
    selected = [*primary, *secondary]
    selected_personal = [group for group in selected if not group["contextual"]]
    selected_areas = _section05_rank_life_areas(
        selected_personal, limit=6, natal_chart=natal_chart,
    )
    return {
        "groups": groups,
        "contextual": contextual,
        "primary": primary,
        "secondary": secondary,
        "selected": selected,
        "selected_personal": selected_personal,
        "selected_areas": selected_areas,
    }


def _build_western_month_evidence_comparison(
    months_events: Dict[str, List[EventSummary]],
    natal_chart: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Compare all calculated monthly profiles before generating any prose."""
    profiles = {
        month: _western_month_selection_profile(events, natal_chart)
        for month, events in sorted(months_events.items())
    }
    contact_months: Dict[tuple[str, ...], List[str]] = {}
    area_months: Dict[str, List[str]] = {}
    for month, profile in profiles.items():
        for group in profile["selected"]:
            contact_months.setdefault(tuple(group["identity"]), []).append(month)
        for area in profile["selected_areas"]:
            area_months.setdefault(str(area["key"]), []).append(month)

    comparison: Dict[str, Dict[str, Any]] = {}
    for month, profile in profiles.items():
        distinctive_contacts = []
        recurring_contacts = []
        for group in profile["selected"]:
            identity = tuple(group["identity"])
            event = group["event"]
            method_label = _monthly_event_method(event)
            contact_label = (
                f"{method_label}: {_annual_reader_point_name(event.transit_body)} {event.aspect} "
                f"natal {_annual_reader_point_name(event.natal_body)}"
                if not group["contextual"] and method_label
                else f"{_annual_reader_point_name(event.transit_body)} {event.aspect} "
                f"natal {_annual_reader_point_name(event.natal_body)}"
                if not group["contextual"]
                else str(_monthly_eclipse_label(event) or "contextual eclipse")
            )
            descriptor = {
                "contact": contact_label,
                "dates": list(group.get("dates") or [])[:4],
                "natal_context": _annual_reader_text(event.natal_context),
                "method_label": method_label,
                "related_areas": [
                    str(area.get("title") or area.get("key") or "")
                    for area in profile["selected_areas"]
                    if not group["contextual"]
                    and any(
                        selected_group["identity"] == group["identity"]
                        for selected_group in _section05_area_contact_groups(
                            profile["selected_personal"], str(area.get("key") or ""),
                        )
                    )
                ][:3],
            }
            selected_months = list(dict.fromkeys(contact_months.get(identity, [])))
            if len(selected_months) <= 1:
                distinctive_contacts.append(descriptor)
            else:
                recurring_contacts.append({
                    **descriptor,
                    "also_selected_in": [selected_month for selected_month in selected_months if selected_month != month],
                })

        comparison[month] = {
            "distinctive_contacts": distinctive_contacts[:3],
            "recurring_contacts": recurring_contacts[:3],
            "selected_life_areas": [
                {
                    "key": str(area["key"]),
                    "title": str(area.get("title") or area["key"].replace("_", " ").title()),
                    "selected_in_month_count": len(set(area_months.get(str(area["key"]), []))),
                }
                for area in profile["selected_areas"]
            ],
        }
    return comparison


async def _generate_personalized_western_month_section(
    month_key: str,
    events: List[EventSummary],
    *,
    birth_time_precision: str = "",
    house_system: str = "",
    zodiac: str = "",
    natal_chart: Optional[Dict[str, Any]] = None,
    cross_month_profile: Optional[Dict[str, Any]] = None,
) -> MonthlySection:
    """Generate a grounded, selective monthly reading from ranked chart contacts."""
    theme_labels = _monthly_theme_labels(events)
    profile = _western_month_selection_profile(events, natal_chart)
    groups = profile["groups"]
    contextual = profile["contextual"]
    primary = profile["primary"]
    secondary = profile["secondary"]
    selected = profile["selected"]
    selected_personal = profile["selected_personal"]
    selected_areas = profile["selected_areas"]
    area_titles = dict(_SECTION05_AREA_TITLES)
    id_by_identity = {group["identity"]: f"M{index:03d}" for index, group in enumerate(selected, 1)}

    def event_row(group: Dict[str, Any]) -> Dict[str, Any]:
        event = group["event"]
        record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        return {
            "id": id_by_identity[group["identity"]],
            "date": event.date.isoformat() if event.date else (group["dates"][0] if group["dates"] else ""),
            "related_dates": group["dates"],
            "exact_pass_dates": list(group.get("exact_pass_dates") or []),
            "observed_dates": list(group.get("observed_dates") or []),
            "timing_quality": str(group.get("timing_quality") or "unverified"),
            "contact_timing": record.get("contact_timing"),
            "exact_contact_verified": bool(group.get("exact_pass_dates")),
            "window_start_date": group.get("window_start_date"),
            "window_end_date": group.get("window_end_date"),
            "orb_degrees": _monthly_event_orb(event),
            "transit": _annual_reader_point_name(event.transit_body),
            "aspect": event.aspect,
            "natal_point": _annual_reader_point_name(event.natal_body),
            "natal_context": _annual_reader_text(event.natal_context),
            "event_type": record.get("event_type") or "transit",
            "stream": event.stream or "transit",
            "method_label": _monthly_event_method(event) or None,
            "eclipse_kind": _monthly_eclipse_label(event) if _monthly_is_eclipse(event) else None,
            "eclipse_contextual": _monthly_is_contextual_eclipse(event),
            "calendar_contextual": _monthly_is_contextual_calendar(event),
            "score_kind": "calendar_event_prominence" if group["contextual"] else "personal_natal_contact_strength",
            "contact_strength": abs(float(event.score or 0)) if not group["contextual"] else None,
            "area_tags": sorted(area for area in area_titles if _section05_group_area_relevance(group, area) >= 2),
        }

    rows_by_id = {event_row(group)["id"]: event_row(group) for group in selected}
    group_by_id = {id_by_identity[group["identity"]]: group for group in selected}
    area_groups: Dict[str, List[Dict[str, Any]]] = {}
    area_rows = []
    for area in selected_areas:
        key = area["key"]
        relevant_groups = _section05_area_contact_groups(selected_personal, key)
        area_groups[key] = relevant_groups
        area_contacts = []
        for group in relevant_groups:
            contact_id = id_by_identity[group["identity"]]
            basis_links = _section05_area_basis_links(group["event"], key)
            area_contacts.append({
                **rows_by_id[contact_id],
                "chart_basis": [
                    reason
                    for link in basis_links
                    for reason in link.get("reasons") or []
                ],
                "interpretive_scope": (
                    "The love-area link is supported by 5th-house evidence only. Explain romance, affection, creativity, pleasure, or shared interests. Do not infer a 7th-house partnership, agreement, client relationship, or commitment from this link."
                    if key == "love_and_romance" and _section05_love_is_fifth_house_only(group["event"])
                    else ""
                ),
            })
        area_focus = {
            "career_and_finance": "Explain the specific work responsibility, workload, role scope, or resource the contact puts in view.",
            "love_and_romance": "Explain the relevant romantic, affectionate, or shared-interest theme using the supplied natal links; do not infer a partnership commitment without 7th-house evidence.",
            "home_and_family": "Explain which household responsibility, family arrangement, or shared decision the contact bears on.",
            "health_and_routines": "Explain which routine, pace, or recovery need is connected to the supplied natal evidence; do not make health predictions.",
            "growth_and_learning": "Explain which skill, study plan, conversation, or wider aim is connected to the supplied natal evidence.",
            "inner_work": "Explain which assumption, boundary, or private priority the contact brings up for review.",
        }.get(key, "Explain the concrete concern in this life area that the supplied contact makes timely.")
        natal_basis = list(area.get("natal_basis") or [])
        if not area_contacts and natal_basis:
            area_focus = (
                "Explain one lasting natal background pattern from natal_basis. Make clear it is not a dated "
                "activation or prediction for this month. Do not invent transits or contact dates."
            )
        elif key == "love_and_romance" and area_contacts and all(
            _section05_love_is_fifth_house_only(group["event"])
            for group in relevant_groups
        ):
            area_focus = (
                "The selected links concern 5th-house romance, affection, creativity, enjoyment, or shared interests. "
                "Explain that specific theme; do not present it as evidence of a 7th-house partnership, agreement, or commitment."
            )
        area_rows.append({
            "key": key, "title": area["title"], "priority": area["priority"],
            "contacts": area_contacts, "natal_basis": natal_basis,
            "interpretation_focus": area_focus,
        })

    primary_rows = [rows_by_id[id_by_identity[group["identity"]]] for group in primary]
    secondary_rows = [rows_by_id[id_by_identity[group["identity"]]] for group in secondary]
    for row in primary_rows:
        row["priority"] = "primary"
    for row in secondary_rows:
        row["priority"] = "secondary"
    prompt_payload = {
        "month": month_key,
        "birth_time_quality": birth_time_precision or "exact_or_unspecified",
        "zodiac": zodiac or "tropical",
        "house_system": house_system or "calculated_chart_setting",
        "primary_contacts": primary_rows,
        "secondary_dates": secondary_rows,
        # Kept as a prompt alias for compatibility with older evaluation
        # fixtures; these are selected contacts, not every calculated event.
        "contact_cards": primary_rows + secondary_rows,
        "activated_life_areas": area_rows,
    }
    if cross_month_profile:
        prompt_payload["cross_month_evidence_comparison"] = cross_month_profile
    prompt = f"""Write a personalized Western yearly forecast chapter for {month_key}. Return JSON only.

WRITING STANDARD: When primary contacts are supplied, the opening sentence must name one and explain its relevance through the supplied natal placement. Lead with the contact or its specific natal tension, not a month-name template. Avoid stock openings such as “This month brings...”, “The month highlights...”, or “Together these contacts...”. The overview synthesizes the month's distinct threads; do not copy or closely paraphrase any contact-card reading. Contact cards explain only their own calculated contact. Transit-linked life areas must explain why their listed contact matters in that area now, using chart_basis or interpretation_focus, then give a concrete area-specific implication. A natal-background area has no selected monthly contact: explain only a lasting natal pattern from natal_basis. The card is already labelled “Natal Background,” and the methodology defines that label; do not repeat a generic timing disclaimer in each card. Never turn a background pattern into a transit forecast. Actions must name a concrete check such as role scope, workload, an agreement, a household task, a routine, a skill plan, or an assumption; avoid generic “review your plans” advice. Explain each practical bridge in plain language: say which choice, expectation, routine, or responsibility is in view instead of relying on abstract wording such as “connects X with Y.” Do not reuse a generic scope/workload instruction across unrelated contact types. Vary sentence structure across the twelve months. If a contact has method_label other than null, name that method explicitly and do not call it a transit. A solar-return chart aspect is a chart snapshot, not an exact transit pass. Do not mention software, calculation libraries, engines, models, or versions.

TIMING LANGUAGE: Follow each contact's timing_quality. Only verified_exact contacts and dates in exact_pass_dates may be called exact. Describe sampled_within_orb and closest_daily_approach dates as observations or approximate timing. A chart_snapshot is not a transit pass. related_dates are observations in the selected contact window, not exact-pass dates unless they also appear in exact_pass_dates. Preserve method_label and never call a progression, solar arc, or solar-return comparison a transit.

CROSS-MONTH EVIDENCE: The comparison in verified inputs was built from all supplied month profiles before prose generation. Prefer a genuinely distinctive listed contact or life-area emphasis when it leads this month's evidence. Treat recurring contacts as background continuity and explain this month's specific timing or other listed evidence. If the evidence does not support a distinct emphasis, state that plainly rather than manufacturing one. Do not repeat or expose comparison labels.

VERIFIED INPUTS (do not change or supplement these facts):
{json.dumps(prompt_payload, ensure_ascii=False, separators=(',', ':'))}

Return this shape:
{{"headline":{{"text":"6-10 word personal theme","event_ids":["M001"]}},
 "overview":{{"text":"80-105 words","event_ids":["M001"]}},
 "contact_readings":[{{"id":"M001","reading":"primary: 25-55 words; secondary: 15-25 words"}}],
 "areas":[{{"key":"one of the supplied area keys","interpretation":"20-40 words for contact-linked areas; 14-28 words for natal-background areas","practical_action":"7-14 words for contact-linked areas, otherwise empty","event_ids":["M001"]}}],
 "opportunity":{{"text":"30-45 words or null","event_ids":["M001"]}},
 "area_for_care":{{"text":"30-45 words or null","event_ids":["M001"]}},
 "planner_actions":[{{"text":"specific practical action","event_ids":["M001"]}}],
 "reflection_prompt":"one specific question"}}

Rules: Return only supplied life-area keys; omit areas that are not in the prompt. Transit-linked areas have contacts and must cite their supplied IDs. M### IDs are private join keys: never show them in prose. For a transit-linked area, use chart_basis to explain the house or ruler connection and add a distinct implication; a ruler link is indirect, so do not imply the contacted planet occupies the linked house. Do not copy a contact reading into an area card. A natal-background area has no contacts but has natal_basis: write 14-28 words about one lasting chart pattern from those facts, cite no event IDs, and do not repeat the “Natal Background” label or add a stock disclaimer about event timing. Give no practical action for natal-background areas. Do not add a general-guidance area when neither contacts nor natal_basis are supplied. Write each primary contact reading in 25-60 words and each secondary date note in 15-30 words. Explain the natal placement and its practical relevance, not just the aspect name. For angle contacts, keep the life area specific: ASC concerns self-presentation and initiative, MC concerns public direction and responsibility, DSC concerns partnerships and agreements, and IC concerns home, privacy and foundations. Do not turn an IC contact into career advice or an MC contact into a home theme without a separate supplied chart link; if one event touches multiple angles, explain each link separately. Avoid formulaic theme labels and awkward chained phrases; use plain English. Keep personal contacts distinct from calendar-only eclipses and lunar phases; neither is a natal activation or a personal-contact score without a separate calculated natal aspect. For an unknown birth time, do not mention houses or angles. For an approximate time, describe them as provisional. Use the supplied zodiac and house system. Do not invent outcomes or make medical, financial, or relationship predictions. Use the supplied date as the closest calculated contact date when an orb is available; related_dates are selected dates within the contact window, not necessarily exact aspect dates. Do not describe every related date as an exact hit. Mention a repeated contact only once in the overview. Use clear, natural English. Keep opportunity/care optional and distinct from the overview. Return no more than three actions, each tied to an included personal contact; return fewer when evidence is sparse. For a calendar-only eclipse or lunar phase, describe broad calendar context and do not attach it to a natal planet, house, or life area."""
    generated = _decode_json_object(await _call_llm_json(
        prompt, max_tokens=2200, context=f"{month_key}_western_month_chapter",
    ))

    selected_source_events = [event for group in selected for event in group["events"]]
    primary_ids = {id_by_identity[group["identity"]] for group in primary}
    contextual_ids = {
        id_by_identity[group["identity"]] for group in selected if group["contextual"]
    }
    personal_by_id = {
        id_by_identity[group["identity"]]: group["event"]
        for group in selected_personal
    }
    all_by_id = {event_id: group["event"] for event_id, group in group_by_id.items()}
    area_ids = {
        key: {id_by_identity[group["identity"]] for group in values}
        for key, values in area_groups.items()
    }
    area_basis_by_key = {
        row["key"]: list(row.get("natal_basis") or [])
        for row in area_rows
    }
    sources = _monthly_event_sources(selected_source_events, month_key)
    time_quality = str(birth_time_precision or "").casefold().replace(" ", "_")

    def clean(text: Any) -> str:
        return _monthly_normalize_editorial_artifacts(text)

    def prose_ok(text: str, extra_sources: Optional[List[str]] = None) -> bool:
        time_sensitive = bool(re.search(r"\b(?:house\s+\d+|ascendant|midheaven|\bmc\b|\basc\b)\b", text, re.IGNORECASE))
        if time_quality in {"unknown", "birth_time_unknown", "date_only"} and time_sensitive:
            return False
        if time_quality in {"approximate", "approx", "estimated"} and time_sensitive and not re.search(
            r"\b(?:provisional(?:ly)?|approximate(?:ly)?|estimated)\b", text, re.IGNORECASE,
        ):
            return False
        return bool(text) and not (
            _monthly_has_grammar_artifact(text)
            or _monthly_has_generic_filler(text)
            or _monthly_has_false_eclipse_activation(text, selected_source_events)
            or _monthly_contextual_eclipse_is_unlabeled(text, selected_source_events)
            or contains_internal_id(text)
            or contains_internal_generator_language(text)
            or unsupported_astrology_facts(text, sources + list(extra_sources or []))
        )

    def contact_errors(text: str, event: EventSummary, event_id: str) -> List[str]:
        errors = []
        primary_contact = event_id in primary_ids
        word_count = len(text.split())
        if primary_contact and not 25 <= word_count <= 60:
            errors.append("use 25-60 words for a primary contact")
        if not primary_contact and not 15 <= word_count <= 30:
            errors.append("use 15-30 words for a secondary date")
        if _monthly_is_contextual_calendar(event):
            if not _monthly_text_mentions_event(text, event):
                errors.append("name the supplied calendar event")
            if not re.search(r"\bcalendar\b", text, re.IGNORECASE):
                errors.append("identify this as calendar context")
            if re.search(r"\b(?:your\s+natal|your\s+\d{1,2}(?:st|nd|rd|th)\s+house)\b", text, re.IGNORECASE):
                errors.append("do not claim a personal natal activation")
            if not prose_ok(text):
                errors.append("remove unsupported, awkward, or internal text")
            return errors
        if not _monthly_text_mentions_event(text, event):
            errors.append("name the supplied transit, aspect, and natal target")
        if not _monthly_text_mentions_natal_context(text, event):
            errors.append("correct the supplied natal context")
        if not _monthly_text_uses_supplied_natal_detail(text, event):
            errors.append("use a supplied natal sign or house when available")
        if _monthly_action_has_unselected_date(text, [event]):
            errors.append("use the closest calculated contact date; other dates are within the active contact window")
        if not _monthly_timing_claim_is_respected(text, [event]):
            errors.append("preserve the supplied timing qualification and calculation method")
        if not prose_ok(text):
            errors.append("remove unsupported, awkward, or internal text")
        return errors

    def citations(text: str, ids: Any, allowed: set[str]) -> set[str]:
        return _monthly_cited_events(text, ids, all_by_id, allowed) if allowed else set()

    def fallback_unlinked_area(key: str) -> str:
        natal_basis = area_basis_by_key.get(key) or []
        if natal_basis:
            area_reflections = {
                "career_and_finance": "For work and money, this can shape how you plan, share responsibility, and set limits.",
                "love_and_romance": "In close relationships, this can shape what feels safe to share and how you set expectations.",
                "home_and_family": "At home, this can inform how you handle privacy, support, and recurring responsibilities.",
                "health_and_routines": "For daily routines, this can shape the pace and support that make consistency sustainable.",
                "growth_and_learning": "For learning, this can inform where you invest attention and how you build a steady practice.",
                "inner_work": "In private work, this can inform how you protect space for reflection and organize personal commitments.",
            }
            reflection = area_reflections.get(
                key, "This pattern can shape how you approach this area over time."
            )
            return f"{natal_basis[0]}. {reflection}"
        return _fallback_unlinked_month_area(area_titles[key], month_key)

    def area_errors(key: str, text: str, ids: Any) -> List[str]:
        clean_text = clean(text)
        matched = citations(clean_text, ids, area_ids.get(key, set()))
        errors = []
        if not area_groups.get(key):
            natal_basis = area_basis_by_key.get(key) or []
            if isinstance(ids, list) and ids:
                errors.append("do not cite a transit for an area with no selected contact")
            if natal_basis:
                if re.search(
                    r"\b(?:recurring natal background|not a dated monthly activation)\b",
                    clean_text, re.IGNORECASE,
                ):
                    errors.append("avoid repeating the Natal Background label as a stock disclaimer")
                if re.search(
                    r"\b(?:transit|conjunction|opposition|square|trine|sextile|quincunx|"
                    r"activates?|will bring|this month)\b",
                    clean_text, re.IGNORECASE,
                ):
                    errors.append("keep natal background distinct from a dated monthly activation")
                anchors = []
                for fact in natal_basis:
                    anchors.extend(re.findall(
                        r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|"
                        r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|"
                        r"Aquarius|Pisces|house\s+\d+)\b",
                        fact, re.IGNORECASE,
                    ))
                if not any(anchor.casefold() in clean_text.casefold() for anchor in anchors):
                    errors.append("name a supplied natal placement or house from natal_basis")
                if not 14 <= len(clean_text.split()) <= 28:
                    errors.append("use 14-28 words for a natal-background reading")
                if not prose_ok(clean_text, natal_basis):
                    errors.append("use only the supplied natal-background facts")
            else:
                if re.search(
                    r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|"
                    r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces|"
                    r"house\s+\d+|conjunction|opposition|square|trine|sextile|quincunx)\b",
                    clean_text, re.IGNORECASE,
                ):
                    errors.append("do not make a chart-specific claim without supplied evidence")
                if not 8 <= len(clean_text.split()) <= 18:
                    errors.append("use 8-18 words for general guidance")
                if not prose_ok(clean_text):
                    errors.append("remove unsupported, awkward, or internal text")
            return errors
        if not matched:
            errors.append("cite a calculated contact selected for this life area")
        elif not any(_monthly_area_prose_is_interpretive(clean_text, key, all_by_id[item]) for item in matched):
            errors.append("explain how the natal placement connects to this area")
        named_personal_contacts = {
            event_id for event_id, event in personal_by_id.items()
            if _monthly_text_mentions_event(clean_text, event)
        }
        if named_personal_contacts - matched:
            errors.append(
                "do not explain a different contact than the one cited for this life area"
            )
        if matched and _monthly_action_has_unselected_date(
            clean_text, [all_by_id[item] for item in matched],
        ):
            errors.append("do not present active-window sample dates as exact contact dates")
        if matched and not _monthly_timing_claim_is_respected(
            clean_text, [all_by_id[item] for item in matched],
        ):
            errors.append("preserve the selected contacts' timing qualification and method")
        if matched and any(
            not _monthly_area_explains_rulership_bridge(clean_text, all_by_id[item], key)
            for item in matched
        ):
            errors.append("explain the indirect house-ruler link between the natal placement and this area")
        if key == "love_and_romance":
            cited_events = [all_by_id[item] for item in matched]
            fifth_only_matches = [
                event for event in cited_events
                if _section05_love_is_fifth_house_only(event)
            ]
            has_seventh_house_support = any(
                7 in _section05_annual_link_houses(event, "love")
                or bool(re.search(r"\bhouse\s+7\b", str(event.natal_context or ""), re.IGNORECASE))
                or re.sub(r"[^a-z0-9]+", "", str(event.natal_body or "").casefold()) in {"descendant", "dsc"}
                for event in cited_events
            )
            if (
                fifth_only_matches and not has_seventh_house_support
                and _section05_fifth_house_love_claim_is_qualified(clean_text)
            ):
                errors.append("do not present 5th-house romance or creativity evidence as partnership evidence")
        if matched:
            repeated_contact_copy = any(
                _monthly_copy_similarity(
                    clean_text,
                    clean((raw_contacts.get(event_id) or {}).get("reading")),
                ) >= 0.58
                for event_id in matched
                if clean((raw_contacts.get(event_id) or {}).get("reading"))
            )
            if repeated_contact_copy:
                errors.append("interpret this life area without repeating the contact-card explanation")
        if not 20 <= len(clean_text.split()) <= 45:
            errors.append("use 20-45 words")
        if not prose_ok(clean_text):
            errors.append("remove unsupported, awkward, or internal text")
        return errors

    def overview_errors(text: str, ids: Any) -> List[str]:
        clean_text = clean(text)
        errors = []
        if primary_ids:
            matched = citations(clean_text, ids, primary_ids | contextual_ids)
            personal_matches = matched & primary_ids
            if not personal_matches:
                errors.append("cite one or two primary contacts")
            elif not any(_monthly_text_uses_supplied_natal_detail(clean_text, all_by_id[item]) for item in personal_matches):
                errors.append("include verified natal context")
            opening = _monthly_first_sentence(clean_text)
            opening_matches = [
                event_id for event_id in personal_matches
                if _monthly_text_mentions_event(opening, all_by_id[event_id])
                and _monthly_text_uses_supplied_natal_detail(opening, all_by_id[event_id])
            ]
            if not opening_matches:
                errors.append("open with a selected contact and its supplied natal context")
            for event_id in personal_matches:
                contact_reading = clean((raw_contacts.get(event_id) or {}).get("reading"))
                if _monthly_overview_repeats_contact_reading(clean_text, contact_reading):
                    errors.append("synthesize the contact without repeating a contact-card sentence")
                    break
            if _monthly_has_template_month_opening(opening):
                errors.append("replace the stock month-opening pattern with a chart-specific opening")
            if _monthly_has_formulaic_area_bridge(clean_text):
                errors.append("explain the specific house-to-life-area meaning instead of using a generic connects-with bridge")
            if any(
                _monthly_contact_mention_count(clean_text, all_by_id[event_id]) > 1
                for event_id in personal_matches
            ):
                errors.append("mention each repeated contact only once, using its lead date")
            if personal_matches and _monthly_action_has_unselected_date(
                clean_text, [all_by_id[item] for item in personal_matches],
            ):
                errors.append("use closest calculated contact dates; related dates are window samples")
            if personal_matches and not _monthly_timing_claim_is_respected(
                clean_text, [all_by_id[item] for item in personal_matches],
            ):
                errors.append("preserve selected contacts' timing qualification and method")
            if re.search(r"\beclips(?:e|es)\b", clean_text, re.IGNORECASE) and not (matched & contextual_ids):
                errors.append("cite the selected contextual eclipse when it is mentioned")
        elif not re.search(
            r"\b(?:no close (?:transit|contact)|broad calendar marker|calendar context)\b",
            clean_text, re.IGNORECASE,
        ):
            errors.append("state that no personal natal contact was selected")
        if not primary_ids and re.search(
            r"\b(?:natal|house\s+\d+|ascendant|midheaven|\bmc\b|\basc\b|conjunction|opposition|square|trine|sextile|quincunx)\b",
            clean_text, re.IGNORECASE,
        ):
            errors.append("do not assign a personal chart meaning without a selected personal contact")
        if not primary_ids and re.search(r"\beclips(?:e|es)\b", clean_text, re.IGNORECASE):
            if not citations(clean_text, ids, contextual_ids):
                errors.append("cite the supplied contextual eclipse when mentioned")
        if not 55 <= len(clean_text.split()) <= 115:
            errors.append("use 55-115 words")
        if not prose_ok(clean_text):
            errors.append("remove unsupported, awkward, or internal text")
        return errors

    generated_areas = {
        str(item.get("key") or ""): item
        for item in generated.get("areas", []) if isinstance(item, dict)
    } if isinstance(generated.get("areas"), list) else {}
    raw_contacts = {
        str(item.get("id") or ""): item
        for item in generated.get("contact_readings", []) if isinstance(item, dict)
    } if isinstance(generated.get("contact_readings"), list) else {}
    raw_overview = generated.get("overview") if isinstance(generated.get("overview"), dict) else {}
    retry_targets: List[Dict[str, Any]] = []
    retry_specs: Dict[str, Any] = {}

    def needs_retry(key: str, text: str, errors: List[str], evidence: Any) -> None:
        if errors:
            retry_specs[key] = evidence
            retry_targets.append({"key": key, "current_text": text, "validation_errors": errors, "verified_evidence": evidence})

    overview_text = clean(raw_overview.get("text"))
    needs_retry("overview", overview_text, overview_errors(overview_text, raw_overview.get("event_ids")), primary_rows)
    contact_texts: Dict[str, str] = {}
    for event_id, event in personal_by_id.items():
        item = raw_contacts.get(event_id) or {}
        text = clean(item.get("reading"))
        contact_texts[event_id] = text
        needs_retry(f"contact:{event_id}", text, contact_errors(text, event, event_id), rows_by_id[event_id])
    area_texts: Dict[str, Dict[str, Any]] = {}
    for area in selected_areas:
        key = area["key"]
        item = generated_areas.get(key) or {}
        text = clean(item.get("interpretation") or item.get("text"))
        area_texts[key] = {"text": text, "event_ids": item.get("event_ids"), "action": clean(item.get("practical_action"))}
        needs_retry(f"area:{key}", text, area_errors(key, text, item.get("event_ids")), area_rows[[row["key"] for row in area_rows].index(key)])

    retry_items: Dict[str, Dict[str, Any]] = {}
    if retry_targets:
        retry_prompt = (
            f"Rewrite only these rejected paragraphs for {month_key}. Keep each fact within its verified evidence; "
            "use no IDs in prose. Return JSON {paragraphs:[{key,text,event_ids}]}. Use 55-105 words for overview, "
            "25-60 words for primary contacts, 15-30 for secondary dates, and "
            "20-45 words for transit-linked life areas and 18-38 words for general reflections. Include the exact transit/aspect/natal point and supplied "
            "placement when available. For an overview, open with a selected contact and its natal context, avoid stock month-led openings, "
            "and explain why the contact matters to this month's main life area. Name the natal house and explain the concrete life-area consequence; do not use an abstract 'house connects X with Y' bridge. Make each action area-specific and concrete. Do not mention software, "
            "calculation libraries, engines, models, or versions. Make the area meaning clear and practical.\n" +
            json.dumps(retry_targets, ensure_ascii=False, separators=(",", ":"))
        )
        try:
            retry_payload = _decode_json_object(await _call_llm_json(
                retry_prompt, max_tokens=1800, context=f"{month_key}_western_month_paragraph_retry",
            ))
            retry_items = {
                str(item.get("key") or ""): item
                for item in retry_payload.get("paragraphs", []) if isinstance(item, dict)
            }
        except Exception:
            logger.warning("section05_month_retry_unavailable month=%s", month_key, exc_info=True)

    overview_retry = retry_items.get("overview") or {}
    if not overview_errors(clean(overview_retry.get("text")), overview_retry.get("event_ids")):
        overview_text = clean(overview_retry.get("text"))
    if overview_errors(overview_text, raw_overview.get("event_ids")):
        overview_text = _fallback_western_month_overview(month_key, selected_source_events)

    readings: Dict[str, str] = {}
    for event_id, event in personal_by_id.items():
        text = contact_texts[event_id]
        retry = retry_items.get(f"contact:{event_id}") or {}
        retry_text = clean(retry.get("text"))
        if not contact_errors(retry_text, event, event_id):
            text = retry_text
        if contact_errors(text, event, event_id):
            fallback = _fallback_monthly_contact_reading(event, include_date=True)
            if event_id not in primary_ids:
                fallback = fallback.split(". ", 1)[0].rstrip(".") + "."
                if len(fallback.split()) < 15:
                    fallback = fallback[:-1] + "; use it to review one practical commitment."
            text = fallback
        readings[event_id] = text
        record = dict(event.interpretation_record or {})
        record["monthly_reader_interpretation"] = text
        record["llm_monthly_interpretation"] = text
        event.interpretation_record = record

    accepted_areas: Dict[str, Dict[str, Any]] = {}
    seen_area_interpretations: List[Tuple[str, set[str]]] = []
    seen_area_actions: set[str] = set()

    def fallback_area_action(key: str) -> str:
        title = area_titles[key].casefold()
        choices = _MONTHLY_AREA_ACTIONS.get(title, ())
        if key == "love_and_romance" and area_groups.get(key) and all(
            _section05_love_is_fifth_house_only(group["event"])
            for group in area_groups[key]
        ):
            choices = (
                "make time for a shared interest that fits the time available",
                "choose a creative or enjoyable activity that fits the time available",
                "notice what you enjoy together before making larger plans",
                "leave space for affection and enjoyment without forcing a decision",
            )
        if not choices:
            return "Choose one practical step that fits your available time."
        month_number, _, _ = _monthly_period_labels(month_key)
        area_offsets = {
            "career and finances": 0, "love and relationships": 2,
            "home and family": 4, "health and routines": 6,
            "growth and learning": 8, "inner work and innovation": 10,
        }
        start = (month_number - 1 + area_offsets.get(title, 0)) % len(choices)
        for offset in range(len(choices)):
            candidate = choices[(start + offset) % len(choices)]
            normalized = re.sub(r"[^a-z0-9]+", " ", candidate.casefold()).strip()
            if normalized not in seen_area_actions and _monthly_action_is_area_specific(candidate, key):
                return candidate[:1].upper() + candidate[1:] + "."
        candidate = next(
            (choice for choice in choices if _monthly_action_is_area_specific(choice, key)),
            choices[start],
        )
        return candidate[:1].upper() + candidate[1:] + "."

    for area in selected_areas:
        key = area["key"]
        item = area_texts[key]
        retry = retry_items.get(f"area:{key}") or {}
        retry_text = clean(retry.get("text"))
        retry_ids = retry.get("event_ids")
        if not area_errors(key, retry_text, retry_ids):
            item = {"text": retry_text, "event_ids": retry_ids, "action": item["action"]}
        if not area_groups[key] and area_errors(key, item["text"], item["event_ids"]):
            item = {"text": fallback_unlinked_area(key), "event_ids": [], "action": ""}
        elif area_groups[key] and area_errors(key, item["text"], item["event_ids"]):
            fallback_events = [group["event"] for group in area_groups[key]]
            item = {
                "text": _fallback_month_area(
                    area_titles[key], fallback_events, month_key=month_key,
                    western_reader_friendly=True, area_key=key,
                ),
                "event_ids": [id_by_identity[area_groups[key][0]["identity"]]],
                "action": fallback_area_action(key),
            }
        current_event_ids = {str(value) for value in item.get("event_ids") or [] if value}
        current_opening = _monthly_first_sentence(item["text"])
        repeats_same_contact_opening = any(
            current_event_ids.intersection(previous_ids)
            and _monthly_copy_similarity(
                current_opening, _monthly_first_sentence(previous_text),
            ) >= 0.72
            for previous_text, previous_ids in seen_area_interpretations
        )
        repeats_full_interpretation = any(
            _monthly_copy_similarity(item["text"], previous_text) >= 0.76
            for previous_text, _ in seen_area_interpretations
        )
        if area_groups[key] and (repeats_same_contact_opening or repeats_full_interpretation):
            item["text"] = (
                _fallback_month_area(
                    area_titles[key], [group["event"] for group in area_groups[key]],
                    month_key=month_key, western_reader_friendly=True, area_key=key,
                )
            )
            item["event_ids"] = [id_by_identity[area_groups[key][0]["identity"]]]
            current_event_ids = {str(value) for value in item.get("event_ids") or [] if value}
        seen_area_interpretations.append((item["text"], current_event_ids))
        if area_groups[key] and (
            not 7 <= len(item["action"].split()) <= 22
            or not prose_ok(item["action"])
            or not _monthly_action_is_area_specific(item["action"], key)
            or _monthly_has_generic_filler(item["action"])
            or unsupported_astrology_facts(item["action"], sources + [area_titles[key]])
        ):
            item["action"] = fallback_area_action(key)
        elif not area_groups[key]:
            item["action"] = ""
        action_key = re.sub(r"[^a-z0-9]+", " ", item["action"].casefold()).strip()
        fifth_house_only_action_claim = (
            key == "love_and_romance"
            and area_groups.get(key)
            and all(_section05_love_is_fifth_house_only(group["event"]) for group in area_groups[key])
            and _section05_fifth_house_love_claim_is_qualified(item["action"])
        )
        if fifth_house_only_action_claim:
            item["action"] = fallback_area_action(key)
            action_key = re.sub(r"[^a-z0-9]+", " ", item["action"].casefold()).strip()
        if action_key and action_key in seen_area_actions:
            item["action"] = fallback_area_action(key)
            action_key = re.sub(r"[^a-z0-9]+", " ", item["action"].casefold()).strip()
        if action_key:
            seen_area_actions.add(action_key)
        accepted_areas[key] = item

    def make_reference(event_id: str, interpretation: str) -> MonthlyEvidenceReference:
        group = group_by_id[event_id]
        event = group["event"]
        row = rows_by_id[event_id]
        return MonthlyEvidenceReference(
            date=str(row["date"]), event_type=str(row["event_type"]),
            stream=str(row.get("stream") or "transit"),
            transit_body=str(row["transit"] or ""), aspect=str(row["aspect"] or ""),
            natal_body=str(row["natal_point"] or ""),
            method_label=str(row.get("method_label") or "") or None,
            natal_point_type=str(getattr(event, "natal_point_type", "planet") or "planet"),
            midpoint_of=getattr(event, "midpoint_of", None),
            midpoint_axis=bool(getattr(event, "midpoint_axis", False)),
            natal_context=str(row["natal_context"] or ""),
            related_dates=list(row["related_dates"]),
            timing_quality=str(row.get("timing_quality") or "unverified"),
            contact_timing=str(row.get("contact_timing") or "") or None,
            exact_contact_verified=bool(row.get("exact_contact_verified")),
            exact_pass_dates=list(row.get("exact_pass_dates") or []),
            observed_dates=list(row.get("observed_dates") or []),
            window_start_date=str(row.get("window_start_date") or "") or None,
            window_end_date=str(row.get("window_end_date") or "") or None,
            orb_degrees=_monthly_event_orb(event),
            score=abs(float(event.score or 0)) if not group["contextual"] else None,
            score_kind=str(row["score_kind"]), interpretation=interpretation,
            canonical_event_id=str(getattr(event, "canonical_event_id", "") or ""),
        )

    overview_ids = citations(overview_text, raw_overview.get("event_ids"), primary_ids | contextual_ids)
    if not overview_ids and primary:
        overview_ids = {id_by_identity[group["identity"]] for group in primary[:2]}
    elif not overview_ids and contextual:
        overview_ids = {id_by_identity[group["identity"]] for group in contextual[:1]}
    primary_activations = [
        MonthlyActivation(priority="primary", evidence=make_reference(event_id, readings[event_id]), interpretation=readings[event_id])
        for event_id in [id_by_identity[group["identity"]] for group in primary]
    ]
    secondary_activations = []
    for group in secondary:
        event_id = id_by_identity[group["identity"]]
        if group["contextual"]:
            interpretation = (
                f"This {_monthly_eclipse_label(group['event'])} is a broad calendar marker; "
                "no close contact to a named natal point was selected."
            )
            for source_event in group["events"]:
                record = dict(source_event.interpretation_record or {})
                record["monthly_reader_interpretation"] = interpretation
                source_event.interpretation_record = record
        else:
            interpretation = readings[event_id]
        secondary_activations.append(MonthlyActivation(
            priority="secondary", evidence=make_reference(event_id, interpretation), interpretation=interpretation,
        ))

    life_area_readings = []
    legacy_areas = {key: "" for key in area_titles}
    for area in selected_areas:
        key = area["key"]
        item = accepted_areas[key]
        chosen_ids = citations(item["text"], item["event_ids"], area_ids[key])
        if not chosen_ids and area_groups[key]:
            chosen_ids = {id_by_identity[area_groups[key][0]["identity"]]}
        evidence = [make_reference(event_id, readings[event_id]) for event_id in sorted(chosen_ids)]
        life_area_readings.append(MonthlyLifeAreaReading(
            area=key, priority=area["priority"], interpretation=item["text"],
            practical_action=item["action"], evidence=evidence,
        ))
        legacy_areas[key] = item["text"]

    def optional_synthesis(name: str) -> tuple[str, List[MonthlyEvidenceReference]]:
        item = generated.get(name)
        if not isinstance(item, dict):
            return "", []
        text = clean(item.get("text"))
        ids = citations(text, item.get("event_ids"), set(personal_by_id))
        matched_events = [personal_by_id[event_id] for event_id in ids if event_id in personal_by_id]
        if (not text or not ids or not prose_ok(text) or not 20 <= len(text.split()) <= 55
                or not _monthly_timing_claim_is_respected(text, matched_events)):
            return "", []
        if any(_monthly_copy_similarity(text, other) >= 0.78 for other in [overview_text, *(readings.values())]):
            return "", []
        return text, [make_reference(event_id, readings[event_id]) for event_id in sorted(ids)]

    opportunity, opportunity_evidence = optional_synthesis("opportunity")
    area_for_care, care_evidence = optional_synthesis("area_for_care")
    raw_actions = generated.get("planner_actions") if isinstance(generated.get("planner_actions"), list) else []
    actions = []
    action_evidence: List[MonthlyPracticalAction] = []
    used_action_ids: set[str] = set()

    def action_is_repeated(candidate: str) -> bool:
        candidate_core = _monthly_action_core(candidate)
        return any(
            _monthly_copy_similarity(candidate_core, _monthly_action_core(previous)) >= 0.78
            for previous in actions
        )

    for item in raw_actions:
        text = clean(item.get("text") if isinstance(item, dict) else item)
        ids = item.get("event_ids") if isinstance(item, dict) else None
        matched = {
            str(event_id) for event_id in ids
            if isinstance(event_id, str) and event_id in personal_by_id
        } if isinstance(ids, list) else set()
        if not matched and not isinstance(item, dict):
            matched = {event_id for event_id, event in personal_by_id.items() if _monthly_action_mentions_event(text, event)}
        matched_events = [personal_by_id[event_id] for event_id in matched if event_id in personal_by_id]
        if (not 5 <= len(text.split()) <= 24 or not matched or not prose_ok(text)
                or not _monthly_timing_claim_is_respected(text, matched_events)):
            continue
        if len(personal_by_id) >= 3:
            unmatched = matched - used_action_ids
            if not unmatched:
                continue
            matched = {sorted(unmatched)[0]}
        if action_is_repeated(text):
            continue
        actions.append(text if text.endswith((".", "!", "?")) else text + ".")
        used_action_ids.update(matched)
        action_evidence.append(MonthlyPracticalAction(
            text=actions[-1],
            evidence=[make_reference(event_id, readings[event_id]) for event_id in sorted(matched)],
        ))
        if len(actions) >= 3:
            break

    fallback_actions_by_event: Dict[str, List[str]] = {}

    def add_fallback_action(group: Dict[str, Any], action: str) -> bool:
        event = group["event"]
        event_id = id_by_identity[group["identity"]]
        date_label = _monthly_full_date_label(event.date) if event.date else "this month"
        aspect_labels = {
            "conjunction": "conjunction with", "opposition": "opposition to",
            "square": "square to", "trine": "trine to", "sextile": "sextile to",
            "quincunx": "quincunx to",
        }
        contact = (
            f"{event.transit_body}'s {aspect_labels.get(str(event.aspect or '').casefold(), str(event.aspect or 'contact'))} "
            f"your natal {event.natal_body}"
        )
        method = _monthly_event_method(event)
        quality = _monthly_event_timing_quality(event)
        timing_phrase = {
            "verified_exact": f"At the verified contact on {date_label}, ",
            "closest_daily_approach": f"Around the closest daily approach on {date_label}, ",
            "sampled_within_orb": f"Around the sampled observation on {date_label}, ",
            "chart_snapshot": f"In the chart snapshot dated {date_label}, ",
            "unverified": f"Around the recorded observation on {date_label}, ",
        }[quality]
        method_phrase = _monthly_method_phrase(method)
        if method_phrase:
            timing_phrase = f"{timing_phrase.rstrip(', ')}, in {method_phrase}, "
        candidate = f"{timing_phrase}use {contact} as a prompt to {action}."
        if action_is_repeated(candidate):
            return False
        actions.append(candidate)
        action_evidence.append(MonthlyPracticalAction(
            text=candidate, evidence=[make_reference(event_id, readings[event_id])],
        ))
        used_action_ids.add(event_id)
        fallback_actions_by_event.setdefault(event_id, []).append(action)
        return True

    # First use one distinct calculated contact per action when the evidence
    # pool supports it. This keeps several valid contacts from collapsing onto
    # the first event simply because it has many available wording variants.
    for group in selected_personal:
        if len(actions) >= 3:
            break
        event = group["event"]
        event_id = id_by_identity[group["identity"]]
        if len(selected_personal) >= 3 and event_id in used_action_ids:
            continue
        area_key = _section05_fallback_action_area_key(event)
        options = _MONTHLY_AREA_ACTIONS.get(
            _SECTION05_AREA_TITLES[area_key].casefold(),
            _MONTHLY_AREA_ACTIONS["career and finances"],
        )
        start_index = (event.date.month + event.date.day) % len(options) if event.date else 0
        used_options = set(fallback_actions_by_event.get(event_id, []))
        action = next((
            options[(start_index + offset) % len(options)]
            for offset in range(len(options))
            if options[(start_index + offset) % len(options)] not in used_options
            and not action_is_repeated(options[(start_index + offset) % len(options)])
        ), None)
        if action:
            add_fallback_action(group, action)

    # If fewer than three distinct contacts qualified, add different practical
    # checks grounded in the same selected contact rather than inventing more
    # astrological events or repeating one generic instruction.
    while len(actions) < 3:
        added = False
        for group in selected_personal:
            if len(actions) >= 3:
                break
            event = group["event"]
            event_id = id_by_identity[group["identity"]]
            area_key = _section05_fallback_action_area_key(event)
            options = _MONTHLY_AREA_ACTIONS.get(
                _SECTION05_AREA_TITLES[area_key].casefold(),
                _MONTHLY_AREA_ACTIONS["career and finances"],
            )
            start_index = (event.date.month + event.date.day) % len(options) if event.date else 0
            used_options = set(fallback_actions_by_event.get(event_id, []))
            action = next((
                options[(start_index + offset) % len(options)]
                for offset in range(len(options))
                if options[(start_index + offset) % len(options)] not in used_options
                and not action_is_repeated(options[(start_index + offset) % len(options)])
            ), None)
            if action and add_fallback_action(group, action):
                added = True
        if not added:
            break

    reflection = clean(generated.get("reflection_prompt"))
    if personal_by_id:
        dominant_event = next(
            (group["event"] for group in primary),
            selected_personal[0]["event"] if selected_personal else next(iter(personal_by_id.values())),
        )
        if (not reflection.endswith("?") or not 8 <= len(reflection.split()) <= 24 or not prose_ok(reflection)
                or not _monthly_text_mentions_event(reflection, dominant_event)
                or not _monthly_timing_claim_is_respected(reflection, [dominant_event])):
            reflection = _fallback_monthly_reflection(month_key, [dominant_event])
    else:
        reflection = "What practical priority would benefit from a fresh review this month?"
    rituals = reflection

    raw_headline = generated.get("headline")
    headline_item = raw_headline if isinstance(raw_headline, dict) else {"text": raw_headline, "event_ids": []}
    headline_text = clean(headline_item.get("text"))[:80]
    headline_ids = {
        str(event_id) for event_id in headline_item.get("event_ids", [])
        if isinstance(event_id, str) and event_id in primary_ids
    } if isinstance(headline_item.get("event_ids"), list) else set()
    headline_valid = (
        4 <= len(headline_text.split()) <= 10
        and bool(headline_ids)
        and not contains_internal_id(headline_text)
        and not contains_internal_generator_language(headline_text)
        and not _monthly_headline_is_technical_contact_label(headline_text)
        and not unsupported_astrology_facts(headline_text, sources)
    )
    if headline_valid:
        headline_refs = [make_reference(event_id, readings[event_id]) for event_id in sorted(headline_ids)]
    elif primary:
        event_id = id_by_identity[primary[0]["identity"]]
        # The visible Monthly Focus must summarize the same selected contact
        # shown first under Primary Chart Activations. Choosing the first
        # life-area label here could contradict that contact (for example,
        # labeling a Mercury/12th-house activation as work and resources).
        headline_text = _fallback_month_story_headline(month_key, [primary[0]["event"]])
        headline_refs = [make_reference(event_id, readings[event_id])]
    elif selected_areas:
        headline_text = "A month for considered priorities"
        headline_refs = []
    else:
        headline_text = "A month for considered priorities"
        headline_refs = []

    reflection_refs = [
        make_reference(event_id, readings[event_id])
        for event_id, event in personal_by_id.items()
        if _monthly_text_mentions_event(reflection, event)
    ][:2]
    reader_story = MonthlyReaderStory(
        headline=headline_text,
        headline_evidence=headline_refs,
        overview_evidence=[make_reference(event_id, readings.get(event_id, "")) for event_id in sorted(overview_ids)],
        primary_activations=primary_activations,
        secondary_dates=secondary_activations,
        life_areas=life_area_readings,
        opportunity=opportunity, opportunity_evidence=opportunity_evidence,
        area_for_care=area_for_care, area_for_care_evidence=care_evidence,
        practical_actions=action_evidence,
        reflection_evidence=reflection_refs,
    )

    selected_events = [group["event"] for group in selected]
    return MonthlySection(
        month=month_key, overview=overview_text, reader_story=reader_story,
        key_themes=[reader_story.headline], high_score_days=selected_events,
        caution_days=[event for event in selected_events if (event.aspect or "").casefold() in CHALLENGING_ASPECTS],
        career_and_finance=legacy_areas["career_and_finance"],
        love_and_romance=legacy_areas["love_and_romance"],
        home_and_family=legacy_areas["home_and_family"],
        health_and_routines=legacy_areas["health_and_routines"],
        growth_and_learning=legacy_areas["growth_and_learning"],
        inner_work=legacy_areas["inner_work"],
        aspect_grid=[{"date": event.date.isoformat(), "transit": event.transit_body,
                      "natal": event.natal_body, "aspect": event.aspect, "score": event.score}
                     for event in selected_events],
        rituals_and_journal=rituals, reflection_prompt=reflection, planner_actions=actions,
    )


async def _generate_month_section(
    month_key: str,
    events: List[EventSummary],
    *,
    western_reader_friendly: bool = False,
    llm_enabled: bool = True,
) -> MonthlySection:
    theme_labels = _monthly_theme_labels(events)
    themes: Set[str] = set(theme_labels or ["General monthly planning"])
    # Score represents calculated contact intensity, not a favorable/unfavorable
    # sign. Aspect geometry supplies the separate supportive/demanding label.
    high_score_days = select_monthly_event_cards(events, limit=8)
    caution_days = select_monthly_event_cards(
        [e for e in events if (e.aspect or "").lower() in CHALLENGING_ASPECTS], limit=6,
    )

    # LOG event sections for debugging
    section_counts = {}
    for ev in events:
        section = ev.section or "none"
        section_counts[section] = section_counts.get(section, 0) + 1
    logger.info(f"MONTH_{month_key}_SECTIONS: {section_counts}")

    # Build all prompts
    overview_prompt = build_month_overview_prompt(month_key, events, themes)

    # Separate events by ALL 11 themes
    theme_events = {
        "career": [e for e in events if e.section == "career" and not _monthly_is_contextual_calendar(e)],
        "money": [e for e in events if e.section == "money" and not _monthly_is_contextual_calendar(e)],
        "love": [e for e in events if e.section == "love" and not _monthly_is_contextual_calendar(e)],
        "home_family": [e for e in events if e.section == "home_family" and not _monthly_is_contextual_calendar(e)],
        "community_goals": [e for e in events if e.section == "community_goals" and not _monthly_is_contextual_calendar(e)],
        "creativity_children": [e for e in events if e.section == "creativity_children" and not _monthly_is_contextual_calendar(e)],
        "health_routines": [e for e in events if e.section == "health_routines" and not _monthly_is_contextual_calendar(e)],
        "mindset_communication": [e for e in events if e.section == "mindset_communication" and not _monthly_is_contextual_calendar(e)],
        "study_travel": [e for e in events if e.section == "study_travel" and not _monthly_is_contextual_calendar(e)],
        "inner_spiritual": [e for e in events if e.section == "inner_spiritual" and not _monthly_is_contextual_calendar(e)],
        "innovation": [e for e in events if e.section == "innovation" and not _monthly_is_contextual_calendar(e)],
    }

    # LOG theme event counts
    theme_counts = {k: len(v) for k, v in theme_events.items() if v}
    logger.info(f"MONTH_{month_key}_THEME_EVENTS: {theme_counts}")

    # DYNAMIC: Generate sections with ANY events (even 1 event is enough for meaningful guidance)
    # Core life areas (career, love, home, health) should ALWAYS be generated
    # Set MIN_EVENTS_FOR_SECTION=0 to always generate all sections regardless of events
    MIN_EVENTS_FOR_SECTION = int(os.getenv("MIN_EVENTS_FOR_SECTION", "1"))  # Lowered from 3 to 1
    MIN_SCORE_FOR_SECTION = float(os.getenv("MIN_SCORE_FOR_SECTION", "0.5"))  # Lowered from 0.7 to 0.5

    # Core life areas that should ALWAYS be generated (user expectations)
    CORE_SECTIONS = {"career", "love", "home_family", "health_routines"}

    def should_generate_section(events_list, theme_key=None):
        # Core sections always generate (even with 0 events - LLM will provide general guidance)
        if theme_key in CORE_SECTIONS:
            return True

        # For other sections, check if there are ANY events
        if not events_list:
            return False
        if len(events_list) >= MIN_EVENTS_FOR_SECTION:
            return True
        # Check if any event is high-scoring
        return any(e.score >= MIN_SCORE_FOR_SECTION for e in events_list)

    # Group themes for combined sections (backward compatible)
    career_finance_events = theme_events["career"] + theme_events["money"]
    love_romance_events = theme_events["love"]
    home_family_events = theme_events["home_family"]
    health_routines_events = theme_events["health_routines"]
    growth_learning_events = (theme_events["study_travel"] +
                               theme_events["mindset_communication"] +
                               theme_events["creativity_children"] +
                               theme_events["community_goals"])
    inner_work_events = theme_events["inner_spiritual"] + theme_events["innovation"]

    # Build deterministic planner actions for the no-LLM path. The same
    # evidence-ranked actions are also supplied as a fallback when LLM copy is
    # requested but unavailable.
    fallback_actions = _fallback_monthly_planner_actions(
        month_key, high_score_days + caution_days,
        western_reader_friendly=western_reader_friendly,
    )
    prompts = []
    if llm_enabled:
        # LLM:false must be a hard boundary: do not create or schedule any
        # model coroutines. The downstream evidence-linked fallbacks construct
        # all customer-facing monthly fields deterministically.
        prompts.append(("overview", _call_llm(overview_prompt, context=f"{month_key}_overview")))
        if should_generate_section(career_finance_events, "career"):
            prompts.append(("career_and_finance", _call_llm(
                build_section_prompt(month_key, "career and finance", career_finance_events or []),
                context=f"{month_key}_career"
            )))
        if should_generate_section(love_romance_events, "love"):
            prompts.append(("love_and_romance", _call_llm(
                build_section_prompt(month_key, "love and romance", love_romance_events or []),
                context=f"{month_key}_love"
            )))
        if should_generate_section(home_family_events, "home_family"):
            prompts.append(("home_and_family", _call_llm(
                build_section_prompt(month_key, "home and family", home_family_events or []),
                context=f"{month_key}_home"
            )))
        if should_generate_section(health_routines_events, "health_routines"):
            prompts.append(("health_and_routines", _call_llm(
                build_section_prompt(month_key, "health and routines", health_routines_events or []),
                context=f"{month_key}_health"
            )))
        if should_generate_section(growth_learning_events):
            prompts.append(("growth_and_learning", _call_llm(
                build_section_prompt(month_key, "growth and learning", growth_learning_events),
                context=f"{month_key}_growth"
            )))
        if should_generate_section(inner_work_events):
            prompts.append(("inner_work", _call_llm(
                build_section_prompt(month_key, "inner work and innovation", inner_work_events),
                context=f"{month_key}_inner"
            )))
        prompts.append(("rituals_and_journal", _call_llm(
            build_rituals_prompt(month_key, themes, high_score_days, caution_days),
            context=f"{month_key}_rituals"
        )))
        planner_prompt = build_planner_actions_prompt(month_key, high_score_days, caution_days)
        prompts.append(("planner_actions", _generate_bullets(
            planner_prompt, fallback_actions, context=f"{month_key}_planner"
        )))

    # Execute only the relevant LLM calls in parallel
    section_names, section_tasks = zip(*prompts) if prompts else ([], [])

    # LOG which sections will be generated
    logger.info(f"MONTH_{month_key}_SECTIONS_TO_GENERATE: {list(section_names)}")

    section_results = await asyncio.gather(*section_tasks) if section_tasks else []

    # Map results back to section names
    results = dict(zip(section_names, section_results))

    # LOG which sections have content
    sections_with_content = {k: len(v) if isinstance(v, str) else len(v) if isinstance(v, list) else 0
                             for k, v in results.items() if v}
    logger.info(f"MONTH_{month_key}_SECTIONS_GENERATED: {sections_with_content}")

    # Extract with fallbacks
    overview_text = results.get("overview", "")
    career_text = results.get("career_and_finance", "")
    love_text = results.get("love_and_romance", "")
    family_text = results.get("home_and_family", "")
    health_text = results.get("health_and_routines", "")
    growth_text = results.get("growth_and_learning", "")
    inner_text = results.get("inner_work", "")
    planner_bullets = []
    seen_actions = set()
    for action in list(results.get("planner_actions", []) or [])[:3] + fallback_actions:
        clean_action = " ".join(str(action or "").split()).strip()
        if not _monthly_prose_is_grounded(clean_action, events, month_key):
            continue
        action_key = re.sub(r"[^a-z0-9]+", " ", clean_action.casefold()).strip()
        if not clean_action or action_key in seen_actions:
            continue
        seen_actions.add(action_key)
        planner_bullets.append(clean_action)
        if len(planner_bullets) >= 3:
            break

    rituals_text = results.get("rituals_and_journal", "")
    reflection_text = next(
        (match.group(0).strip() for match in re.finditer(r"[^\n.!?]*\?", rituals_text or "") if len(match.group(0).strip()) > 15),
        "",
    )
    if not _monthly_prose_is_grounded(reflection_text, events, month_key):
        theme = theme_labels[0] if theme_labels else "this month's priorities"
        reflection_text = f"What is one practical choice I can make this month to give more attention to {theme.casefold()}?"

    overview_text = _evidence_linked_month_area(
        overview_text, "the month's main themes", events,
        overview=True, month_key=month_key,
        western_reader_friendly=western_reader_friendly,
    )
    career_text = _evidence_linked_month_area(
        career_text, "career and finances", career_finance_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )
    love_text = _evidence_linked_month_area(
        love_text, "love and relationships", love_romance_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )
    family_text = _evidence_linked_month_area(
        family_text, "home and family", home_family_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )
    health_text = _evidence_linked_month_area(
        health_text, "health and routines", health_routines_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )
    growth_text = _evidence_linked_month_area(
        growth_text, "growth and learning", growth_learning_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )
    inner_text = _evidence_linked_month_area(
        inner_text, "inner work", inner_work_events,
        western_reader_friendly=western_reader_friendly, month_key=month_key,
    )

    return MonthlySection(
        month=month_key,
        overview=overview_text,
        key_themes=theme_labels,
        high_score_days=high_score_days,
        caution_days=caution_days,
        career_and_finance=career_text,
        love_and_romance=love_text,
        home_and_family=family_text,
        health_and_routines=health_text,
        growth_and_learning=growth_text,
        inner_work=inner_text,
        aspect_grid=[
            {
                "date": ev.date.isoformat(),
                "transit": ev.transit_body,
                "natal": ev.natal_body,
                "aspect": ev.aspect,
                "score": ev.score,
            }
            for ev in events[:20]
        ],
        rituals_and_journal=(
            rituals_text if _monthly_prose_is_grounded(rituals_text, events, month_key)
            else _fallback_paragraph("Rituals", month_key)
        ),
        reflection_prompt=reflection_text,
        planner_actions=planner_bullets,
    )


def _fallback_monthly_planner_actions(
    month_key: str,
    events: List[EventSummary],
    limit: int = 3,
    *,
    western_reader_friendly: bool = False,
) -> List[str]:
    """Create distinct, date-linked actions from this month's strongest contacts."""
    try:
        month_date = dt.date.fromisoformat(f"{str(month_key)[:7]}-01")
        month_label = month_date.strftime("%B %Y")
    except (TypeError, ValueError):
        month_label = str(month_key or "This month")

    def intensity(event: EventSummary) -> float:
        try:
            value = abs(float(event.ranking_score if event.ranking_score is not None else event.score or 0.0))
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return value if math.isfinite(value) else 0.0

    ordered = select_monthly_event_cards(sorted(events, key=intensity, reverse=True), limit=limit)
    actions: List[str] = []
    area_actions = {
        "career": [
            "compare the proposed scope with your current responsibilities and available time",
            "write down one outcome you want and the next step you control",
            "confirm expectations, decision rights and deadlines before agreeing to more work",
        ],
        "money": [
            "check the figures and timing before changing a budget or commitment",
            "list shared costs and clarify who is responsible for each one",
            "compare the proposed expense with your current priorities and reserves",
        ],
        "love": [
            "state one expectation plainly and invite the other person to respond",
            "make time for a conversation about what each person can realistically offer",
            "confirm shared plans before assuming you both understand them the same way",
        ],
        "home_family": [
            "agree on who will handle one practical household responsibility",
            "check the timing and cost before committing to a home-related plan",
            "set aside time for a family conversation that needs a clear decision",
        ],
        "health_routines": [
            "adjust one routine to fit the time and energy you actually have",
            "schedule a pause between demanding tasks and notice what helps you recover",
            "use qualified professional advice for health concerns or treatment decisions",
        ],
        "study_travel": [
            "check the time, cost and requirements for the learning or travel plan",
            "choose one skill to practise and schedule a short first session",
            "write down the information you still need before making a larger commitment",
        ],
        "mindset_communication": [
            "prepare the key points before an important conversation or message",
            "verify details and ask one clarifying question before replying",
            "set aside focused time for the writing or learning task you have postponed",
        ],
        "creativity_children": [
            "protect a realistic block of time for the creative activity you value",
            "decide what materials or support you need before starting the project",
            "share one draft or idea with someone who can give useful feedback",
        ],
        "community_goals": [
            "follow up with one useful contact and state clearly what you are asking",
            "check whether a group commitment still fits your priorities",
            "turn one longer-term aim into a next step you can complete this month",
        ],
        "inner_spiritual": [
            "set aside quiet time to review what is within your control",
            "write down one assumption and check it against current information",
            "make space for rest before taking on another obligation",
        ],
        "innovation": [
            "test a new method on a small task before changing the wider plan",
            "keep a backup for the routine or tool you are experimenting with",
            "review what worked after one week and adjust the next trial",
        ],
    }
    used_by_area: Dict[str, int] = {}
    for action_index in range(limit if ordered else 0):
        event = ordered[action_index % len(ordered)]
        date_label = _monthly_full_date_label(event.date) if event.date else month_label
        area = str(event.section or "general").casefold()
        if western_reader_friendly:
            angle_area = _monthly_direct_angle_area_key(event)
            if angle_area:
                area = {
                    "career_and_finance": "career",
                    "love_and_romance": "love",
                    "home_and_family": "home_family",
                    "health_and_routines": "health_routines",
                    "growth_and_learning": "study_travel",
                    "inner_work": "inner_spiritual",
                }.get(angle_area, area)
        choices = area_actions.get(area, [
            "check the current facts and choose one manageable next step",
            "write down the main question you need answered before deciding",
            "review the result at month's end and adjust your plan if needed",
        ])
        choice_index = used_by_area.get(area, 0)
        used_by_area[area] = choice_index + 1
        instruction = choices[choice_index % len(choices)]
        if _monthly_is_contextual_calendar(event):
            actions.append(
                f"{date_label}: Treat the {_monthly_calendar_label(event)} as broad calendar context, "
                f"not as a personal activation. {instruction[:1].upper() + instruction[1:]}."
            )
            continue
        timing_lead = f"{date_label}:"
        if western_reader_friendly:
            timing_quality = _monthly_event_timing_quality(event)
            timing_lead = {
                "verified_exact": f"Verified contact on {date_label}:",
                "closest_daily_approach": f"Closest daily approach on {date_label}:",
                "sampled_within_orb": f"Sampled observation on {date_label}:",
                "chart_snapshot": f"Chart snapshot dated {date_label}:",
                "unverified": f"Recorded observation on {date_label} (exactness unverified):",
            }[timing_quality]
            method = _monthly_event_method(event)
            if method:
                timing_lead = f"{method}: {timing_lead[0].lower() + timing_lead[1:]}"
        if _monthly_has_natal_aspect(event):
            transit = _monthly_clean_point(event.transit_body)
            natal = _monthly_clean_point(event.natal_body)
            aspect = str(event.aspect or "contact").casefold()
            verb = {
                "square": "squares", "trine": "trines", "sextile": "forms a sextile to",
                "opposition": "opposes", "quincunx": "forms a quincunx to",
                "conjunction": "conjoins",
            }.get(aspect, aspect)
            contact_lead = f"As {transit} {verb} your natal {natal}"
        else:
            contact_lead = "For this month's timing"
        actions.append(f"{timing_lead} {contact_lead}, {instruction}.")

    baseline = [
        "Choose one priority and schedule its first practical step.",
        "Write down what information you need before making a commitment.",
        "Set a date to review progress and adjust the plan if needed.",
    ]
    for item in baseline:
        if len(actions) >= limit:
            break
        actions.append(f"{month_label}: {item}")
    return actions[:limit]


def _fallback_monthly_reflection(month_key: str, events: List[EventSummary]) -> str:
    _, month_full, _ = _monthly_period_labels(month_key)
    month_label = month_full.rsplit(" ", 1)[0]
    if not events:
        step = _monthly_general_review_step(month_key)
        return f"In {month_label}, what would help you {step}?"
    groups = _section05_contact_groups(events)
    ranked = _section05_rank_contact_groups(groups, limit=1)
    event = ranked[0]["event"] if ranked else select_monthly_event_cards(events, limit=1)[0]
    if _monthly_is_contextual_calendar(event):
        return f"What priority merits review during {month_label}'s {_monthly_calendar_label(event)} calendar marker?"
    area = str(event.section or "general").casefold()
    angle_area = _monthly_direct_angle_area_key(event)
    if angle_area:
        area = {
            "career_and_finance": "career",
            "love_and_romance": "love",
            "home_and_family": "home_family",
            "health_and_routines": "health_routines",
            "growth_and_learning": "study_travel",
            "inner_work": "inner_spiritual",
        }.get(angle_area, area)
    area_question = {
        "career": "work decision", "money": "money decision", "love": "relationship choice",
        "home_family": "home decision", "health_routines": "routine change",
        "study_travel": "learning choice", "mindset_communication": "communication choice",
        "creativity_children": "creative priority", "community_goals": "shared goal",
        "inner_spiritual": "private priority", "innovation": "new approach",
    }.get(area, "practical choice")
    transit = _monthly_clean_point(event.transit_body) or "this contact"
    natal = _monthly_clean_point(event.natal_body)
    if natal:
        event_date = _monthly_full_date_label(event.date) if event.date else month_label
        timing_quality = _monthly_event_timing_quality(event)
        question_opening = {
            "verified_exact": f"{event_date}",
            "closest_daily_approach": f"Closest daily approach on {event_date}",
            "sampled_within_orb": f"Sampled observation on {event_date}",
            "chart_snapshot": f"In the {event_date} snapshot",
            "unverified": f"Around the recorded observation on {event_date}",
        }[timing_quality]
        aspect = str(event.aspect or "contacts").casefold().strip()
        verb = {
            "conjunction": "conjoins", "conjunct": "conjoins",
            "opposition": "opposes", "opposite": "opposes",
            "square": "squares", "trine": "trines", "sextile": "forms a sextile to",
            "quincunx": "forms a quincunx to", "inconjunct": "forms a quincunx to",
        }.get(aspect, f"makes a {aspect}")
        context = _natal_context_without_target(event.natal_context, natal)
        sign_match = re.search(
            r"\bin\s+(Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
            context, re.IGNORECASE,
        )
        placement = f" in {sign_match.group(1)}" if sign_match else ""
        house_match = re.search(r"\bhouse\s+(\d+)\b", context, re.IGNORECASE)
        if house_match:
            provisional = " (provisional)" if re.search(r"\bprovisional\b", context, re.IGNORECASE) else ""
            placement += f", house {house_match.group(1)}{provisional}"
        contact_clause = f"{transit} {verb} your natal {natal}{placement}"
        return f"{question_opening}: Which {area_question} merits attention as {contact_clause}?"
    return f"What {area_question} deserves attention in {month_label}?"


def _monthly_action_core(text: str) -> str:
    """Compare the customer action separately from its repeated evidence lead-in."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    match = re.search(r"\bas a prompt to\s+(.+)$", value, re.IGNORECASE)
    if match:
        value = match.group(1).strip()
    return value.rstrip(" .;:")


def _monthly_copy_similarity(first: str, second: str) -> float:
    stopwords = {
        "a", "an", "and", "are", "as", "at", "be", "before", "by", "can", "for", "from",
        "in", "into", "is", "it", "of", "on", "or", "the", "this", "to", "with", "you",
        "your", "month", "monthly", "may", "might", "will", "could", "should", "what",
    }
    tokenize = lambda value: {
        word for word in re.findall(r"[a-z0-9]+", str(value or "").casefold())
        if len(word) > 2 and word not in stopwords
    }
    left, right = tokenize(first), tokenize(second)
    if not left or not right:
        return 1.0 if str(first or "").strip() == str(second or "").strip() else 0.0
    return len(left & right) / len(left | right)


def _monthly_text_reuses_substantive_sentence(first: str, second: str) -> bool:
    """Find a substantially repeated sentence across two customer-facing blocks."""
    first_sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", str(first or ""))
        if len(sentence.split()) >= 7
    ]
    second_sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", str(second or ""))
        if len(sentence.split()) >= 7
    ]
    return any(
        _monthly_copy_similarity(first_sentence, second_sentence) >= 0.78
        for first_sentence in first_sentences
        for second_sentence in second_sentences
    )


def _monthly_overview_repeats_contact_reading(overview: str, contact_reading: str) -> bool:
    """Reject close sentence reuse between a monthly summary and its contact card."""
    return _monthly_text_reuses_substantive_sentence(overview, contact_reading)


def _monthly_first_sentence(text: str) -> str:
    """Return a normalized first sentence for monthly-opening quality checks."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return re.split(r"(?<=[.!?])\s+", value, maxsplit=1)[0].strip()


def _fallback_month_story_headline(month_key: str, events: List[EventSummary]) -> str:
    """Build a month-specific, reader-facing heading from selected evidence."""
    _, month_label, _ = _monthly_period_labels(month_key)
    month_name = month_label.split()[0] if month_label else "Monthly"
    selected = select_monthly_event_cards(events, limit=1)
    event = selected[0] if selected else None
    if event is None:
        return f"{month_name}: practical priorities for the month"
    if _monthly_is_contextual_calendar(event):
        return f"{month_name}: {_monthly_calendar_label(event)} as calendar context"

    transit = _monthly_clean_point(event.transit_body) or "Transit"
    natal = _monthly_clean_point(event.natal_body)
    if not natal:
        return f"{month_name}: a calculated contact to review"
    transit_key = re.sub(r"[^a-z]+", "", transit.casefold())
    natal_key = re.sub(r"[^a-z]+", "", natal.casefold())
    planet_themes = {
        "sun": "self-direction", "moon": "emotional needs", "mercury": "communication",
        "venus": "values and cooperation", "mars": "initiative", "jupiter": "growth",
        "saturn": "responsibility", "uranus": "independence", "neptune": "ideals",
        "pluto": "influence", "chiron": "sensitive priorities", "northnode": "new directions",
        "truenode": "new directions", "meannode": "new directions",
    }
    transit_theme = planet_themes.get(transit_key, "changing priorities")
    angle_themes = {
        "ascendant": "self-direction", "asc": "self-direction",
        "descendant": "relationship expectations", "dsc": "relationship expectations",
        "midheaven": "public priorities", "mc": "public priorities",
        "imumcoeli": "home foundations", "ic": "home foundations",
    }
    target_theme = angle_themes.get(natal_key, "")
    if not target_theme:
        context = str(event.natal_context or "")
        house_match = re.search(r"\bhouse\s+(\d{1,2})\b", context, re.IGNORECASE)
        house_topics = {
            1: "personal direction", 2: "resources", 3: "communication and learning",
            4: "home foundations", 5: "creative interests", 6: "daily routines",
            7: "relationships and agreements", 8: "shared responsibilities",
            9: "learning and wider plans", 10: "public responsibilities",
            11: "networks and shared goals", 12: "private priorities",
        }
        house_topic = house_topics.get(int(house_match.group(1))) if house_match else ""
        natal_theme = planet_themes.get(natal_key, "natal themes")
        combined_topics = {
            ("moon", 6): "emotional needs and daily routines",
            ("moon", 9): "emotional needs and wider plans",
            ("sun", 1): "personal direction",
            ("sun", 10): "identity and public responsibilities",
            ("mercury", 12): "private thinking and communication",
            ("venus", 11): "values and shared goals",
            ("mars", 10): "initiative and public responsibilities",
            ("saturn", 10): "responsibility and public priorities",
        }
        target_theme = combined_topics.get((natal_key, int(house_match.group(1)))) if house_match else None
        target_theme = target_theme or (house_topic or natal_theme)

    aspect = str(event.aspect or "").casefold().strip()
    if aspect in {"square", "opposition", "quincunx", "inconjunct"}:
        title = f"Balance {transit_theme} with {target_theme}"
    elif aspect in {"trine", "sextile"}:
        title = f"Use {transit_theme} to support {target_theme}"
    else:
        title = f"Give {target_theme} focused attention"
    return f"{month_name}: {title}"


def _monthly_headline_is_technical_contact_label(headline: str) -> bool:
    """Reject a month title that simply repeats a planet/aspect formula."""
    body = (
        r"sun|moon|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|chiron|"
        r"north\s+node|south\s+node|true\s+node|mean\s+node"
    )
    aspect = (
        r"conjunction|conjunct|conjoins?|opposition|opposes?|opposite|"
        r"squares?|trines?|sextiles?|quincunxes?|inconjunct"
    )
    return bool(re.search(
        rf"\b(?:{body})(?:['’]s)?\s+(?:exact\s+)?(?:{aspect})\b",
        str(headline or ""), re.IGNORECASE,
    ))


def _is_natal_moon_return_headline(headline: str) -> bool:
    """Identify a Moon-to-natal-Moon title that may overstate a short trigger."""
    return bool(re.search(
        r"\bmoon(?:['’]s)?\s+(?:conjunction|conjunct)\s+(?:to\s+)?(?:your\s+)?natal\s+moon\b",
        str(headline or ""),
        re.IGNORECASE,
    ))


def _monthly_has_template_month_opening(text: str) -> bool:
    """Flag recurring calendar-led openers that do not explain the chart contact."""
    opening = _monthly_first_sentence(text).casefold()
    month_names = (
        r"january|february|march|april|may|june|july|august|september|october|"
        r"november|december"
    )
    return bool(re.search(
        rf"^(?:(?:{month_names})(?:\s+20\d{{2}})?\s+)?"
        r"(?:this month|the month|the month ahead|these contacts|the selected contacts|"
        r"the calculated contacts|overall)\s+(?:brings?|highlights?|puts?|places?|"
        r"cent(?:er|res)?s?|focus(?:es)?|offers?|asks?)\b|"
        rf"^(?:{month_names})(?:\s+20\d{{2}})?\s+(?:brings?|highlights?|puts?|"
        r"places?|cent(?:er|res)?s?|focus(?:es)?|offers?|asks?)\s+.+\b(?:into focus|to the fore)\b|"
        r"^(?:the clearest chart thread|one chart-linked theme|a second chart-linked thread|"
        r"a separate chart thread|there is also a distinct chart link)\b",
        opening,
    ))


def _western_cross_section_reference_texts(
    annual_synthesis: Dict[str, Any],
    turning_points: List[MajorTurningPoint],
) -> List[str]:
    """Collect substantial Section 03/04 prose for Section 05 copy checks."""
    references: List[str] = []

    def plain(value: Any) -> Dict[str, Any]:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="python")
        return value if isinstance(value, dict) else {}

    for item in annual_synthesis.get("annual_life_forecasts") or []:
        row = plain(item)
        for field in ("overview", "opportunities", "challenges"):
            text = re.sub(r"\s+", " ", str(row.get(field) or "")).strip()
            if len(text.split()) >= 15:
                references.append(text)
        actions = row.get("practical_actions") or []
        if isinstance(actions, str):
            actions = [actions]
        for action in actions if isinstance(actions, list) else []:
            text = re.sub(r"\s+", " ", str(action or "")).strip()
            if len(text.split()) >= 15:
                references.append(text)

    for point in turning_points:
        row = plain(point)
        text = re.sub(r"\s+", " ", str(row.get("practical_implication") or "")).strip()
        if len(text.split()) >= 15:
            references.append(text)

    # Avoid spending comparison and prompt budget on the same sentence twice.
    return list(dict.fromkeys(references))


def _reduce_near_duplicate_western_03_04_copy(
    annual_synthesis: Dict[str, Any],
    turning_points: List[MajorTurningPoint],
) -> None:
    """Keep near-verbatim Section 04 readings from repeating Section 03 prose."""
    section_three: List[str] = []
    for item in annual_synthesis.get("annual_life_forecasts") or []:
        row = item.model_dump(mode="python") if hasattr(item, "model_dump") else item
        if not isinstance(row, dict):
            continue
        for field in ("overview", "opportunities", "challenges", "practical_actions"):
            value = row.get(field) or []
            values = value if isinstance(value, list) else [value]
            section_three.extend(
                re.sub(r"\s+", " ", str(text or "")).strip()
                for text in values
                if len(str(text or "").split()) >= 15
            )

    seen_section_four: List[str] = []
    for point in turning_points:
        current = re.sub(r"\s+", " ", str(point.practical_implication or "")).strip()
        repeated_against = next((
            previous for previous in [*section_three, *seen_section_four]
            if _monthly_copy_similarity(current, previous) >= 0.82
        ), None)
        if repeated_against:
            title_parts = str(point.title or "").split()
            transit_body = title_parts[0] if title_parts else ""
            aspect = title_parts[1] if len(title_parts) > 1 else ""
            natal_body = ""
            match = re.search(r"\bnatal\s+(.+?)(?:\s*\(|$)", str(point.title or ""), re.IGNORECASE)
            if match:
                natal_body = match.group(1).strip()
            point.practical_implication = _turning_point_practical_reading(
                point.category,
                aspect,
                "; ".join(point.affected_areas or []),
                point.title,
                transit_body=transit_body,
                natal_body=natal_body,
            )
            logger.info(
                "western_cross_section_copy_replaced section=04 reason=near_duplicate_of_section_03_or_04"
            )
            current = point.practical_implication
        if current:
            seen_section_four.append(current)


def _deduplicate_repeated_month_narratives(
    months: List[MonthlySection],
    *,
    cross_section_references: Optional[List[str]] = None,
) -> None:
    """Replace repeated Section 05 prose with this month's evidence-based copy."""
    cross_section_references = [
        str(value).strip() for value in (cross_section_references or []) if str(value).strip()
    ]
    area_fields = (
        ("career_and_finance", "Career and finances"),
        ("love_and_romance", "Love and relationships"),
        ("home_and_family", "Home and family"),
        ("health_and_routines", "Health and routines"),
        ("growth_and_learning", "Growth and learning"),
        ("inner_work", "Inner work and innovation"),
    )
    seen_overviews: List[str] = []
    seen_overview_openings: List[str] = []
    seen_headlines: List[str] = []
    seen_areas: Dict[str, List[str]] = {field: [] for field, _ in area_fields}
    seen_reflections: List[str] = []
    seen_contact_readings: List[str] = []
    contact_readings_by_key: Dict[tuple[str, ...], List[str]] = {}
    seen_contact_keys: set[tuple[str, ...]] = set()
    first_contact_dates: Dict[tuple[str, ...], dt.date] = {}

    def event_matches_reference(event: EventSummary, reference: MonthlyEvidenceReference) -> bool:
        """Match a calculated event to the evidence already shown on a card."""
        event_id = str(getattr(event, "canonical_event_id", "") or "").strip()
        reference_id = str(getattr(reference, "canonical_event_id", "") or "").strip()
        if event_id and reference_id:
            return event_id == reference_id

        if (
            str(event.transit_body or "").casefold() != str(reference.transit_body or "").casefold()
            or str(event.natal_body or "").casefold() != str(reference.natal_body or "").casefold()
            or str(event.aspect or "").casefold() != str(reference.aspect or "").casefold()
            or str(event.stream or "transit").casefold() != str(reference.stream or "transit").casefold()
            or _monthly_event_method(event).casefold() != str(reference.method_label or "").casefold()
            or str(event.natal_point_type or "planet").casefold() != str(reference.natal_point_type or "planet").casefold()
            or str(event.midpoint_of or "").casefold() != str(reference.midpoint_of or "").casefold()
            or bool(event.midpoint_axis) != bool(reference.midpoint_axis)
        ):
            return False

        reference_dates = {
            str(value)[:10]
            for value in [
                reference.date, *(reference.related_dates or []),
                *(reference.exact_pass_dates or []), *(reference.observed_dates or []),
            ]
            if value
        }
        if not reference_dates:
            return True
        event_record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
        event_dates = {
            str(value)[:10]
            for value in [
                event.date.isoformat() if event.date else "",
                *(event_record.get("section05_related_dates") or []),
                *(event_record.get("section05_exact_pass_dates") or []),
                *(event_record.get("section05_observed_dates") or []),
            ]
            if value
        }
        return bool(reference_dates & event_dates)

    def contact_family_key(event: EventSummary) -> tuple[str, ...]:
        return (
            str(event.transit_body or ""), str(event.natal_body or ""),
            str(event.aspect or ""), str(event.natal_context or ""),
            *_monthly_event_technique_identity(event),
        )

    for month in sorted(months, key=lambda item: item.month):
        seen_this_month: set[tuple[str, ...]] = set()
        for event in [*(month.high_score_days or []), *(month.caution_days or [])]:
            event_key = (
                event.date.isoformat(), str(event.transit_body or ""),
                str(event.natal_body or ""), str(event.aspect or ""),
                *_monthly_event_technique_identity(event),
            )
            contact_key = contact_family_key(event)
            if event_key in seen_this_month:
                continue
            seen_this_month.add(event_key)
            prior_date = first_contact_dates.get(contact_key)
            if event.date and prior_date is None:
                first_contact_dates[contact_key] = event.date
            record = dict(event.interpretation_record or {})
            reading = re.sub(
                r"\s+", " ", str(record.get("monthly_reader_interpretation") or ""),
            ).strip()
            normalized_reading = _monthly_normalize_editorial_artifacts(reading)
            if normalized_reading != reading:
                reading = normalized_reading
                record["monthly_reader_interpretation"] = reading
                if record.get("llm_monthly_interpretation"):
                    record["llm_monthly_interpretation"] = _monthly_normalize_editorial_artifacts(
                        record.get("llm_monthly_interpretation")
                    )
                event.interpretation_record = record
            repeated_copy = bool(reading) and any(
                _monthly_copy_similarity(reading, previous) >= 0.91
                for previous in [*seen_contact_readings, *cross_section_references]
            )
            repeated_contact_sentence = bool(reading and prior_date) and any(
                _monthly_text_reuses_substantive_sentence(reading, previous)
                for previous in contact_readings_by_key.get(contact_key, [])
            )
            editorial_failure = bool(reading) and (
                _monthly_has_grammar_artifact(reading)
                or contains_internal_id(reading)
                or contains_internal_generator_language(reading)
            )
            # A recurring contact may deserve a new interpretation in a later
            # month. Do not replace it solely because its chart signature
            # matches an earlier event; replace only near-duplicate wording,
            # a reused substantive sentence, or copy that fails editorial checks.
            if reading and (repeated_copy or repeated_contact_sentence or editorial_failure):
                area = _monthly_area_label(str(event.section or "general"))
                reading = _fallback_monthly_contact_reading(
                    event, area, include_date=True, repeated=True,
                    prior_date=prior_date,
                )
                record["monthly_reader_interpretation"] = reading
                event.interpretation_record = record
            if reading:
                seen_contact_readings.append(reading)
                contact_readings_by_key.setdefault(contact_key, []).append(reading)
            seen_contact_keys.add(contact_key)

        # Keep the structured Section 05 cards synchronized with the shared
        # interpretation record if duplicate prose was replaced above.
        if month.reader_story:
            story = month.reader_story
            headline = re.sub(r"\s+", " ", str(story.headline or "")).strip()
            repeated_headline = bool(headline) and any(
                _monthly_copy_similarity(headline, previous) >= 0.58
                for previous in seen_headlines
            )
            generic_headline = bool(re.search(
                r"^(?:a month for considered priorities|monthly focus|general priorities)$",
                headline, re.IGNORECASE,
            ))
            headline_events = [*(month.high_score_days or []), *(month.caution_days or [])]
            selected_event = None
            replace_moon_return = _is_natal_moon_return_headline(headline)
            if replace_moon_return:
                # A lunar return can be useful supporting context, but it
                # should not headline a month when a stronger non-lunar
                # contact is already selected for the reader-facing story.
                story_references = [
                    activation.evidence
                    for activation in [*story.primary_activations, *story.secondary_dates]
                ]
                eligible_non_lunar = []
                for event in headline_events:
                    if (
                        str(event.transit_body or "").casefold() == "moon"
                        or not str(event.natal_body or "").strip()
                        or _monthly_is_contextual_calendar(event)
                    ):
                        continue
                    event_date = event.date.isoformat() if event.date else ""
                    event_record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
                    for reference in story_references:
                        reference_dates = {
                            str(value)[:10]
                            for value in [reference.date, *(reference.related_dates or [])]
                            if value
                        }
                        if (
                            reference.transit_body.casefold() == str(event.transit_body or "").casefold()
                            and reference.natal_body.casefold() == str(event.natal_body or "").casefold()
                            and reference.aspect.casefold() == str(event.aspect or "").casefold()
                            and _monthly_event_method(event).casefold() == str(reference.method_label or "").casefold()
                            and str(event.stream or "transit").casefold() == str(reference.stream or "transit").casefold()
                            and str(event.natal_point_type or "planet").casefold() == str(reference.natal_point_type or "planet").casefold()
                            and str(event.midpoint_of or "").casefold() == str(reference.midpoint_of or "").casefold()
                            and bool(event.midpoint_axis) == bool(reference.midpoint_axis)
                            and (
                                not reference_dates
                                or event_date in reference_dates
                                or bool(
                                    {str(value)[:10] for value in event_record.get("section05_related_dates") or []}
                                    & reference_dates
                                )
                            )
                        ):
                            eligible_non_lunar.append(event)
                            break
                selected_event = next(iter(select_monthly_event_cards(eligible_non_lunar, limit=1)), None)
                replace_moon_return = selected_event is not None
            technical_contact_title = _monthly_headline_is_technical_contact_label(headline)
            if not headline or repeated_headline or generic_headline or replace_moon_return or technical_contact_title:
                selected_event = selected_event or next(iter(select_monthly_event_cards(headline_events, limit=1)), None)
                replacement = (
                    _fallback_month_story_headline(month.month, [selected_event])
                    if selected_event else _fallback_month_story_headline(month.month, headline_events)
                )
                headline_reference = None
                if selected_event:
                    for activation in [*story.primary_activations, *story.secondary_dates]:
                        reference = activation.evidence
                        reference_dates = {
                            str(value)[:10]
                            for value in [reference.date, *(reference.related_dates or [])]
                            if value
                        }
                        if (
                            reference.transit_body.casefold() == str(selected_event.transit_body or "").casefold()
                            and reference.natal_body.casefold() == str(selected_event.natal_body or "").casefold()
                            and reference.aspect.casefold() == str(selected_event.aspect or "").casefold()
                            and _monthly_event_method(selected_event).casefold() == str(reference.method_label or "").casefold()
                            and str(selected_event.stream or "transit").casefold() == str(reference.stream or "transit").casefold()
                            and (
                                not reference_dates
                                or (selected_event.date and selected_event.date.isoformat() in reference_dates)
                            )
                        ):
                            headline_reference = reference
                            break
                story = story.model_copy(update={
                    "headline": replacement,
                    "headline_evidence": [headline_reference] if headline_reference else [],
                })
                month.reader_story = story
                headline = replacement
            if headline:
                seen_headlines.append(headline)

            revised_activations = []
            month_events = [*(month.high_score_days or []), *(month.caution_days or [])]
            for collection in (month.reader_story.primary_activations, month.reader_story.secondary_dates):
                revised = []
                for activation in collection:
                    reference = activation.evidence
                    contact_matches = [
                        event for event in month_events
                        if str(event.transit_body or "").casefold() == reference.transit_body.casefold()
                        and str(event.natal_body or "").casefold() == reference.natal_body.casefold()
                        and str(event.aspect or "").casefold() == reference.aspect.casefold()
                        and _monthly_event_method(event).casefold() == str(reference.method_label or "").casefold()
                        and str(event.stream or "transit").casefold() == str(reference.stream or "transit").casefold()
                        and str(event.natal_point_type or "planet").casefold() == str(reference.natal_point_type or "planet").casefold()
                        and str(event.midpoint_of or "").casefold() == str(reference.midpoint_of or "").casefold()
                        and bool(event.midpoint_axis) == bool(reference.midpoint_axis)
                        and (
                            not (reference.date or reference.related_dates)
                            or bool(
                                {str(reference.date)[:10], *(str(value)[:10] for value in reference.related_dates or [])}
                                & {
                                    str(event.date.isoformat()) if event.date else "",
                                    *(str(value)[:10] for value in (event.interpretation_record or {}).get("section05_related_dates") or []),
                                    *(str(value)[:10] for value in (event.interpretation_record or {}).get("section05_exact_pass_dates") or []),
                                }
                            )
                        )
                    ]
                    reading = activation.interpretation
                    if contact_matches:
                        shared = str((contact_matches[0].interpretation_record or {}).get("monthly_reader_interpretation") or "").strip()
                        if shared:
                            reading = shared
                    revised.append(activation.model_copy(update={
                        "interpretation": reading,
                        "evidence": reference.model_copy(update={"interpretation": reading}),
                    }))
                revised_activations.append(revised)
            month.reader_story = month.reader_story.model_copy(update={
                "primary_activations": revised_activations[0],
                "secondary_dates": revised_activations[1],
            })

        generic_overview = re.search(
            r"\b(?:this month brings positive opportunities|opportunities for growth and progress|"
            r"calculated contacts shape the month|use this month to make progress)\b",
            month.overview,
            re.IGNORECASE,
        )
        month_opening = _monthly_first_sentence(month.overview)
        month_contact_readings = [
            str((event.interpretation_record or {}).get("monthly_reader_interpretation") or "").strip()
            for event in [*(month.high_score_days or []), *(month.caution_days or [])]
        ]
        repeats_contact_card = any(
            _monthly_overview_repeats_contact_reading(month.overview, reading)
            for reading in month_contact_readings if reading
        )
        replace_overview = bool(generic_overview) or repeats_contact_card or _monthly_has_template_month_opening(month_opening) or any(
            _monthly_copy_similarity(month.overview, previous) >= 0.78
            for previous in [*seen_overviews, *cross_section_references]
        ) or any(
            _monthly_copy_similarity(month_opening, previous) >= 0.72
            for previous in seen_overview_openings
        ) or _monthly_has_grammar_artifact(month.overview) or _monthly_has_formulaic_area_bridge(
            month.overview
        ) or _monthly_has_generic_filler(
            month.overview
        )
        if replace_overview:
            month.overview = _fallback_western_month_overview(
                month.month, month.high_score_days + month.caution_days,
            )
            if month.reader_story:
                selected_refs = [
                    activation.evidence
                    for activation in [*month.reader_story.primary_activations, *month.reader_story.secondary_dates]
                ]
                fallback_events = select_monthly_event_cards(
                    [*month.high_score_days, *month.caution_days], limit=2,
                )
                refreshed_refs = [
                    reference for reference in selected_refs
                    if any(
                        str(event.transit_body or "").casefold() == reference.transit_body.casefold()
                        and str(event.natal_body or "").casefold() == reference.natal_body.casefold()
                        and str(event.aspect or "").casefold() == reference.aspect.casefold()
                        and _monthly_event_method(event).casefold() == str(reference.method_label or "").casefold()
                        and str(event.stream or "transit").casefold() == str(reference.stream or "transit").casefold()
                        and bool(
                            {str(reference.date)[:10], *(str(value)[:10] for value in reference.related_dates or [])}
                            & {
                                str(event.date.isoformat()) if event.date else "",
                                *(str(value)[:10] for value in (event.interpretation_record or {}).get("section05_related_dates") or []),
                                *(str(value)[:10] for value in (event.interpretation_record or {}).get("section05_exact_pass_dates") or []),
                            }
                        )
                        for event in fallback_events
                    )
                ]
                if refreshed_refs:
                    month.reader_story = month.reader_story.model_copy(update={"overview_evidence": refreshed_refs})
        # A month can be distinct overall while still reusing one explanatory
        # sentence verbatim (for example, the bridge for a recurring Jupiter
        # sextile to the natal Moon). Remove only that repeated sentence;
        # retain this month's dated contacts and all of its other prose.
        deduplicated_overview = _remove_repeated_narrative_sentences(
            month.overview, seen_overviews,
        )
        if deduplicated_overview != month.overview:
            month.overview = deduplicated_overview
        seen_overviews.append(month.overview)
        seen_overview_openings.append(_monthly_first_sentence(month.overview))

        month_area_copy: List[str] = []
        story = month.reader_story
        if story and story.life_areas:
            area_field_by_key = {
                "career_and_finance": "career_and_finance",
                "love_and_romance": "love_and_romance",
                "home_and_family": "home_and_family",
                "health_and_routines": "health_and_routines",
                "growth_and_learning": "growth_and_learning",
                "inner_work": "inner_work",
            }
            revised_story_areas = []
            for area_reading in story.life_areas:
                key = str(area_reading.area or "")
                field = area_field_by_key.get(key)
                title = _SECTION05_AREA_TITLES.get(key, key.replace("_", " "))
                text = str(getattr(month, field) or area_reading.interpretation or "").strip() if field else str(area_reading.interpretation or "").strip()
                if not text:
                    revised_story_areas.append(area_reading)
                    continue
                repeated = (
                    _monthly_has_grammar_artifact(text)
                    or _monthly_has_generic_filler(text)
                    or any(
                        _monthly_copy_similarity(text, previous) >= 0.78
                        for previous in [*seen_areas.get(field or key, []), *cross_section_references]
                    )
                    or any(_monthly_copy_similarity(text, previous) >= 0.84 for previous in month_area_copy)
                )
                if repeated:
                    relevant = [
                        event for event in [*(month.high_score_days or []), *(month.caution_days or [])]
                        if _section05_area_relevance(event, key) >= 2
                        and any(
                            event_matches_reference(event, reference)
                            for reference in area_reading.evidence
                        )
                    ]
                    if relevant:
                        # A cleanup rewrite must retain the life-area card's
                        # existing evidence binding. Do not substitute a
                        # different, merely related event after validation.
                        selected = max(
                            relevant,
                            key=lambda event: abs(
                                event.ranking_score if event.ranking_score is not None else event.score
                            ),
                        )
                        text = _fallback_month_area(
                            title, [selected], month_key=month.month,
                            western_reader_friendly=True, area_key=key,
                            prior_date=first_contact_dates.get(contact_family_key(selected)),
                        )
                    # If the card has no matching calculated evidence, keep
                    # its validated copy. Replacing it with an unrelated event
                    # would make the prose and its displayed evidence disagree.
                    if field:
                        setattr(month, field, text)
                # Different months can share one chart bridge while having
                # distinct contact timing and practical advice. Remove only
                # an exact sentence already shown for this same life area.
                area_key = field or key
                deduplicated = _remove_repeated_narrative_sentences(
                    text, seen_areas.get(area_key, []),
                )
                if deduplicated != text and len(deduplicated.split()) >= 8:
                    text = deduplicated
                    if field:
                        setattr(month, field, text)
                revised_story_areas.append(area_reading.model_copy(update={"interpretation": text}))
                seen_areas.setdefault(area_key, []).append(text)
                month_area_copy.append(text)
            month.reader_story = story.model_copy(update={"life_areas": revised_story_areas})
        else:
            for field, title in area_fields:
                text = str(getattr(month, field) or "").strip()
                if not text:
                    continue
                repeated = (
                    _monthly_has_grammar_artifact(text)
                    or _monthly_has_generic_filler(text)
                    or any(
                        _monthly_copy_similarity(text, previous) >= 0.78
                        for previous in [*seen_areas[field], *cross_section_references]
                    )
                    or any(_monthly_copy_similarity(text, previous) >= 0.84 for previous in month_area_copy)
                )
                if repeated:
                    relevant = [
                        event for event in [*(month.high_score_days or []), *(month.caution_days or [])]
                        if field in _monthly_event_areas(event)
                    ]
                    if relevant:
                        text = _fallback_month_area(
                            title, relevant, month_key=month.month,
                            western_reader_friendly=True, area_key=field,
                            prior_date=first_contact_dates.get(contact_family_key(relevant[0])),
                        )
                    else:
                        text = _fallback_unlinked_month_area(title, month.month)
                # Keep area-specific guidance fresh across months even when
                # similarity detection does not trigger a full rewrite.
                deduplicated = _remove_repeated_narrative_sentences(text, seen_areas[field])
                if deduplicated != text and len(deduplicated.split()) >= 8:
                    text = deduplicated
                setattr(month, field, text)
                seen_areas[field].append(text)
                month_area_copy.append(text)

        if any(_monthly_copy_similarity(month.reflection_prompt, previous) >= 0.78 for previous in seen_reflections):
            month.reflection_prompt = _fallback_monthly_reflection(
                month.month, month.high_score_days + month.caution_days,
            )
        seen_reflections.append(month.reflection_prompt)


async def _regenerate_repeated_month_narratives(
    months: List[MonthlySection],
    *,
    cross_section_references: Optional[List[str]] = None,
) -> None:
    """Rewrite repeated monthly paragraphs against month and annual report copy."""
    area_fields = (
        ("career_and_finance", "Career and finances"),
        ("love_and_romance", "Love and relationships"),
        ("home_and_family", "Home and family"),
        ("health_and_routines", "Health and routines"),
        ("growth_and_learning", "Growth and learning"),
        ("inner_work", "Inner work and innovation"),
    )
    ordered_months = sorted(months, key=lambda item: item.month)
    cross_section_references = [
        re.sub(r"\s+", " ", str(value)).strip()
        for value in (cross_section_references or [])
        if len(str(value or "").split()) >= 15
    ]
    previous_overviews: List[str] = []
    previous_openings: List[str] = []
    previous_areas: Dict[str, List[str]] = {field: [] for field, _ in area_fields}
    previous_reflections: List[str] = []
    previous_contact_readings: List[str] = []
    previous_contact_keys: set[tuple[str, ...]] = set()
    payload_events: Dict[tuple[str, ...], Dict[str, Any]] = {}
    event_ids: Dict[tuple[str, ...], str] = {}
    tasks: List[Dict[str, Any]] = []
    specs: Dict[str, Dict[str, Any]] = {}

    def event_identity(event: EventSummary) -> tuple[str, ...]:
        return (
            event.date.isoformat(), str(event.transit_body or ""),
            str(event.natal_body or ""), str(event.aspect or ""),
            *_monthly_event_technique_identity(event),
        )

    def event_payload(event: EventSummary) -> Dict[str, Any]:
        identity = event_identity(event)
        if identity not in event_ids:
            event_id = f"M{len(event_ids) + 1:03d}"
            event_ids[identity] = event_id
            record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
            payload_events[identity] = {
                "id": event_id, "date": event.date.isoformat(),
                "transit": event.transit_body, "aspect": event.aspect,
                "natal_point": event.natal_body, "natal_context": event.natal_context,
                "event_type": record.get("event_type") or "transit",
                "stream": event.stream or record.get("stream") or "transit",
                "method_label": record.get("method_label"),
                "timing_quality": _monthly_event_timing_quality(event),
                "contact_timing": record.get("contact_timing"),
                "exact_contact_verified": _monthly_event_timing_quality(event) == "verified_exact",
                "exact_pass_dates": list(record.get("section05_exact_pass_dates") or []),
                "observed_dates": [
                    value for value in record.get("section05_related_dates") or []
                    if value not in set(record.get("section05_exact_pass_dates") or [])
                ],
                "related_dates": list(record.get("section05_related_dates") or []),
                "window_start_date": record.get("window_start_date"),
                "window_end_date": record.get("window_end_date"),
                "eclipse_kind": _monthly_eclipse_label(event) if _monthly_is_eclipse(event) else None,
                "eclipse_contextual": _monthly_is_contextual_eclipse(event),
                "area_tag": event.section,
            }
        return payload_events[identity]

    def add_task(kind: str, month: MonthlySection, field: str, title: str, text: str,
                 source_events: List[EventSummary], avoid: List[str]) -> None:
        task_key = f"D{len(tasks) + 1:03d}"
        unique_events = []
        seen_event_keys = set()
        for event in source_events:
            identity = event_identity(event)
            if identity in seen_event_keys:
                continue
            seen_event_keys.add(identity)
            unique_events.append(event)
        rows = [event_payload(event) for event in unique_events]
        tasks.append({
            "key": task_key, "month": month.month, "kind": kind, "area": title,
            "current_text": text, "avoid_wording": avoid[-4:], "calculated_contacts": rows,
        })
        specs[task_key] = {
            "month": month, "kind": kind, "field": field, "title": title,
            "events": unique_events, "allowed_ids": {row["id"] for row in rows},
        }

    for month in ordered_months:
        candidates = list(dict.fromkeys(
            event_identity(event)
            for event in [*(month.high_score_days or []), *(month.caution_days or [])]
        ))
        by_identity = {
            event_identity(event): event
            for event in [*(month.high_score_days or []), *(month.caution_days or [])]
        }
        unique_events = [by_identity[key] for key in candidates]
        natal_background_fields = {
            str(item.area)
            for item in (month.reader_story.life_areas if month.reader_story else [])
            if str(item.priority or "").casefold().startswith("natal background")
        }

        month_seen_contacts: set[tuple[str, ...]] = set()
        for event in unique_events:
            identity = event_identity(event)
            contact_key = (
                str(event.transit_body or ""), str(event.natal_body or ""),
                str(event.aspect or ""), str(event.natal_context or ""),
                *_monthly_event_technique_identity(event),
            )
            record = event.interpretation_record if isinstance(event.interpretation_record, dict) else {}
            text = re.sub(r"\s+", " ", str(record.get("monthly_reader_interpretation") or "")).strip()
            previous = [value for value in previous_contact_readings
                        if _monthly_copy_similarity(text, value) >= 0.55]
            annual_copy = [value for value in cross_section_references
                           if _monthly_copy_similarity(text, value) >= 0.78]
            if text and (contact_key in previous_contact_keys or previous or annual_copy):
                area = _monthly_area_label(str(event.section or "general"))
                add_task(
                    "contact_reading", month, identity[0], area, text, [event],
                    previous + annual_copy,
                )
            if text:
                previous_contact_readings.append(text)
            previous_contact_keys.add(contact_key)
            month_seen_contacts.add(identity)

        overview = str(month.overview or "").strip()
        opening = _monthly_first_sentence(overview)
        generic_overview = re.search(
            r"\b(?:this month brings positive opportunities|opportunities for growth and progress|"
            r"calculated contacts shape the month|use this month to make progress)\b",
            overview, re.IGNORECASE,
        )
        similar_overview = [value for value in previous_overviews
                            if _monthly_copy_similarity(overview, value) >= 0.55]
        similar_annual_copy = [value for value in cross_section_references
                               if _monthly_copy_similarity(overview, value) >= 0.78]
        similar_opening = [value for value in previous_openings
                           if _monthly_copy_similarity(opening, value) >= 0.40]
        generic_opening = _monthly_has_template_month_opening(opening)
        if overview and unique_events and (
            generic_overview or similar_overview or similar_annual_copy
            or similar_opening or generic_opening
            or _monthly_has_grammar_artifact(overview)
            or _monthly_has_formulaic_area_bridge(overview)
            or _monthly_has_generic_filler(overview)
        ):
            personal_events = [event for event in unique_events if not _monthly_is_contextual_calendar(event)]
            source = select_monthly_event_cards(personal_events or unique_events, limit=2)
            add_task("monthly_overview", month, "overview", "Monthly overview", overview, source,
                     similar_overview + similar_annual_copy + similar_opening + previous_overviews[-2:])
        if overview:
            previous_overviews.append(overview)
            previous_openings.append(opening)

        month_area_copy: List[str] = []
        for field, title in area_fields:
            text = str(getattr(month, field) or "").strip()
            similar_area = [value for value in previous_areas[field]
                            if _monthly_copy_similarity(text, value) >= 0.55]
            similar_annual_area = [value for value in cross_section_references
                                   if _monthly_copy_similarity(text, value) >= 0.78]
            similar_within_month = [value for value in month_area_copy
                                    if _monthly_copy_similarity(text, value) >= 0.65]
            editorial_failure = bool(text) and (
                _monthly_has_grammar_artifact(text)
                or _monthly_has_generic_filler(text)
            )
            if text and (similar_area or similar_annual_area or similar_within_month or editorial_failure):
                relevant = [
                    event for event in unique_events
                    if _section05_area_relevance(event, field) >= 2
                ]
                # The same natal foundation can legitimately recur across
                # months. Do not rewrite it as generic advice when no dated
                # contact belongs to that area.
                if relevant or field not in natal_background_fields or similar_annual_area:
                    add_task("life_area", month, field, title, text, relevant,
                             similar_area + similar_annual_area + similar_within_month)
            if text:
                previous_areas[field].append(text)
                month_area_copy.append(text)

        reflection = str(month.reflection_prompt or "").strip()
        similar_reflection = [value for value in previous_reflections
                              if _monthly_copy_similarity(reflection, value) >= 0.55]
        if reflection and similar_reflection:
            source = []
            if month.reader_story:
                dominant_refs = [
                    activation.evidence
                    for activation in month.reader_story.primary_activations
                ]
                if dominant_refs:
                    ref = dominant_refs[0]
                    source = [
                        event for event in unique_events
                        if (event.date.isoformat() if event.date else "") == ref.date
                        and str(event.transit_body or "").casefold() == ref.transit_body.casefold()
                        and str(event.natal_body or "").casefold() == ref.natal_body.casefold()
                        and str(event.aspect or "").casefold() == ref.aspect.casefold()
                        and str(event.stream or "transit").casefold() == str(ref.stream or "transit").casefold()
                        and _monthly_event_method(event).casefold() == str(ref.method_label or "").casefold()
                    ][:1]
            if not source:
                source = select_monthly_event_cards(unique_events, limit=1)
            add_task("reflection", month, "reflection_prompt", "Monthly reflection", reflection,
                     source, similar_reflection[-3:])
        if reflection:
            previous_reflections.append(reflection)

    if not tasks:
        return

    batch_size = 8
    accepted_by_scope: Dict[str, List[str]] = {}
    accepted_life_area_by_month: Dict[str, List[str]] = {}

    def rewrite_scope(task: Dict[str, Any]) -> str:
        if task["kind"] == "life_area":
            field = specs.get(task["key"], {}).get("field") or task.get("field") or "unknown"
            return f"life_area:{field}"
        return str(task["kind"])

    for batch_start in range(0, len(tasks), batch_size):
        batch_number = batch_start // batch_size + 1
        batch_count = (len(tasks) + batch_size - 1) // batch_size
        batch_tasks = []
        for task in tasks[batch_start:batch_start + batch_size]:
            scope = rewrite_scope(task)
            avoid = list(task.get("avoid_wording") or [])
            avoid.extend(accepted_by_scope.get(scope, [])[-4:])
            if task["kind"] == "life_area":
                avoid.extend(accepted_life_area_by_month.get(task["month"], [])[-4:])
            batch_tasks.append({
                **task,
                "avoid_wording": list(dict.fromkeys(avoid))[-8:],
            })

        prompt = f"""Rewrite only the repeated paragraphs below for a personalized Western yearly forecast. Return valid JSON only.

Use the specific month, assigned life area, and calculated contacts supplied for each paragraph. Make its central interpretation, opening sentence, and practical angle distinct from the wording listed under avoid_wording. For an overview, lead with a selected contact and its supplied natal context, not a month-name template. Explain why this contact matters to this month's life area and what concrete decision or responsibility it makes timely. Preserve the actual transit, aspect, natal point, method_label, stream, date, timing_quality, exact_pass_dates, and house context. Describe only verified_exact contacts and exact_pass_dates as exact; qualify sampled observations and closest approaches; treat chart_snapshot as a snapshot, not a transit pass. Do not add astrology facts, dates, events, houses, or outcomes. When a placement is supplied, you may omit its sign or house if natural; if you include one, it must be accurate. Write complementary methods as natural prose, for example, "In the secondary progression, Saturn ..." or "In the solar-arc direction, Jupiter ..."; never use raw labels such as "Secondary progressed:" or "Solar-arc directed:". Do not reuse a generic closing about contacts connecting two areas or one choice affecting time/resources; explain the actual bridge for this month's evidence. An area with no selected contact must remain a short, non-astrological planning check. Actions must identify an area-specific object to check, not generic advice to review plans. Do not mention software, calculation libraries, engines, models, or versions.

For contact_reading, return 18-34 words and name the transit, aspect, and natal point. For monthly_overview, return 55-100 words and synthesize up to two contacts into a distinctive theme. For life_area, return 25-65 words with a cited contact when supplied, or 8-14 words of general planning guidance when none is supplied. For reflection, return one specific question of 8-35 words. Use only listed contact IDs in event_ids; never put IDs in prose. Return {{"rewrites":[{{"key":"same key","text":"revised paragraph","event_ids":["M001"]}}]}}.

PARAGRAPHS:
{json.dumps(batch_tasks, ensure_ascii=False, separators=(',', ':'))}"""
        logger.info(
            "western_month_repetition_retry_batch batch=%d/%d tasks=%d",
            batch_number, batch_count, len(batch_tasks),
        )
        response = await _call_llm_json(
            prompt,
            max_tokens=min(3200, 700 + len(batch_tasks) * 300),
            context=f"western_month_repetition_retry_{batch_number}",
        )
        payload = _decode_json_object(response)
        items = payload.get("rewrites")
        if not isinstance(items, list):
            continue
        items_by_key = {
            str(item.get("key") or ""): item for item in items if isinstance(item, dict)
        }

        for task in batch_tasks:
            key = str(task["key"])
            spec = specs[key]
            item = items_by_key.get(key)
            if not item:
                continue
            text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
            events = spec["events"]
            month = spec["month"]
            kind = spec["kind"]
            citations = item.get("event_ids")
            cited = _monthly_cited_events(
                text,
                citations,
                {row["id"]: event for event in events for row in [event_payload(event)]},
                spec["allowed_ids"],
            ) if events else set()
            sources = _monthly_event_sources(events, month.month)
            scope = rewrite_scope(task)
            repeated_accepted = any(
                _monthly_copy_similarity(text, previous) >= 0.78
                for previous in accepted_by_scope.get(scope, [])
            )
            if kind == "monthly_overview":
                repeated_accepted = repeated_accepted or any(
                    _monthly_copy_similarity(
                        _monthly_first_sentence(text), _monthly_first_sentence(previous),
                    ) >= 0.40
                    for previous in accepted_by_scope.get(scope, [])
                )
            if kind == "life_area":
                repeated_accepted = repeated_accepted or any(
                    _monthly_copy_similarity(text, previous) >= 0.78
                    for previous in accepted_life_area_by_month.get(month.month, [])
                )
            valid = (
                bool(text)
                and not contains_internal_id(text)
                and not contains_internal_generator_language(text)
                and not _monthly_has_grammar_artifact(text)
                and not _monthly_has_generic_filler(text)
                and not _monthly_has_false_eclipse_activation(text, events)
                and not _monthly_contextual_eclipse_is_unlabeled(text, events)
                and not unsupported_astrology_facts(text, sources + [spec["title"]])
                and not any(
                    _monthly_copy_similarity(text, avoided) >= 0.78
                    for avoided in task.get("avoid_wording") or []
                )
                and not repeated_accepted
            )
            if kind == "contact_reading":
                valid = valid and 18 <= len(text.split()) <= 34 and len(events) == 1 \
                    and _monthly_text_mentions_event(text, events[0]) \
                    and _monthly_text_mentions_natal_context(text, events[0]) \
                    and _monthly_timing_claim_is_respected(text, events)
            elif kind == "monthly_overview":
                personal_events = [event for event in events if not _monthly_is_contextual_calendar(event)]
                opening = _monthly_first_sentence(text)
                opening_is_chart_specific = not personal_events or any(
                    _monthly_text_mentions_event(opening, event)
                    and _monthly_text_uses_supplied_natal_detail(opening, event)
                    for event in personal_events
                )
                valid = (
                    valid and 55 <= len(text.split()) <= 100 and bool(cited)
                    and opening_is_chart_specific
                    and not _monthly_has_template_month_opening(opening)
                    and _monthly_timing_claim_is_respected(text, events)
                )
            elif kind == "life_area":
                if events:
                    valid = (
                        valid and 25 <= len(text.split()) <= 65 and bool(cited)
                        and _monthly_timing_claim_is_respected(
                            text, [event for event in events if event_payload(event)["id"] in cited],
                        )
                    )
                else:
                    valid = valid and 7 <= len(text.split()) <= 22 and not re.search(
                        r"\b(?:transit|natal|aspect|eclipse|planet|house)\b", text, re.IGNORECASE,
                    )
            elif kind == "reflection":
                valid = valid and text.endswith("?") and 8 <= len(text.split()) <= 24
                if events:
                    valid = valid and any(
                        _monthly_text_mentions_event(text, event)
                        and _monthly_text_mentions_natal_context(text, event)
                        for event in events
                    ) and _monthly_timing_claim_is_respected(text, events)
            if not valid:
                continue

            if kind == "contact_reading":
                event = events[0]
                record = dict(event.interpretation_record or {})
                record["monthly_reader_interpretation"] = text
                record["llm_monthly_interpretation"] = text
                event.interpretation_record = record
            elif kind == "monthly_overview":
                month.overview = text
            elif kind == "life_area":
                setattr(month, spec["field"], text)
                accepted_life_area_by_month.setdefault(month.month, []).append(text)
            elif kind == "reflection":
                month.reflection_prompt = text
            accepted_by_scope.setdefault(scope, []).append(text)


def _deduplicate_repeated_month_actions(
    months: List[MonthlySection], *, semantic: bool = False, western_reader_friendly: bool = False,
) -> None:
    """Remove repeated Section 05 actions while retaining their evidence links."""
    seen_actions = set()
    seen_area_actions: Dict[str, List[str]] = {}
    for month in sorted(months, key=lambda item: item.month):
        if month.reader_story:
            selected_story_actions: List[MonthlyPracticalAction] = []
            local_texts: List[str] = []
            for action in month.reader_story.practical_actions:
                text = " ".join(str(action.text or "").split()).strip()
                action_key = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
                similar = semantic and any(_monthly_copy_similarity(text, previous) >= 0.80 for previous in local_texts)
                if not text or action_key in seen_actions or similar:
                    continue
                seen_actions.add(action_key)
                local_texts.append(text)
                selected_story_actions.append(action)
                if len(selected_story_actions) >= 3:
                    break

            used_evidence = {
                (
                    ref.date, ref.transit_body.casefold(), ref.natal_body.casefold(), ref.aspect.casefold(),
                    str(ref.stream or "transit").casefold(), str(ref.method_label or "").casefold(),
                    str(ref.natal_point_type or "planet").casefold(), str(ref.midpoint_of or "").casefold(),
                    bool(ref.midpoint_axis),
                )
                for action in selected_story_actions for ref in action.evidence
            }
            source_refs = [
                activation.evidence
                for activation in [*month.reader_story.primary_activations, *month.reader_story.secondary_dates]
                if activation.evidence.score_kind == "personal_natal_contact_strength"
            ]
            for ref in source_refs:
                if len(selected_story_actions) >= 3:
                    break
                identity = (
                    ref.date, ref.transit_body.casefold(), ref.natal_body.casefold(), ref.aspect.casefold(),
                    str(ref.stream or "transit").casefold(), str(ref.method_label or "").casefold(),
                    str(ref.natal_point_type or "planet").casefold(), str(ref.midpoint_of or "").casefold(),
                    bool(ref.midpoint_axis),
                )
                if identity in used_evidence:
                    continue
                aspect_wording = {
                    "conjunction": "conjunction with", "opposition": "opposition to",
                    "square": "square to", "trine": "trine to", "sextile": "sextile to",
                    "quincunx": "quincunx to",
                }.get(ref.aspect.casefold(), "contact with")
                date_label = ref.date
                try:
                    date_label = dt.date.fromisoformat(ref.date[:10]).strftime("%b %d").replace(" 0", " ")
                except (TypeError, ValueError):
                    pass
                if western_reader_friendly:
                    ref_quality = str(ref.timing_quality or "unverified").casefold()
                    if ref.exact_contact_verified and ref_quality == "unverified":
                        ref_quality = "verified_exact"
                    if ref_quality not in {
                        "verified_exact", "closest_daily_approach", "sampled_within_orb",
                        "chart_snapshot", "unverified",
                    }:
                        ref_quality = "unverified"
                    timing_opening = {
                        "verified_exact": f"At the verified contact on {date_label}",
                        "closest_daily_approach": f"Near the closest daily approach on {date_label}",
                        "sampled_within_orb": f"Around the sampled observation on {date_label}",
                        "chart_snapshot": f"For the chart snapshot dated {date_label}",
                        "unverified": f"Around the recorded observation on {date_label}, whose exactness is unverified",
                    }[ref_quality]
                    method_phrase = _monthly_method_phrase(str(ref.method_label or ""))
                    method_prefix = f"in {method_phrase}, " if method_phrase else ""
                    text = (
                        f"{timing_opening[0].lower() + timing_opening[1:]}, {method_prefix}"
                        f"review one current commitment in light of {ref.transit_body}'s "
                        f"{aspect_wording} your natal {ref.natal_body}; check its scope before agreeing to more."
                    )
                else:
                    text = (
                        f"Around {date_label}, review one current commitment in light of {ref.transit_body}'s "
                        f"{aspect_wording} your natal {ref.natal_body}; check its scope before agreeing to more."
                    )
                action_key = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
                if action_key in seen_actions:
                    continue
                seen_actions.add(action_key)
                selected_story_actions.append(MonthlyPracticalAction(text=text, evidence=[ref]))
                used_evidence.add(identity)

            month.reader_story = month.reader_story.model_copy(update={"practical_actions": selected_story_actions})
            month.planner_actions = [action.text for action in selected_story_actions]

            # Section 05 also has a practical-focus line inside each life-area
            # card. Keep those actions distinct across the year, just as the
            # three standalone actions are, while retaining the same card and
            # its calculated evidence.
            month_number, _, _ = _monthly_period_labels(month.month)
            month_area_actions: List[str] = []
            revised_life_areas = []
            for area_index, area_reading in enumerate(month.reader_story.life_areas):
                area_key = str(area_reading.area or "")
                action = " ".join(str(area_reading.practical_action or "").split()).strip()
                if not action:
                    revised_life_areas.append(area_reading)
                    continue
                normalized = _monthly_action_core(action).casefold()
                prior_for_area = seen_area_actions.setdefault(area_key, [])
                repeated = (
                    normalized in {value.casefold() for value in prior_for_area}
                    or normalized in {value.casefold() for value in month_area_actions}
                    or any(
                        _monthly_copy_similarity(action, prior) >= 0.80
                        for prior in [*prior_for_area, *month_area_actions]
                    )
                )
                if repeated:
                    title = _SECTION05_AREA_TITLES.get(area_key, area_key.replace("_", " "))
                    options = _MONTHLY_AREA_ACTIONS.get(title.casefold(), ())
                    if options:
                        start = (month_number - 1 + area_index * 3) % len(options)
                        for offset in range(len(options)):
                            candidate = options[(start + offset) % len(options)]
                            if any(
                                _monthly_copy_similarity(candidate, previous) >= 0.80
                                for previous in [*prior_for_area, *month_area_actions]
                            ):
                                continue
                            action = candidate[:1].upper() + candidate[1:].rstrip(" .") + "."
                            normalized = _monthly_action_core(action).casefold()
                            logger.info(
                                "western_month_area_action_replaced month=%s area=%s reason=repeated_action",
                                month.month, area_key,
                            )
                            break
                prior_for_area.append(action)
                month_area_actions.append(action)
                revised_life_areas.append(area_reading.model_copy(update={"practical_action": action}))
            month.reader_story = month.reader_story.model_copy(update={"life_areas": revised_life_areas})
            continue

        selected: List[str] = []
        for action in month.planner_actions or []:
            clean_action = " ".join(str(action or "").split()).strip()
            action_key = re.sub(r"[^a-z0-9]+", " ", clean_action.casefold()).strip()
            similar = semantic and any(
                _monthly_copy_similarity(clean_action, previous) >= 0.80
                for previous in selected
            )
            if not clean_action or action_key in seen_actions or similar:
                continue
            seen_actions.add(action_key)
            selected.append(clean_action)
            if len(selected) >= 3:
                break

        fallback_actions = _fallback_monthly_planner_actions(
            month.month, month.high_score_days + month.caution_days,
            western_reader_friendly=western_reader_friendly,
        )
        for action in fallback_actions:
            if len(selected) >= 3:
                break
            action_key = re.sub(r"[^a-z0-9]+", " ", action.casefold()).strip()
            similar = semantic and any(
                _monthly_copy_similarity(action, previous) >= 0.80
                for previous in selected
            )
            if action_key in seen_actions or similar:
                continue
            seen_actions.add(action_key)
            selected.append(action)
            if len(selected) >= 3:
                break
        month.planner_actions = selected


async def interpret_yearly_forecast(
    raw_result: Dict[str, Any],
    *,
    include_western_synthesis: bool = True,
    llm_enabled: bool = True,
) -> YearlyForecastReport:
    # Get target year from meta
    meta = raw_result.get("meta", {})
    target_year = str(meta.get("target_year") or meta.get("year", ""))
    chart_context = (meta.get("chart_context") or {}) if isinstance(meta, dict) else {}
    is_western = str(chart_context.get("system") or meta.get("system") or "").lower() == "western"
    natal_chart = raw_result.get("natal_chart") or {}
    western_unknown_time = (
        str(chart_context.get("system") or meta.get("system") or "").lower() == "western"
        and natal_chart.get("time_known") is False
    )

    # Get all months from raw result
    months_raw: Dict[str, List[Dict[str, Any]]] = raw_result.get("months", {}) or {}

    # FILTER: Only include months from the target year (exclude previous year's December)
    # Month keys are in format "YYYY-MM", e.g., "2026-01", "2025-12"
    months_filtered = {
        month_key: events
        for month_key, events in months_raw.items()
        if month_key.startswith(target_year)
    }
    if is_western:
        # Stations are presented once in the consolidated Section 04 timeline,
        # rather than repeated as ordinary monthly aspect rows.
        months_filtered = {
            month: [
                event for event in events
                if str(event.get("aspect") or "").casefold() != "station"
            ]
            for month, events in months_filtered.items()
        }
    if western_unknown_time:
        months_filtered = {
            month: [event for event in events if not _event_requires_birth_time(event)]
            for month, events in months_filtered.items()
        }

    logger.info(f"YEAR_FILTER: target={target_year} raw_months={len(months_raw)} filtered_months={len(months_filtered)}")
    if len(months_raw) != len(months_filtered):
        excluded = [k for k in months_raw.keys() if not k.startswith(target_year)]
        logger.info(f"EXCLUDED_MONTHS: {excluded}")

    top_events: List[TopEventSummary] = []
    top_event_sources: List[Dict[str, Any]] = []
    for event in raw_result.get("top_events", []):
        if (
            is_western and target_year
            and (
                _turning_point_date(event) is None
                or str(_turning_point_date(event).year) != target_year
            )
        ):
            continue
        if western_unknown_time and _event_requires_birth_time(event):
            continue
        if is_western and str(event.get("aspect") or "").casefold() == "station":
            continue
        top_events.append(TopEventSummary(
            title=_top_event_title(event),
            date=_turning_point_date(event),
            summary=str(event.get("note") or ""),
            score=float(event.get("score", 0.0)),
            ranking_score=float(event.get("ranking_score", event.get("score", 0.0))),
            tags=list(classify_event(event)),
            transit_body=str(event.get("transit_body") or ""),
            natal_body=event.get("natal_body"),
            aspect=event.get("aspect"),
            natal_point_type=str(event.get("natal_point_type") or "planet"),
            midpoint_of=event.get("midpoint_of"),
            midpoint_axis=bool(event.get("midpoint_axis")),
            source_stream=str(event.get("stream") or "transit"),
            source_event_type=str(event.get("event_type") or event.get("type") or "transit"),
            source_method=str(
                (event.get("details") or {}).get("method")
                if isinstance(event.get("details"), dict)
                else event.get("method") or ""
            ),
            canonical_event_id=canonical_event_id(event),
        ))
        top_event_sources.append(event)

    raw_interpretation_events = raw_result.get("raw_events") or [
        event
        for event_list in months_raw.values()
        for event in event_list
        if isinstance(event, dict)
    ]
    if is_western:
        months_filtered = _western_month_buckets_from_raw_events(
            raw_interpretation_events,
            target_year=target_year,
            natal_chart=natal_chart,
            fallback_months=months_filtered,
        )
        logger.info(
            "WESTERN_REPORT_MONTH_EVIDENCE: target=%s months=%d events=%d raw_events=%d",
            target_year,
            len(months_filtered),
            sum(len(events) for events in months_filtered.values()),
            len(raw_interpretation_events),
        )
    section02_source_events = natal_chart.get("section02_activations") or []
    registry_sources = [
        *raw_interpretation_events,
        *top_event_sources,
        *(event for event_list in months_filtered.values() for event in event_list),
        *(item for item in section02_source_events if isinstance(item, dict)),
    ]
    event_registry = build_canonical_event_registry(registry_sources, natal_chart) if is_western else {}
    registry_by_key: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in event_registry.values():
        registry_by_key.setdefault(tuple(item.get("canonical_event_key") or ()), []).append(item)

    def registry_event_for(event: Dict[str, Any]) -> Dict[str, Any]:
        event_id = canonical_event_id(event)
        registered = event_registry.get(event_id)
        if registered is not None:
            return registered
        candidates = registry_by_key.get(canonical_event_key(event), [])
        return candidates[0] if len(candidates) == 1 else event

    if is_western:
        months_filtered = {
            month: [registry_event_for(event) for event in events]
            for month, events in months_filtered.items()
        }
        top_event_sources = [registry_event_for(event) for event in top_event_sources]
        raw_interpretation_events = list(event_registry.values())
        if section02_source_events:
            natal_chart = dict(natal_chart)
            natal_chart["section02_activations"] = [
                registry_event_for(item) for item in section02_source_events
                if isinstance(item, dict)
            ]

    months_events: Dict[str, List[EventSummary]] = {
        month: [_event_summary(e, natal_chart) for e in events]
        for month, events in months_filtered.items()
    }

    heatmap = _build_heatmap(months_events)
    all_events_flat: List[EventSummary] = [ev for events in months_events.values() for ev in events]
    eclipses = _extract_eclipses(all_events_flat)

    def canonical_topic(event: Any) -> str:
        if isinstance(event, EventSummary):
            return str(event.section or "general")
        if isinstance(event, dict):
            return _primary_monthly_event_theme(event, classify_event(event), natal_chart)
        return "general"

    def canonical_turning_areas(event: Any) -> List[str]:
        if not isinstance(event, dict):
            return []
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        event_type = str(event.get("type") or details.get("event_type") or "transit").casefold()
        use_transit_house = event_type in {"eclipse", "station"} or "eclipse" in str(event.get("aspect") or "").casefold()
        return _turning_point_areas(event, natal_chart, use_transit_house=use_transit_house)

    interpretation_layer = (
        build_yearly_interpretation_layer(
            list(event_registry.values()),
            natal_chart,
            _ANNUAL_LIFE_AREAS,
            primary_topic_resolver=canonical_topic,
            turning_point_area_resolver=canonical_turning_areas,
        )
        if is_western else {}
    )
    for event in all_events_flat:
        event.interpretation_record = interpretation_layer.get(canonical_event_key(event), {})
    if is_western:
        for top_event, source_event in zip(top_events, top_event_sources):
            top_event.title = _top_event_title(source_event)
            top_event.natal_body = source_event.get("natal_body")
            top_event.natal_point_type = str(source_event.get("natal_point_type") or "planet")
            top_event.midpoint_of = source_event.get("midpoint_of")
            top_event.midpoint_axis = bool(source_event.get("midpoint_axis"))
            top_event.interpretation_record = interpretation_layer.get(
                canonical_event_key(source_event), {}
            )
            if top_event.interpretation_record:
                top_event.summary = _shared_interpretation_text(top_event)
        for eclipse in eclipses:
            matching_eclipse = next((
                event for event in all_events_flat
                if event.date == eclipse.date
                and (
                    "eclipse" in str(event.aspect or "").casefold()
                    or "eclipse" in str(event.raw_note or "").casefold()
                    or "new moon" in str(event.raw_note or "").casefold()
                    or "full moon" in str(event.raw_note or "").casefold()
                )
            ), None)
            if matching_eclipse and matching_eclipse.interpretation_record.get("canonical_interpretation"):
                eclipse.guidance = _shared_interpretation_text(matching_eclipse)

    if is_western and natal_chart:
        from .yearly_natal_interpretation import build_natal_interpretation_profile

        natal_chart = dict(natal_chart)
        natal_chart["natal_interpretation_profile"] = build_natal_interpretation_profile(
            natal_chart, interpretation_layer=interpretation_layer
        )
        _mark_section02_priority_contacts(natal_chart, interpretation_layer)

    # Western yearly reports can request evidence-linked front matter. Keep the
    # existing overview prompt for Vedic reports and for callers that opt out.
    meta = raw_result.get("meta", {}) or {}
    section_event_source = (
        {**raw_result, "raw_events": list(event_registry.values())}
        if is_western else raw_result
    )
    major_turning_points = (
        _build_major_turning_points(
            section_event_source, natal_chart, target_year, heatmap,
            interpretation_layer=interpretation_layer,
        )
        if is_western else []
    )
    month_inputs: List[Dict[str, Any]] = []
    area_inputs: List[Dict[str, Any]] = []
    evidence_by_id: Dict[str, AnnualEvidence] = {}
    synthesis_months = months_events
    synthesis_heatmap = heatmap
    synthesis_top_events = top_events
    if is_western:
        if natal_chart.get("time_known") is False:
            synthesis_months = {
                month: [event for event in events if str(event.natal_body or "").casefold() != "moon"]
                for month, events in months_events.items()
            }
            synthesis_heatmap = _build_heatmap(synthesis_months)
            synthesis_top_events = [
                event for event in top_events
                if "moon" not in str(event.title or "").casefold()
                and "ascendant" not in str(event.title or "").casefold()
                and "midheaven" not in str(event.title or "").casefold()
            ]
        month_inputs, area_inputs, evidence_by_id = _build_annual_synthesis_inputs(
            synthesis_heatmap, synthesis_months, synthesis_top_events, natal_chart,
            target_year=target_year or meta.get("year"),
        )
    summary_month_inputs = _select_annual_significant_month_inputs(
        month_inputs, evidence_by_id,
    )
    if is_western and include_western_synthesis:
        year_overview_prompt = build_western_year_overview_prompt(
            target_year or meta.get("year"),
            chart_context,
            synthesis_top_events,
            summary_month_inputs,
            evidence_by_id,
            natal_chart,
            area_inputs,
        )
    else:
        year_overview_prompt = build_year_overview_prompt(meta, top_events, heatmap)
    # Western eclipse cards use the same calculated contact interpretation as
    # the other sections. Keep the generic, tradition-specific guide on the
    # legacy Vedic path only.
    eclipse_general_prompt = build_eclipse_guide_prompt(eclipses) if not is_western else ""

    western_full_llm = llm_enabled and is_western and include_western_synthesis

    # Rephrase guidance for MAJOR eclipses only (for better readability)
    # Note: eclipses already have guidance from engine calculations
    # LLM only REPHRASES for readability, doesn't generate new astrological content
    major_eclipses = [e for e in eclipses if "eclipse" in e.kind.lower() and "lunar_phase" not in e.kind.lower()]

    # Build prompts to REPHRASE our calculated guidance (not generate new)
    eclipse_rephrase_prompts = []
    if llm_enabled and not western_full_llm:
        for i, eclipse in enumerate(major_eclipses[:6]):  # Limit to 6 major eclipses to control LLM costs
            if eclipse.guidance and len(eclipse.guidance) > 15:  # Only rephrase if we have content
                prompt = build_eclipse_rephrase_prompt(eclipse)
                eclipse_rephrase_prompts.append(_call_llm(
                    prompt,
                    max_tokens=150,
                    context=f"eclipse_rephrase_{i+1}_{eclipse.date.strftime('%Y-%m-%d')}"
                ))
            else:
                eclipse_rephrase_prompts.append(None)  # No rephrasing needed

    # Gather all LLM calls in parallel
    overview_max_tokens = 6800 if is_western and include_western_synthesis else 800
    llm_tasks = []
    overview_task_index = None
    if llm_enabled:
        overview_task_index = len(llm_tasks)
        llm_tasks.append(
            _call_llm_json(year_overview_prompt, max_tokens=overview_max_tokens, context="year_overview")
            if western_full_llm
            else _call_llm(year_overview_prompt, max_tokens=overview_max_tokens, context="year_overview")
        )
    eclipse_task_index = None
    if llm_enabled and not western_full_llm and not is_western:
        eclipse_task_index = len(llm_tasks)
        llm_tasks.append(_call_llm(eclipse_general_prompt, context="eclipse_general_guide"))
    # Filter out None prompts
    rephrase_tasks = [task for task in eclipse_rephrase_prompts if task is not None]
    rephrase_start = len(llm_tasks)
    llm_tasks.extend(rephrase_tasks)
    section_task_indexes = {}
    if western_full_llm:
        section_task_indexes["turning_points"] = len(llm_tasks)
        llm_tasks.append(_generate_western_turning_point_readings(major_turning_points))
        section_task_indexes["methodology"] = len(llm_tasks)
        llm_tasks.append(_generate_western_methodology_narrative(raw_result, natal_chart))

    llm_results = await asyncio.gather(*llm_tasks) if llm_tasks else []

    year_overview_text = (
        llm_results[overview_task_index]
        if overview_task_index is not None
        else _fallback_paragraph("Year overview")
    )
    eclipse_text = llm_results[eclipse_task_index] if eclipse_task_index is not None else ""
    rephrase_end = rephrase_start + len(rephrase_tasks)
    rephrased_guidances = llm_results[rephrase_start:rephrase_end]
    methodology_narrative = (
        llm_results[section_task_indexes["methodology"]]
        if "methodology" in section_task_indexes else ""
    )
    turning_point_narrative = (
        llm_results[section_task_indexes["turning_points"]]
        if "turning_points" in section_task_indexes else ""
    )

    annual_synthesis: Dict[str, Any] = {}
    if western_full_llm:
        annual_synthesis = _decode_annual_synthesis(
            year_overview_text,
            summary_month_inputs,
            area_inputs,
            evidence_by_id,
            fallback_commentary=_fallback_paragraph("Year overview"),
            natal_chart=natal_chart,
        )
        retry_targets = annual_synthesis.pop("_retry_targets", [])
        if retry_targets and str(year_overview_text or "").strip():
            retry_prompt = _build_annual_retry_prompt(retry_targets, evidence_by_id)
            retry_text = await _call_llm_json(
                retry_prompt,
                max_tokens=min(3600, 450 + 360 * len(retry_targets)),
                context="year_overview_rejected_items_retry",
            )
            if retry_text:
                merged_text = _merge_annual_retry_response(
                    year_overview_text, retry_text, retry_targets,
                )
                retried_synthesis = _decode_annual_synthesis(
                    merged_text,
                    summary_month_inputs,
                    area_inputs,
                    evidence_by_id,
                    fallback_commentary=_fallback_paragraph("Year overview"),
                    natal_chart=natal_chart,
                )
                retried_synthesis.pop("_retry_targets", None)
                annual_synthesis = retried_synthesis
            else:
                logger.warning(
                    "annual_synthesis_retry_unavailable targets=%s; using validated calculated fallbacks",
                    len(retry_targets),
                )
        year_overview_text = annual_synthesis["commentary"]
        if annual_synthesis.get("birth_chart_reading"):
            natal_chart["yearly_interpretation"] = annual_synthesis["birth_chart_reading"]
        _apply_natal_profile_llm_readings(
            natal_chart, annual_synthesis.get("natal_profile_readings")
        )

    # Assign rephrased guidance back to major eclipses (if rephrased)
    rephrase_idx = 0
    for i, eclipse in enumerate(major_eclipses[:6]):
        if i < len(eclipse_rephrase_prompts) and eclipse_rephrase_prompts[i] is not None:  # This eclipse was rephrased
            if rephrase_idx < len(rephrased_guidances) and rephrased_guidances[rephrase_idx]:
                eclipse.guidance = rephrased_guidances[rephrase_idx]
            rephrase_idx += 1
        # Otherwise keep original engine guidance

    cross_section_copy = _western_cross_section_reference_texts(
        annual_synthesis, major_turning_points,
    ) if is_western else []
    if is_western and western_full_llm:
        _reduce_near_duplicate_western_03_04_copy(
            annual_synthesis, major_turning_points,
        )
        cross_section_copy = _western_cross_section_reference_texts(
            annual_synthesis, major_turning_points,
        )
    if turning_point_narrative and len(str(turning_point_narrative).split()) >= 15:
        cross_section_copy.append(str(turning_point_narrative).strip())

    if western_full_llm:
        time_precision = str(
            natal_chart.get("birth_time_precision")
            or meta.get("birth_time_precision")
            or ("unknown" if natal_chart.get("time_known") is False else "exact_or_unspecified")
        ).casefold().replace(" ", "_")
        cross_month_profiles = _build_western_month_evidence_comparison(
            months_events, natal_chart,
        )
        month_sections = await asyncio.gather(*[
            _generate_personalized_western_month_section(
                month, events, birth_time_precision=time_precision,
                house_system=str(natal_chart.get("house_system") or chart_context.get("house_system") or ""),
                zodiac=str(natal_chart.get("zodiac") or chart_context.get("zodiac") or "tropical"),
                natal_chart=natal_chart,
                cross_month_profile=cross_month_profiles.get(month),
            )
            for month, events in months_events.items()
        ])
    else:
        month_sections = await asyncio.gather(*[
            _generate_month_section(
                month, events, western_reader_friendly=is_western,
                llm_enabled=llm_enabled,
            )
            for month, events in months_events.items()
        ])
    if western_full_llm:
        await _regenerate_repeated_month_narratives(
            month_sections, cross_section_references=cross_section_copy,
        )
        _deduplicate_repeated_month_narratives(
            month_sections, cross_section_references=cross_section_copy,
        )
    if is_western:
        # Final customer-copy guard after generation, rewrites, and
        # deduplication. Preserve chart-specific copy; use the calculated
        # fallback only if a generic or malformed sentence remains.
        for month in month_sections:
            overview = _monthly_normalize_editorial_artifacts(month.overview)
            if (
                _monthly_has_generic_filler(overview)
                or _monthly_has_grammar_artifact(overview)
                or _monthly_has_formulaic_area_bridge(overview)
            ):
                overview = _fallback_western_month_overview(
                    month.month, month.high_score_days + month.caution_days,
                )
            month.overview = overview
            _normalize_monthly_reader_story_copy(month)
    _deduplicate_repeated_month_actions(
        month_sections,
        semantic=western_full_llm,
        western_reader_friendly=is_western,
    )
    if is_western:
        # These summaries are also consumed by the PDF's dated-contact cards
        # and reference appendix. Keep those surfaces on the same shared
        # interpretation used by the section narratives.
        canonical_by_event = {}
        for event in all_events_flat:
            canonical = str(
                (event.interpretation_record or {}).get("canonical_interpretation") or ""
            ).strip()
            if canonical:
                event.user_friendly_summary = canonical
                canonical_by_event[canonical_event_key(event)] = canonical
        for month in month_sections:
            for event in [*(month.high_score_days or []), *(month.caution_days or [])]:
                canonical = canonical_by_event.get(canonical_event_key(event))
                monthly_reader_copy = str(
                    (event.interpretation_record or {}).get("monthly_reader_interpretation")
                    or (event.interpretation_record or {}).get("llm_monthly_interpretation")
                    or ""
                ).strip()
                if monthly_reader_copy:
                    event.user_friendly_summary = monthly_reader_copy
                elif canonical:
                    event.user_friendly_summary = canonical

    glossary = {
        "conjunction": "Two points share the same zodiac degree, blending energies.",
        "square": "Tension that pushes for action and adjustment.",
        "trine": "A smooth flow that supports ease and collaboration.",
    }
    interpretation_index = {
        f"{ev.transit_body} to {ev.natal_body}": (
            _shared_interpretation_text(ev)
        )
        for ev in all_events_flat[:50]
    }

    section_narratives = {}
    if turning_point_narrative:
        section_narratives["section_04"] = turning_point_narrative
    if annual_synthesis.get("planner_overview"):
        section_narratives["section_06"] = annual_synthesis["planner_overview"]
    if methodology_narrative:
        section_narratives["section_07"] = methodology_narrative

    year_at_glance = YearAtGlance(
        heatmap=heatmap,
        top_events=top_events,
        commentary=year_overview_text or _fallback_paragraph("Year overview"),
        defining_themes=annual_synthesis.get("defining_themes", []),
        opportunities=annual_synthesis.get("opportunities", []),
        challenges=annual_synthesis.get("challenges", []),
        significant_months=annual_synthesis.get("significant_months", []),
    )

    # Store eclipse guidance once (not duplicated for each eclipse)
    meta = raw_result.get("meta", {})
    report = YearlyForecastReport(
        meta=meta,
        year_at_glance=year_at_glance,
        natal_chart=(
            {
                **natal_chart,
                "house_interpretations": (
                    annual_synthesis.get("house_interpretations")
                    or _fallback_house_interpretations(natal_chart)
                ),
            }
            if is_western else {}
        ),
        annual_life_forecasts=(
            annual_synthesis.get("annual_life_forecasts") or _fallback_annual_life_forecasts(area_inputs, evidence_by_id)
            if is_western else []
        ),
        annual_planner_recommendations=(
            annual_synthesis.get("planner_recommendations") or []
            if is_western else []
        ),
        section_narratives=section_narratives,
        llm_narratives_requested=western_full_llm,
        major_turning_points=major_turning_points,
        eclipse_guidance=eclipse_text if eclipse_text else "",
        eclipses_and_lunations=eclipses,
        months=sorted(month_sections, key=lambda m: m.month),
        appendix_all_events=sorted(all_events_flat, key=lambda ev: ev.date),
        glossary=glossary,
        interpretation_index=interpretation_index,
    )

    # LOG FINAL REPORT SUMMARY
    target_year = meta.get("target_year") or meta.get("year") or "unknown"
    logger.info(
        f"REPORT_GENERATED: year={target_year} months={len(report.months)} " +
        f"eclipses={len(report.eclipses_and_lunations)} " +
        f"major_eclipses_with_guidance={sum(1 for e in report.eclipses_and_lunations if e.guidance and len(e.guidance) > 50)} " +
        f"total_events={len(report.appendix_all_events)}"
    )
    eclipse_details = [(e.date.isoformat() if hasattr(e.date, 'isoformat') else str(e.date),
                        e.kind,
                        len(e.guidance if e.guidance else ''))
                       for e in report.eclipses_and_lunations[:10]]
    logger.debug(f"REPORT_ECLIPSE_DETAILS: {eclipse_details}")

    return report
