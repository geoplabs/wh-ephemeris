"""Shared, calculation-grounded interpretation context for yearly reports.

This module does not calculate astrology. It normalizes already-calculated chart
and event data once so the yearly report sections can use the same contact
facts, topic assignment, and relevance rationale.
"""

from __future__ import annotations

import hashlib
import json
import re
import math
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple


MONTHLY_HOUSE_TOPICS = {
    1: "identity and self-direction",
    2: "income and personal resources",
    3: "communication and learning",
    4: "home and family foundations",
    5: "creativity and self-expression",
    6: "daily work, routines and service",
    7: "partnerships, clients and agreements",
    8: "shared resources and significant change",
    9: "higher learning, travel and wider perspectives",
    10: "career, responsibility and public role",
    11: "networks and long-term aims",
    12: "reflection and work behind the scenes",
}

TOPIC_LABELS = {
    "career": "career and public role",
    "money": "income and resources",
    "love": "relationships and agreements",
    "home_family": "home and family",
    "community_goals": "networks and shared goals",
    "creativity_children": "creativity and self-expression",
    "health_routines": "daily work, routines and service",
    "mindset_communication": "communication and learning",
    "study_travel": "study, travel and wider perspectives",
    "inner_spiritual": "reflection and inner work",
    "innovation": "change and experimentation",
    "general": "general priorities",
}

# Monthly evidence and annual life areas use different public topic keys for
# the same chart areas. Keep these aliases at the shared interpretation
# boundary so house/rulership bridges are still attached to the right topic.
_ANNUAL_AREA_KEY_ALIASES = {
    "money": "finance",
    "income": "finance",
    "home_family": "family",
    "home": "family",
    "health_routines": "health",
    "wellbeing": "health",
    "wellness": "health",
}


def _canonical_annual_area_key(value: Any) -> str:
    token = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().casefold()).strip("_")
    return _ANNUAL_AREA_KEY_ALIASES.get(token, token)

# Shared shortlist limits are used by selection code and its customer-facing
# methodology text so those descriptions cannot drift independently.
SECTION02_TOP_TRANSIT_LIMIT = 8
SECTION02_MAX_TRANSITS_PER_MONTH = 2
SECTION04_MAX_TRANSIT_CONTACTS = 12
SECTION04_MAX_TRANSITS_PER_MONTH = 3

_ASPECT_CHARACTER = {
    "trine": "cooperative",
    "sextile": "cooperative",
    "square": "demanding",
    "opposition": "demanding",
    "quincunx": "demanding",
    "conjunction": "blended",
}

_ASPECT_ANGLES = {
    "conjunction": 0.0,
    "sextile": 60.0,
    "square": 90.0,
    "trine": 120.0,
    "quincunx": 150.0,
    "opposition": 180.0,
}
_ASPECT_ALIASES = {
    "conjunct": "conjunction",
    "conj": "conjunction",
    "opp": "opposition",
    "inconjunct": "quincunx",
    "inconj": "quincunx",
}

_INTERNAL_ID_RE = re.compile(r"(?<![A-Za-z0-9])(?:M\d{3,}|E\d{3,}|P\d{2,})(?![A-Za-z0-9])", re.IGNORECASE)
_INTERNAL_GENERATOR_PATTERNS = (
    re.compile(r"\bAspect style\s*:\s*(?:cooperative|demanding|blended|contextual)\.?", re.IGNORECASE),
    re.compile(r"\b(?:aspect|contact) style\s*(?::|is)\s*[^.;]+[.;]?", re.IGNORECASE),
    re.compile(r"\b(?:primary|secondary) focus\s*:\s*[^.;]*(?:\([^)]*\))?\.?", re.IGNORECASE),
    re.compile(r"\b(?:primary|secondary) focus\s+is\s+[^.;]+[.;]?", re.IGNORECASE),
    re.compile(r"\(\s*selected by the shared monthly topic rule\s*\)", re.IGNORECASE),
    re.compile(r"\b(?:selected|chosen|assigned) by (?:the )?(?:shared )?(?:monthly )?(?:topic|selection|matching) rule\b", re.IGNORECASE),
    re.compile(r"\b(?:shared )?monthly topic (?:selection )?rule\b", re.IGNORECASE),
    re.compile(r"\bcanonical_(?:interpretation|focus_links)\b", re.IGNORECASE),
)

_SOFTWARE_DISCLOSURE_PATTERNS = (
    re.compile(r"\b(?:swiss ephemeris|swisseph|pyswisseph|wh[- ]?ephemeris|ephemeris)\b", re.IGNORECASE),
    re.compile(r"\b(?:reportlab|weasyprint|python)\b", re.IGNORECASE),
    re.compile(r"\b(?:narrative|interpretation|calculation) engine\b", re.IGNORECASE),
    re.compile(r"\b(?:engine|algorithm|software) versions?\b", re.IGNORECASE),
    re.compile(r"\bNASA JPL(?:\s+DE\d+)?\b", re.IGNORECASE),
    re.compile(r"\b(?:LLM|large language model|AI[- ]generated|API)\b", re.IGNORECASE),
)


def contains_internal_generator_language(value: Any) -> bool:
    """Detect internal metadata and software provenance that must not reach readers."""
    text = str(value or "")
    return any(pattern.search(text) for pattern in (
        *_INTERNAL_GENERATOR_PATTERNS, *_SOFTWARE_DISCLOSURE_PATTERNS,
    ))


def strip_internal_generator_language(value: Any) -> str:
    """Remove known generator labels from legacy or generated reader copy."""
    text = str(value or "")
    for pattern in _INTERNAL_GENERATOR_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def _event_method_label(event: Any) -> str:
    """Return the reader-facing name of a non-transit timing technique."""
    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}
    record = _get(event, "interpretation_record", {})
    record = record if isinstance(record, dict) else {}
    stream = str(_get(event, "stream") or details.get("stream") or "").casefold()
    event_type = str(
        _get(event, "event_type") or _get(event, "type")
        or details.get("event_type") or ""
    ).casefold()
    method = str(_get(event, "method") or details.get("method") or "").casefold()
    supplied_label = str(
        _get(event, "method_label") or details.get("method_label")
        or record.get("method_label") or ""
    ).strip().casefold()
    label_aliases = {
        "secondary progressed": "Secondary progressed",
        "secondary progression": "Secondary progressed",
        "solar-arc directed": "Solar-arc directed",
        "solar arc directed": "Solar-arc directed",
        "solar arc direction": "Solar-arc directed",
        "solar-return chart": "Solar-return chart",
        "solar return chart": "Solar-return chart",
        "solar return aspect": "Solar-return chart",
    }
    # Compact section views can retain the calculated event type or method
    # while losing the original stream. Those facts still identify a timing
    # technique; defaulting their identity to an ordinary transit would merge
    # contacts calculated by different methods.
    if event_type == "solar_arc" or "solar_arc" in method or stream == "solar_arc":
        return "Solar-arc directed"
    if event_type == "progression" or "secondary_progression" in method or stream == "progression":
        return "Secondary progressed"
    if stream == "progressed" and "progression" in method:
        return "Secondary progressed"
    if (
        stream == "solar_return" and event_type == "solar_return_aspect"
    ) or event_type == "solar_return_aspect" or "solar_return" in method:
        return "Solar-return chart"
    if supplied_label in label_aliases:
        return label_aliases[supplied_label]
    return ""


def _event_technique_discriminator(event: Any) -> str:
    """Return a stable identity suffix for the calculation method/event kind."""
    method_label = _event_method_label(event)
    if method_label:
        return {
            "Secondary progressed": "method:secondary_progression",
            "Solar-arc directed": "method:solar_arc_direction",
            "Solar-return chart": "method:solar_return_chart",
        }[method_label]

    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}
    stream = str(_get(event, "stream") or details.get("stream") or "transit").strip().casefold()
    event_type = str(
        _get(event, "event_type") or _get(event, "type")
        or details.get("event_type") or "transit"
    ).strip().casefold()
    if event_type == "retrograde_campaign":
        return "event:transit:retrograde_campaign"
    if stream in {"progressed", "progression", "solar_arc", "solar_return"}:
        # Preserve stream identity even when an older/partial row lacks enough
        # fields to produce one of the known reader-facing method labels.
        return f"event:{stream}:{event_type or 'unknown'}"
    # Keep established identities for ordinary transits and calendar events.
    # Their type is not an additional calculation technique for the contact.
    return ""


def _natural_contact_interpretation(
    *,
    transit_body: str,
    natal_body: str,
    aspect: str,
    context: str,
    transit_theme: str,
    natal_theme: str,
    primary_label: str,
    natal_area_bridge: str = "",
    contextual_eclipse: bool = False,
    contextual_lunation: bool = False,
    contextual_ingress: bool = False,
    eclipse_label: str = "eclipse",
    lunation_label: str = "lunar phase",
    ingress_sign: str = "",
    event_date: str = "",
    method_label: str = "",
) -> str:
    """Write the shared event meaning in plain language from fixed chart facts."""
    if contextual_eclipse or contextual_lunation:
        date_label = f" on {event_date}" if event_date else ""
        label = eclipse_label if contextual_eclipse else lunation_label
        return (
            f"{label.capitalize()}{date_label} is included as contextual calendar information; "
            "no qualifying contact to a named natal point is supplied."
        )
    if contextual_ingress:
        date_label = f" on {event_date}" if event_date else ""
        sign_label = f" {ingress_sign}" if ingress_sign else " a new sign"
        return (
            f"{transit_body} enters{sign_label}{date_label}. This is a change in the "
            "broader sky pattern, not a measured contact to your birth chart."
        )
    aspect_notes = {
        "trine": "This can make it easier to draw on both themes together.",
        "sextile": "This can offer a useful opening when you take initiative.",
        "square": "This can bring friction between the themes, so one practical adjustment may help.",
        "opposition": "This can bring competing needs into view; compare both sides before deciding.",
        "quincunx": "This may call for small, repeated adjustments between the themes.",
        "conjunction": "This brings the themes close together, so both may need attention at once.",
    }
    same_point = (
        re.sub(r"[^a-z0-9]+", "", str(transit_body or "").casefold())
        == re.sub(r"[^a-z0-9]+", "", str(natal_body or "").casefold())
        and bool(transit_body and natal_body)
    )
    if same_point:
        aspect_notes = {
            "trine": f"This can support a fresh review of how you use {natal_theme}.",
            "sextile": f"This offers an opening to develop {natal_theme} deliberately.",
            "square": f"This can expose friction in how you express {natal_theme}; adjust one practical habit.",
            "opposition": f"This can make balance in how you use {natal_theme} more visible.",
            "quincunx": f"This may call for a practical adjustment in how you use {natal_theme}.",
            "conjunction": f"This brings your approach to {natal_theme} into sharper focus.",
        }
    focus_objects = {
        "career": "professional responsibilities and public commitments",
        "money": "income plans, available resources, and shared costs",
        "love": "relationship expectations and shared agreements",
        "home_family": "household responsibilities and family expectations",
        "community_goals": "shared goals and the commitments they require",
        "creativity_children": "creative plans and the time they require",
        "health_routines": "daily routines and the demands they place on you",
        "mindset_communication": "important details and the next conversation",
        "study_travel": "learning or travel plans and their practical requirements",
        "inner_spiritual": "current priorities and the boundaries around them",
        "innovation": "a new approach and the commitments it could change",
        "general": "the current priority and its practical requirements",
    }
    transit_checks = {
        "sun": "state the priority and make your contribution visible in {focus}",
        "moon": "notice the immediate needs tied to {focus}",
        "mercury": "verify details and make expectations clear around {focus}",
        "venus": "clarify shared values and expectations around {focus}",
        "mars": "choose a measured next step for {focus}",
        "jupiter": "check whether expansion in {focus} fits your time and resources",
        "saturn": "set a sustainable limit around {focus}",
        "uranus": "test a new approach to {focus}",
        "neptune": "confirm what is agreed about {focus}",
        "pluto": "identify what may need renegotiation around {focus}",
    }
    position = context.strip()
    method_label = str(method_label or "").strip()
    if method_label == "Solar-return chart":
        aspect_phrase = {
            "conjunction": "a conjunction", "opposition": "an opposition",
            "square": "a square", "trine": "a trine", "sextile": "a sextile",
            "quincunx": "a quincunx",
        }.get(aspect.casefold(), aspect)
        prefix = (
            f"In the solar-return chart, {transit_body} forms {aspect_phrase} "
            f"to your natal {natal_body}"
        )
    elif method_label:
        prefix = f"{method_label} {transit_body} {aspect} your natal {natal_body}"
    else:
        prefix = f"{transit_body} {aspect} your natal {natal_body}"
    if position:
        prefix += f" ({position})"
    if same_point:
        first = f"{prefix} returns attention to {natal_theme}."
    elif method_label == "Solar-return chart":
        first = (
            f"{prefix}, linking {transit_theme} with {natal_theme}."
            if transit_theme and natal_theme
            else f"{prefix}, bringing this chart theme into focus."
        )
    else:
        first = (
            f"{prefix} links {transit_theme} with {natal_theme}."
            if transit_theme and natal_theme
            else f"{prefix} brings this chart theme into focus."
        )
    meaning = aspect_notes.get(aspect, "Notice how these themes interact before making a decision.")
    topic_key = next(
        (key for key, label in TOPIC_LABELS.items() if label.casefold() == primary_label.casefold()),
        "general",
    )
    action_template = transit_checks.get(
        re.sub(r"[^a-z]", "", transit_body.casefold()),
        "review the practical requirements around {focus}",
    )
    object_text = focus_objects.get(topic_key, focus_objects["general"])
    bridge = f" {natal_area_bridge.strip()}" if natal_area_bridge.strip() else ""
    action = action_template.format(focus=object_text)
    return f"{first} {meaning}{bridge} For {primary_label}, {action}."


def _natal_area_bridge(
    area_links: List[Dict[str, Any]], primary_topic: str,
) -> str:
    """Turn a calculated house occupancy or rulership into a short area bridge."""
    primary_area = _canonical_annual_area_key(primary_topic)
    link = next((
        item for item in area_links
        if _canonical_annual_area_key(item.get("area")) == primary_area
    ), None)
    if not link:
        return ""
    reasons = link.get("reasons") if isinstance(link.get("reasons"), list) else []
    for reason in reasons:
        text = str(reason or "")
        direct = re.search(
            r"Natal\s+(.+?)\s+is in house\s+(\d+), associated with\s+(.+?)\.",
            text, re.IGNORECASE,
        )
        if direct:
            target, house, theme = direct.groups()
            return (
                f"The contacted natal {target} is in house {house}, linking this contact "
                f"with {theme.rstrip('.')} as well."
            )
        ruler = re.search(
            r"Natal\s+(.+?)\s+rules house\s+(\d+), associated with\s+(.+?)\.",
            text, re.IGNORECASE,
        )
        if ruler:
            target, house, theme = ruler.groups()
            return (
                f"The contacted natal {target} also rules house {house}, linking this contact "
                f"with {theme.rstrip('.')} as well."
            )
    return ""


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _iso_date(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    text = str(value or "").strip()
    return text[:10] if text else ""


def calculated_event_window_days(event: Any) -> Optional[float]:
    """Return a supplied grouped/sampled contact-window span, when available.

    This deliberately reads only explicit window bounds or duration fields;
    it does not infer an active period from a planet's usual speed. Event
    windows may summarize sampled observations merged by the detector, so the
    span is an approximate ranking signal rather than an exact continuous orb
    ingress-to-egress interval.
    """
    details = _get(event, "details", {})
    if not isinstance(details, dict):
        details = _get(event, "info", {})
    details = details if isinstance(details, dict) else {}
    for source in (event if isinstance(event, dict) else {}, details):
        if not isinstance(source, dict):
            continue
        for field in ("calculated_window_days", "window_duration_days", "duration_days"):
            try:
                value = float(source.get(field))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value) and value >= 0:
                return value

    windows: List[Dict[str, Any]] = []
    for source in (event if isinstance(event, dict) else {}, details):
        if not isinstance(source, dict):
            continue
        for field in ("window", "active_window", "contact_window", "campaign", "retrograde_window"):
            value = source.get(field)
            if isinstance(value, dict):
                windows.append(value)
        if source.get("window_start") and source.get("window_end"):
            windows.append({"start": source.get("window_start"), "end": source.get("window_end")})

    def parse_datetime(value: Any) -> Optional[datetime]:
        if isinstance(value, datetime):
            result = value
        elif isinstance(value, date):
            result = datetime.combine(value, datetime.min.time())
        else:
            text = str(value or "").strip()
            if not text:
                return None
            try:
                result = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                try:
                    result = datetime.combine(date.fromisoformat(text[:10]), datetime.min.time())
                except ValueError:
                    return None
        if result.tzinfo is None:
            return result.replace(tzinfo=timezone.utc)
        return result.astimezone(timezone.utc)

    durations = []
    for window in windows:
        start = parse_datetime(window.get("start") or window.get("start_date"))
        end = parse_datetime(window.get("end") or window.get("end_date"))
        if start is None or end is None:
            continue
        days = (end - start).total_seconds() / 86400.0
        if math.isfinite(days) and days >= 0:
            durations.append(days)
    return max(durations) if durations else None


def _event_target(event: Any) -> Dict[str, str | bool]:
    """Return an unambiguous, typed target description for a calculated event."""
    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}

    def first_value(*values: Any) -> str:
        return next((str(value).strip() for value in values if value not in (None, "")), "")

    raw_target = first_value(
        _get(event, "canonical_natal_body"),
        details.get("canonical_natal_body"),
        _get(event, "natal_body"),
        details.get("natal_body"),
    )
    if raw_target.casefold() in {chr(0xfffd), chr(0x2014), chr(0x2013), "-", "none", "null", "n/a", "unknown"}:
        raw_target = ""
    midpoint_of = first_value(
        _get(event, "midpoint_of"), details.get("midpoint_of"),
    )
    event_type = first_value(
        _get(event, "event_type"), _get(event, "type"),
        details.get("event_type"), details.get("type"),
    ).casefold()
    target_type = first_value(
        _get(event, "natal_point_type"), details.get("natal_point_type"),
    ).casefold()
    midpoint_axis = bool(
        _get(event, "midpoint_axis", False) or details.get("midpoint_axis", False)
    )
    if event_type == "midpoint" or midpoint_of or target_type == "midpoint":
        target_type = "midpoint"
    elif "/" in raw_target and target_type:
        # A pair of bodies is only a valid target when the source explicitly
        # identifies a calculated midpoint. Never label a composite pair as a
        # single planet.
        target_type = "composite"
    elif not target_type:
        compact = re.sub(r"[^a-z0-9]+", "", raw_target.casefold())
        if compact in {"asc", "ascendant", "mc", "midheaven", "dsc", "descendant", "ic", "imumcoeli"}:
            target_type = "angle"
        elif re.fullmatch(r"house\s*\d{1,2}", raw_target, re.IGNORECASE):
            target_type = "house"
        elif "/" in raw_target:
            # Slash-separated natal targets in this engine represent a
            # calculated composite point; never treat them as two planets.
            target_type = "midpoint"
            midpoint_of = raw_target
        else:
            target_type = "planet" if raw_target else "event"

    if target_type == "midpoint":
        pair = midpoint_of or re.sub(r"\s+midpoint(?:\s+axis)?$", "", raw_target, flags=re.IGNORECASE)
        parts = [re.sub(r"\s+", " ", part.strip()).casefold() for part in re.split(r"\s*/\s*", pair) if part.strip()]
        canonical_pair = "/".join(sorted(parts)) if parts else re.sub(r"\s+", " ", pair.casefold())
        label_pair = midpoint_of or pair
        label = f"{label_pair} midpoint{' axis' if midpoint_axis or 'axis' in raw_target.casefold() else ''}".strip()
        key = f"midpoint:{canonical_pair}:{'axis' if midpoint_axis or 'axis' in raw_target.casefold() else 'point'}"
        return {
            "type": "midpoint", "name": label_pair, "label": label,
            "key": key, "midpoint_of": label_pair,
            "midpoint_axis": midpoint_axis or "axis" in raw_target.casefold(),
        }

    normalized = re.sub(r"[^a-z0-9]+", "", raw_target.casefold())
    normalized = {
        "mc": "midheaven", "asc": "ascendant", "dsc": "descendant", "ic": "imumcoeli",
    }.get(normalized, normalized)
    if target_type == "angle":
        target_type = "angle"
    elif target_type == "house":
        target_type = "house"
        match = re.search(r"\d{1,2}", raw_target)
        normalized = f"house{match.group(0)}" if match else normalized
    elif target_type not in {"planet", "event"}:
        target_type = "composite"
    label = raw_target
    return {
        "type": target_type, "name": raw_target, "label": label,
        "key": f"{target_type}:{normalized}", "midpoint_of": "", "midpoint_axis": False,
    }


def canonical_event_key(event: Any) -> Tuple[str, ...]:
    """Stable typed lookup key, including calculation technique and event kind."""
    # The event's normalized calendar date is the report-facing date. Prefer
    # it consistently; fall back to timestamp only for raw engine records that
    # have not yet been normalized.
    event_date = _iso_date(_get(event, "date")) or _iso_date(_get(event, "timestamp"))
    target = _event_target(event)
    key = (
        event_date,
        re.sub(r"\s+", " ", str(_get(event, "transit_body") or "").strip()).casefold(),
        str(target["key"]),
        _canonical_aspect_name(_get(event, "aspect")),
    )
    technique = _event_technique_discriminator(event)
    return (*key, technique) if technique else key


def _canonical_aspect_name(value: Any) -> str:
    aspect = re.sub(r"\s+", " ", str(value or "").strip()).casefold()
    return _ASPECT_ALIASES.get(aspect, aspect)


def canonical_event_id(event: Any) -> str:
    """Create a stable report-level identity for equivalent event views.

    Engine event IDs include implementation-specific sampling details. Report
    sections instead join by the reader-visible calculated contact: local date,
    moving body, typed natal target, canonical aspect, and calculation technique.
    """
    key = canonical_event_key(event)
    return "evt-" + hashlib.sha256("|".join(key).encode("utf-8")).hexdigest()[:20]


def _event_number(event: Any, *names: str) -> Optional[float]:
    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}
    for name in names:
        value = _get(event, name)
        if value in (None, ""):
            value = details.get(name)
        if value in (None, ""):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None
    return None


def verified_exact_contact_time(event: Any) -> Optional[datetime]:
    """Read an exact contact only when timing provenance and geometry agree."""
    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}

    def value(name: str) -> Any:
        result = _get(event, name)
        return details.get(name) if result is None else result

    if value("exact_contact_verified") is not True:
        return None
    method = str(value("timing_method") or value("resolved_timing_method") or "").casefold()
    basis = str(value("date_basis") or value("resolved_date_basis") or "").casefold()
    target_type = _event_target(event)["type"]
    allowed = {
        ("verified_exact_crossing", "verified_exact_midpoint_crossing"),
        ("verified_exact_geometry", "verified_exact_midpoint_contact"),
    } if target_type == "midpoint" else {("verified_exact_crossing", "verified_exact_aspect_crossing")}
    if target_type not in {"planet", "angle", "midpoint"}:
        return None
    if (method, basis) not in allowed:
        return None
    try:
        exact = datetime.fromisoformat(str(value("exact_hit_time_utc") or "").replace("Z", "+00:00"))
        if exact.tzinfo is None or exact.utcoffset() is None:
            return None
        exact = exact.astimezone(timezone.utc)
        if value("timestamp"):
            timestamp = datetime.fromisoformat(str(value("timestamp")).replace("Z", "+00:00"))
            if timestamp.tzinfo is None or abs((timestamp - exact).total_seconds()) > 1.0:
                return None
    except (TypeError, ValueError, OverflowError):
        return None
    transit = _event_number(event, "transit_longitude")
    target = _event_number(event, "natal_target_longitude", "contacted_axis_point")
    aspect = _canonical_aspect_name(value("aspect"))
    if transit is None or target is None or aspect not in _ASPECT_ANGLES:
        return None
    if not (0.0 <= transit < 360.0 and 0.0 <= target < 360.0):
        return None
    separation = abs((transit - target + 180.0) % 360.0 - 180.0)
    if abs(separation - _ASPECT_ANGLES[aspect]) > 1e-4:
        return None
    return exact


def _chart_longitude_for_target(target: Dict[str, Any], natal_chart: Dict[str, Any]) -> Optional[float]:
    def normalized(value: Any) -> str:
        key = re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())
        return {
            "truenode": "northnode", "nnode": "northnode",
            "asc": "ascendant", "mc": "midheaven",
            "dsc": "descendant", "ic": "imumcoeli",
        }.get(key, key)

    point_type = str(target.get("type") or "")
    name = str(target.get("name") or "")
    if point_type == "midpoint":
        positions = {
            normalized(item.get("name")): _event_number(item, "longitude")
            for item in natal_chart.get("positions") or []
            if isinstance(item, dict)
        }
        components = [normalized(part) for part in str(target.get("midpoint_of") or name).split("/")]
        if len(components) != 2 or any(part not in positions or positions[part] is None for part in components):
            return None
        left, right = (float(positions[part]) for part in components)
        delta = (right - left + 180.0) % 360.0 - 180.0
        midpoint = (left + delta / 2.0) % 360.0
        return midpoint

    if point_type == "angle":
        alias = {
            "asc": "ascendant", "dsc": "descendant", "mc": "midheaven",
            "ic": "imumcoeli",
        }.get(normalized(name), normalized(name))
        angle_longitudes: Dict[str, float] = {}
        for key, angle in (natal_chart.get("angles") or {}).items():
            if not isinstance(angle, dict):
                continue
            value = _event_number(angle, "longitude")
            if value is None:
                continue
            for angle_name in (key, angle.get("name")):
                if angle_name:
                    angle_longitudes[normalized(angle_name)] = value
        if alias in angle_longitudes:
            return angle_longitudes[alias]
        # Natal chart references store the two independently calculated angles
        # (Ascendant and Midheaven). Descendant and IC are their exact
        # antipodes, and the transit scanner legitimately exposes all four as
        # targets. Resolve those from the calculated counterpart so a valid
        # contact is not rejected as an unknown natal point.
        opposite_angle = {
            "descendant": "ascendant",
            "imumcoeli": "midheaven",
        }.get(alias)
        if opposite_angle in angle_longitudes:
            return (angle_longitudes[opposite_angle] + 180.0) % 360.0
    if point_type == "planet":
        for position in natal_chart.get("positions") or []:
            if isinstance(position, dict) and normalized(position.get("name")) == normalized(name):
                return _event_number(position, "longitude")
    return None


def _validate_calculated_contact(event: Dict[str, Any], target: Dict[str, Any], natal_chart: Dict[str, Any]) -> None:
    """Fail closed on contradictory direct-contact identity or geometry."""
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    event_type = str(
        event.get("event_type") or event.get("type") or details.get("event_type") or "transit"
    ).casefold()
    stream = str(event.get("stream") or details.get("stream") or "transit").casefold()
    aspect = _canonical_aspect_name(event.get("aspect") or details.get("aspect"))
    if stream != "transit" or event_type not in {"transit", "midpoint", "eclipse_natal_contact"}:
        return
    if aspect not in _ASPECT_ANGLES:
        raise ValueError(f"Unsupported calculated contact aspect in yearly event: {aspect or 'missing'}")
    if target.get("type") in {"event", "composite"} or not target.get("name"):
        raise ValueError("A personal yearly contact has no unambiguous typed natal target.")

    orb = _event_number(event, "orb")
    if orb is None or orb < 0.0:
        raise ValueError("A personal yearly contact has no valid calculated orb.")
    orb_limit = _event_number(event, "orb_limit")
    if orb_limit is not None and (orb_limit < 0.0 or orb > orb_limit + 0.03):
        event_ref = str(event.get("event_id") or event.get("canonical_event_id") or "unknown")
        date = str(event.get("date") or event.get("timestamp") or "unknown")
        transit = str(event.get("transit_body") or "unknown")
        natal = str(event.get("canonical_natal_body") or event.get("natal_body") or "unknown")
        raise ValueError(
            "A yearly contact orb exceeds its calculated inclusion limit "
            f"(event={event_ref}, date={date}, contact={transit} {aspect} {natal}, "
            f"orb={orb:g}, limit={orb_limit:g})."
        )

    transit_longitude = _event_number(event, "transit_longitude")
    target_longitude = _event_number(
        event, "natal_target_longitude", "contacted_axis_point", "natal_longitude",
    )
    if target.get("type") == "midpoint" and target_longitude is None:
        target_longitude = _event_number(event, "midpoint_longitude")
    if transit_longitude is None or target_longitude is None:
        event_ref = str(event.get("event_id") or event.get("canonical_event_id") or "unknown")
        date = str(event.get("date") or event.get("timestamp") or "unknown")
        transit = str(event.get("transit_body") or "unknown")
        natal = str(event.get("canonical_natal_body") or event.get("natal_body") or "unknown")
        raise ValueError(
            "A personal yearly contact is missing calculated longitude evidence "
            f"(event={event_ref}, date={date}, contact={transit} {aspect} {natal}, "
            f"transit_longitude={transit_longitude is not None}, "
            f"natal_target_longitude={target_longitude is not None})."
        )
    if not (0.0 <= transit_longitude < 360.0 and 0.0 <= target_longitude < 360.0):
        raise ValueError("A yearly contact contains an invalid longitude.")

    declared_target = target_longitude
    chart_target = _chart_longitude_for_target(target, natal_chart)
    chart_has_reference = bool(natal_chart.get("positions") or natal_chart.get("angles"))
    if chart_has_reference and chart_target is None:
        raise ValueError("A yearly contact target is not present in the calculated natal chart.")
    if chart_target is not None:
        if target.get("type") == "midpoint" and bool(target.get("midpoint_axis")):
            opposite = (chart_target + 180.0) % 360.0
            chart_target = min(
                (chart_target, opposite),
                key=lambda value: abs((declared_target - value + 180.0) % 360.0 - 180.0),
            )
        chart_diff = abs((declared_target - chart_target + 180.0) % 360.0 - 180.0)
        if chart_diff > 0.08:
            raise ValueError("A yearly contact target longitude disagrees with the natal chart.")

    separation = abs((transit_longitude - declared_target + 180.0) % 360.0 - 180.0)
    expected = _ASPECT_ANGLES[aspect]
    measured_orb = abs(separation - expected)
    if bool(target.get("midpoint_axis")) and aspect == "conjunction":
        opposite_separation = abs((transit_longitude - (declared_target + 180.0) % 360.0 + 180.0) % 360.0 - 180.0)
        measured_orb = min(measured_orb, opposite_separation)
    if abs(measured_orb - orb) > 0.05:
        raise ValueError("A yearly contact orb does not match its calculated longitudes.")


def build_canonical_event_registry(
    events: Iterable[Any], natal_chart: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Normalize event copies into one validated, typed yearly evidence registry.

    The same calculated event may arrive through the raw timeline, month buckets,
    top-contact list, and natal activation profile. These are views of one source
    event, not separate events. Copies are merged before direct-contact geometry
    is validated so a compact section-specific view cannot shadow the calculated
    coordinates carried by another view of the same event. Engine event IDs are
    retained as metadata only; the canonical typed evidence key is the identity
    used here because source IDs are not guaranteed unique across event streams.
    """
    registry: Dict[str, Dict[str, Any]] = {}
    natal_chart = natal_chart if isinstance(natal_chart, dict) else {}
    for source in events:
        if source is None:
            continue
        if isinstance(source, dict):
            source_data = dict(source)
        elif hasattr(source, "model_dump"):
            source_data = source.model_dump(exclude_none=False)
        elif hasattr(source, "__dict__"):
            source_data = dict(source.__dict__)
        else:
            continue

        details = source_data.get("details") if isinstance(source_data.get("details"), dict) else {}
        target = _event_target(source_data)
        key = canonical_event_key(source_data)
        identity = canonical_event_id(source_data)
        if source_data.get("canonical_natal_body") or details.get("canonical_natal_body"):
            alternate = dict(source_data)
            alternate.pop("canonical_natal_body", None)
            alternate_details = alternate.get("details")
            if isinstance(alternate_details, dict):
                alternate_details = dict(alternate_details)
                alternate_details.pop("canonical_natal_body", None)
                alternate["details"] = alternate_details
            if _event_target(alternate).get("key") != target.get("key"):
                raise ValueError("A yearly contact has conflicting display and canonical target identities.")
        event_type = str(
            source_data.get("event_type") or source_data.get("type")
            or details.get("event_type") or "transit"
        ).casefold()
        normalized = {
            **source_data,
            "date": key[0],
            "canonical_event_id": identity,
            "canonical_event_key": list(key),
            "event_type": event_type,
            "aspect": key[3] or source_data.get("aspect"),
            "natal_body": str(target["label"] or "").strip() or None,
            "canonical_natal_body": str(target["name"] or "").strip() or None,
            "natal_point_type": str(target["type"]),
            "midpoint_of": str(target["midpoint_of"] or "").strip() or None,
            "midpoint_axis": bool(target["midpoint_axis"]),
        }
        previous = registry.get(identity)
        if previous is None:
            registry[identity] = normalized
            continue
        previous_key = tuple(previous.get("canonical_event_key") or ())
        if previous_key != key:
            raise ValueError(
                f"Annual event registry identity conflict for {identity}: "
                f"{previous_key!r} != {key!r}"
            )
        # Prefer the first (normally timeline) record, but fill fields it omitted
        # from later views. In particular, do not let an explicit None from the
        # first copy erase calculated geometry present in a month/top-event copy.
        merged = {**normalized, **previous}
        for field in (
            "orb", "orb_limit", "score", "event_id", "exact_hit_time_utc", "stream",
            "transit_longitude", "natal_target_longitude", "contacted_axis_point",
            "midpoint_longitude", "transit_motion", "natal_longitude",
        ):
            if merged.get(field) in (None, "") and normalized.get(field) not in (None, ""):
                merged[field] = normalized[field]
        previous_details = previous.get("details") if isinstance(previous.get("details"), dict) else {}
        source_details = normalized.get("details") if isinstance(normalized.get("details"), dict) else {}
        if previous_details or source_details:
            merged_details = {**source_details, **previous_details}
            for field, value in source_details.items():
                if merged_details.get(field) in (None, "") and value not in (None, ""):
                    merged_details[field] = value
            merged["details"] = merged_details
        for field in ("midpoint_of", "natal_point_type", "midpoint_axis", "canonical_natal_body"):
            if normalized.get(field) not in (None, "", False):
                merged[field] = normalized[field]
        registry[identity] = merged

    # Validate only after every timeline, month, top-contact, and activation
    # view has had a chance to contribute its authoritative calculated values.
    for event in registry.values():
        _validate_calculated_contact(event, _event_target(event), natal_chart)
    return registry


def is_contextual_eclipse_event(event: Any) -> bool:
    """True when an eclipse has no calculated aspect to a named natal point."""
    record = _get(event, "interpretation_record", {})
    record = record if isinstance(record, dict) else {}
    event_type = str(
        record.get("event_type")
        or _get(event, "event_type")
        or _get(event, "type")
        or ""
    ).casefold()
    if event_type == "contextual_eclipse":
        return True
    if event_type == "eclipse_natal_contact":
        return False

    aspect = re.sub(r"[^a-z]", "", str(_get(event, "aspect") or "").casefold())
    source = " ".join(
        str(_get(event, key) or "")
        for key in ("raw_note", "note", "title", "kind", "summary", "user_friendly_summary")
    ).casefold()
    is_eclipse = "eclipse" in event_type or "eclipse" in source or "eclipse" in aspect
    if not is_eclipse:
        return False

    natal = re.sub(r"[^a-z0-9]+", "", str(_get(event, "natal_body") or "").casefold())
    named_natal = natal not in {"", "none", "null", "na", "n/a", "unknown", "-", "--"}
    has_aspect = aspect in {"conjunction", "opposition", "square", "trine", "sextile", "quincunx"}
    return not (named_natal and has_aspect)


def is_contextual_lunation_event(event: Any) -> bool:
    """True for a lunar phase without a separate measured natal contact."""
    record = _get(event, "interpretation_record", {})
    record = record if isinstance(record, dict) else {}
    event_type = str(
        record.get("event_type") or _get(event, "event_type") or _get(event, "type") or ""
    ).casefold()
    aspect = str(_get(event, "aspect") or "").casefold()
    return event_type in {"lunar_phase", "contextual_lunation"} or aspect == "lunar_phase"


def is_contextual_calendar_event(event: Any) -> bool:
    details = _get(event, "details", {})
    details = details if isinstance(details, dict) else {}
    record = _get(event, "interpretation_record", {})
    record = record if isinstance(record, dict) else {}
    score_kind = str(
        _get(event, "score_kind") or details.get("score_kind") or record.get("score_kind") or ""
    ).casefold()
    event_type = str(_get(event, "event_type") or _get(event, "type") or "").casefold()
    return (
        score_kind == "calendar_event_prominence"
        or event_type == "ingress"
        or is_contextual_eclipse_event(event)
        or is_contextual_lunation_event(event)
    )


def select_monthly_event_cards(events: Sequence[Any], limit: int = 5) -> List[Any]:
    """Select distinct personal contacts before contextual calendar events.

    Event scores are not directly comparable between personal natal contacts and
    contextual eclipses or lunations. Keep them available as calendar events,
    but never let their prominence score outrank a calculated natal contact.
    """
    if limit <= 0:
        return []

    def score(event: Any) -> float:
        try:
            value = float(_get(event, "score", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return abs(value) if math.isfinite(value) else 0.0

    ranked = sorted(
        events,
        key=lambda event: (
            1 if is_contextual_calendar_event(event) else 0,
            -score(event),
            _iso_date(_get(event, "date")),
        ),
    )
    selected: List[Any] = []
    deferred: List[Any] = []
    seen_events = set()
    contact_counts: Dict[Tuple[str, str, str], int] = {}
    for event in ranked:
        identity = str(_get(event, "event_id") or "").strip()
        if not identity:
            identity = "|".join(
                str(_get(event, key) or "").casefold()
                for key in ("date", "transit_body", "natal_body", "aspect", "event_type", "type")
            )
        if identity in seen_events:
            continue
        seen_events.add(identity)
        contact_key = tuple(
            str(_get(event, key) or "").casefold().strip()
            for key in ("transit_body", "natal_body", "aspect")
        )
        if contact_counts.get(contact_key, 0) >= 2:
            deferred.append(event)
            continue
        selected.append(event)
        contact_counts[contact_key] = contact_counts.get(contact_key, 0) + 1
        if len(selected) >= limit:
            break

    if len(selected) < limit:
        selected.extend(deferred[:limit - len(selected)])
    return sorted(selected, key=lambda event: _iso_date(_get(event, "date")))


def _position_index(natal_chart: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        str(row.get("name") or "").strip().casefold(): row
        for row in natal_chart.get("positions") or []
        if isinstance(row, dict) and row.get("name")
    }


def _natal_context(event: Any, positions: Dict[str, Dict[str, Any]], natal_chart: Dict[str, Any]) -> str:
    target = str(_get(event, "natal_body") or "").strip()
    position = positions.get(target.casefold())
    if position:
        parts = [str(position.get("sign") or "").strip()]
        if position.get("house") is not None and natal_chart.get("time_known") is not False:
            parts.append(f"house {position['house']}")
        placement = ", ".join(part for part in parts if part)
        return f"Natal {target} in {placement}" if placement else ""

    angle_key = {
        "asc": "ascendant", "ascendant": "ascendant",
        "mc": "mc", "midheaven": "mc",
        "dsc": "descendant", "descendant": "descendant",
        "ic": "ic", "imum coeli": "ic",
    }.get(target.casefold())
    angle = (natal_chart.get("angles") or {}).get(angle_key) if angle_key else None
    if angle and natal_chart.get("time_known") is not False:
        sign = str(angle.get("sign") or "").strip()
        return f"Natal {angle.get('name') or target} in {sign}" if sign else ""
    return ""


def _annual_area_links(
    event: Any,
    positions: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
    area_specs: Sequence[Dict[str, Any]],
    *,
    time_known: bool,
) -> List[Dict[str, Any]]:
    event_target = _event_target(event)
    target = (
        re.sub(r"[^a-z0-9]+", "", str(event_target["name"]).casefold())
        if event_target["type"] != "midpoint" else ""
    )
    position = positions.get(target) if target else None
    try:
        natal_house = int(position.get("house")) if position and position.get("house") is not None else None
    except (TypeError, ValueError, OverflowError):
        natal_house = None
    links = []
    for area in area_specs:
        area_houses = set(area.get("houses") or ()) if time_known else set()
        target_names = {str(name).casefold() for name in area.get("bodies") or ()}
        rulers = {
            str(row.get("ruler") or "").casefold()
            for number, row in houses.items()
            if number in area_houses and row.get("ruler")
        }
        reasons = []
        linked_houses = set()
        rank = 0
        priority_rank = 0
        if natal_house in area_houses:
            house_theme = houses.get(natal_house, {}).get("theme") or f"house {natal_house}"
            reasons.append(
                f"Natal {str(_get(event, 'natal_body') or '').strip()} is in house {natal_house}, associated with {house_theme}."
            )
            linked_houses.add(natal_house)
            rank += 3
            priority_rank = 3
        if target in rulers:
            ruled_houses = [
                number for number in sorted(area_houses)
                if str((houses.get(number) or {}).get("ruler") or "").casefold() == target
            ]
            reasons.extend(
                f"Natal {str(_get(event, 'natal_body') or '').strip()} rules house {number}, "
                f"associated with {(houses.get(number) or {}).get('theme') or area.get('focus') or area.get('title')}."
                for number in ruled_houses
            )
            linked_houses.update(ruled_houses)
            rank += 2
            priority_rank = max(priority_rank, 2)
        if target in target_names:
            reasons.append(
                f"The chart calculation also connects {str(_get(event, 'natal_body') or '').strip()} with {area.get('title')}."
            )
            rank += 1
            priority_rank = max(priority_rank, 1)
        if reasons:
            link = {
                "area": str(area.get("key") or ""),
                "title": str(area.get("title") or area.get("key") or ""),
                "rank": rank,
                # Keep the strongest kind of chart link as the primary sort
                # tier. A direct house occupancy must outrank a combination
                # of weaker, general associations.
                "priority_rank": priority_rank,
                "reasons": list(dict.fromkeys(reasons)),
            }
            if linked_houses:
                link["linked_houses"] = sorted(linked_houses)
            if str(area.get("key") or "") == "love":
                if 5 in linked_houses and 7 not in linked_houses:
                    link["interpretive_scope"] = (
                        "This is a 5th-house link to romance, creative expression and enjoyment; "
                        "it does not by itself establish a 7th-house partnership or agreement theme."
                    )
                elif 7 in linked_houses and 5 not in linked_houses:
                    link["interpretive_scope"] = (
                        "This is a 7th-house link to one-to-one relationships, cooperation and agreements."
                    )
                elif {5, 7}.issubset(linked_houses):
                    link["interpretive_scope"] = (
                        "Both 5th-house romance and enjoyment and 7th-house partnership themes are linked."
                    )
            links.append(link)
    return links


def build_yearly_interpretation_layer(
    events: Iterable[Any],
    natal_chart: Dict[str, Any] | None,
    area_specs: Sequence[Dict[str, Any]],
    *,
    primary_topic_resolver: Callable[[Any], str],
    turning_point_area_resolver: Optional[Callable[[Any], List[str]]] = None,
) -> Dict[Tuple[str, ...], Dict[str, Any]]:
    """Build one fact/relevance record per selected event for all report sections."""
    chart = natal_chart if isinstance(natal_chart, dict) else {}
    known_time = chart.get("time_known") is not False
    positions = _position_index(chart)
    houses = {
        int(row.get("number")): row
        for row in chart.get("houses") or []
        if isinstance(row, dict) and str(row.get("number") or "").isdigit()
    } if known_time else {}

    layer: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for event in events:
        details = _get(event, "details", {})
        details = details if isinstance(details, dict) else {}
        event_type = str(
            _get(event, "event_type") or _get(event, "type")
            or details.get("event_type") or "transit"
        ).casefold()
        stream = str(_get(event, "stream") or details.get("stream") or "transit").casefold()
        method_label = _event_method_label(event)
        score_kind = str(
            _get(event, "score_kind") or details.get("score_kind") or ""
        ).casefold()
        if event_type == "house_blueprint" or score_kind == "structural_context":
            # Static house metadata belongs to chart context, not the event
            # interpretation layer shared by forecast sections.
            continue
        key = canonical_event_key(event)
        if not key[0] or not key[1]:
            continue
        # Interpret the registered target and aspect. A calendar eclipse may
        # carry proximity/boost metadata, but that metadata must not silently
        # replace its canonical identity with a different natal contact.
        primary_topic = str(primary_topic_resolver(event) or "general").casefold()
        target = _event_target(event)
        natal_target = re.sub(r"[^a-z0-9]+", "", str(target["name"]).casefold())
        natal_display = str(target["label"] or "").strip()
        position = positions.get(natal_target) if target["type"] == "planet" else None
        try:
            natal_house = int(position.get("house")) if position and position.get("house") is not None else None
        except (TypeError, ValueError, OverflowError):
            natal_house = None
        house_topic = (
            MONTHLY_HOUSE_TOPICS.get(natal_house)
            if natal_house is not None and known_time else None
        )
        focus_links = [{
            "topic": primary_topic,
            "label": TOPIC_LABELS.get(primary_topic, primary_topic.replace("_", " ")),
            "role": "primary",
            "reason": "The contact is considered in this area of life.",
        }]
        if house_topic:
            if house_topic.casefold() != TOPIC_LABELS.get(primary_topic, primary_topic).casefold():
                focus_links.append({
                    "topic": f"house_{natal_house}",
                    "label": house_topic,
                    "role": "additional",
                    "reason": f"Natal {natal_display} is in house {natal_house}, associated with {house_topic}.",
                })

        # Keep the shared primary topic first so all sections and the
        # non-LLM turning-point fallback lead with the same chart focus.
        affected_areas = [
            str(link.get("label") or "").strip()
            for link in focus_links
            if str(link.get("label") or "").strip()
        ]
        resolved_areas = []
        if turning_point_area_resolver:
            try:
                resolved_areas = list(turning_point_area_resolver(event) or [])
            except Exception:
                resolved_areas = []
        affected_areas.extend(
            str(area).strip() for area in resolved_areas
            if str(area).strip() and str(area).strip() not in affected_areas
        )

        aspect = key[3]
        character = _ASPECT_CHARACTER.get(aspect, "contextual")
        raw_note = " ".join(
            str(_get(event, field) or "")
            for field in ("raw_note", "kind", "title", "summary", "user_friendly_summary")
        ).casefold()
        is_eclipse = "eclipse" in event_type or "eclipse" in raw_note or aspect == "eclipse"
        natal_placeholders = {"", "-", "--", "—", "–", "n/a", "na", "none", "unknown"}
        has_named_natal_target = natal_display.casefold() not in natal_placeholders
        has_calculated_natal_contact = aspect in _ASPECT_CHARACTER and has_named_natal_target
        contextual_eclipse = is_eclipse and not has_calculated_natal_contact
        contextual_lunation = (
            (event_type == "lunar_phase" or aspect == "lunar_phase")
            and not has_calculated_natal_contact
        )
        contextual_ingress = event_type == "ingress"
        contextual_calendar = contextual_eclipse or contextual_lunation or contextual_ingress
        # Ignore preformatted house/angle context when the birth time is
        # unknown. Some upstream event records carry local-noon houses; those
        # must never leak into the shared interpretation record.
        provided_context = str(_get(event, "natal_context") or "").strip()
        context = "" if target["type"] == "midpoint" else (
            (provided_context or _natal_context(event, positions, chart))
            if known_time
            else _natal_context(event, positions, chart)
        )
        area_links = _annual_area_links(event, positions, houses, area_specs, time_known=known_time)
        primary_label = str(focus_links[0].get("label") or "general priorities")
        position_context = context
        if position_context.casefold().startswith(f"natal {natal_target}".casefold()):
            position_context = position_context[len(f"natal {natal_target}"):].strip()
        if position_context.casefold().startswith("in "):
            position_context = position_context[3:].strip()
        transit_name = str(_get(event, "transit_body") or key[1]).strip()
        natal_name = str(target["label"] or _get(event, "natal_body") or "").strip()
        transit_theme = {
            "sun": "purpose and agency",
            "moon": "emotional needs and responses",
            "mercury": "thinking and communication",
            "venus": "values and cooperation",
            "mars": "initiative and effort",
            "jupiter": "growth and wider aims",
            "saturn": "responsibility and structure",
            "uranus": "independence and change",
            "neptune": "imagination and ideals",
            "pluto": "deep change and renewal",
        }.get(re.sub(r"[^a-z]", "", transit_name.casefold()), "a changing emphasis")
        natal_theme = {
            "sun": "purpose and agency",
            "moon": "emotional needs and instinctive responses",
            "mercury": "thinking, communication and learning",
            "venus": "relationships, values and cooperation",
            "mars": "initiative, effort and assertion",
            "jupiter": "growth, learning and wider aims",
            "saturn": "responsibility, structure and limits",
            "uranus": "independence, change and experimentation",
            "neptune": "imagination, ideals and boundaries",
            "pluto": "deep change, control and renewal",
        }.get(re.sub(r"[^a-z]", "", natal_name.casefold()), "this natal chart theme")
        if target["type"] == "midpoint":
            component_themes = {
                "sun": "purpose and agency", "moon": "emotional needs",
                "mercury": "thinking and communication", "venus": "values and relating",
                "mars": "initiative and assertion", "jupiter": "growth and wider aims",
                "saturn": "responsibility and structure", "uranus": "independence and change",
                "neptune": "ideals and imagination", "pluto": "deep change",
            }
            themes = [
                component_themes.get(re.sub(r"[^a-z]", "", part.casefold()), part.strip())
                for part in str(target["midpoint_of"]).split("/") if part.strip()
            ]
            if themes:
                natal_theme = "the combined themes of " + " and ".join(themes)
        eclipse_info = details.get("eclipse_info") or _get(event, "eclipse_info", {})
        eclipse_info = eclipse_info if isinstance(eclipse_info, dict) else {}
        eclipse_family = str(
            _get(event, "eclipse_category") or details.get("eclipse_category")
            or eclipse_info.get("eclipse_category") or ""
        ).casefold()
        eclipse_label = f"{eclipse_family} eclipse" if eclipse_family in {"solar", "lunar"} else (
            "lunar eclipse" if eclipse_family == "lunar" or "lunar" in raw_note
            or "lunar" in event_type or str(_get(event, "transit_body") or "").casefold() == "moon"
            else "solar eclipse"
        )
        phase_info = details.get("lunar_phase_info") if isinstance(details.get("lunar_phase_info"), dict) else {}
        phase_name = str(phase_info.get("phase_name") or details.get("phase_name") or "").replace("_", " ")
        lunation_label = (
            f"{phase_name} moon" if phase_name and not phase_name.endswith("moon")
            else phase_name or "lunar phase"
        )
        ingress_info = details.get("ingress_info") or _get(event, "ingress_info", {})
        ingress_info = ingress_info if isinstance(ingress_info, dict) else {}
        contact_text = _natural_contact_interpretation(
            transit_body=transit_name,
            natal_body=natal_name,
            aspect=aspect,
            context=position_context,
            transit_theme=transit_theme,
            natal_theme=natal_theme,
            primary_label=primary_label,
            natal_area_bridge=_natal_area_bridge(area_links, primary_topic),
            contextual_eclipse=contextual_eclipse,
            contextual_lunation=contextual_lunation,
            contextual_ingress=contextual_ingress,
            eclipse_label=eclipse_label,
            lunation_label=lunation_label,
            ingress_sign=str(ingress_info.get("to_sign") or ""),
            event_date=key[0],
            method_label=method_label,
        )
        try:
            contact_score = abs(float(_get(event, "score", 0) or 0))
            if not math.isfinite(contact_score):
                contact_score = 0.0
        except (TypeError, ValueError, OverflowError):
            contact_score = 0.0
        contact_timing = str(
            _get(event, "contact_timing") or details.get("contact_timing") or ""
        ).casefold()
        exact_time = verified_exact_contact_time(event)
        exact_progression_root = (
            contact_timing == "calculated_exact"
            and stream == "progressed"
            and event_type in {"progression", "solar_arc"}
        )
        timing_quality = (
            "chart_snapshot" if event_type in {"solar_return", "solar_return_aspect"}
            else "verified_exact" if exact_time is not None or exact_progression_root
            else "closest_daily_approach" if contact_timing == "closest_daily_approach"
            else "sampled_within_orb" if contact_timing == "sampled_within_orb"
            or _get(event, "exact_contact_verified", details.get("exact_contact_verified")) is False
            else "unverified"
        )
        record = {
            "canonical_event_id": canonical_event_id(event),
            "canonical_event_key": list(key),
            "date": key[0],
            "transit_body": str(_get(event, "transit_body") or "").strip(),
            "natal_body": natal_display,
            "canonical_natal_body": str(target["name"] or "").strip(),
            "natal_point_type": str(target["type"]),
            "midpoint_of": str(target["midpoint_of"]),
            "midpoint_axis": bool(target["midpoint_axis"]),
            "aspect": aspect,
            "aspect_character": character,
            "orb": _get(event, "orb"),
            "applying": _get(event, "applying"),
            "natal_context": context,
            "natal_house": natal_house,
            "primary_topic": primary_topic,
            "focus_links": focus_links,
            "annual_area_links": area_links,
            "affected_areas": list(dict.fromkeys(affected_areas)),
            "canonical_interpretation": contact_text,
            "source": "calculated chart and event data",
            "event_type": (
                "contextual_eclipse" if contextual_eclipse else
                "contextual_lunation" if contextual_lunation else
                "eclipse_natal_contact" if is_eclipse else event_type
            ),
            "source_event_type": event_type,
            "stream": stream,
            "method_label": method_label or None,
            # Section 01 must distinguish a verified crossing from a sampled
            # observation or a chart snapshot. Keep the source provenance
            # alongside the canonical interpretation so later prose cannot
            # turn a sampled date into an asserted exact event.
            "timing_quality": timing_quality,
            "contact_timing": contact_timing or None,
            "exact_contact_verified": timing_quality == "verified_exact",
            "exact_hit_time_utc": _get(event, "exact_hit_time_utc") or details.get("exact_hit_time_utc"),
            "sample_time_utc": _get(event, "sample_time_utc") or details.get("sample_time_utc"),
            "timing_method": (
                _get(event, "resolved_timing_method") or _get(event, "timing_method")
                or details.get("resolved_timing_method") or details.get("timing_method")
            ),
            "date_basis": (
                _get(event, "resolved_date_basis") or _get(event, "date_basis")
                or details.get("resolved_date_basis") or details.get("date_basis")
            ),
            "window_start_date": _get(event, "window_start_date") or details.get("window_start_date"),
            "window_end_date": _get(event, "window_end_date") or details.get("window_end_date"),
            # A calendar eclipse can have event prominence without being a
            # transit-to-natal contact. Keep the two score meanings separate.
            "score_kind": (
                "calendar_event_prominence"
                if contextual_calendar else "personal_natal_contact_strength"
            ),
            "contact_score": None if contextual_calendar else contact_score,
            "calendar_event_prominence_score": contact_score if contextual_calendar else None,
            "calculated_window_days": calculated_event_window_days(event),
        }
        previous = layer.get(key)
        if previous is None or len(record["affected_areas"]) > len(previous["affected_areas"]):
            layer[key] = record
        # Some raw forecast events retain a UTC ``date`` alongside a localized
        # ``timestamp``. Section 04 dates are derived from the timestamp, while
        # the monthly event rows use the normalized date. Keep a lookup alias
        # for both representations without changing the calculated event.
        timestamp_date = _iso_date(_get(event, "timestamp"))
        if timestamp_date and timestamp_date != key[0]:
            timestamp_key = (timestamp_date, *key[1:])
            timestamp_previous = layer.get(timestamp_key)
            if timestamp_previous is None or len(record["affected_areas"]) > len(timestamp_previous["affected_areas"]):
                layer[timestamp_key] = record
    return layer


def unsupported_astrology_facts(text: Any, sources: Iterable[Any]) -> List[str]:
    """Return celestial facts in generated prose that are absent from its sources."""
    prose = str(text or "")
    if sources is None:
        source_items: List[Any] = []
    elif isinstance(sources, (str, dict)):
        source_items = [sources]
    else:
        source_items = list(sources)
    source_text = " ".join(str(value or "") for value in source_items)
    issues = []
    planet_pattern = re.compile(
        r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|"
        r"North Node|South Node|True Node|Mean Node|Ascendant|Midheaven|Descendant|"
        r"Imum Coeli|\bMC\b|\bASC\b|\bDSC\b|\bIC\b)\b",
        re.IGNORECASE,
    )
    for mention in planet_pattern.findall(prose):
        if not re.search(rf"(?<![A-Za-z]){re.escape(mention)}(?![A-Za-z])", source_text, re.IGNORECASE):
            issues.append(f"unsupported celestial point: {mention}")

    signs = (
        "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio",
        "Sagittarius", "Capricorn", "Aquarius", "Pisces",
    )
    for sign in signs:
        if re.search(rf"\b{sign}\b", prose, re.IGNORECASE) and not re.search(rf"\b{sign}\b", source_text, re.IGNORECASE):
            issues.append(f"unsupported sign: {sign}")

    aspect_families = {
        "conjunction": ("conjunction", "conjunct", "conjoins", "conjoined"),
        "opposition": ("opposition", "opposes", "opposed", "opposing"),
        "square": ("square", "squares", "squared", "squaring"),
        "trine": ("trine", "trines", "trined", "trining"),
        "sextile": ("sextile", "sextiles", "sextiled", "sextiling"),
        "quincunx": ("quincunx", "inconjunct", "inconjuncts"),
    }
    for family, forms in aspect_families.items():
        mentioned = any(re.search(rf"\b{form}\b", prose, re.IGNORECASE) for form in forms)
        sourced = any(re.search(rf"\b{form}\b", source_text, re.IGNORECASE) for form in forms)
        if mentioned and not sourced:
            issues.append(f"unsupported aspect: {family}")

    celestial_point = (
        r"(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|"
        r"North Node|South Node|True Node|Mean Node|Ascendant|Midheaven|Descendant|"
        r"Imum Coeli|MC|ASC|DSC|IC)"
    )

    def point_key(value: str) -> str:
        compact = re.sub(r"[^a-z]", "", str(value or "").casefold())
        return {
            "mc": "midheaven", "asc": "ascendant", "dsc": "descendant",
            "ic": "imumcoeli",
        }.get(compact, compact)
    relation_forms = {
        "conjunction": r"conjunction|conjuncts?|conjoins?|conjoined",
        "opposition": r"opposition|opposes?|opposed|opposing",
        "square": r"square|squares|squared|squaring",
        "trine": r"trine|trines|trined|trining",
        "sextile": r"sextile|sextiles|sextiled|sextiling",
        "quincunx": r"quincunx|inconjunct|inconjuncts|inconjuncted",
    }

    def named_contacts(value: str) -> set[tuple[str, str, str]]:
        contacts = set()
        for family, forms in relation_forms.items():
            pattern = re.compile(
                rf"\b({celestial_point})\b(?:['’]s)?\s+(?:{forms})\s+"
                rf"(?:(?:to|with)\s+)?(?:natal\s+|transit\s+)?({celestial_point})\b",
                re.IGNORECASE,
            )
            for match in pattern.finditer(value):
                first, second = point_key(match.group(1)), point_key(match.group(2))
                contacts.add((family, min(first, second), max(first, second)))
        return contacts

    def contact_mentions(value: str) -> List[Dict[str, Any]]:
        """Extract ordered contacts; order is moving body then natal target."""
        mentions: List[Dict[str, Any]] = []
        for family, forms in relation_forms.items():
            pattern = re.compile(
                rf"\b(?P<first>{celestial_point})\b(?:['’]s)?\s+"
                rf"(?:(?:is|forms?|makes?)\s+)?(?:{forms})\s+"
                rf"(?:(?:to|with)\s+)?(?:your\s+)?"
                rf"(?:(?P<second_role>natal|transit(?:ing)?)\s+)?"
                rf"(?P<second>{celestial_point})\b",
                re.IGNORECASE,
            )
            for match in pattern.finditer(value):
                prefix = value[max(0, match.start("first") - 24):match.start("first")]
                first_role_match = re.search(r"\b(natal|transit(?:ing)?)\s*$", prefix, re.IGNORECASE)
                first_role = str(first_role_match.group(1) or "").casefold() if first_role_match else ""
                second_role = str(match.group("second_role") or "").casefold()
                first, second = point_key(match.group("first")), point_key(match.group("second"))
                if first_role == "natal" and second_role not in {"transit", "transiting"}:
                    directed = None  # A natal-first phrase may describe a natal aspect.
                elif first_role in {"transit", "transiting"}:
                    directed = (first, second)
                elif second_role == "natal":
                    directed = (first, second)
                elif second_role in {"transit", "transiting"}:
                    directed = (second, first)
                else:
                    directed = (first, second)
                mentions.append({
                    "family": family,
                    "first": first,
                    "second": second,
                    "directed": directed,
                    "start": match.start(),
                    "end": match.end(),
                    "natal_marker": second_role == "natal",
                    "first_role": first_role,
                })
        return sorted(mentions, key=lambda item: (item["start"], item["end"]))

    source_contacts = named_contacts(source_text)
    prose_contacts = contact_mentions(prose)

    sign_expression = "|".join(signs)

    def planet_sign_pairs(value: str) -> set[tuple[str, str]]:
        pairs = set()
        direct = re.compile(
            rf"\b({celestial_point})\b\s+(?:is\s+)?(?:located\s+|placed\s+)?"
            rf"in\s+(?:the\s+sign\s+of\s+)?({sign_expression})\b",
            re.IGNORECASE,
        )
        for match in direct.finditer(value):
            pairs.add((point_key(match.group(1)), match.group(2).casefold()))
        reverse = re.compile(
            rf"\b({sign_expression})\s+(?:rising|Ascendant|Midheaven|MC|Descendant|DSC|IC)\b",
            re.IGNORECASE,
        )
        for match in reverse.finditer(value):
            angle_name = "ascendant" if match.group(0).casefold().endswith("rising") else match.group(0).split()[-1]
            pairs.add((point_key(angle_name), match.group(1).casefold()))
        return pairs

    source_sign_pairs = planet_sign_pairs(source_text)
    for point, sign in planet_sign_pairs(prose):
        if (point, sign) not in source_sign_pairs:
            issues.append(f"unsupported placement: {point} in {sign}")

    def house_numbers(value: str) -> set[int]:
        found = set()
        ordinal_values = {
            "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
            "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
            "eleventh": 11, "twelfth": 12,
        }
        for match in re.finditer(
            r"\bhouse\s+(\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)[ -]house\b|"
            r"\b(\d{1,2})\s+house\b|\b(first|second|third|fourth|fifth|sixth|seventh|"
            r"eighth|ninth|tenth|eleventh|twelfth)[ -]house\b",
            value,
            re.IGNORECASE,
        ):
            number = match.group(1) or match.group(2) or match.group(3)
            if number:
                found.add(int(number))
            elif match.group(4):
                found.add(ordinal_values[match.group(4).casefold()])
        return found

    allowed_houses = house_numbers(source_text)
    for house_number in house_numbers(prose):
        if house_number not in allowed_houses:
            issues.append(f"unsupported house: {house_number}")

    def planet_house_pairs(value: str) -> set[tuple[str, int]]:
        pairs = set()
        ordinal_values = {
            "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
            "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
            "eleventh": 11, "twelfth": 12,
        }
        pattern = re.compile(
            rf"\b({celestial_point})\b\s+(?:is\s+)?(?:located\s+|placed\s+)?in\s+"
            rf"(?:(?:{sign_expression})\b\s*[,()]?\s*(?:(?:is\s+)?in\s+)?)?(?:the\s+)?"
            rf"(?:house\s+(\d{{1,2}})|(\d{{1,2}})(?:st|nd|rd|th)[ -]house|"
            rf"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
            rf"eleventh|twelfth)[ -]house)\b",
            re.IGNORECASE,
        )
        for match in pattern.finditer(value):
            number = match.group(2) or match.group(3)
            if number is None and match.group(4):
                number = ordinal_values[match.group(4).casefold()]
            if number:
                pairs.add((point_key(match.group(1)), int(number)))
        return pairs

    source_house_pairs = planet_house_pairs(source_text)
    for point, house_number in planet_house_pairs(prose):
        if (point, house_number) not in source_house_pairs:
            issues.append(f"unsupported placement: {point} in house {house_number}")

    def planet_rulerships(value: str) -> set[tuple[str, int]]:
        pairs = set()
        house_ref = (
            r"(?:house\s+(?P<house_num>\d{1,2})|"
            r"(?P<ordinal_num>\d{1,2})(?:st|nd|rd|th)[ -]house|"
            r"(?P<ordinal_word>first|second|third|fourth|fifth|sixth|seventh|eighth|"
            r"ninth|tenth|eleventh|twelfth)[ -]house)"
        )
        number_by_word = {
            "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
            "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
            "eleventh": 11, "twelfth": 12,
        }

        def add_matches(pattern: re.Pattern) -> None:
            for match in pattern.finditer(value):
                point = point_key(match.group("point"))
                number = match.group("house_num") or match.group("ordinal_num")
                if number is None:
                    number = number_by_word.get(str(match.group("ordinal_word") or "").casefold())
                if number is not None:
                    pairs.add((point, int(number)))

        add_matches(re.compile(
            rf"\b(?P<point>{celestial_point})\b\s+(?:is\s+)?(?:the\s+)?ruler\s+of\s+(?:the\s+)?{house_ref}",
            re.IGNORECASE,
        ))
        add_matches(re.compile(
            rf"\b(?P<point>{celestial_point})\b\s+rules\s+(?:the\s+)?{house_ref}",
            re.IGNORECASE,
        ))
        add_matches(re.compile(
            rf"\bruler\s+of\s+(?:the\s+)?{house_ref}\s+(?:is\s+)?(?P<point>{celestial_point})\b",
            re.IGNORECASE,
        ))
        add_matches(re.compile(
            rf"(?:the\s+)?{house_ref}\s+(?:is\s+)?ruled\s+by\s+(?P<point>{celestial_point})\b",
            re.IGNORECASE,
        ))
        return pairs

    source_rulers = planet_rulerships(source_text)
    for point, house_number in planet_rulerships(prose):
        if (point, house_number) not in source_rulers:
            issues.append(f"unsupported rulership: {point} rules house {house_number}")

    month_numbers = {
        "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
        "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7,
        "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
        "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    }

    def date_facts(value: str) -> tuple[set[tuple[int, int, int]], set[tuple[int, int]], set[tuple[int, int]]]:
        exact_dates: set[tuple[int, int, int]] = set()
        month_days: set[tuple[int, int]] = set()
        month_years: set[tuple[int, int]] = set()
        for raw_date in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", value):
            try:
                parsed = date.fromisoformat(raw_date)
            except ValueError:
                continue
            exact_dates.add((parsed.year, parsed.month, parsed.day))
            month_days.add((parsed.month, parsed.day))
            month_years.add((parsed.year, parsed.month))
        for year_text, month_text in re.findall(
            r"\b(\d{4})-(0[1-9]|1[0-2])\b", value
        ):
            month_years.add((int(year_text), int(month_text)))
        month_pattern = re.compile(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        for match in month_pattern.finditer(value):
            month_name, day_text, year_text = match.groups()
            month = month_numbers[month_name.casefold()]
            day = int(day_text)
            month_days.add((month, day))
            if year_text:
                year = int(year_text)
                exact_dates.add((year, month, day))
                month_years.add((year, month))
        day_month_pattern = re.compile(
            r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
            r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        for match in day_month_pattern.finditer(value):
            day_text, month_name, year_text = match.groups()
            month = month_numbers[month_name.casefold()]
            day = int(day_text)
            month_days.add((month, day))
            if year_text:
                year = int(year_text)
                exact_dates.add((year, month, day))
                month_years.add((year, month))
        month_year_pattern = re.compile(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(\d{4})\b",
            re.IGNORECASE,
        )
        for match in month_year_pattern.finditer(value):
            month_years.add((int(match.group(2)), month_numbers[match.group(1).casefold()]))
        return exact_dates, month_days, month_years

    def date_mentions(value: str) -> List[Dict[str, Any]]:
        """Return date mentions with precision and text spans for contact binding."""
        mentions: List[Dict[str, Any]] = []
        occupied: List[tuple[int, int]] = []

        def add(start: int, end: int, year: Optional[int], month: int, day: Optional[int]) -> None:
            if any(start < right and end > left for left, right in occupied):
                return
            if day is not None:
                try:
                    date(int(year or 2000), month, day)
                except ValueError:
                    return
            mentions.append({"start": start, "end": end, "year": year, "month": month, "day": day})
            occupied.append((start, end))

        for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", value):
            try:
                parsed = date.fromisoformat(match.group(0))
            except ValueError:
                continue
            add(match.start(), match.end(), parsed.year, parsed.month, parsed.day)

        month_day = re.compile(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        for match in month_day.finditer(value):
            add(
                match.start(), match.end(), int(match.group(3)) if match.group(3) else None,
                month_numbers[match.group(1).casefold()], int(match.group(2)),
            )

        day_month = re.compile(
            r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
            r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        for match in day_month.finditer(value):
            add(
                match.start(), match.end(), int(match.group(3)) if match.group(3) else None,
                month_numbers[match.group(2).casefold()], int(match.group(1)),
            )

        month_year = re.compile(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(\d{4})\b",
            re.IGNORECASE,
        )
        for match in month_year.finditer(value):
            add(match.start(), match.end(), int(match.group(2)), month_numbers[match.group(1).casefold()], None)
        return sorted(mentions, key=lambda item: (item["start"], item["end"]))

    direct_source_contacts: set[tuple[str, str, str]] = set()
    date_contact_anchors: List[tuple[tuple[str, str, str], Dict[str, Any]]] = []

    def add_direct_contact(
        family: str, first: str, second: str, date_values: Iterable[Any] = (),
    ) -> None:
        contact = (family, first, second)
        direct_source_contacts.add(contact)
        for raw_date in date_values:
            for mention in date_mentions(str(raw_date or "")):
                date_contact_anchors.append((contact, mention))

    def visit_source(value: Any) -> None:
        """Collect role-aware transit/natal contacts without flattening their dates."""
        if isinstance(value, (list, tuple)):
            for item in value:
                visit_source(item)
            return
        if isinstance(value, dict):
            details = value.get("details") if isinstance(value.get("details"), dict) else {}
            moving = value.get("transit_body") or value.get("moving_body") or details.get("transit_body")
            target = (
                value.get("canonical_natal_body") or value.get("natal_body")
                or value.get("target_name") or details.get("canonical_natal_body")
                or details.get("natal_body")
            )
            if isinstance(target, dict):
                target = target.get("name") or target.get("label")
            aspect = _canonical_aspect_name(
                value.get("aspect") or value.get("calculated_aspect") or details.get("aspect")
            )
            dates = [
                value.get(key) or details.get(key)
                for key in (
                    "date", "timestamp", "exact_hit_time_utc", "start_date", "end_date",
                    "window_start_date", "window_end_date",
                )
                if value.get(key) or details.get(key)
            ]
            direct_record = bool(moving and target and aspect in relation_forms)
            if direct_record:
                add_direct_contact(aspect, point_key(str(moving)), point_key(str(target)), dates)

            # Some prompt/source rows carry the event identity in reader-facing
            # evidence fields instead of separate body fields.
            searchable = " ".join(
                str(value.get(key) or "")
                for key in ("title", "contact", "calculated_evidence", "canonical_interpretation", "evidence")
            )
            if searchable and not direct_record:
                for mention in contact_mentions(searchable):
                    if mention["natal_marker"] or dates:
                        directed = mention.get("directed")
                        if directed is None and dates and mention.get("first_role") != "natal":
                            directed = (mention["first"], mention["second"])
                        if directed is None:
                            continue
                        add_direct_contact(
                            mention["family"], directed[0], directed[1], dates,
                        )

            if value.get("p1") and value.get("p2") and aspect in relation_forms:
                first, second = point_key(str(value["p1"])), point_key(str(value["p2"]))
                source_contacts.add((aspect, min(first, second), max(first, second)))
            for item in value.values():
                if isinstance(item, (dict, list, tuple)):
                    visit_source(item)
            return
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith(("{", "[")):
                try:
                    parsed = json.loads(stripped)
                except (TypeError, ValueError, json.JSONDecodeError):
                    parsed = None
                if isinstance(parsed, (dict, list)):
                    visit_source(parsed)
                    return
            for sentence in re.split(r"(?<=[.!?;])\s+|\n+", value):
                dates = date_mentions(sentence)
                for mention in contact_mentions(sentence):
                    directed = mention.get("directed")
                    if directed is None and dates and mention.get("first_role") != "natal":
                        directed = (mention["first"], mention["second"])
                    if dates and directed is not None:
                        add_direct_contact(
                            mention["family"], directed[0], directed[1],
                            [sentence[date_item["start"]:date_item["end"]] for date_item in dates],
                        )
                    elif mention["natal_marker"] and directed is not None:
                        add_direct_contact(mention["family"], directed[0], directed[1])

    if prose_contacts:
        for source_item in source_items:
            visit_source(source_item)

    source_contacts.update(
        (family, min(first, second), max(first, second))
        for family, first, second in direct_source_contacts
    )
    for family, first, second in named_contacts(prose):
        if (family, first, second) not in source_contacts:
            issues.append(f"unsupported contact: {first} {family} {second}")

    direct_contact_families = {
        (family, min(first, second), max(first, second))
        for family, first, second in direct_source_contacts
    }

    def same_date_precision(prose_date: Dict[str, Any], source_date: Dict[str, Any]) -> bool:
        if prose_date["month"] != source_date["month"]:
            return False
        if prose_date["year"] is not None and source_date["year"] is not None:
            if prose_date["year"] != source_date["year"]:
                return False
        if prose_date["day"] is not None:
            return source_date["day"] is not None and prose_date["day"] == source_date["day"]
        # A month-only statement is valid when that contact occurred at any
        # point in the stated month; a day-specific claim still needs the exact
        # calculated day above.
        return prose_date["day"] is None

    def validate_contact_date(contact: tuple[str, str, str], date_mention: Dict[str, Any]) -> None:
        if not any(
            source_contact == contact and same_date_precision(date_mention, source_date)
            for source_contact, source_date in date_contact_anchors
        ):
            label = (
                f"{date_mention['year']:04d}-" if date_mention["year"] is not None else ""
            ) + f"{date_mention['month']:02d}"
            if date_mention["day"] is not None:
                label += f"-{date_mention['day']:02d}"
            issues.append(
                f"date/contact mismatch: {label} does not support "
                f"{contact[1]} {contact[0]} {contact[2]}"
            )

    for mention in prose_contacts:
        directed = mention.get("directed")
        if directed is None:
            continue
        unordered = (
            mention["family"], min(directed[0], directed[1]),
            max(directed[0], directed[1]),
        )
        if unordered in direct_contact_families and (
            mention["family"], directed[0], directed[1]
        ) not in direct_source_contacts:
            issues.append(
                "contact direction mismatch: "
                f"{directed[0]} {mention['family']} {directed[1]}"
            )

    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", prose):
        dates = date_mentions(sentence)
        if not dates:
            continue
        contacts = contact_mentions(sentence)
        for mention in contacts:
            directed = mention.get("directed")
            if directed is None:
                continue
            contact = (mention["family"], directed[0], directed[1])
            unordered = (contact[0], min(contact[1], contact[2]), max(contact[1], contact[2]))
            if unordered not in direct_contact_families:
                continue
            if contact not in direct_source_contacts:
                continue  # Direction mismatch is reported above.
            date_mention = min(
                dates,
                key=lambda item: (
                    abs(item["start"] - mention["end"]),
                    0 if item["end"] <= mention["start"] else 1,
                ),
            )
            validate_contact_date(contact, date_mention)

    # Also bind a contact to the nearest date in its paragraph when a date and
    # contact fall in adjacent sentences. A short distance limit avoids using a
    # paragraph-wide date for an unrelated later sentence.
    for paragraph in re.split(r"\n\s*\n", prose):
        paragraph_dates = date_mentions(paragraph)
        paragraph_contacts = []
        for mention in contact_mentions(paragraph):
            directed = mention.get("directed")
            if directed is None:
                continue
            contact = (mention["family"], directed[0], directed[1])
            unordered = (contact[0], min(contact[1], contact[2]), max(contact[1], contact[2]))
            if unordered in direct_contact_families and contact in direct_source_contacts:
                paragraph_contacts.append((mention, contact))
        for mention, contact in paragraph_contacts:
            nearest_date = min(
                paragraph_dates,
                key=lambda item: (
                    abs(item["start"] - mention["end"]),
                    0 if item["end"] <= mention["start"] else 1,
                ),
                default=None,
            )
            if nearest_date and abs(nearest_date["start"] - mention["end"]) <= 180:
                # Sentence-level validation may already have added the same
                # issue; duplicates are removed before returning.
                validate_contact_date(contact, nearest_date)

    source_exact_dates, source_month_days, source_month_years = date_facts(source_text)
    prose_exact_dates, prose_month_days, prose_month_years = date_facts(prose)
    source_years = {int(year) for year in re.findall(r"\b(?:19|20)\d{2}\b", source_text)}
    prose_years = {int(year) for year in re.findall(r"\b(?:19|20)\d{2}\b", prose)}
    for value in prose_exact_dates - source_exact_dates:
        issues.append(f"unsupported date: {value[0]:04d}-{value[1]:02d}-{value[2]:02d}")
    for value in prose_month_days:
        # A full explicitly-yeared date is checked above. A month/day without a
        # year is allowed only if that same day and month was calculated.
        if value not in source_month_days:
            issues.append(f"unsupported date: {value[0]:02d}-{value[1]:02d}")
    for value in prose_month_years - source_month_years:
        issues.append(f"unsupported month: {value[0]:04d}-{value[1]:02d}")
    for year in prose_years - source_years:
        issues.append(f"unsupported year: {year}")

    return list(dict.fromkeys(issues))


def contains_internal_id(text: Any) -> bool:
    return bool(_INTERNAL_ID_RE.search(str(text or "")))


def strip_internal_ids(text: Any) -> str:
    """Remove any reader-facing sentence that leaked a prompt-only ID.

    Dropping the sentence is safer than deleting an ID token and leaving broken
    grammar such as ``Use, and as evidence`` in a customer report.
    """
    raw = str(text or "").strip()
    if not _INTERNAL_ID_RE.search(raw):
        return re.sub(r"\s{2,}", " ", raw)
    retained = []
    for line in raw.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line.strip()):
            sentence = sentence.strip()
            if sentence and not _INTERNAL_ID_RE.search(sentence):
                retained.append(sentence)
    cleaned = " ".join(retained)
    cleaned = re.sub(r"\s+([,;:.!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,;:])\s*([.!?])", r"\2", cleaned)
    return cleaned.strip()


def strip_internal_ids_recursive(value: Any) -> Any:
    """Apply the customer-facing ID safeguard to report payloads recursively."""
    if isinstance(value, str):
        return strip_internal_ids(value)
    if isinstance(value, list):
        return [strip_internal_ids_recursive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(strip_internal_ids_recursive(item) for item in value)
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if contains_internal_id(key):
                continue
            cleaned[strip_internal_ids(str(key))] = strip_internal_ids_recursive(item)
        return cleaned
    return value


def strip_internal_event_metadata_recursive(value: Any) -> Any:
    """Remove private canonical join metadata before exposing report payloads."""
    private_keys = {
        "canonical_event_id", "canonical_event_key", "source_event_ids",
        "event_id", "event_ids",
    }
    if isinstance(value, list):
        return [strip_internal_event_metadata_recursive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(strip_internal_event_metadata_recursive(item) for item in value)
    if isinstance(value, dict):
        return {
            key: strip_internal_event_metadata_recursive(item)
            for key, item in value.items()
            if str(key).casefold() not in private_keys
        }
    return value


__all__ = [
    "MONTHLY_HOUSE_TOPICS",
    "TOPIC_LABELS",
    "build_yearly_interpretation_layer",
    "build_canonical_event_registry",
    "canonical_event_key",
    "canonical_event_id",
    "contains_internal_id",
    "contains_internal_generator_language",
    "strip_internal_ids",
    "strip_internal_ids_recursive",
    "strip_internal_event_metadata_recursive",
    "strip_internal_generator_language",
    "unsupported_astrology_facts",
    "select_monthly_event_cards",
]
