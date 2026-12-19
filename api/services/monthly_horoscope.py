"""Evidence-led interpretation model for personalized monthly horoscopes.

The calculated forecast remains the source of dates and planetary facts. This
module groups the daily observations into reader-facing windows and builds one
shared interpretation profile used by every report section.
"""

from __future__ import annotations

import calendar
import copy
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import ephem
from .dashas_vimshottari import compute_vimshottari
from .forecast_builders import monthly_payload
from .houses import house_of as _house_of
from .orchestrators.natal_full import _compute_core

logger = logging.getLogger(__name__)

_SIGNS = (
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra",
    "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
)
_HOUSE_THEMES = {
    1: "identity, approach and self-direction",
    2: "income, possessions and personal values",
    3: "communication, learning and local connections",
    4: "home, family and foundations",
    5: "creativity, enjoyment and self-expression",
    6: "daily work, routines and service",
    7: "partnerships, clients and agreements",
    8: "shared resources, commitments and significant changes",
    9: "learning, travel and wider perspectives",
    10: "career, responsibility and public role",
    11: "friends, networks and long-term aims",
    12: "rest, reflection and work behind the scenes",
}
_AREA_HOUSES = {
    "career": {2, 6, 10, 11},
    "finance": {2, 8, 11},
    "relationships": {5, 7, 8},
    "family": {4, 2},
    "health and routines": {1, 6, 12},
    "personal growth": {3, 5, 9, 12},
}
_AREA_PRIMARY_HOUSE = {
    "career": 10, "finance": 2, "relationships": 7,
    "family": 4, "health and routines": 6, "personal growth": 9,
}
_VEDIC_AREA_HOUSES = {
    "career": (10, 6, 2, 11),
    "finance": (2, 11, 8),
    "relationships": (7, 5, 8),
    "family": (4, 2),
    "health and routines": (6, 1, 8, 12),
    "personal growth": (9, 5, 3, 12),
}
_VEDIC_SIGN_LORDS = {
    "Aries": "Mars", "Taurus": "Venus", "Gemini": "Mercury", "Cancer": "Moon",
    "Leo": "Sun", "Virgo": "Mercury", "Libra": "Venus", "Scorpio": "Mars",
    "Sagittarius": "Jupiter", "Capricorn": "Saturn", "Aquarius": "Saturn", "Pisces": "Jupiter",
}
_VEDIC_CLASSICAL_GRAHAS = {
    "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
    "rah u", "rahu", "ketu", "truenode", "meannode", "northnode", "southnode",
}
_AREA_HOUSE_BRIDGES = {
    "career": {
        2: "income and work values", 6: "daily work and responsibilities",
        10: "public responsibilities", 11: "professional networks and longer-term aims",
    },
    "finance": {
        2: "income and personal resources", 8: "shared resources and obligations",
        11: "gains, networks and future aims",
    },
    "relationships": {
        5: "personal expression and affection", 7: "partnerships and agreements",
        8: "trust and shared responsibilities",
    },
    "family": {2: "household resources", 4: "home and family foundations"},
    "health and routines": {
        1: "personal needs", 6: "daily routines and service",
        8: "longer-term changes that call for careful pacing",
        12: "rest and work behind the scenes",
    },
    "personal growth": {
        3: "communication and learning", 5: "creative development",
        9: "wider learning and perspective", 12: "reflection and focused work",
    },
}
_AREA_OPENING_ACTIONS = {
    "career": "improve one work process or coordinate a shared goal",
    "finance": "review a confirmed income option or update a budget",
    "relationships": "begin a conversation about shared expectations",
    "family": "coordinate one shared responsibility",
    "health and routines": "reinforce a routine that is sustainable",
    "personal growth": "turn one idea into a manageable learning step",
}
_AREA_REVIEW_ACTIONS = {
    "career": "compare new duties with your time, authority and available support",
    "finance": "check costs, obligations and written terms before deciding",
    "relationships": "clarify expectations before assuming agreement",
    "family": "agree how responsibilities will be divided",
    "health and routines": "review strain and whether your routine is sustainable",
    "personal growth": "check the time and evidence behind a new plan",
}
_AREA_INDIRECT_BRIDGES = {
    "career": "work priorities and coordination",
    "finance": "income choices and shared obligations",
    "relationships": "communication and expectations",
    "family": "household needs and shared responsibilities",
    "health and routines": "daily capacity and routines",
    "personal growth": "learning and wider perspective",
}
_AREA_CONTACT_MEANINGS = {
    "Sun": "purpose and visibility", "Moon": "emotional needs",
    "Mercury": "communication and learning", "Venus": "values and cooperation",
    "Mars": "initiative and effort", "Jupiter": "growth and perspective",
    "Saturn": "responsibility and limits", "Uranus": "change and independence",
    "Neptune": "ideals and uncertainty", "Pluto": "deep change and control",
    "Chiron": "sensitive experiences", "North Node": "longer-term direction",
    "South Node": "past patterns", "Midheaven": "public and professional direction",
    "MC": "public and professional direction", "Ascendant": "personal approach",
    "ASC": "personal approach",
}
_PLANET_AREAS = {
    "Sun": {"career", "personal growth"},
    "Moon": {"relationships", "family", "health and routines"},
    "Mercury": {"career", "personal growth"},
    "Venus": {"relationships", "family", "finance"},
    "Mars": {"career", "health and routines"},
    "Jupiter": {"career", "finance", "personal growth"},
    "Saturn": {"career", "finance", "health and routines"},
    "Midheaven": {"career"},
    "MC": {"career"},
    "Ascendant": {"personal growth"},
    "ASC": {"personal growth"},
}
_NATAL_ASPECTS = {"conjunction", "opposition", "square", "trine", "sextile", "quincunx"}
_TIME_DEPENDENT_POINTS = {
    "moon", "ascendant", "asc", "midheaven", "mc", "descendant", "desc", "ic",
    "vertex", "house1", "house2", "house3", "house4", "house5", "house6",
    "house7", "house8", "house9", "house10", "house11", "house12",
}
_TIME_INDEPENDENT_NATAL_TARGETS = [
    "Sun", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
    "Uranus", "Neptune", "Pluto", "TrueNode", "Chiron",
]
_PLANET_IMPORTANCE = {
    "Sun": 1.0, "Moon": 1.0, "Mercury": 0.85, "Venus": 0.85,
    "Mars": 0.9, "Jupiter": 0.95, "Saturn": 0.95,
}
_PLANET_MEANINGS = {
    "Sun": "purpose and self-expression",
    "Moon": "emotional needs and everyday responses",
    "Mercury": "thinking, communication and learning",
    "Venus": "cooperation, values and connection",
    "Mars": "initiative, effort and how you handle pressure",
    "Jupiter": "growth, perspective and confidence",
    "Saturn": "responsibility, limits and sustained effort",
    "Uranus": "change, independence and experimentation",
    "Neptune": "imagination, ideals and the need for clarity",
    "Pluto": "deep change, control and renewal",
    "Chiron": "learning from sensitive experiences",
    "TrueNode": "development and long-term direction",
    "MeanNode": "development and long-term direction",
    "North Node": "development and long-term direction",
    "South Node": "past patterns and release",
    "Midheaven": "career direction and public contribution",
    "MC": "career direction and public contribution",
    "Ascendant": "personal approach and self-direction",
    "ASC": "personal approach and self-direction",
}


def _local_month_bounds(options: dict[str, Any]) -> tuple[date, date]:
    year, month = int(options["year"]), int(options["month"])
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _normalize_month_chart(chart_input: dict[str, Any]) -> dict[str, Any]:
    """Resolve monthly chart settings locally without importing yearly code."""
    chart = copy.deepcopy(chart_input or {})
    options = dict(chart.get("options") or {})
    system = str(chart.get("system") or "western").strip().lower()
    chart["system"] = system
    for key in ("zodiac", "house_system"):
        direct = chart.get(key)
        nested = options.get(key)
        direct_value = re.sub(r"[\s-]+", "_", str(direct).strip().casefold()) if direct else ""
        nested_value = re.sub(r"[\s-]+", "_", str(nested).strip().casefold()) if nested else ""
        if direct_value and nested_value and direct_value != nested_value:
            raise ValueError(
                f"Conflicting chart setting for {key}: top-level and chart_input.options values differ."
            )
        selected = direct_value or nested_value
        if key == "zodiac" and not selected:
            selected = "sidereal" if system == "vedic" else "tropical"
        if key == "house_system" and not selected:
            selected = "whole_sign"
        chart[key] = selected
        options[key] = selected
    chart["options"] = options
    return chart


def _birth_time_note(chart: dict[str, Any], *, time_known: bool) -> str:
    if not time_known:
        return (
            "Birth time was not supplied; angles, houses, the natal Moon sign and Nakshatra, "
            "Moon-based Gochar and Vimshottari periods are omitted."
        )
    precision = str(chart.get("birth_time_precision") or "").casefold()
    if precision == "approximate" or chart.get("birth_time_uncertainty_minutes"):
        return "The supplied birth time is approximate; house, angle and period-based details may shift if the time is revised."
    if precision == "unknown":
        return "A birth time was supplied, but its accuracy is unknown; house, angle and period-based details use the entered time and may shift."
    if not precision:
        return "A birth time was supplied, but its accuracy was not specified; time-sensitive details use the entered time."
    return ""


def _display_sign(longitude: float) -> str:
    return _SIGNS[int(float(longitude) // 30) % 12]


def _degree_text(longitude: float) -> str:
    within = float(longitude) % 30.0
    degrees = int(within)
    minutes = int(round((within - degrees) * 60))
    if minutes == 60:
        degrees = (degrees + 1) % 30
        minutes = 0
    return f"{degrees:02d}° {minutes:02d}′"


def _exact_local_hit_date(event: dict[str, Any], tz_name: str) -> date | None:
    """Return the exact contact's local calendar date when an exact time exists."""
    exact = event.get("exact_hit_time_utc")
    if not exact:
        return None
    try:
        moment = datetime.fromisoformat(str(exact).replace("Z", "+00:00"))
        return moment.astimezone(ZoneInfo(tz_name)).date()
    except (ValueError, TypeError, KeyError):
        return None


def _event_window_label(group: dict[str, Any], tz_name: str) -> str:
    """Describe sampled dates separately from any interpolated exact contact date."""
    del tz_name  # Sample dates are already stored in the chart's local calendar.
    start, end = group["start_date"], group["end_date"]
    if start == end:
        return f"Observed {date.fromisoformat(start).strftime('%d %b %Y')}"
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first.year == last.year and first.month == last.month:
        return f"Observed {first.strftime('%d')}-{last.strftime('%d %b %Y')}"
    if first.year == last.year:
        return f"Observed {first.strftime('%d %b')}-{last.strftime('%d %b %Y')}"
    return f"Observed {first.strftime('%d %b %Y')}-{last.strftime('%d %b %Y')}"


def _group_calculated_events(
    events: list[dict[str, Any]], *, step_days: int, tz_name: str
) -> list[dict[str, Any]]:
    by_contact: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for event in events:
        # The transit engine also emits eclipses, lunar phases and other sky
        # markers. They are not transit-to-natal aspects and must not enter the
        # personalized contact ranking or acquire a fictitious natal target.
        if event.get("event_type") or str(event.get("aspect") or "").casefold() not in _NATAL_ASPECTS:
            continue
        natal_target = str(event.get("natal_body") or "").strip()
        if not natal_target or natal_target in {"-", "—"}:
            continue
        key = (
            str(event.get("transit_body") or ""),
            str(event.get("aspect") or ""),
            natal_target,
        )
        by_contact.setdefault(key, []).append(event)

    groups: list[dict[str, Any]] = []
    max_gap = max(1, int(step_days or 1))
    for (transit, aspect, natal), observations in by_contact.items():
        observations.sort(key=lambda item: str(item.get("date") or ""))
        runs: list[list[dict[str, Any]]] = []
        for observation in observations:
            try:
                observed = date.fromisoformat(str(observation.get("date"))[:10])
            except ValueError:
                continue
            if not runs:
                runs.append([observation])
                continue
            previous = date.fromisoformat(str(runs[-1][-1].get("date"))[:10])
            if (observed - previous).days <= max_gap:
                runs[-1].append(observation)
            else:
                runs.append([observation])
        for run in runs:
            strongest = max(
                run,
                key=lambda item: (
                    _event_strength(item),
                    -float(item.get("orb") or 99),
                ),
            )
            group = {
                "transit_body": transit,
                "aspect": aspect,
                "natal_body": natal,
                "start_date": str(run[0].get("date"))[:10],
                "end_date": str(run[-1].get("date"))[:10],
                "_peak_date": str(strongest.get("date") or "")[:10],
                "sample_count": len(run),
                "score": float(strongest.get("score") or 0),
                "_strength": _event_strength(strongest),
                "orb": strongest.get("orb"),
                "transit_sign": strongest.get("transit_sign"),
                "natal_sign": strongest.get("natal_sign"),
                "exact_hit_time_utc": strongest.get("exact_hit_time_utc"),
                "motion": strongest.get("transit_motion"),
                "phase": strongest.get("phase"),
                "zodiac": strongest.get("zodiac"),
            }
            group["date_label"] = _event_window_label(group, tz_name)
            groups.append(group)
    groups.sort(
        key=lambda item: (
            -item["_strength"],
            -_PLANET_IMPORTANCE.get(item["transit_body"], 0.5),
            item["start_date"],
            item["natal_body"],
        )
    )
    for index, group in enumerate(groups, start=1):
        # Private join key. It is removed from the public report model.
        group["_key"] = f"M{index:03d}"
    return groups


def _event_strength(event: dict[str, Any]) -> float:
    """Return aspect magnitude without treating supportive negative scores as weak."""
    raw = event.get("_strength")
    if raw is None:
        raw = event.get("base_score")
    if raw is None:
        raw = event.get("score")
    try:
        return abs(float(raw or 0.0))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _contextual_eclipse_cards(
    events: list[dict[str, Any]], tz_name: str, start_day: date, end_day: date
) -> list[dict[str, Any]]:
    """Keep eclipses visible as calendar context without scoring them as natal contacts."""
    cards: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for event in events:
        if str(event.get("event_type") or "").casefold() != "eclipse":
            continue
        info = event.get("eclipse_info") if isinstance(event.get("eclipse_info"), dict) else {}
        exact = event.get("exact_hit_time_utc") or info.get("peak_datetime_utc")
        try:
            if exact:
                moment = datetime.fromisoformat(str(exact).replace("Z", "+00:00"))
                local_day = moment.astimezone(ZoneInfo(tz_name)).date()
            else:
                local_day = date.fromisoformat(str(event.get("date"))[:10])
        except (ValueError, TypeError):
            continue
        if not start_day <= local_day <= end_day:
            continue
        category = str(event.get("eclipse_category") or info.get("eclipse_category") or "").casefold()
        eclipse_type = str(event.get("eclipse_type") or info.get("eclipse_type") or "").casefold()
        key = (category, eclipse_type, local_day.isoformat())
        if key in seen:
            continue
        seen.add(key)
        label = " ".join(part.title() for part in (eclipse_type, category, "eclipse") if part)
        if not label:
            label = "Eclipse"
        cards.append({
            "date": local_day.strftime("%d %b %Y"),
            "contact": f"{label} (calendar context)",
            "interpretation": (
                "This is listed as a calendar marker. The report does not treat the eclipse itself as a "
                "transit-to-natal contact or infer a personal effect from the event alone."
            ),
            "contextual": True,
        })
    cards.sort(key=lambda item: datetime.strptime(item["date"], "%d %b %Y").date())
    return cards[:2]


def _house_for_body(natal: dict[str, Any], body: str) -> int | None:
    value = (natal.get("body_by_name") or {}).get(body, {}).get("house")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _event_context(group: dict[str, Any], natal: dict[str, Any]) -> dict[str, Any]:
    target = str(group.get("natal_body") or "")
    house = _house_for_body(natal, target)
    angle = _angle_context(natal, target)
    return {
        **group,
        "natal_house": house,
        "natal_house_theme": _HOUSE_THEMES.get(house, "") if house else "",
        "natal_target_type": "angle" if angle else "planet",
        "natal_sign": angle.get("sign") if angle else group.get("natal_sign"),
        "contact_label": (
            f"{group['transit_body']} {group['aspect']} natal {group['natal_body']}"
        ),
    }


def _angle_context(natal: dict[str, Any], target: str) -> dict[str, Any] | None:
    normalized = str(target or "").replace(" ", "").casefold()
    key = {
        "ascendant": "ascendant", "asc": "ascendant",
        "midheaven": "mc", "mc": "mc",
        "descendant": "descendant", "desc": "descendant", "ic": "ic",
    }.get(normalized)
    if not key:
        return None
    value = (natal.get("angles") or {}).get(key)
    if value is None:
        return None
    try:
        longitude = float(value)
    except (TypeError, ValueError):
        return None
    return {
        "name": "Midheaven" if key == "mc" else key.title(),
        "longitude": longitude,
        "sign": _display_sign(longitude),
    }


def _natural_contact_label(group: dict[str, Any]) -> str:
    transit = str(group.get("transit_body") or "The transit")
    target = str(group.get("natal_body") or "natal placement")
    if group.get("sign_based"):
        ordinal = int(group.get("aspect_number") or 7)
        ordinal_text = {
            1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
            6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
        }.get(ordinal, f"{ordinal}{_ordinal(ordinal)}")
        return f"{transit}'s {ordinal_text}-sign aspect to the sign containing your natal {target}"
    aspect = str(group.get("aspect") or "contact").lower()
    if aspect == "conjunction":
        return f"{transit}'s conjunction with your natal {target}"
    return f"{transit}'s {aspect} to your natal {target}"


def _relationship_area_for_event(event: dict[str, Any]) -> list[str]:
    house = event.get("natal_house")
    target = event.get("natal_body")
    areas: list[str] = []
    for area, houses in _AREA_HOUSES.items():
        if house in houses:
            areas.append(area)
    for area in _PLANET_AREAS.get(str(target), set()):
        if area not in areas:
            areas.append(area)
    return areas


def _natural_fallback(group: dict[str, Any], area: str | None = None) -> str:
    transit = group["transit_body"]
    aspect = group["aspect"]
    natal_body = group["natal_body"]
    house = group.get("natal_house")
    house_theme = group.get("natal_house_theme")
    transit_meaning = _PLANET_MEANINGS.get(transit, "a changing focus")
    natal_meaning = _PLANET_MEANINGS.get(natal_body, "a personal theme")
    if group.get("sign_based"):
        ordinal = group.get("aspect_number") or 7
        ordinal_text = {
            1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
            6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
        }.get(int(ordinal), f"{ordinal}{_ordinal(int(ordinal))}")
        lead = (
            f"In the Vedic reading, {transit}'s {ordinal_text}-sign aspect reaches the sign containing "
            f"your natal {natal_body}. Symbolically, it connects themes of {transit_meaning} and {natal_meaning}."
        )
    else:
        aspect_label = str(aspect).lower()
        if aspect in {"trine", "sextile"}:
            lead = (
                f"The transiting {transit} forms a {aspect_label} to your natal {natal_body}. "
                f"Symbolically, this may help you combine themes of {transit_meaning} with {natal_meaning}."
            )
        elif aspect in {"square", "opposition", "quincunx"}:
            lead = (
                f"The transiting {transit} forms a {aspect_label} to your natal {natal_body}. "
                f"This may bring themes of {transit_meaning} and {natal_meaning} into tension, calling for adjustment."
            )
        else:
            lead = (
                f"The transiting {transit} meets your natal {natal_body}, bringing "
                f"themes of {transit_meaning} and {natal_meaning} into focus together."
            )
    if group.get("natal_target_type") == "angle":
        target = str(group.get("natal_body") or "chart angle")
        bridge = f" This contact directly engages your natal {target}, a chart angle linked to public direction or personal approach."
    elif house and house_theme:
        bridge = f" Your natal {natal_body} is in house {house}, associated with {house_theme}."
    else:
        bridge = " Birth-time-dependent house context is not used here."
    if area:
        area_houses = _AREA_HOUSES.get(area, set())
        if house and house in area_houses:
            bridge += f" This gives the contact a direct house connection to {area}."
        elif house and house_theme:
            bridge += f" Any connection to {area} is indirect, through {house_theme}, rather than a direct activation of its usual houses."
        elif not house and group.get("natal_target_type") != "angle":
            bridge += f" Its connection to {area} is a broad planetary association, not a house-based finding."
        bridge += " Use it to choose one practical question to review, not to assume an event."
    else:
        bridge += " Use it to choose one practical question to review, not to assume an event."
    return lead + bridge


def _aspect_style(aspect: str) -> str:
    if aspect in {"trine", "sextile"}:
        return "cooperative"
    if aspect in {"square", "opposition", "quincunx"}:
        return "adjustment"
    return "concentrated"


def _western_groups(events: list[dict[str, Any]], natal: dict[str, Any], options: dict[str, Any], tz_name: str) -> list[dict[str, Any]]:
    grouped = _group_calculated_events(
        events, step_days=int(options.get("step_days") or 1), tz_name=tz_name
    )
    return [_event_context(group, natal) for group in grouped]


def _sign_index(longitude: float) -> int:
    return int(float(longitude) // 30.0) % 12


def _house_count_from_sign(start_sign: int, current_sign: int) -> int:
    return (current_sign - start_sign) % 12 + 1


def _vedic_graha_aspect_distance(transit_body: str, target_sign_distance: int) -> bool:
    distances = {7}
    if transit_body == "Mars":
        distances.update({4, 8})
    elif transit_body == "Jupiter":
        distances.update({5, 9})
    elif transit_body == "Saturn":
        distances.update({3, 10})
    return target_sign_distance in distances


def _vedic_month_context(
    chart: dict[str, Any],
    natal: dict[str, Any],
    start_day: date,
    end_day: date,
) -> dict[str, Any]:
    """Calculate sign-based Gochar and Parashari graha-drishti windows.

    These are sign-level relationships, not degree-exact aspects. Unknown birth
    times suppress Lagna houses, Moon-based transit houses and Vimshottari.
    """
    chart_options = chart.get("options") or {}
    ayanamsha = str(chart_options.get("ayanamsha") or chart_options.get("ayanamsa") or "lahiri")
    tz_name = str((chart.get("place") or {}).get("tz") or "UTC")
    known_time = chart.get("time_known", True) is not False
    body_by_name = natal.get("body_by_name") or {}
    lagna_sign = natal.get("lagna_sign_index") if known_time else None
    moon = body_by_name.get("Moon") or {}
    moon_sign = moon.get("sign_index") if known_time and moon.get("sign_index") is not None else None

    transit_rows: list[dict[str, Any]] = []
    drishti_days: dict[tuple[str, str, int], list[str]] = {}
    major_bodies = ["Jupiter", "Saturn", "Mars", "Rahu", "Ketu"]
    current_signs: dict[str, int] = {}
    ingress_events: list[dict[str, Any]] = []
    classical_targets = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn"}
    day = start_day
    while day <= end_day:
        jd = ephem.to_jd_utc(day.isoformat(), "12:00:00", tz_name)
        positions = ephem.positions_ecliptic(
            jd, sidereal=True, ayanamsha=ayanamsha,
            lunar_node=str(chart_options.get("lunar_node") or "true"),
        )
        node = positions.get("TrueNode") or positions.get("MeanNode")
        sign_by_body: dict[str, int] = {
            name: _sign_index(positions[name]["lon"])
            for name in major_bodies[:3]
            if name in positions
        }
        if node:
            sign_by_body["Rahu"] = _sign_index(node["lon"])
            sign_by_body["Ketu"] = (sign_by_body["Rahu"] + 6) % 12
        for body in major_bodies:
            sign = sign_by_body.get(body)
            if sign is None:
                continue
            previous = current_signs.get(body)
            if previous is not None and previous != sign:
                ingress_events.append({
                    "date": day.isoformat(), "planet": body,
                    "from_sign": _SIGNS[previous], "to_sign": _SIGNS[sign],
                    "from_house_lagna": _house_count_from_sign(lagna_sign, previous) if lagna_sign is not None else None,
                    "to_house_lagna": _house_count_from_sign(lagna_sign, sign) if lagna_sign is not None else None,
                    "from_house_moon": _house_count_from_sign(moon_sign, previous) if moon_sign is not None else None,
                    "to_house_moon": _house_count_from_sign(moon_sign, sign) if moon_sign is not None else None,
                    "house_from_lagna": _house_count_from_sign(lagna_sign, sign) if lagna_sign is not None else None,
                    "house_from_moon": _house_count_from_sign(moon_sign, sign) if moon_sign is not None else None,
                })
            current_signs[body] = sign
        if day == start_day or day.day in {8, 15, 22, 29} or day == end_day:
            transit_rows.append({
                "date": day.isoformat(),
                "signs": {body: _SIGNS[sign_by_body[body]] for body in major_bodies if body in sign_by_body},
                "houses_from_lagna": {
                    body: _house_count_from_sign(lagna_sign, sign)
                    for body, sign in sign_by_body.items()
                } if lagna_sign is not None else {},
                "houses_from_moon": {
                    body: _house_count_from_sign(moon_sign, sign)
                    for body, sign in sign_by_body.items()
                } if moon_sign is not None else {},
            })

        # Classical Parashari aspects are sign-to-sign; only the seven grahas
        # are included here. Nodes are treated through Gochar, not optional
        # node-aspect conventions.
        for transit_body in ("Jupiter", "Saturn", "Mars"):
            transit_sign = sign_by_body.get(transit_body)
            if transit_sign is None:
                continue
            for target, natal_item in body_by_name.items():
                # Classical Parashari graha drishti targets the seven visible
                # grahas. Nodes are handled as Gochar references, while outer
                # planets and Chiron remain supplemental modern points.
                target_name = re.sub(r"[^a-z]", "", str(target).casefold())
                if target_name not in classical_targets:
                    continue
                if not known_time and target == "Moon":
                    continue
                natal_sign = natal_item.get("sign_index")
                if natal_sign is None:
                    continue
                distance = (int(natal_sign) - transit_sign) % 12 + 1
                if _vedic_graha_aspect_distance(transit_body, distance):
                    drishti_days.setdefault((transit_body, target, distance), []).append(day.isoformat())
        day += timedelta(days=1)

    graha_contacts: list[dict[str, Any]] = []
    for (transit_body, natal_body, distance), dates in drishti_days.items():
        target_house = _house_for_body(natal, natal_body) if known_time else None
        graha_contacts.append({
            "transit_body": transit_body,
            "natal_body": natal_body,
            "aspect_number": distance,
            "start_date": min(dates),
            "end_date": max(dates),
            "natal_house": target_house,
            "natal_house_theme": _HOUSE_THEMES.get(target_house, "") if target_house else "",
            "score": _PLANET_IMPORTANCE.get(transit_body, 0.5) + _PLANET_IMPORTANCE.get(natal_body, 0.5),
            "contact_label": f"{transit_body} casts its {distance}{_ordinal(distance)} aspect to natal {natal_body}'s sign",
            "sign_based": True,
            "_key": f"V{len(graha_contacts) + 1:03d}",
        })
    graha_contacts.sort(key=lambda item: (-item["score"], item["start_date"], item["natal_body"]))
    for index, item in enumerate(graha_contacts, start=1):
        item["_key"] = f"V{index:03d}"

    dasha_context: list[dict[str, Any]] = []
    if chart.get("system") == "vedic" and known_time:
        try:
            periods = compute_vimshottari(chart, levels=2, ayanamsha=ayanamsha)
            month_start = start_day.isoformat()
            month_end_exclusive = (end_day + timedelta(days=1)).isoformat()
            for item in periods:
                period_start = str(item.get("start", ""))
                period_end = str(item.get("end", ""))
                if (item.get("level") in {1, 2}
                        and period_start < month_end_exclusive
                        and period_end > month_start):
                    record = {
                        "level": int(item["level"]), "lord": str(item["lord"]),
                        "start": period_start, "end": period_end,
                        "mahadasha": item.get("mahadasha"),
                        "antardasha": item.get("antardasha"),
                    }
                    if record not in dasha_context:
                        dasha_context.append(record)
        except Exception:
            logger.exception("MONTHLY_VIMSHOTTARI_CONTEXT_FAILED")

    return {
        "gochar_snapshots": transit_rows,
        "gochar_ingresses": ingress_events,
        "graha_drishti_windows": graha_contacts,
        "dasha_periods": dasha_context,
        "lagna_available": lagna_sign is not None,
        "moon_reference_available": moon_sign is not None,
        "birth_time_caveat": _birth_time_note(chart, time_known=known_time),
    }


def _ordinal(value: int) -> str:
    return {1: "st", 2: "nd", 3: "rd"}.get(value, "th")


def _weekly_windows(start_day: date, end_day: date) -> list[dict[str, Any]]:
    # Divide the month into consecutive seven-day forecast periods. A final
    # short period (for example, 29–31 March) gets its own Week 5 rather than
    # being stretched across the whole of the 22nd to month-end.
    result = []
    for first in range(1, end_day.day + 1, 7):
        last = min(first + 6, end_day.day)
        begin = date(start_day.year, start_day.month, first)
        finish = date(start_day.year, start_day.month, last)
        result.append({
            "key": f"week_{len(result) + 1}",
            "start_date": begin.isoformat(),
            "end_date": finish.isoformat(),
            "period": f"{begin.day} to {finish.day} {begin.strftime('%B')}",
        })
    return result


def _group_overlaps(group: dict[str, Any], begin: date, finish: date) -> bool:
    start = date.fromisoformat(group["start_date"])
    end = date.fromisoformat(group["end_date"])
    return start <= finish and end >= begin


def _week_specific(group: dict[str, Any]) -> bool:
    """Avoid repeating persistent monthly contacts in every weekly card."""
    if group.get("sign_based"):
        return False
    try:
        start = date.fromisoformat(str(group["start_date"]))
        end = date.fromisoformat(str(group["end_date"]))
    except (KeyError, TypeError, ValueError):
        return False
    return (end - start).days <= 10


def _make_natal_profile(chart: dict[str, Any]) -> dict[str, Any]:
    known_time = chart.get("time_known", True) is not False
    calculate_chart = copy.deepcopy(chart)
    if not known_time:
        calculate_chart["time"] = "12:00:00"
    core = _compute_core(calculate_chart)
    if not known_time:
        core["angles"] = None
        core["houses"] = None
        for body in core.get("bodies") or []:
            body["house"] = None
            body.pop("nakshatra", None)
    bodies = core.get("bodies") or []
    body_by_name = {}
    for body in bodies:
        if not known_time and str(body.get("name") or "").casefold() == "moon":
            continue
        longitude = float(body.get("lon") or 0.0)
        retrograde = body.get("retrograde")
        if retrograde is None:
            retrograde = body.get("retro")
        if retrograde is None:
            speed = body.get("speed_lon", body.get("speed"))
            try:
                retrograde = float(speed) < 0.0
            except (TypeError, ValueError, OverflowError):
                retrograde = False
        body_by_name[str(body.get("name"))] = {
            **body,
            "longitude": longitude,
            "sign_index": _sign_index(longitude),
            "degree_text": _degree_text(longitude),
            "retrograde": bool(retrograde),
        }
    angles = core.get("angles") or {}
    houses = core.get("houses") or []
    lagna_sign_index = _sign_index(float(angles["ascendant"])) if angles.get("ascendant") is not None else None
    house_rows = [
        {
            "house": int(item.get("num") or index + 1),
            "sign": _display_sign(float(item.get("cusp_lon") or 0.0)),
            "cusp_longitude": float(item.get("cusp_lon") or 0.0),
            "theme": _HOUSE_THEMES.get(int(item.get("num") or index + 1), ""),
            "natal_planets": [body["name"] for body in bodies if body.get("house") == item.get("num")],
        }
        for index, item in enumerate(houses)
    ]
    if chart.get("system") == "vedic":
        natal_relations = _vedic_natal_graha_drishti(body_by_name, known_time)
    else:
        natal_relations = [
            {
                "planet_1": item.get("p1"), "planet_2": item.get("p2"),
                "aspect": item.get("type"), "orb": item.get("orb"),
                "applying": item.get("applying"), "method": "degree aspect",
            }
            for item in (core.get("aspects") or [])
            if known_time or not any(
                (
                    str(item.get(point) or "").replace(" ", "").casefold() in _TIME_DEPENDENT_POINTS
                    or str(item.get(point) or "").replace(" ", "").casefold().startswith("house")
                )
                for point in ("p1", "p2")
            )
        ]
        natal_relations = natal_relations[:10]
    return {
        "system": str(chart.get("system") or "western"),
        "zodiac": (core.get("meta") or {}).get("zodiac"),
        "house_system": (core.get("meta") or {}).get("house_system"),
        "ayanamsha": (core.get("meta") or {}).get("ayanamsha"),
        "time_known": known_time,
        "time_precision": str(chart.get("birth_time_precision") or ("not specified" if known_time else "unknown")),
        "angles": angles,
        "lagna_sign": _display_sign(float(angles["ascendant"])) if angles.get("ascendant") is not None else None,
        "lagna_sign_index": lagna_sign_index,
        "bodies": list(body_by_name.values()),
        "body_by_name": body_by_name,
        "houses": house_rows,
        "relationships": natal_relations,
        "warnings": list(core.get("warnings") or []),
    }


def _vedic_natal_graha_drishti(body_by_name: dict[str, dict[str, Any]], known_time: bool) -> list[dict[str, Any]]:
    items = []
    grahas = [name for name in ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn") if name in body_by_name]
    for source in grahas:
        for target in grahas:
            if source == target or (not known_time and target == "Moon"):
                continue
            source_sign = int(body_by_name[source]["sign_index"])
            target_sign = int(body_by_name[target]["sign_index"])
            distance = (target_sign - source_sign) % 12 + 1
            if _vedic_graha_aspect_distance(source, distance):
                items.append({
                    "planet_1": source, "planet_2": target,
                    "aspect": f"{distance}{_ordinal(distance)} sign aspect",
                    "orb": None, "applying": None,
                    "method": "classical sign-based graha drishti",
                })
    return items


def _whole_sign_transit_house_theme(
    natal: dict[str, Any], raw_events: list[dict[str, Any]], start_day: date, end_day: date
) -> dict[str, Any] | None:
    """Summarize a sustained Western Whole Sign house focus from sampled transit positions."""
    if (
        natal.get("system") != "western"
        or natal.get("house_system") != "whole_sign"
        or not natal.get("time_known")
        or natal.get("lagna_sign_index") is None
    ):
        return None

    days_by_body: dict[str, dict[str, tuple[str, str]]] = {}
    for event in raw_events:
        body = str(event.get("transit_body") or "")
        if body not in {"Jupiter", "Saturn", "Mars"} or event.get("event_type"):
            continue
        observed = str(event.get("date") or "")[:10]
        sign = str(event.get("transit_sign") or "")
        try:
            observed_day = date.fromisoformat(observed)
        except ValueError:
            continue
        if not sign or not start_day <= observed_day <= end_day:
            continue
        days_by_body.setdefault(body, {})[observed] = (sign, str(event.get("transit_motion") or ""))

    month_days = (end_day - start_day).days + 1
    body_placements: list[dict[str, Any]] = []
    for body, observations in days_by_body.items():
        if len(observations) < max(7, int(month_days * 0.4)):
            continue
        sign_counts: dict[str, int] = {}
        for sign, _motion in observations.values():
            sign_counts[sign] = sign_counts.get(sign, 0) + 1
        sign, count = max(sign_counts.items(), key=lambda item: item[1])
        if count / len(observations) < 0.9:
            continue
        dominant_dates = sorted(
            date.fromisoformat(day) for day, (observed_sign, _motion) in observations.items()
            if observed_sign == sign
        )
        # Retain the longest uninterrupted sampled run. This allows a planet
        # that changes signs midway through the month to qualify for its real
        # portion of a shared house focus without calling it month-long.
        runs: list[list[date]] = []
        for sampled_day in dominant_dates:
            if not runs or sampled_day != runs[-1][-1] + timedelta(days=1):
                runs.append([sampled_day])
            else:
                runs[-1].append(sampled_day)
        longest_run = max(runs, key=len, default=[])
        if len(longest_run) < max(7, int(month_days * 0.3)):
            continue
        if sign not in _SIGNS:
            continue
        house = _house_count_from_sign(int(natal["lagna_sign_index"]), _SIGNS.index(sign))
        longest_run_days = {sampled_day.isoformat() for sampled_day in longest_run}
        run_motions = [
            motion for day, (observed_sign, motion) in observations.items()
            if day in longest_run_days and observed_sign == sign
        ]
        retrograde_days = sum(
            1 for motion in run_motions
            if motion.casefold() in {"retrograde", "retro"}
        )
        body_placements.append({
            "body": body,
            "sign": sign,
            "house": house,
            "retrograde": bool(run_motions) and retrograde_days > len(run_motions) / 2,
            "period_start": longest_run[0],
            "period_end": longest_run[-1],
        })

    by_house: dict[int, list[dict[str, Any]]] = {}
    for item in body_placements:
        by_house.setdefault(int(item["house"]), []).append(item)
    clusters = [items for items in by_house.values() if len(items) >= 2]
    if not clusters:
        return None
    weights = {"Jupiter": 3, "Saturn": 3, "Mars": 2}
    cluster = max(
        clusters,
        key=lambda items: (
            sum(weights.get(str(item["body"]), 1) for item in items),
            len(items),
        ),
    )
    cluster.sort(key=lambda item: (-weights.get(str(item["body"]), 1), str(item["body"])))
    house = int(cluster[0]["house"])
    sign = str(cluster[0]["sign"])
    overlap_start = max(item["period_start"] for item in cluster)
    overlap_end = min(item["period_end"] for item in cluster)
    if overlap_end < overlap_start or (overlap_end - overlap_start).days < 6:
        return None
    body_names = [str(item["body"]) for item in cluster]
    if len(body_names) == 2:
        body_phrase = f"{body_names[0]} and {body_names[1]}"
    else:
        body_phrase = ", ".join(body_names[:-1]) + f", and {body_names[-1]}"
    month_name = start_day.strftime("%B")
    if overlap_start <= start_day + timedelta(days=1) and overlap_end >= end_day - timedelta(days=1):
        period_label = f"Throughout {month_name}"
    elif overlap_start == overlap_end:
        period_label = f"Around {overlap_start.day} {month_name}"
    else:
        period_label = f"{overlap_start.day} to {overlap_end.day} {month_name}"
    retrograde_names = [str(item["body"]) for item in cluster if item["retrograde"]]
    motion_note = ""
    if retrograde_names and len(retrograde_names) == len(cluster):
        motion_note = " All planets are retrograde." if len(cluster) > 2 else " Both planets are retrograde."
    elif retrograde_names:
        if len(retrograde_names) == 1:
            motion_note = f" {retrograde_names[0]} is retrograde."
        else:
            motion_note = f" {' and '.join(retrograde_names)} are retrograde."
    sentence = (
        f"{body_phrase} transit {sign}, the sign of your {house}{_ordinal(house)} house."
        f"{motion_note}"
    )
    return {
        "title": _HOUSE_THEMES.get(house, "natal house themes").capitalize(),
        "sign": sign,
        "natal_basis": f"{sign} is your {house}{_ordinal(house)} Whole Sign house.",
        "house": house,
        "theme": _HOUSE_THEMES.get(house, "natal house themes"),
        "month_link": sentence,
        "date_label": period_label,
        "evidence_keys": [],
        "family": _theme_family(house),
        "source_type": "transit_house_cluster",
        "evidence_sentence": sentence,
        "transit_bodies": [str(item["body"]) for item in cluster],
        "retrograde_bodies": retrograde_names,
        "_strength": float(sum(weights.get(str(item["body"]), 1) for item in cluster)),
    }


def _western_planetary_climate(
    chart: dict[str, Any],
    natal: dict[str, Any],
    start_day: date,
    end_day: date,
    evidence_windows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Summarize month-long Western transits in the selected natal houses.

    The daily samples provide sign, house, and motion context only. Dated
    personal contacts continue to come from the existing calculated event
    windows, so the climate cards cannot introduce new aspect dates.
    """
    if str(chart.get("system") or "western").casefold() != "western":
        return {}

    options = chart.get("options") or {}
    sidereal = str(natal.get("zodiac") or "tropical").casefold() == "sidereal"
    ayanamsha = str(options.get("ayanamsha") or options.get("ayanamsa") or "lahiri")
    tz_name = str((chart.get("place") or {}).get("tz") or "UTC")
    time_known = bool(natal.get("time_known"))
    cusps = [
        float(item["cusp_longitude"])
        for item in sorted(natal.get("houses") or [], key=lambda row: int(row.get("house") or 0))
        if item.get("cusp_longitude") is not None
    ]
    if len(cusps) != 12:
        time_known = False

    # Collect the bodies the ephemeris actually returns. The featured climate
    # cards are selected later from their calculated residence, speed and
    # natal-contact evidence rather than from a fixed list of planets.
    observations: dict[str, list[dict[str, Any]]] = {}
    day = start_day
    while day <= end_day:
        jd = ephem.to_jd_utc(day.isoformat(), "12:00:00", tz_name)
        positions = ephem.positions_ecliptic(
            jd,
            sidereal=sidereal,
            ayanamsha=ayanamsha,
            lunar_node=str(options.get("lunar_node") or "true"),
        )
        for body_name, position in positions.items():
            if position.get("calculation_status") == "unavailable" or position.get("lon") is None:
                continue
            longitude = float(position["lon"]) % 360.0
            house = _house_of(longitude, cusps) if time_known else None
            observations.setdefault(str(body_name), []).append({
                "date": day.isoformat(),
                "sign": _display_sign(longitude),
                "house": house,
                "retrograde": bool(position.get("retro")),
                "speed_lon": float(position.get("speed_lon") or 0.0),
            })
        day += timedelta(days=1)

    def runs_for(rows: list[dict[str, Any]], key: str) -> list[list[dict[str, Any]]]:
        runs: list[list[dict[str, Any]]] = []
        for row in rows:
            value = row.get(key)
            if value is None:
                continue
            if not runs or row.get(key) != runs[-1][-1].get(key):
                runs.append([row])
            else:
                runs[-1].append(row)
        return runs

    def run_label(run: list[dict[str, Any]], count: int) -> str:
        first = date.fromisoformat(str(run[0]["date"]))
        last = date.fromisoformat(str(run[-1]["date"]))
        if first == start_day and last == end_day:
            return f"Throughout {start_day.strftime('%B')}"
        if len(run) >= max(1, int(count * 0.8)):
            return f"Most of {start_day.strftime('%B')}"
        if first == last:
            return f"Around {first.day} {first.strftime('%B')}"
        if first == start_day:
            return f"Through {last.day} {last.strftime('%B')}"
        if last == end_day:
            return f"From {first.day} {first.strftime('%B')} onward"
        return f"{first.day}–{last.day} {first.strftime('%B')}"

    month_days = (end_day - start_day).days + 1
    # A month-long card requires a stable calculated sign placement and a
    # genuinely slow observed motion. Rank eligible bodies by their actual
    # natal contacts, then residence duration; this lets different charts and
    # months select different planetary backgrounds.
    slow_candidates: list[tuple[tuple[float, float, float, float], str, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]] = []
    excluded_climate_points = {"Moon", "TrueNode", "MeanNode", "SouthNode", "Ketu"}
    for body, rows in observations.items():
        if body in excluded_climate_points or not rows:
            continue
        sign_run = max(runs_for(rows, "sign"), key=len, default=[])
        if not sign_run:
            continue
        residence_ratio = len(sign_run) / max(1, month_days)
        observed_speeds = sorted(abs(float(row.get("speed_lon") or 0.0)) for row in rows)
        median_speed = observed_speeds[len(observed_speeds) // 2] if observed_speeds else float("inf")
        if residence_ratio < 0.80 or median_speed > 0.75:
            continue
        house_runs = runs_for(rows, "house") if time_known else []
        house_run = max(house_runs, key=len, default=[])
        sign = str(sign_run[0]["sign"])
        house = house_run[0].get("house") if house_run and len(house_run) >= max(1, int(month_days * 0.45)) else None
        house_dates = {row.get("date") for row in house_run}
        active_motion = [row for row in sign_run if row.get("date") in house_dates] if house_run else sign_run
        retrograde = bool(active_motion) and sum(bool(row.get("retrograde")) for row in active_motion) > len(active_motion) / 2

        matching_candidates = [
            item for item in evidence_windows
            if str(item.get("transit_body") or "") == body
        ]
        matching_candidates.sort(key=lambda item: (
            -_event_strength(item),
            str(item.get("_peak_date") or item.get("start_date") or "9999-12-31"),
        ))
        matching: list[dict[str, Any]] = []
        matched_targets: set[str] = set()
        for item in matching_candidates:
            target_name = str(item.get("natal_body") or "")
            if target_name not in (natal.get("body_by_name") or {}) and item.get("natal_target_type") != "angle":
                continue
            if not target_name or target_name in matched_targets:
                continue
            matching.append(item)
            matched_targets.add(target_name)
            if len(matching) == 2:
                break
        contact_strength = sum(_event_strength(item) for item in matching)
        # Without a reliable birth time, house residence cannot personalize a
        # background transit. Keep only candidates with a calculated natal
        # contact rather than filling the page with generic sign placements.
        if not time_known and not matching:
            continue
        # A stable residence alone is useful background, while personal
        # contacts and longer residence make a transit more prominent.
        score = (float(bool(matching)), contact_strength, residence_ratio, -median_speed)
        slow_candidates.append((score, body, rows, sign_run, matching))

    slow_cards: list[dict[str, Any]] = []
    for _score, body, rows, sign_run, matching in sorted(
        slow_candidates,
        key=lambda item: (
            -item[0][0], -item[0][1], -item[0][2], -item[0][3], item[1]
        ),
    )[:3]:
        house_runs = runs_for(rows, "house") if time_known else []
        house_run = max(house_runs, key=len, default=[])
        sign = str(sign_run[0]["sign"])
        house = house_run[0].get("house") if house_run and len(house_run) >= max(1, int(month_days * 0.45)) else None
        house_dates = {row.get("date") for row in house_run}
        active_motion = [row for row in sign_run if row.get("date") in house_dates] if house_run else sign_run
        retrograde = bool(active_motion) and sum(bool(row.get("retrograde")) for row in active_motion) > len(active_motion) / 2
        house_period_label = run_label(house_run, month_days) if house_run and house is not None else None
        period_label = run_label(sign_run, month_days)
        if house is None:
            title = f"{body} / {sign}"
            if not time_known:
                location = "This sign placement provides background context; no house-based claim is assigned because the birth time is unknown."
            else:
                location = "This sign placement provides background context; the daily calculation does not support one stable house assignment."
        else:
            title = f"{body} / {sign} / {int(house)}{_ordinal(int(house))}"
            house_period_phrase = (
                f"throughout {start_day.strftime('%B')}" if house_period_label.startswith("Throughout") else
                f"for most of {start_day.strftime('%B')}" if house_period_label.startswith("Most of") else
                house_period_label.lower()
            )
            house_period_phrase = re.sub(
                r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\b",
                lambda match: match.group(0).title(),
                house_period_phrase,
                flags=re.I,
            )
            location = (
                f"Its calculated placement emphasizes {_HOUSE_THEMES.get(int(house), 'this chart area')} "
                f"{house_period_phrase}."
            )

        interpretation = location
        if retrograde:
            interpretation += " Its retrograde motion makes review and revision especially relevant."
        selected_contacts = matching
        if selected_contacts:
            for item in selected_contacts:
                target = str(item.get("natal_body") or "")
                if target in {"TrueNode", "MeanNode", "NorthNode"}:
                    target = "North Node"
                aspect = str(item.get("aspect") or "").casefold()
                if aspect == "conjunct":
                    aspect = "conjunction"
                peak = item.get("_peak_date") or item.get("peak_date")
                when = ""
                if peak:
                    try:
                        peak_day = date.fromisoformat(str(peak)[:10])
                        when = f"Around {peak_day.day} {peak_day.strftime('%B')}, "
                    except ValueError:
                        pass
                target_house = item.get("natal_house")
                target_theme = _HOUSE_THEMES.get(int(target_house)) if target_house else None
                transit_theme = _HOUSE_THEMES.get(int(house), "this background theme") if house is not None else "this background theme"
                same_house = target_house is not None and house is not None and int(target_house) == int(house)
                target_topic = (
                    _PLANET_MEANINGS.get(target, target_theme or "this natal theme")
                    if same_house else target_theme or _PLANET_MEANINGS.get(target, "this natal theme")
                )
                transit_quality = _PLANET_MEANINGS.get(body, "this transit")
                target_location = (
                    f" in your {int(target_house)}{_ordinal(int(target_house))} house"
                    if target_house is not None else ""
                )
                if aspect in {"conjunction", "conjunct"}:
                    clause = (
                        f"brings {transit_quality} together with {target_topic}"
                        if same_house else f"brings {transit_theme} together with {target_topic}"
                    )
                elif aspect in {"trine", "sextile"}:
                    clause = f"may make it easier to coordinate {transit_theme} with {target_topic}"
                elif aspect in {"square", "opposition"}:
                    clause = f"may bring competing demands between {transit_theme} and {target_topic}"
                elif aspect == "quincunx":
                    clause = f"may call for adjustments between {transit_theme} and {target_topic}"
                else:
                    clause = f"links {transit_theme} with {target_topic}"
                interpretation += (
                    f" {when}{body}'s {aspect} to your natal {target}{target_location} {clause}."
                )
        elif house is not None:
            interpretation += " No close natal aspect was selected, so read this as a broad house emphasis rather than a direct personal activation."
        contact_fact_parts = []
        for item in selected_contacts:
            target_label = str(item.get("natal_body") or "")
            if target_label in {"TrueNode", "MeanNode", "NorthNode"}:
                target_label = "North Node"
            aspect_label = str(item.get("aspect") or "contact").replace("_", " ")
            peak = item.get("_peak_date") or item.get("peak_date")
            when = ""
            if peak:
                try:
                    peak_day = date.fromisoformat(str(peak)[:10])
                    when = f" around {peak_day.day} {peak_day.strftime('%B')}"
                except ValueError:
                    pass
            target_house = item.get("natal_house")
            placement = f" in the {int(target_house)}{_ordinal(int(target_house))} house" if target_house else ""
            contact_fact_parts.append(
                f"{aspect_label} to natal {target_label}{placement}{when}"
            )
        context_parts = []
        if retrograde:
            context_parts.append("Retrograde")
        if contact_fact_parts:
            context_parts.extend(contact_fact_parts)
        elif house is not None:
            context_parts.append("No close natal aspect selected; this is background house context")
        calculated_context = "; ".join(context_parts)
        slow_cards.append({
            "body": body, "sign": sign, "house": house, "retrograde": retrograde,
            "date_label": run_label(sign_run, month_days), "title": title,
            "interpretation": interpretation,
            "calculated_context": calculated_context,
            "contacts": [
                {
                    "natal_body": (
                        "North Node"
                        if str(item.get("natal_body") or "") in {"TrueNode", "MeanNode", "NorthNode"}
                        else str(item.get("natal_body") or "")
                    ),
                    "aspect": str(item.get("aspect") or ""),
                    "peak_date": item.get("_peak_date"),
                    "natal_house": item.get("natal_house"),
                }
                for item in selected_contacts
            ],
            "_sample_days": len(sign_run),
            "_house_sample_days": len(house_run),
        })

    # A single faster-planet ingress adds a useful change-of-tone marker. Use
    # the latest calculated sign or house transition, not a hard-coded date.
    transitions: list[tuple[date, str, dict[str, Any], dict[str, Any]]] = []
    excluded_timing_points = excluded_climate_points
    for body, rows in observations.items():
        if body in excluded_timing_points or not rows:
            continue
        speeds = sorted(abs(float(row.get("speed_lon") or 0.0)) for row in rows)
        median_speed = speeds[len(speeds) // 2] if speeds else 0.0
        # The timing card is reserved for faster-moving calculated changes;
        # slowly moving background planets belong in the month-long cards.
        if median_speed < 0.75:
            continue
        for previous, current in zip(rows, rows[1:]):
            sign_changed = previous.get("sign") != current.get("sign")
            house_changed = time_known and previous.get("house") != current.get("house")
            if sign_changed or house_changed:
                transitions.append((date.fromisoformat(str(current["date"])), body, previous, current))
    ingress_card = None
    if transitions:
        ingress_day, ingress_body, previous_row, first_row = max(transitions, key=lambda item: (item[0], item[1]))
        old_house, new_house = previous_row.get("house"), first_row.get("house")
        old_sign, new_sign = previous_row.get("sign"), first_row.get("sign")
        sign_changed = old_sign != new_sign
        house_changed = time_known and old_house != new_house
        title_parts = [ingress_body]
        if sign_changed:
            title_parts.append(f"{old_sign} to {new_sign}")
        if house_changed:
            title_parts.append(
                f"{int(old_house)}{_ordinal(int(old_house))} to {int(new_house)}{_ordinal(int(new_house))}"
            )
        title = " / ".join(title_parts)
        if sign_changed and house_changed:
            shift = (
                f"{ingress_body} moves from {old_sign} in your {int(old_house)}{_ordinal(int(old_house))} house "
                f"into {new_sign} in your {int(new_house)}{_ordinal(int(new_house))} house."
            )
        elif sign_changed:
            shift = f"{ingress_body} changes signs from {old_sign} to {new_sign}, shifting its symbolic emphasis."
        elif house_changed:
            shift = (
                f"{ingress_body} moves from your {int(old_house)}{_ordinal(int(old_house))} house "
                f"of {_HOUSE_THEMES.get(int(old_house), 'one area')} into your "
                f"{int(new_house)}{_ordinal(int(new_house))} house of "
                f"{_HOUSE_THEMES.get(int(new_house), 'another area')}."
            )
        else:
            shift = f"{ingress_body} changes position, shifting the month’s symbolic emphasis."
        ingress_card = {
            "body": ingress_body, "from_sign": old_sign, "to_sign": new_sign,
            "from_house": old_house, "to_house": new_house,
            "date_label": f"Around {ingress_day.day} {ingress_day.strftime('%B')}",
            "title": title,
            "calculated_context": (
                f"{ingress_body} changes from {old_sign} to {new_sign}"
                + (
                    f", moving from your {int(old_house)}{_ordinal(int(old_house))} house "
                    f"to your {int(new_house)}{_ordinal(int(new_house))} house"
                    if old_house is not None and new_house is not None else ""
                )
                + f" around {ingress_day.day} {ingress_day.strftime('%B')}."
            ),
            "interpretation": (
                f"Around {ingress_day.day} {ingress_day.strftime('%B')}, {shift} "
                "Use the change as a prompt to review priorities and expectations, not as a prediction of an event."
            ),
        }

    # House residence is background transit context; count only the selected
    # sustained transit cards so brief faster-planet passages do not dominate
    # the month-long theme summary. Natal contact houses remain a separate
    # evidence stream.
    residence_counts: dict[int, int] = {}
    for item in slow_cards:
        if item.get("house") is not None:
            house = int(item["house"])
            residence_counts[house] = residence_counts.get(house, 0) + int(item.get("_house_sample_days") or 1)
        item.pop("_sample_days", None)
        item.pop("_house_sample_days", None)
    residence_order = sorted(residence_counts, key=lambda house: (-residence_counts[house], house))
    contact_house_counts: dict[int, int] = {}
    for event in evidence_windows:
        house = event.get("natal_house")
        if house is not None:
            contact_house_counts[int(house)] = contact_house_counts.get(int(house), 0) + 1
    active_contact_houses = sorted(contact_house_counts, key=lambda house: (-contact_house_counts[house], house))
    active_houses: list[int] = []
    moon = (natal.get("body_by_name") or {}).get("Moon") or {}
    moon_house = moon.get("house")
    if moon_house is not None and int(moon_house) in contact_house_counts:
        active_houses.append(int(moon_house))
    if residence_order and residence_order[0] not in active_houses:
        active_houses.append(residence_order[0])
    for house in active_contact_houses + residence_order:
        if len(active_houses) >= 2:
            break
        if house not in active_houses:
            active_houses.append(house)

    short_house_titles = {
        1: "Self-direction", 2: "Resources and values", 3: "Communication",
        4: "Home and family", 5: "Creativity", 6: "Daily work", 7: "Partnerships",
        8: "Shared responsibilities", 9: "Wider plans", 10: "Public role",
        11: "Networks and aims", 12: "Reflection and private work",
    }
    if len(active_houses) >= 2:
        focus_title = " + ".join(short_house_titles.get(house, "Chart theme") for house in active_houses[:2])
        focus_theme = " + ".join(_HOUSE_THEMES.get(house, "chart themes") for house in active_houses[:2])
        contact_houses = [house for house in active_houses[:2] if house in contact_house_counts]
        residence_houses = [house for house in active_houses[:2] if house in residence_counts]
        house_labels = _english_names([f"House {house}" for house in active_houses[:2]])
        if contact_houses and residence_houses:
            focus_basis = f"{house_labels} are linked by this month's natal contacts and sustained transits"
        elif contact_houses:
            focus_basis = f"This month's natal contacts link {house_labels}"
        else:
            focus_basis = f"Sustained transits emphasize {house_labels}"
    elif active_houses:
        house = active_houses[0]
        focus_title = short_house_titles.get(house, "Chart theme")
        focus_theme = _HOUSE_THEMES.get(house, "chart themes")
        focus_basis = (
            f"The {house}{_ordinal(house)} house is linked by natal contacts"
            if house in contact_house_counts else
            f"A sustained transit emphasizes the {house}{_ordinal(house)} house"
        )
    else:
        focus_title = None
        focus_theme = None
        focus_basis = ""

    body_by_name = natal.get("body_by_name") or {}
    moon_sign = (body_by_name.get("Moon") or {}).get("sign")
    asc_sign = natal.get("lagna_sign")
    sun_sign = (body_by_name.get("Sun") or {}).get("sign")
    if time_known and asc_sign:
        anchor_one = {"title": f"{asc_sign} rising", "detail": "Natal Ascendant"}
    else:
        anchor_one = {"title": f"Sun in {sun_sign}" if sun_sign else "Natal chart", "detail": "Birth-time independent anchor"}
    if moon_sign and time_known:
        moon_house = (body_by_name.get("Moon") or {}).get("house")
        anchor_two = {
            "title": f"{moon_sign} Moon" + (f" / {int(moon_house)}{_ordinal(int(moon_house))}" if moon_house is not None else ""),
            "detail": "Natal Moon and house" if moon_house is not None else "Natal Moon sign",
        }
    else:
        top_targets: list[str] = []
        for event in sorted(evidence_windows, key=lambda item: -_event_strength(item)):
            target = _reader_planet_name(event.get("natal_body"))
            if target and target not in top_targets:
                top_targets.append(target)
            if len(top_targets) == 2:
                break
        anchor_two = {
            "title": " + ".join(top_targets) if top_targets else "Birth time unknown",
            "detail": "Most contacted natal planets" if top_targets else "Houses and angles omitted",
        }
    anchor_three = {
        "title": focus_title or ("No house emphasis selected" if time_known else "House context omitted"),
        "detail": (
            focus_basis if focus_title else
            "No single house stands out in the selected contacts" if time_known else
            "Birth time is unknown, so houses are not assigned"
        ),
        "basis": focus_basis,
    }

    return {
        "anchors": [anchor_one, anchor_two, anchor_three],
        "slow_transits": slow_cards,
        "timing_context": ingress_card,
        "active_houses": active_houses,
        "active_house_themes": [_HOUSE_THEMES.get(house, f"House {house}") for house in active_houses[:2]],
        "house_focus_theme": focus_theme,
        "interpretive_thread": _western_climate_thread(slow_cards, active_houses),
        "llm_personalized": False,
        "time_known": time_known,
    }


def _western_climate_thread(slow_cards: list[dict[str, Any]], active_houses: list[int]) -> str:
    """Join the month's background house themes to its strongest personal contacts."""
    topic_by_house = {
        1: "self-direction", 2: "resources and personal values", 3: "day-to-day communication",
        4: "home and family foundations", 5: "creative expression", 6: "daily work and routines",
        7: "partnerships and agreements", 8: "shared responsibilities", 9: "wider learning and travel",
        10: "career and public direction", 11: "groups and long-term aims", 12: "reflection and behind-the-scenes work",
    }
    lead = next((item for item in slow_cards if item.get("contacts")), None)
    if lead:
        transit_topic = topic_by_house.get(int(lead["house"]), "the month-long transit themes") if lead.get("house") else "the month-long transit themes"
        target_topics = []
        target_names = []
        for contact in lead.get("contacts") or []:
            name = str(contact.get("natal_body") or "")
            if name and name not in target_names:
                target_names.append(name)
            house = contact.get("natal_house")
            if house is not None:
                topic = topic_by_house.get(int(house))
                if topic and topic != transit_topic and topic not in target_topics:
                    target_topics.append(topic)
        name_phrase = _english_names(target_names)
        if target_topics:
            target_topic_phrase = _english_names(target_topics)
            first_sentence = (
                f"{lead['body']}'s contacts to your natal {name_phrase} connect "
                f"{transit_topic} with {target_topic_phrase}."
            )
        else:
            first_sentence = (
                f"{lead['body']}'s contacts to your natal {name_phrase} deepen the month's focus on {transit_topic}."
            )
    elif active_houses:
        topic = topic_by_house.get(int(active_houses[0]), "the chart's active themes")
        first_sentence = f"The month's most prominent chart links center on {topic}."
    else:
        first_sentence = "The month-long placements provide a broad background rather than a direct timed house emphasis."

    other_house = int(active_houses[1]) if len(active_houses) > 1 else None
    if other_house is not None:
        planets = [
            str(item.get("body")) for item in slow_cards
            if item.get("house") == other_house and item.get("body")
        ]
        planet_phrase = _english_names(list(dict.fromkeys(planets)))
        topic = topic_by_house.get(other_house, "another chart area")
        if planet_phrase:
            second_sentence = (
                f"{planet_phrase} also emphasize {topic}, adding a second calculated background theme."
            )
        else:
            second_sentence = f"{topic.capitalize()} provides a second calculated background theme."
    else:
        second_sentence = "Read house placements as background and the dated contacts as chart-specific activations."
    return f"{first_sentence} {second_sentence}"


def _natal_signature_candidates(
    natal: dict[str, Any], events: list[dict[str, Any]],
    transit_house_theme: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, Any], list[dict[str, Any]]] = {}
    for event in events:
        house = event.get("natal_house")
        target = str(event.get("natal_body") or "")
        key = ("house", house) if house is not None else ("planet", target)
        grouped.setdefault(key, []).append(event)
    candidates: list[dict[str, Any]] = []
    for (kind, identity), grouped_events in grouped.items():
        grouped_events.sort(key=_event_strength, reverse=True)
        lead_event = grouped_events[0]
        house = lead_event.get("natal_house")
        basis = []
        for event in grouped_events:
            target = str(event.get("natal_body") or "")
            body = (natal.get("body_by_name") or {}).get(target) or {}
            if body:
                placement = _placement_label(body, natal)
                if placement not in basis:
                    basis.append(placement)
            else:
                angle = _angle_context(natal, target)
                if angle:
                    placement = f"{angle['name']} in {angle['sign']}"
                    if placement not in basis:
                        basis.append(placement)
            if len(basis) >= 2:
                break
        supporting = grouped_events[:2]
        if not basis:
            continue
        theme = _HOUSE_THEMES.get(house, "natal planetary themes") if house else "natal planetary themes"
        title = theme.capitalize() if kind == "house" else f"{identity} in the natal chart"
        if not house:
            theme = _PLANET_MEANINGS.get(str(identity), {
                "Midheaven": "career direction and public contribution",
                "MC": "career direction and public contribution",
                "Ascendant": "approach and self-direction",
                "ASC": "approach and self-direction",
            }.get(str(identity), "natal planetary themes"))
        signature = {
            "title": title,
            "natal_basis": "; ".join(basis),
            "house": house,
            "theme": theme,
            "month_link": "; ".join(item.get("contact_label", "") for item in supporting),
            "date_label": "; ".join(dict.fromkeys(item.get("date_label", "") for item in supporting)),
            "evidence_keys": [item.get("_key") for item in supporting],
            "family": _theme_family(house, str(identity)),
            "source_type": "natal_contact",
            "anchor_body": str(lead_event.get("natal_body") or identity),
            "primary_transit_body": str(lead_event.get("transit_body") or ""),
            "_strength": _event_strength(lead_event),
        }
        candidates.append(signature)

    if transit_house_theme:
        candidates.append(transit_house_theme)

    # Choose genuinely different work-and-life themes. A different planet or
    # house alone is not enough when two candidates describe the same topic.
    selected: list[dict[str, Any]] = []
    used_families: set[str] = set()

    # A sustained multi-planet Whole Sign house emphasis is a distinct monthly
    # theme. Reserve a slot for it, then rank natal contacts by strength and
    # give luminary contacts a modest prominence boost.
    house_themes = [item for item in candidates if item.get("source_type") == "transit_house_cluster"]
    if house_themes:
        chosen_house_theme = max(house_themes, key=lambda item: item.get("_strength", 0))
        selected.append(chosen_house_theme)
        used_families.add(str(chosen_house_theme.get("family") or "general"))

    def signature_rank(item: dict[str, Any]) -> float:
        score = float(item.get("_strength") or 0.0)
        anchor = str(item.get("anchor_body") or "").casefold()
        transit = str(item.get("primary_transit_body") or "").casefold()
        if anchor in {"sun", "moon"}:
            score += 3.0
        if transit in {"jupiter", "saturn"}:
            score += 1.0
        return score

    ranked = sorted(
        (item for item in candidates if item.get("source_type") != "transit_house_cluster"),
        key=signature_rank,
        reverse=True,
    )
    for signature in ranked:
        family = str(signature.get("family") or "general")
        if family in used_families:
            continue
        selected.append(signature)
        used_families.add(family)
        if len(selected) == 3:
            break
    return selected


def _theme_family(house: Any, target: str = "") -> str:
    """Map chart anchors to broad, non-overlapping themes for the glance page."""
    if house is not None:
        return {
            1: "identity", 2: "resources", 3: "communication", 4: "home",
            5: "creativity", 6: "daily_work", 7: "partnerships", 8: "shared_matters",
            9: "wider_plans", 10: "career", 11: "networks", 12: "rest_and_focus",
        }.get(int(house), "general")
    normalized = target.replace(" ", "").casefold()
    if normalized in {"midheaven", "mc"}:
        return "career"
    if normalized in {"ascendant", "asc"}:
        return "identity"
    return {
        "sun": "purpose", "moon": "emotional_needs", "mercury": "communication",
        "venus": "relationships", "mars": "effort", "jupiter": "growth",
        "saturn": "responsibility", "uranus": "change", "neptune": "ideals",
        "pluto": "renewal", "truenode": "direction", "meannode": "direction",
        "chiron": "learning_from_experience",
    }.get(normalized, "general")


_GLANCE_THEME_TITLES = {
    "identity": "Choose a next step that reflects your priorities",
    "resources": "Review what feels worth the cost",
    "communication": "A defining conversation may need structure",
    "home": "Keep home plans workable",
    "creativity": "Make room for purposeful creativity",
    "daily_work": "Build a manageable daily rhythm",
    "partnerships": "Keep partnerships in proportion",
    "shared_matters": "Set clear terms around shared commitments",
    "wider_plans": "Don't overextend the bigger plan",
    "career": "Choose a clear professional priority",
    "networks": "Use your network with intention",
    "rest_and_focus": "Protect time for rest and focused work",
    "purpose": "Make your effort serve a clear purpose",
    "emotional_needs": "Make space for what you need",
    "relationships": "Be clear about values and expectations",
    "effort": "Direct your energy toward one useful step",
    "growth": "Let growth follow a workable plan",
    "responsibility": "Balance ambition with existing duties",
    "change": "Make room for thoughtful adjustments",
    "ideals": "Check assumptions against practical details",
    "renewal": "Approach a significant change deliberately",
    "direction": "Keep long-term direction in view",
    "learning_from_experience": "Turn experience into a useful lesson",
    "general": "Notice what deserves your attention",
}

_GLANCE_THEME_SUMMARIES = {
    "identity": "self-direction", "resources": "resources and priorities",
    "communication": "important conversations", "home": "home and family plans",
    "creativity": "creative interests", "daily_work": "daily routines and responsibilities",
    "partnerships": "shared expectations", "shared_matters": "shared commitments",
    "wider_plans": "long-range plans", "career": "professional direction",
    "networks": "networks and longer-term aims", "rest_and_focus": "rest and focused work",
    "purpose": "purpose and priorities", "emotional_needs": "personal needs",
    "relationships": "relationships and values", "effort": "effort and initiative",
    "growth": "growth and perspective", "responsibility": "responsibility and capacity",
    "change": "change and flexibility", "ideals": "hopes and practical limits",
    "renewal": "deep changes", "direction": "future direction",
    "learning_from_experience": "learning from experience", "general": "personal priorities",
}


_GLANCE_THEME_COPY = {
    "identity": "A change in direction may feel easier to manage when you choose one priority and give it a clear next step.",
    "resources": "Decisions about security or spending benefit from a grounded review of what you can sustain. Check costs and existing commitments before agreeing to more.",
    "communication": "Conversations, learning and daily coordination may carry extra weight. Clarify what is expected, then leave room to respond rather than rushing a decision.",
    "home": "Home or family plans may need to fit around other demands. Agree on responsibilities and make one practical adjustment at a time.",
    "creativity": "Creative plans are easier to sustain when enjoyment and time commitments are both considered. Set aside a realistic block of time for what matters to you.",
    "daily_work": "Work routines and service commitments benefit from steady pacing. Identify the task that matters most and protect enough time to complete it.",
    "partnerships": "Agreements work better when both sides understand the expectations. Ask what needs to be decided and confirm the next step clearly.",
    "shared_matters": "Shared costs or responsibilities call for clear terms. Review who is responsible for what before making a larger commitment.",
    "wider_plans": "Study, travel or other long-range plans may call for patience around current limits. Check the time, cost and support involved before expanding the plan.",
    "career": "Professional direction may benefit from a clear message and a manageable next step. Decide what outcome matters most before taking on extra visibility or responsibility.",
    "networks": "Longer-term aims may depend on useful conversations and reliable cooperation. Follow up with the people connected to one specific goal.",
    "rest_and_focus": "Some priorities may develop best with protected time and fewer distractions. Leave room for rest while deciding what can be handled behind the scenes.",
    "purpose": "Choose work that reflects what you want to contribute, then break the larger intention into a practical step.",
    "emotional_needs": "Notice what helps you feel steady before reacting to competing demands. A brief pause can make the next response more deliberate.",
    "relationships": "Values and expectations may need an honest conversation. Be specific about what you can offer and what you need in return.",
    "effort": "Use your energy selectively instead of trying to move every plan at once. Define a realistic goal and review progress before adding more.",
    "growth": "New possibilities are most useful when they fit your current capacity. Compare the benefit with the time and effort required.",
    "responsibility": "A larger goal may need to be balanced with existing duties. Review your capacity and set a sustainable pace before accepting more.",
    "change": "An adjustment can be useful when it is made deliberately. Identify what needs to change, then test one manageable alternative.",
    "ideals": "Hopes and assumptions benefit from a practical check. Confirm details before making plans around expectations that have not yet been agreed.",
    "renewal": "A significant change is easier to navigate when you separate what is urgent from what needs time. Review the facts and choose the next decision carefully.",
    "direction": "Keep long-term aims visible while deciding what is realistic now. One steady step can be more useful than a rushed change of course.",
    "learning_from_experience": "An earlier experience may offer a useful perspective on a current choice. Name what you have learned and apply it to one concrete next step.",
    "general": "Notice which current priority deserves attention and choose a practical next step based on your circumstances.",
}


def _theme_fallback(signature: dict[str, Any], event_by_key: dict[str, dict[str, Any]]) -> str:
    if signature.get("source_type") == "transit_house_cluster":
        house = signature.get("house")
        cluster_copy = {
            1: "Self-direction and confidence may take more attention. Review a plan before pushing ahead, especially where a retrograde planet is part of the emphasis.",
            2: "Income, spending and personal priorities may be more prominent. Check whether a proposed change fits the resources and commitments you already have.",
            3: "Conversations, learning and local commitments may pick up. Revisit details and expectations before making promises or changing plans.",
            4: "Home and family priorities could take up more room. Review unfinished arrangements before adding another responsibility.",
            5: "Creative plans and personal interests may feel more inviting. Consider what can be sustained before committing more time or money.",
            6: "Daily work, routines and service may become a stronger focus. Adjust the pace and clarify how tasks are divided before taking on more.",
            7: "Partnerships, clients or agreements may bring both bigger expectations and a need to reconsider how initiative is shared. Clarify roles and terms before committing.",
            8: "Shared resources, costs or responsibilities may need closer attention. Confirm what each person is contributing before expanding an obligation.",
            9: "Learning, travel or longer-range plans may invite renewed interest. Check the timing, cost and practical support before expanding the plan.",
            10: "Professional direction and public responsibilities may draw attention. Review what success would require before accepting additional visibility or duties.",
            11: "Networks and longer-term aims may be more active. Reconnect with useful contacts while checking that shared plans have clear responsibilities.",
            12: "Time for reflection, recovery or work behind the scenes may matter more. Leave room to review plans before making them public or adding demands.",
        }
        return cluster_copy.get(int(house or 0), _GLANCE_THEME_COPY["general"])
    family = str(signature.get("family") or _theme_family(signature.get("house")))
    return _GLANCE_THEME_COPY.get(family, _GLANCE_THEME_COPY["general"])


def _glance_date_sort_key(event: dict[str, Any], tz_name: str) -> str:
    try:
        start_day = date.fromisoformat(str(event.get("start_date")))
    except (ValueError, TypeError):
        start_day = None
    exact = event.get("exact_hit_time_utc")
    if exact:
        try:
            moment = datetime.fromisoformat(str(exact).replace("Z", "+00:00"))
            exact_day = moment.astimezone(ZoneInfo(tz_name)).date()
            if start_day and (exact_day.year, exact_day.month) == (start_day.year, start_day.month):
                return exact_day.isoformat()
        except (ValueError, TypeError):
            pass
    return start_day.isoformat() if start_day else "9999-12-31"


def _select_glance_windows(
    events: list[dict[str, Any]], *, tz_name: str, limit: int = 4, vedic_mode: bool = False
) -> list[dict[str, Any]]:
    """Select a small, varied set of calculated contacts, then order by date."""
    ranked = sorted(
        events,
        key=lambda item: (
            -_event_strength(item),
            -(1 if item.get("exact_hit_time_utc") else 0),
            _glance_date_sort_key(item, tz_name),
        ),
    )
    selected: list[dict[str, Any]] = []
    selected_keys: set[str] = set()

    def add(item: dict[str, Any], *, max_body: int, max_house: int, max_target: int) -> bool:
        key = str(item.get("_key") or "")
        if key in selected_keys:
            return False
        body = str(item.get("transit_body") or "")
        house = item.get("natal_house")
        target = str(item.get("natal_body") or "")
        if sum(str(value.get("transit_body") or "") == body for value in selected) >= max_body:
            return False
        if house is not None and sum(value.get("natal_house") == house for value in selected) >= max_house:
            return False
        if sum(str(value.get("natal_body") or "") == target for value in selected) >= max_target:
            return False
        selected.append(item)
        selected_keys.add(key)
        return True

    if not vedic_mode:
        # Preserve both a constructive and an adjustment contact when the
        # calculations provide them, so the page's framing is evidence-led.
        for aspects in ({"trine", "sextile"}, {"square", "opposition", "quincunx"}):
            candidate = next((item for item in ranked if str(item.get("aspect") or "").casefold() in aspects), None)
            if candidate:
                add(candidate, max_body=2, max_house=2, max_target=1)

    for max_body, max_house, max_target in ((1, 1, 1), (2, 2, 1), (2, 2, 2)):
        for item in ranked:
            add(item, max_body=max_body, max_house=max_house, max_target=max_target)
            if len(selected) >= limit:
                break
        if len(selected) >= limit:
            break
    return sorted(selected[:limit], key=lambda item: _glance_date_sort_key(item, tz_name))


def _window_duration_days(event: dict[str, Any]) -> int:
    try:
        start = date.fromisoformat(str(event.get("start_date")))
        end = date.fromisoformat(str(event.get("end_date")))
    except (TypeError, ValueError):
        return 1
    return max(1, (end - start).days + 1)


def _select_vedic_contact_windows(
    events: list[dict[str, Any]], *, profile: dict[str, Any], limit: int,
    max_sustained: int = 1,
) -> list[dict[str, Any]]:
    """Choose dated Vedic drishti windows without letting month-long contacts dominate."""
    if not events or limit <= 0:
        return []
    try:
        month_start = date.fromisoformat(str(profile["month_start"]))
        month_end = date.fromisoformat(str(profile["month_end"]))
        month_days = (month_end - month_start).days + 1
    except (KeyError, TypeError, ValueError):
        month_days = 31
    sustained_cutoff = max(6, int(month_days * 0.50 + 0.5))
    ranked = sorted(
        events,
        key=lambda item: (
            -_turning_point_rank(item),
            _window_duration_days(item),
            str(item.get("start_date") or "9999-12-31"),
        ),
    )
    bounded = [item for item in ranked if _window_duration_days(item) < sustained_cutoff]
    sustained = [item for item in ranked if _window_duration_days(item) >= sustained_cutoff]
    selected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    body_counts: dict[str, int] = {}
    target_counts: dict[str, int] = {}

    def add(item: dict[str, Any]) -> bool:
        key = str(item.get("_key") or id(item))
        body = str(item.get("transit_body") or "")
        target = str(item.get("natal_body") or "")
        if key in seen_keys or body_counts.get(body, 0) >= 2 or target_counts.get(target, 0) >= 1:
            return False
        selected.append(item)
        seen_keys.add(key)
        body_counts[body] = body_counts.get(body, 0) + 1
        target_counts[target] = target_counts.get(target, 0) + 1
        return True

    # Lead with a genuinely bounded window when one exists, then allow one
    # sustained contact as background. Any remaining places go to other
    # distinct bounded windows; a second all-month contact is intentionally
    # not used to suggest extra date-level precision.
    for item in bounded:
        if add(item):
            break
    sustained_added = 0
    for item in sustained:
        if len(selected) >= limit or sustained_added >= max(0, max_sustained):
            break
        if add(item):
            sustained_added += 1
    for item in bounded:
        if len(selected) >= limit:
            break
        add(item)
    return sorted(
        selected[:limit],
        key=lambda item: (str(item.get("start_date") or "9999-12-31"), str(item.get("end_date") or "")),
    )


def _select_vedic_gochar_ingresses(vedic: dict[str, Any] | None, *, limit: int = 2) -> list[dict[str, Any]]:
    """Pick the most relevant calculated sign changes, then present them by date."""
    if not vedic or limit <= 0:
        return []
    importance = {"Saturn": 4.0, "Jupiter": 3.8, "Mars": 3.5, "Rahu": 2.0, "Ketu": 1.8}
    ranked = sorted(
        vedic.get("gochar_ingresses") or [],
        key=lambda item: (-importance.get(str(item.get("planet") or ""), 0.0), str(item.get("date") or "9999-12-31")),
    )
    selected: list[dict[str, Any]] = []
    seen_planets: set[str] = set()
    for item in ranked:
        planet = str(item.get("planet") or "")
        if planet in seen_planets:
            continue
        selected.append(item)
        seen_planets.add(planet)
        if len(selected) >= limit:
            break
    return sorted(selected, key=lambda item: str(item.get("date") or "9999-12-31"))


def _vedic_gochar_date_card(ingress: dict[str, Any], natal: dict[str, Any]) -> dict[str, Any]:
    """Build a reader-facing date card for a daily-sampled sidereal sign change."""
    day = _safe_iso_date(ingress.get("date"), date(1900, 1, 1))
    planet = str(ingress.get("planet") or "A transiting graha")
    from_sign = str(ingress.get("from_sign") or "the previous sign")
    to_sign = str(ingress.get("to_sign") or "the next sign")
    house_context: list[str] = []
    from_lagna, to_lagna = ingress.get("from_house_lagna"), ingress.get("to_house_lagna")
    from_moon, to_moon = ingress.get("from_house_moon"), ingress.get("to_house_moon")
    if from_lagna and to_lagna:
        house_context.append(
            f"{int(from_lagna)}{_ordinal(int(from_lagna))} to {int(to_lagna)}{_ordinal(int(to_lagna))} house from Lagna"
        )
    if from_moon and to_moon:
        house_context.append(
            f"{int(from_moon)}{_ordinal(int(from_moon))} to {int(to_moon)}{_ordinal(int(to_moon))} house from the Moon"
        )
    if house_context:
        context = "; ".join(house_context)
        focus = f"Review the themes of this transit as its house emphasis shifts ({context})."
    elif natal.get("time_known") is False:
        context = "No natal house shift is assigned because the birth time is unknown."
        focus = "Note the sidereal sign change as general Gochar context; no natal house emphasis is assigned."
    else:
        context = "No house shift is available for this transit."
        focus = "Use the sign change as general Gochar context, not as a degree-exact natal contact."
    return {
        "date": f"{day.day} {day.strftime('%B')} - Gochar sign change",
        "contact": f"{planet} moves from {from_sign} to {to_sign}",
        "natal_context": context,
        "focus": focus,
        "tone": "neutral",
        "gochar_shift": True,
        "_sort_date": day.isoformat(),
    }


def _vedic_gochar_turning_card(ingress: dict[str, Any], natal: dict[str, Any]) -> dict[str, Any]:
    """Build the Section 04 record for a Gochar sign change, not an aspect."""
    date_card = _vedic_gochar_date_card(ingress, natal)
    day = _safe_iso_date(ingress.get("date"), date(1900, 1, 1))
    planet = str(ingress.get("planet") or "The transiting graha")
    to_house = ingress.get("to_house_lagna")
    from_house = ingress.get("from_house_lagna")
    if to_house:
        house_theme = _HOUSE_THEMES.get(int(to_house), "this life area")
        interpretation = (
            f"The daily Gochar scan first places {planet} in {ingress.get('to_sign') or 'its new sign'} "
            f"on {day.day} {day.strftime('%B')}, shifting its Lagna-based emphasis toward {house_theme}. "
            "This is a sign change, not a degree-exact natal aspect."
        )
        if from_house:
            previous_theme = _HOUSE_THEMES.get(int(from_house), "the previous life area")
            interpretation = (
                f"The daily Gochar scan first places {planet} in {ingress.get('to_sign') or 'its new sign'} "
                f"on {day.day} {day.strftime('%B')}. Its Lagna-based emphasis moves from {previous_theme} "
                f"to {house_theme}; this is a sign change, not a degree-exact natal aspect."
            )
        action = f"Review responsibilities connected with {house_theme} as this transit changes sign."
    else:
        interpretation = (
            f"The daily Gochar scan first shows {planet} in {ingress.get('to_sign') or 'its new sign'} "
            f"on {day.day} {day.strftime('%B')}. This marks a sidereal sign change, not a degree-exact natal aspect."
        )
        action = "Use the shift as general context and check it against current circumstances."
    return {
        **date_card,
        "date": f"{day.day} {day.strftime('%B')}",
        "date_note": "Daily Gochar scan date; ingress time not specified",
        "active_window": "",
        "rank_label": "Gochar sign change",
        "tone": "Transit sign change",
        "interpretation": interpretation,
        "practical_action": action,
        "contextual": False,
    }


def _glance_window_label(event: dict[str, Any], profile: dict[str, Any]) -> str:
    tz_name = str(profile.get("timezone") or "UTC")
    try:
        start = date.fromisoformat(str(event.get("start_date")))
        end = date.fromisoformat(str(event.get("end_date")))
    except (ValueError, TypeError):
        return str(event.get("date_label") or "")
    exact = event.get("exact_hit_time_utc")
    if exact:
        try:
            moment = datetime.fromisoformat(str(exact).replace("Z", "+00:00"))
            local_day = moment.astimezone(ZoneInfo(tz_name)).date()
            if (local_day.year, local_day.month) == (start.year, start.month):
                return f"{local_day.day} {local_day.strftime('%B')}"
        except (ValueError, TypeError):
            pass
    month_start = date.fromisoformat(str(profile["month_start"]))
    month_end = date.fromisoformat(str(profile["month_end"]))
    if start <= month_start + timedelta(days=1) and end >= month_end - timedelta(days=1):
        return f"Observed throughout {month_start.strftime('%B')}"
    if start.month == end.month:
        if start == end:
            return f"{start.day} {start.strftime('%B')}"
        return f"Observed {start.day} to {end.day} {end.strftime('%B')}"
    return f"Observed {start.day} {start.strftime('%b')} to {end.day} {end.strftime('%b')}"


def _glance_event_focus(event: dict[str, Any]) -> str:
    house = event.get("natal_house")
    if house is not None:
        return {
            1: "Set one personal priority before reacting to competing demands.",
            2: "Review costs and existing commitments before agreeing to more.",
            3: "Clarify the message and confirm what each person has understood.",
            4: "Agree on one workable home or family responsibility.",
            5: "Make space for a creative or personal interest without overloading the schedule.",
            6: "Choose a realistic work routine and protect time to complete it.",
            7: "Confirm expectations with the people involved before deciding.",
            8: "Check shared costs, responsibilities and terms carefully.",
            9: "Check the time, cost and scope before expanding a longer-term plan.",
            10: "Choose one professional priority and define a manageable next step.",
            11: "Follow up with the people connected to one specific longer-term aim.",
            12: "Protect time for reflection and focused work behind the scenes.",
        }.get(int(house), "Choose one practical next step based on current circumstances.")
    if event.get("natal_target_type") == "angle" or str(event.get("natal_body") or "").casefold() in {"midheaven", "mc"}:
        return "Choose one public or professional priority and communicate it clearly."
    return {
        "Moon": "Pause long enough to notice what you need before responding.",
        "Mercury": "Check details and make the next conversation easy to follow.",
        "Venus": "Be clear about shared expectations and what matters to you.",
        "Mars": "Direct your effort toward one achievable next step.",
        "Jupiter": "Compare a promising idea with the time and resources it needs.",
        "Saturn": "Set a sustainable pace and be explicit about responsibilities.",
    }.get(str(event.get("natal_body") or ""), "Choose one practical next step based on current circumstances.")


def _glance_window_action(event: dict[str, Any]) -> str:
    """Keep the date-card action distinct from the broader theme prose."""
    aspect = str(event.get("aspect") or "").casefold()
    house = event.get("natal_house")
    demanding = aspect in {"square", "opposition", "quincunx"}
    angle = event.get("natal_target_type") == "angle" or str(event.get("natal_body") or "").casefold() in {"midheaven", "mc"}
    if aspect == "conjunction" and str(event.get("natal_body") or "") == "Jupiter":
        return "Notice what feels promising, then check the time and effort it would require."
    if demanding and angle:
        return "Check the evidence and timing before making a visible commitment."
    if demanding and house == 9:
        return "Set a limit on time or cost, and choose when to review the wider plan."
    return _glance_event_focus(event)


def _section01_when(event: dict[str, Any], profile: dict[str, Any]) -> str:
    """Prefer exact local dates, otherwise name the closest sampled day clearly."""
    tz_name = str(profile.get("timezone") or "UTC")
    try:
        month_start = date.fromisoformat(str(profile["month_start"]))
        month_end = date.fromisoformat(str(profile["month_end"]))
    except (KeyError, ValueError, TypeError):
        return str(event.get("date_label") or "")
    local_day = _exact_local_hit_date(event, tz_name)
    if local_day and month_start <= local_day <= month_end:
        return f"{local_day.day} {local_day.strftime('%B')}"
    peak = event.get("_peak_date")
    try:
        peak_day = date.fromisoformat(str(peak)[:10])
    except (ValueError, TypeError):
        peak_day = None
    if peak_day and month_start <= peak_day <= month_end:
        return f"Around {peak_day.day} {peak_day.strftime('%B')}"
    return _glance_window_label(event, profile)


def _section01_contact_label(event: dict[str, Any]) -> str:
    """Use reader-facing aspect verbs in the short Section 01 date cards."""
    transit = str(event.get("transit_body") or "The transit")
    target = str(event.get("natal_body") or "natal chart point")
    aspect = str(event.get("aspect") or "").casefold()
    if aspect == "conjunction":
        return f"{transit} meets your natal {target}"
    verb = {
        "opposition": "opposes", "square": "squares", "trine": "trines",
        "sextile": "forms a sextile to", "quincunx": "forms a quincunx to",
    }.get(aspect)
    return f"{transit} {verb} your natal {target}" if verb else str(event.get("contact_label") or "")


def _section01_date_cards(
    events: list[dict[str, Any]],
    signatures: list[dict[str, Any]],
    raw_events: list[dict[str, Any]],
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Select a short Section 01 date list without changing other event rankings."""
    tz_name = str(profile.get("timezone") or "UTC")
    try:
        month_start = date.fromisoformat(str(profile["month_start"]))
        month_end = date.fromisoformat(str(profile["month_end"]))
    except (KeyError, ValueError, TypeError):
        month_start, month_end = date.min, date.max

    event_by_key = {str(item.get("_key")): item for item in events}
    selected: list[dict[str, Any]] = []
    selected_keys: set[str] = set()

    def add_event(event: dict[str, Any] | None) -> None:
        if not event:
            return
        key = str(event.get("_key") or "")
        if key and key in selected_keys:
            return
        selected.append(event)
        if key:
            selected_keys.add(key)

    # Lead with the contacts that anchor the two strongest direct natal themes.
    # This keeps the month summary tied to the same evidence as its theme cards.
    for signature in signatures[:2]:
        keys = signature.get("evidence_keys") or []
        event = next((event_by_key.get(str(key)) for key in keys if event_by_key.get(str(key))), None)
        add_event(event)

    # Add one exact inner-planet contact to a natal planet when one is available.
    # Aspect type and planetary importance break ties; exactness alone does not
    # make a contact the most meaningful date in the month.
    exact_candidates = []
    aspect_weight = {
        "conjunction": 4.0, "trine": 3.2, "sextile": 2.8,
        "square": 2.0, "opposition": 2.0, "quincunx": 1.5,
    }
    transit_weight = {"Venus": 2.0, "Mercury": 1.5, "Mars": 1.2, "Sun": 1.0}
    natal_weight = {"Jupiter": 1.5, "Saturn": 1.4, "Sun": 1.3, "Moon": 1.3,
                    "Venus": 1.2, "Mars": 1.2, "Mercury": 1.1}
    for event in events:
        transit = str(event.get("transit_body") or "")
        target = str(event.get("natal_body") or "")
        if (
            not event.get("exact_hit_time_utc")
            or transit not in transit_weight
            or target not in natal_weight
            or event.get("natal_target_type") == "angle"
            or event.get("sign_based")
        ):
            continue
        try:
            exact_day = datetime.fromisoformat(
                str(event["exact_hit_time_utc"]).replace("Z", "+00:00")
            ).astimezone(ZoneInfo(tz_name)).date()
        except (ValueError, TypeError):
            continue
        if not month_start <= exact_day <= month_end:
            continue
        if exact_day in {
            date.fromisoformat(str(item.get("_peak_date"))[:10])
            for item in selected
            if item.get("_peak_date")
        }:
            continue
        score = (
            aspect_weight.get(str(event.get("aspect") or "").casefold(), 0.0)
            + transit_weight[transit]
            + natal_weight[target]
            + min(_event_strength(event), 10.0) * 0.08
        )
        exact_candidates.append((score, exact_day.isoformat(), event))
    exact_candidates.sort(key=lambda row: (-row[0], row[1]))
    add_event(next((row[2] for row in exact_candidates if str(row[2].get("_key") or "") not in selected_keys), None))

    # If the chart has no exact personal contact in the month, use another
    # distinct calculated contact rather than implying that no dates exist.
    if len(selected) < 3:
        alternatives = sorted(events, key=lambda item: (_event_strength(item), bool(item.get("exact_hit_time_utc"))), reverse=True)
        add_event(next((item for item in alternatives if str(item.get("_key") or "") not in selected_keys), None))

    cards: list[dict[str, Any]] = []
    for event in selected[:3]:
        cards.append({
            "date": _section01_when(event, profile),
            "contact": _section01_contact_label(event),
            "natal_context": _glance_natal_context(event, profile.get("natal") or {}),
            "focus": _glance_window_action(event),
            "tone": (
                "constructive" if event.get("aspect") in {"trine", "sextile"}
                else "adjustment" if event.get("aspect") in {"square", "opposition", "quincunx"}
                else "neutral"
            ),
            "_sort_date": _section01_when(event, profile),
        })

    # A lunar phase is shown only as calendar context. Its sign and house are
    # attached only when the calculated daily transit record supplies them.
    phase = next((
        item for item in raw_events
        if item.get("event_type") == "lunar_phase"
        and item.get("phase_name") == "new_moon"
        and month_start <= _safe_iso_date(item.get("date"), month_start) <= month_end
    ), None)
    if phase is None:
        phase = next((
            item for item in raw_events
            if item.get("event_type") == "lunar_phase"
            and item.get("phase_name") == "full_moon"
            and month_start <= _safe_iso_date(item.get("date"), month_start) <= month_end
        ), None)
    if phase:
        phase_day = _safe_iso_date(phase.get("date"), month_start)
        phase_name = "New Moon" if phase.get("phase_name") == "new_moon" else "Full Moon"
        same_day_moon = next((
            item for item in raw_events
            if str(item.get("date") or "")[:10] == phase_day.isoformat()
            and item.get("transit_body") == "Moon"
            and item.get("transit_sign")
            and not item.get("event_type")
        ), None)
        sign = str(same_day_moon.get("transit_sign")) if same_day_moon else ""
        house = None
        natal = profile.get("natal") or {}
        if sign and natal.get("time_known") and natal.get("lagna_sign_index") is not None:
            try:
                house = _house_count_from_sign(
                    int(natal["lagna_sign_index"]), _SIGNS.index(sign)
                )
            except ValueError:
                house = None
        if house == 2:
            focus = "Use this calendar marker to review resources and personal priorities."
        elif house:
            focus = f"Use this calendar marker to reflect on { _HOUSE_THEMES.get(house, 'current priorities') }."
        else:
            focus = "Use this calendar marker for reflection; it is not a calculated natal contact."
        contact = f"{phase_name}{f' in {sign}' if sign else ''} (calendar context)"
        cards.append({
            "date": f"{phase_day.day} {phase_day.strftime('%B')}",
            "contact": contact,
            "natal_context": f"{house}{_ordinal(house)} Whole Sign house" if house else "Calendar context only",
            "focus": focus,
            "tone": "neutral",
            "_sort_date": phase_day.isoformat(),
        })

    def card_day(card: dict[str, Any]) -> str:
        value = str(card.get("_sort_date") or "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return value
        match = re.search(r"(\d{1,2})\s+([A-Za-z]+)", value)
        if match:
            try:
                return date(month_start.year, datetime.strptime(match.group(2), "%B").month, int(match.group(1))).isoformat()
            except ValueError:
                pass
        return "9999-12-31"

    cards.sort(key=card_day)
    for card in cards:
        card.pop("_sort_date", None)
    return cards[:4]


def _section01_vedic_date_cards(
    events: list[dict[str, Any]], profile: dict[str, Any]
) -> list[dict[str, Any]]:
    """Pair a small set of graha-drishti periods with dated Gochar sign changes."""
    selected_contacts = _select_vedic_contact_windows(events, profile=profile, limit=2)
    cards: list[dict[str, Any]] = []
    for event in selected_contacts:
        cards.append({
            "date": _glance_window_label(event, profile),
            "contact": event.get("contact_label") or _natural_contact_label(event),
            "natal_context": _glance_natal_context(event, profile.get("natal") or {}),
            "focus": _glance_window_action(event),
            "tone": "neutral",
            "_sort_date": str(event.get("start_date") or "9999-12-31"),
        })
    for ingress in _select_vedic_gochar_ingresses(profile.get("vedic"), limit=2):
        cards.append(_vedic_gochar_date_card(ingress, profile.get("natal") or {}))
    cards.sort(key=lambda item: str(item.get("_sort_date") or "9999-12-31"))
    for item in cards:
        item.pop("_sort_date", None)
    return cards[:4]


def _safe_iso_date(value: Any, fallback: date) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return fallback


def _glance_natal_context(event: dict[str, Any], natal: dict[str, Any]) -> str:
    target = str(event.get("natal_body") or "")
    sign = event.get("natal_sign") or (natal.get("body_by_name") or {}).get(target, {}).get("sign")
    if event.get("natal_target_type") == "angle" or target.casefold() in {"midheaven", "mc", "ascendant", "asc"}:
        angle = "Midheaven" if target.casefold() in {"midheaven", "mc"} else "Ascendant"
        return f"{angle} in {sign}" if sign else angle
    label = f"Natal {target}" if target else "Natal chart"
    if sign:
        label += f" in {sign}"
    if event.get("natal_house") is not None:
        label += f", house {event['natal_house']}"
    return label


def _glance_evidence_sentence(event: dict[str, Any] | None, natal: dict[str, Any]) -> str:
    """Turn the selected contact and natal placement into one readable fact sentence."""
    if not event:
        return ""
    transit = str(event.get("transit_body") or "The transit")
    target = str(event.get("natal_body") or "natal point")
    sign = event.get("natal_sign") or (natal.get("body_by_name") or {}).get(target, {}).get("sign")
    house = event.get("natal_house")
    if event.get("sign_based"):
        number = int(event.get("aspect_number") or 7)
        ordinal = f"{number}{_ordinal(number)}-sign"
        placement = f" in {sign}" if sign else ""
        if house:
            placement += f" in your {house}{_ordinal(int(house))} house"
        return f"{transit}'s {ordinal} aspect reaches your natal {target}'s sign{placement}."

    target_key = target.replace(" ", "").casefold()
    if target_key in {"midheaven", "mc", "ascendant", "asc", "descendant", "desc", "ic"}:
        point = "Midheaven" if target_key in {"midheaven", "mc"} else "Ascendant" if target_key in {"ascendant", "asc"} else target.title()
        suffix = f" in {sign}" if sign else ""
        relation = {
            "conjunction": "conjoins", "opposition": "opposes", "square": "squares",
            "trine": "trines", "sextile": "forms a sextile to", "quincunx": "forms a quincunx to",
        }.get(str(event.get("aspect") or "").casefold(), "contacts")
        return f"{transit} {relation} your natal {point}{suffix}."

    aspect = str(event.get("aspect") or "contact").casefold()
    if aspect == "conjunction":
        contact = f"{transit} is conjunct your natal {target}"
    elif aspect == "opposition":
        contact = f"{transit} opposes your natal {target}"
    elif aspect == "square":
        contact = f"{transit} squares your natal {target}"
    elif aspect == "trine":
        contact = f"{transit} trines your natal {target}"
    elif aspect == "sextile":
        contact = f"{transit} forms a sextile to your natal {target}"
    elif aspect == "quincunx":
        contact = f"{transit} forms a quincunx to your natal {target}"
    else:
        contact = f"{transit} contacts your natal {target}"
    if sign:
        contact += f" in {sign}"
    if house:
        contact += f" in your {house}{_ordinal(int(house))} house"
    return contact + "."


def _glance_framing(event: dict[str, Any] | None, *, role: str, vedic_mode: bool) -> tuple[str, str]:
    if not event:
        if role == "opening":
            return "A theme to use deliberately", "Choose one current priority and give it a manageable next step."
        return "What to keep in view", "Review your time, resources and responsibilities before adding commitments."
    house = event.get("natal_house")
    theme = _HOUSE_THEMES.get(house, "the chart theme involved") if house else (
        "career direction" if str(event.get("natal_body") or "").casefold() in {"midheaven", "mc"}
        else "the personal theme involved"
    )
    aspect = str(event.get("aspect") or "").casefold()
    target = str(event.get("natal_body") or "")
    if vedic_mode:
        title = "A theme to develop" if role == "opening" else "What to keep in view"
        if role == "opening":
            sentence = f"Use {theme} as the focus for one deliberate choice. Confirm what information or support is available, then set a practical next step."
        else:
            sentence = f"Review how {theme} fits your present obligations and resources. This sign-based period is broad context, not evidence that an event will happen."
    elif role == "opening":
        title = "A constructive theme to use"
        if target == "Mercury":
            sentence = "Patient effort can help organize ideas and make longer-term plans clearer. Build on one useful conversation with a defined next step."
        elif target == "Sun":
            sentence = "A clear sense of purpose can help focus your effort. Choose one priority and give it a realistic amount of time."
        elif target == "Moon":
            sentence = "Steady support can make it easier to respond thoughtfully to changing needs. Keep one helpful routine or conversation consistent."
        elif house in {2, 8}:
            sentence = "Cooperation can help clarify shared priorities and resources. Use the opening to agree on practical terms and responsibilities."
        elif house in {10, 11}:
            sentence = "Consistent effort can help turn a professional or longer-term aim into a workable plan. Choose one step and identify who can support it."
        else:
            sentence = f"This cooperative contact can help you work constructively with {theme}. {_glance_event_focus(event)}"
    else:
        title = "What deserves care"
        if aspect in {"square", "opposition", "quincunx"} and house == 10 and target == "Venus":
            sentence = "If professional responsibilities expand, review how recognition, value and workload are balanced. Check that the terms fit before committing."
        elif aspect in {"square", "opposition", "quincunx"} and house == 9:
            sentence = "Longer-range ambitions may need to be weighed against limits on time, cost or effort. Decide what can realistically move now and what can wait."
        elif aspect in {"square", "opposition", "quincunx"} and house == 10:
            sentence = "Expansion can increase expectations around professional responsibilities. Check whether the terms, workload and available support fit before agreeing to more."
        elif aspect in {"square", "opposition", "quincunx"} and target == "Moon":
            sentence = "Emotional needs and external demands may be harder to balance at once. Leave time to consider what is being asked before responding."
        elif aspect in {"square", "opposition", "quincunx"}:
            sentence = f"A demanding contact may put {theme} under review. {_glance_event_focus(event)}"
        else:
            sentence = f"This contact brings {theme} into focus. {_glance_event_focus(event)}"
    return title, sentence


def _select_distinct_windows(events: list[dict[str, Any]], limit: int, *, max_per_body: int = 2, max_per_house: int = 2) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    body_counts: dict[str, int] = {}
    house_counts: dict[Any, int] = {}
    for event in sorted(events, key=_event_strength, reverse=True):
        body = str(event.get("transit_body") or "")
        house = event.get("natal_house")
        if body_counts.get(body, 0) >= max_per_body:
            continue
        if house is not None and house_counts.get(house, 0) >= max_per_house:
            continue
        selected.append(event)
        body_counts[body] = body_counts.get(body, 0) + 1
        if house is not None:
            house_counts[house] = house_counts.get(house, 0) + 1
        if len(selected) >= limit:
            break
    return selected


def _placement_label(body: dict[str, Any], natal: dict[str, Any]) -> str:
    text = f"{body.get('name')} in {body.get('sign')}"
    if body.get("house") is not None:
        text += f", house {body['house']}"
    return text


def _sampled_event_bounds(event: dict[str, Any]) -> tuple[date, date] | None:
    """Read the local-calendar sample range attached to a grouped contact."""
    try:
        start_raw = event.get("start_date") or event.get("_peak_date")
        end_raw = event.get("end_date") or event.get("_peak_date")
        return date.fromisoformat(str(start_raw)[:10]), date.fromisoformat(str(end_raw)[:10])
    except (TypeError, ValueError):
        return None


def _assign_weekly_evidence(
    weeks: list[dict[str, Any]], events: list[dict[str, Any]], *, limit: int = 3,
    include_overlap_context: bool = False,
) -> list[list[dict[str, Any]]]:
    """Assign each calculated contact to one weekly window, then rank locally."""
    buckets: list[list[dict[str, Any]]] = [[] for _ in weeks]
    ongoing_sign_context: list[dict[str, Any]] = []
    parsed_weeks = [
        (date.fromisoformat(item["start_date"]), date.fromisoformat(item["end_date"]))
        for item in weeks
    ]
    for event in events:
        try:
            if event.get("_peak_date"):
                anchor = date.fromisoformat(str(event["_peak_date"])[:10])
            elif event.get("start_date") and event.get("end_date"):
                start = date.fromisoformat(str(event["start_date"])[:10])
                end = date.fromisoformat(str(event["end_date"])[:10])
                anchor = start + timedelta(days=(end - start).days // 2)
            else:
                raw = str(event.get("date") or event.get("date_label") or "")
                match = re.search(r"(\d{1,2})\s+([A-Za-z]{3})", raw)
                if not match:
                    continue
                anchor = date(
                    parsed_weeks[0][0].year,
                    datetime.strptime(match.group(2), "%b").month,
                    int(match.group(1)),
                )
        except (ValueError, TypeError):
            continue
        if event.get("sign_based") and event.get("start_date") and event.get("end_date"):
            try:
                range_start = date.fromisoformat(str(event["start_date"])[:10])
                range_end = date.fromisoformat(str(event["end_date"])[:10])
                if (range_end - range_start).days > 10:
                    # Keep sustained Vedic sign links distinct from short weekly
                    # activations. They can support a weekly discussion once,
                    # labeled as continuing context rather than a timed peak.
                    ongoing_sign_context.append(event)
                    continue
            except (TypeError, ValueError):
                continue
        for index, (begin, finish) in enumerate(parsed_weeks):
            if begin <= anchor <= finish:
                buckets[index].append(event)
                break

    if ongoing_sign_context and weeks:
        ongoing_ranked = sorted(
            ongoing_sign_context,
            key=lambda item: (
                -_event_strength(item),
                str(item.get("natal_house") or "99"),
                str(item.get("natal_body") or ""),
                str(item.get("transit_body") or ""),
            ),
        )
        assigned_context: set[str] = set()
        assigned_context_topics: set[str] = set()
        target_count = min(2, limit)
        # Use each sustained relationship at most once and only in a week that
        # overlaps its observed start/end dates. This prevents an ingress that
        # begins mid-month from appearing in earlier weekly evidence.
        for bucket, (begin, finish) in zip(buckets, parsed_weeks):
            if len(bucket) >= target_count:
                continue
            local_topics = {
                str(item.get("natal_house") or item.get("natal_house_theme") or item.get("natal_body") or "")
                for item in bucket
            }
            local_targets = {
                _reader_planet_name(item.get("natal_body")).casefold()
                for item in bucket if item.get("natal_body")
            }
            for prefer_month_new_topic in (True, False):
                for prefer_new_topic_in_week in (True, False):
                    for event in ongoing_ranked:
                        key = str(event.get("_key") or id(event))
                        if key in assigned_context or len(bucket) >= target_count:
                            continue
                        bounds = _sampled_event_bounds(event)
                        if not bounds or bounds[1] < begin or bounds[0] > finish:
                            continue
                        if _weekly_planet_phrase(event.get("transit_body")) == _weekly_planet_phrase(event.get("natal_body")):
                            continue
                        topic = str(
                            event.get("natal_house") or event.get("natal_house_theme")
                            or event.get("natal_body") or ""
                        )
                        if prefer_month_new_topic and topic and topic in assigned_context_topics:
                            continue
                        if prefer_new_topic_in_week and topic and topic in local_topics:
                            continue
                        target_body = _reader_planet_name(event.get("natal_body")).casefold()
                        if prefer_new_topic_in_week and target_body and target_body in local_targets:
                            continue
                        background_event = dict(event)
                        background_event["_weekly_background"] = True
                        bucket.append(background_event)
                        assigned_context.add(key)
                        if topic:
                            local_topics.add(topic)
                            assigned_context_topics.add(topic)
                        if target_body:
                            local_targets.add(target_body)
                    if len(bucket) >= target_count:
                        break
                if len(bucket) >= target_count:
                    break

    output: list[list[dict[str, Any]]] = []
    for bucket in buckets:
        ranked = sorted(
            bucket,
            key=lambda item: (
                bool(item.get("_weekly_background")),
                -_event_strength(item),
                str(item.get("_peak_date") or item.get("start_date") or "9999-12-31"),
                str(item.get("natal_body") or ""),
            ),
        )
        chosen: list[dict[str, Any]] = []
        seen_topics: set[str] = set()
        # Prefer a spread of chart areas before filling by contact strength.
        for event in ranked:
            topic = str(event.get("natal_house") or event.get("natal_house_theme") or event.get("natal_body") or "")
            if topic and topic in seen_topics:
                continue
            chosen.append(event)
            if topic:
                seen_topics.add(topic)
            if len(chosen) >= limit:
                break
        if len(chosen) < limit:
            chosen_keys = {str(item.get("_key") or id(item)) for item in chosen}
            for event in ranked:
                key = str(event.get("_key") or id(event))
                if key in chosen_keys:
                    continue
                chosen.append(event)
                chosen_keys.add(key)
                if len(chosen) >= limit:
                    break
        output.append(chosen)

    if not include_overlap_context:
        return output

    # A pair can share sampled dates even when its peak dates fall in adjacent
    # weekly buckets. Place that pair together once in the week containing the
    # middle of its shared interval, marking any copied factor as overlap
    # context so it is not presented as a new exact event in that week.
    selected_by_key: dict[str, dict[str, Any]] = {}
    for bucket in output:
        for event in bucket:
            key = str(event.get("_key") or id(event))
            selected_by_key.setdefault(key, event)
    selected_events = list(selected_by_key.items())
    overlap_pairs_by_week: dict[int, list[tuple[float, str, str, date, date]]] = {}
    for index, (first_key, first) in enumerate(selected_events):
        first_bounds = _sampled_event_bounds(first)
        if not first_bounds:
            continue
        for second_key, second in selected_events[index + 1:]:
            second_bounds = _sampled_event_bounds(second)
            if not second_bounds:
                continue
            shared_start = max(first_bounds[0], second_bounds[0])
            shared_end = min(first_bounds[1], second_bounds[1])
            if shared_start > shared_end:
                continue
            midpoint = shared_start + timedelta(days=(shared_end - shared_start).days // 2)
            week_index = next((
                i for i, (begin, finish) in enumerate(parsed_weeks)
                if begin <= midpoint <= finish
            ), None)
            if week_index is None:
                continue
            overlap_pairs_by_week.setdefault(week_index, []).append((
                _event_strength(first) + _event_strength(second),
                first_key, second_key, shared_start, shared_end,
            ))
    for week_index, pairs in overlap_pairs_by_week.items():
        pairs.sort(key=lambda pair: (-pair[0], -(pair[4] - pair[3]).days, pair[1], pair[2]))
        _score, first_key, second_key, shared_start, shared_end = pairs[0]
        current = output[week_index]
        current_by_key = {str(item.get("_key") or id(item)): item for item in current}
        pair_items: list[dict[str, Any]] = []
        for key in (first_key, second_key):
            item = current_by_key.get(key) or selected_by_key[key]
            if key not in current_by_key:
                item = dict(item)
                item["_weekly_overlap_context"] = True
                item["_weekly_overlap_start"] = shared_start.isoformat()
                item["_weekly_overlap_end"] = shared_end.isoformat()
            pair_items.append(item)
        pair_keys = {first_key, second_key}
        remaining = [
            item for item in current
            if str(item.get("_key") or id(item)) not in pair_keys
        ]
        output[week_index] = (pair_items + remaining)[:max(2, limit)]
    return output


def _weekly_theme_phrase(event: dict[str, Any]) -> str:
    topics = {
        1: "self-direction", 2: "personal resources", 3: "communication",
        4: "household responsibilities", 5: "creative work", 6: "daily routines",
        7: "agreements", 8: "shared obligations", 9: "long-range plans",
        10: "public role", 11: "networks", 12: "behind-the-scenes work",
    }
    try:
        house = int(event.get("natal_house"))
    except (TypeError, ValueError):
        house = 0
    if house in topics:
        return topics[house]
    target = str(event.get("natal_body") or "")
    angle_topics = {
        "Midheaven": "public role", "MC": "public role",
        "Ascendant": "self-direction", "ASC": "self-direction",
    }
    if target in angle_topics:
        return angle_topics[target]
    return {
        "Sun": "purpose", "Moon": "personal needs", "Mercury": "communication",
        "Venus": "values", "Mars": "initiative", "Jupiter": "growth",
        "Saturn": "responsibility", "Uranus": "change", "Neptune": "ideals",
        "Pluto": "deep change", "Chiron": "sensitive learning",
        "TrueNode": "long-term direction", "MeanNode": "long-term direction",
        "North Node": "long-term direction", "South Node": "past patterns",
    }.get(target, "personal priorities")


def _weekly_focus_topic(event: dict[str, Any]) -> str:
    """Return a short, reader-facing topic for weekly titles and prose."""
    topics = {
        1: "self-direction", 2: "resources and personal priorities",
        3: "communication and learning", 4: "home and family",
        5: "creative plans", 6: "workload and routines",
        7: "agreements and partnerships", 8: "shared responsibilities",
        9: "study and longer-range plans", 10: "professional direction",
        11: "networks and long-term aims", 12: "private work and recovery",
    }
    try:
        house = int(event.get("natal_house"))
    except (TypeError, ValueError):
        house = 0
    if house in topics:
        return topics[house]
    target = _reader_planet_name(event.get("natal_body"))
    if target in {"Midheaven", "MC"}:
        return "professional direction"
    if target in {"Ascendant", "ASC"}:
        return "self-direction"
    return _weekly_theme_phrase(event)


def _vedic_week_gochar_shift(profile: dict[str, Any], week: dict[str, Any]) -> dict[str, Any] | None:
    """Return the most consequential calculated Vedic sign change in a week."""
    vedic = profile.get("vedic") or {}
    try:
        start = date.fromisoformat(str(week["start_date"])[:10])
        end = date.fromisoformat(str(week["end_date"])[:10])
    except (KeyError, TypeError, ValueError):
        return None
    importance = {"Saturn": 4.0, "Jupiter": 3.8, "Mars": 3.5, "Rahu": 2.0, "Ketu": 1.8}
    candidates = []
    for item in vedic.get("gochar_ingresses") or []:
        try:
            ingress_day = date.fromisoformat(str(item.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        if start <= ingress_day <= end:
            candidates.append(item)
    return max(
        candidates,
        key=lambda item: (importance.get(str(item.get("planet") or ""), 0.0), str(item.get("date") or "")),
        default=None,
    )


def _vedic_gochar_week_copy(
    ingress: dict[str, Any], evidence: list[dict[str, Any]],
) -> tuple[str, str, str]:
    """Write a weekly interpretation around a dated Gochar sign change."""
    planet = str(ingress.get("planet") or "The transiting graha")
    day = _safe_iso_date(ingress.get("date"), date(1900, 1, 1))
    from_house = ingress.get("from_house_lagna")
    to_house = ingress.get("to_house_lagna")
    from_theme = _HOUSE_THEMES.get(int(from_house), "the previous area") if from_house else None
    to_theme = _HOUSE_THEMES.get(int(to_house), "a new area") if to_house else None
    from_to = None
    if from_theme and to_theme:
        from_to = f"from {from_theme} toward {to_theme}"
        short_topics = {
            1: "self-direction", 2: "resources", 3: "communication", 4: "home and family",
            5: "creative plans", 6: "daily work", 7: "agreements", 8: "shared commitments",
            9: "wider plans", 10: "career responsibilities", 11: "networks", 12: "private work",
        }
        from_short = short_topics.get(int(from_house), from_theme)
        to_short = short_topics.get(int(to_house), to_theme)
        focus = f"Adjust plans as {planet} shifts from {from_short} to {to_short}"
    else:
        focus = f"Review priorities after {planet}'s sign change"

    if from_to:
        interpretation = (
            f"The daily Gochar scan first records {planet} in {ingress.get('to_sign') or 'its new sign'} "
            f"on {day.day} {day.strftime('%B')}, shifting its Lagna-based emphasis {from_to}."
        )
    else:
        interpretation = (
            f"The daily Gochar scan first records {planet} in {ingress.get('to_sign') or 'its new sign'} "
            f"on {day.day} {day.strftime('%B')}. Treat this as a sidereal sign change, not a degree-exact natal contact."
        )

    related = None
    for item in evidence:
        bounds = _sampled_event_bounds(item)
        if (
            _reader_planet_name(item.get("transit_body")).casefold()
            == _reader_planet_name(planet).casefold()
            and bounds and bounds[0] <= day <= bounds[1]
        ):
            related = item
            break
    if related:
        target = _reader_planet_name(related.get("natal_body") or "a natal graha")
        topic = _weekly_focus_topic(related)
        interpretation += (
            f" The week's calculated link from {planet} to natal {target} also involves {topic}; "
            "clarify expectations before taking on another commitment."
        )
    else:
        interpretation += " Use the shift to review current responsibilities and make expectations explicit."

    if to_house == 7:
        action = "Confirm roles, expectations and timing with the people involved."
    elif to_house == 10:
        action = "Review the responsibilities attached to one current professional commitment."
    elif to_house == 8:
        action = "Clarify shared costs, responsibilities or terms before agreeing to a change."
    elif to_house == 3:
        action = "Put one important conversation, message or learning task into a clear next step."
    else:
        action = "Name the main responsibility in focus and agree on one manageable next step."
    return focus, interpretation, action


def _vedic_contact_week_copy(evidence: list[dict[str, Any]]) -> tuple[str, str]:
    """Explain this week's selected Vedic contacts through their natal houses."""
    role = {
        "Sun": "purpose and self-expression", "Moon": "emotional needs and responses",
        "Mercury": "thinking and communication", "Venus": "values and cooperation",
        "Mars": "initiative and effort", "Jupiter": "growth and perspective",
        "Saturn": "responsibility and sustained effort", "Rahu": "ambition and unfamiliar aims",
        "Ketu": "review and release",
    }
    clauses = []
    topics: list[str] = []
    lead_house = None
    for item in evidence[:2]:
        transit = _reader_planet_name(item.get("transit_body") or "The transiting graha")
        target = _reader_planet_name(item.get("natal_body") or "natal graha")
        house = item.get("natal_house")
        house_theme = str(item.get("natal_house_theme") or "the natal chart")
        transit_role = role.get(transit, _weekly_planet_phrase(transit))
        target_role = role.get(target, _weekly_planet_phrase(target))
        clause = (
            f"{transit}'s sign-based link to natal {target} connects {transit_role} "
            f"with {target_role}"
        )
        if house is not None and house_theme:
            clause += f" through themes of {house_theme}"
        clauses.append(clause)
        topic = _weekly_focus_topic(item)
        if topic.casefold() not in {value.casefold() for value in topics}:
            topics.append(topic)
        if lead_house is None:
            lead_house = house

    if len(clauses) == 1:
        interpretation = clauses[0] + f". This makes {topics[0]} a useful theme to review this week."
    elif len(clauses) >= 2:
        interpretation = (
            clauses[0] + "; " + clauses[1] + ". Together, they connect "
            + (f"{topics[0]} with {topics[1]}" if len(topics) > 1 else topics[0])
            + "; choose a priority that fits your available time and support."
        )
    else:
        interpretation = "No distinct sign-based natal relationship is selected for this interval."

    actions = {
        1: "Name one personal priority and the first practical step toward it.",
        2: "Review one resource or spending decision against your current needs.",
        3: "Clarify one important message, learning task or conversation before moving ahead.",
        4: "Agree on one workable home or family responsibility and who will handle it.",
        5: "Give one creative or personal project a realistic time and scope.",
        6: "Check the week's workload and adjust one routine that is difficult to sustain.",
        7: "Confirm roles, expectations and timing with the people involved.",
        8: "Clarify shared costs, responsibilities or terms before making a commitment.",
        9: "Choose one longer-range goal and list the time, cost and support it requires.",
        10: "Check one public or professional responsibility against your capacity and deadlines.",
        11: "Follow up with one useful contact or group connected to a longer-term aim.",
        12: "Protect time for focused work and recovery before adding another task.",
    }
    return interpretation, actions.get(int(lead_house), "Set one manageable priority and confirm the support it requires.") if lead_house else "Set one manageable priority and confirm the support it requires."


def _vedic_no_new_contact_week_copy(
    profile: dict[str, Any], week: dict[str, Any], index: int,
) -> tuple[str, str, str]:
    """Describe a quiet week or the month-end handoff without inventing a transit."""
    events = profile.get("evidence_windows") or []
    try:
        week_start = date.fromisoformat(str(week["start_date"])[:10])
        week_end = date.fromisoformat(str(week["end_date"])[:10])
        month_end = date.fromisoformat(str(profile.get("month_end")))
    except (TypeError, ValueError):
        week_start = week_end = month_end = date.min
    active = []
    for event in events:
        bounds = _sampled_event_bounds(event)
        if bounds and bounds[0] <= week_end and bounds[1] >= week_start:
            active.append(event)
    active.sort(key=lambda item: (-_turning_point_rank(item), str(item.get("natal_body") or "")))
    active = active[:2]
    month_name = month_end.strftime("%B") if month_end != date.min else "the month"
    last_week = index == len(profile.get("weeks") or []) - 1

    if last_week:
        focus = f"Close {month_name} with a clear carry-forward"
        if active:
            themes = []
            for event in active:
                theme = _weekly_focus_topic(event)
                if theme.casefold() not in {item.casefold() for item in themes}:
                    themes.append(theme)
            theme_text = " alongside ".join(themes[:2])
            interpretation = (
                f"No new sign-based relationship is selected for these closing days. The month's ongoing "
                f"contacts keep {theme_text} in view through {month_end.day} {month_name}; use this week to note "
                "what has become clearer and what still needs a decision."
            )
        else:
            interpretation = (
                f"No new sign-based relationship is selected for these closing days. Review what changed during "
                f"{month_name}, then carry one unresolved decision into April with a date to revisit it."
            )
        action = "Carry one open decision into April with its next step and a date to review it."
        return focus, interpretation, action

    if active:
        event = active[0]
        topic = _weekly_focus_topic(event)
        transit = _reader_planet_name(event.get("transit_body") or "The transiting graha")
        target = _reader_planet_name(event.get("natal_body") or "a natal graha")
        focus = f"Check how {topic} is developing"
        interpretation = (
            f"No new sign-based relationship is selected for this interval. The continuing {transit} link to "
            f"your natal {target} keeps {topic} as background, rather than marking a fresh weekly activation. "
            "Use these days to check what is workable before adding another commitment."
        )
        action = f"Review one current commitment connected with {topic} and decide what can wait."
        return focus, interpretation, action

    next_ingress = None
    for ingress in (profile.get("vedic") or {}).get("gochar_ingresses") or []:
        try:
            ingress_day = date.fromisoformat(str(ingress.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        if ingress_day > week_end:
            next_ingress = ingress
            break
    if next_ingress:
        day = _safe_iso_date(next_ingress.get("date"), date(1900, 1, 1))
        planet = str(next_ingress.get("planet") or "A graha")
        focus = f"Prepare for the next {planet} sign change"
        interpretation = (
            f"No distinct sign-based natal relationship is selected for this interval. The next calculated Gochar "
            f"shift is {planet}'s sign change, first observed on {day.day} {day.strftime('%B')}; use this week to "
            "finish current priorities before reassessing them."
        )
    else:
        focus = "Finish current priorities before adding more"
        interpretation = (
            "No new sign-based relationship is selected for this interval. Use the quieter stretch to finish one "
            "existing priority and note what still needs a decision."
        )
    return focus, interpretation, "Close one current task and note the next decision it depends on."


def _vedic_week_gochar_factor(ingress: dict[str, Any]) -> dict[str, Any]:
    """Prepare a weekly evidence line for a daily-scanned, not exact, sign change."""
    day = _safe_iso_date(ingress.get("date"), date(1900, 1, 1))
    context = []
    if ingress.get("from_house_lagna") and ingress.get("to_house_lagna"):
        context.append(
            f"{int(ingress['from_house_lagna'])}{_ordinal(int(ingress['from_house_lagna']))} to "
            f"{int(ingress['to_house_lagna'])}{_ordinal(int(ingress['to_house_lagna']))} house from Lagna"
        )
    if ingress.get("from_house_moon") and ingress.get("to_house_moon"):
        context.append(
            f"{int(ingress['from_house_moon'])}{_ordinal(int(ingress['from_house_moon']))} to "
            f"{int(ingress['to_house_moon'])}{_ordinal(int(ingress['to_house_moon']))} house from the Moon"
        )
    return {
        "date": f"Daily Gochar scan: {day.day} {day.strftime('%b')}",
        "contact": (
            f"{ingress.get('planet') or 'A graha'} changes sign from "
            f"{ingress.get('from_sign') or 'the previous sign'} to {ingress.get('to_sign') or 'the next sign'}"
        ),
        "natal_context": "; ".join(context) or "No natal house shift assigned",
        "gochar_shift": True,
        "tone": "neutral",
    }


def _weekly_planet_phrase(body: Any) -> str:
    return {
        "Sun": "purpose", "Moon": "emotional needs", "Mercury": "communication",
        "Venus": "personal values", "Mars": "initiative", "Jupiter": "growth",
        "Saturn": "responsibilities", "Uranus": "change", "Neptune": "ideals",
        "Pluto": "deep change", "Chiron": "a sensitive concern",
        "TrueNode": "long-term direction", "MeanNode": "long-term direction",
        "North Node": "long-term direction", "South Node": "past patterns",
        "Midheaven": "professional direction", "MC": "professional direction",
        "Ascendant": "self-direction", "ASC": "self-direction",
    }.get(str(body or ""), "personal priorities")


def _weekly_planning_stage(
    index: int, count: int, evidence: list[dict[str, Any]], system: str
) -> str:
    """Name the planning job for a window without making it an event prediction."""
    # Labels describe how to use each window, rather than scoring its astrology.
    # Explicit sequences prevent adjacent weeks from repeating the same label.
    sequences = {
        1: ("Consider",),
        2: ("Prepare", "Review"),
        3: ("Prepare", "Care", "Review"),
        4: ("Prepare", "Opportunity", "Care", "Review"),
        5: ("Prepare", "Opportunity", "Balance", "Care", "Review"),
    }
    if count in sequences:
        return sequences[count][index]
    if index == 0:
        return "Prepare"
    if index == count - 1:
        return "Review"
    tones = {_event_polarity(item, system) for item in evidence}
    if "supportive" in tones and "demanding" in tones:
        return "Balance"
    if "demanding" in tones:
        return "Care"
    if "supportive" in tones:
        return "Opportunity"
    return "Consider"


def _weekly_focus_title(
    evidence: list[dict[str, Any]], index: int, used: set[str], system: str
) -> str:
    if not evidence:
        candidates = [
            "Set up the next priority",
            "Make space for one useful step",
            "Check what needs attention",
            "Review what is working",
        ]
    else:
        lead = evidence[0]
        topic = _weekly_focus_topic(lead)
        body = _reader_planet_name(lead.get("transit_body"))
        polarity = _event_polarity(lead, system)
        vedic_context = system == "vedic" or bool(lead.get("sign_based"))
        other_topics = [
            value for value in dict.fromkeys(_weekly_focus_topic(item) for item in evidence[1:])
            if value.casefold() != topic.casefold()
        ]
        if vedic_context:
            # Vedic month-long sign aspects often share one natal house theme.
            # Name the actual transit/target relationship in each title so the
            # weeks remain distinct without pretending the backdrop changes.
            natal_theme = _weekly_planet_phrase(_reader_planet_name(lead.get("natal_body")))
            vedic_templates = {
                "Jupiter": "Let growth support {natal_theme} in {topic}",
                "Saturn": "Give {natal_theme} a steadier structure in {topic}",
                "Mars": "Direct initiative toward {natal_theme} in {topic}",
                "Mercury": "Use clear communication to support {natal_theme} in {topic}",
                "Venus": "Bring cooperation to {natal_theme} in {topic}",
                "Sun": "Bring {natal_theme} into focus in {topic}",
                "Moon": "Make room for needs tied to {natal_theme} in {topic}",
                "Uranus": "Allow change to reshape {natal_theme} in {topic}",
                "Neptune": "Clarify ideals around {natal_theme} in {topic}",
                "Pluto": "Review how influence affects {natal_theme} in {topic}",
                "Chiron": "Attend to a sensitive concern around {natal_theme} in {topic}",
            }
            candidates = [vedic_templates.get(body, "Keep {natal_theme} in view in {topic}").format(
                natal_theme=natal_theme, topic=topic
            )]
            if other_topics:
                candidates.append(f"Balance {natal_theme} in {topic} with {other_topics[0]}")
        else:
            candidates = []
        title_templates = {
            "Mercury": {
                "supportive": "Use clear communication for {topic}",
                "demanding": "Clarify conversations about {topic}",
                "default": "Check details related to {topic}",
            },
            "Venus": {
                "supportive": "Strengthen agreements around {topic}",
                "demanding": "Review expectations around {topic}",
                "default": "Make expectations clear around {topic}",
            },
            "Mars": {
                "supportive": "Direct effort toward {topic}",
                "demanding": "Pace effort around {topic}",
                "default": "Choose one active step for {topic}",
            },
            "Sun": {
                "supportive": "Build purpose around {topic}",
                "demanding": "Set a clear priority for {topic}",
                "default": "Bring {topic} into focus",
            },
            "Jupiter": {
                "supportive": "Develop {topic} at a workable pace",
                "demanding": "Check capacity before expanding {topic}",
                "default": "Review the scope of {topic}",
            },
            "Saturn": {
                "supportive": "Build steady progress in {topic}",
                "demanding": "Set realistic limits around {topic}",
                "default": "Define responsibilities for {topic}",
            },
            "Moon": {
                "supportive": "Respond to needs within {topic}",
                "demanding": "Make room for changing needs in {topic}",
                "default": "Notice what needs attention in {topic}",
            },
            "Uranus": {
                "supportive": "Try a considered change in {topic}",
                "demanding": "Leave room to revise {topic}",
                "default": "Review what is changing in {topic}",
            },
            "Neptune": {
                "supportive": "Give an ideal a practical form in {topic}",
                "demanding": "Check assumptions about {topic}",
                "default": "Bring more clarity to {topic}",
            },
            "Pluto": {
                "supportive": "Use focused effort to reshape {topic}",
                "demanding": "Review control and boundaries in {topic}",
                "default": "Look beneath the surface of {topic}",
            },
            "Chiron": {
                "supportive": "Build confidence through {topic}",
                "demanding": "Handle a sensitive issue in {topic} with care",
                "default": "Give a sensitive issue in {topic} attention",
            },
        }
        if not candidates:
            templates = title_templates.get(body, {
                "supportive": "Build on {topic}",
                "demanding": "Review {topic} before committing more",
                "default": "Keep {topic} in view",
            })
            template = templates.get(polarity, templates["default"])
            candidates = [template.format(topic=topic)]
        # A second chart area can distinguish repeated house topics without
        # inventing a new forecast theme.
        if other_topics:
            secondary = other_topics[0]
            if vedic_context:
                candidates.append(f"Keep {secondary} in view while working with {natal_theme}")
            else:
                candidates.extend([
                    f"{template.format(topic=topic)} alongside {secondary}",
                    f"Keep {secondary} in view while addressing {topic}",
                ])
        if vedic_context:
            natal_theme = _weekly_planet_phrase(_reader_planet_name(lead.get("natal_body")))
            candidates.extend([
                f"Use {natal_theme} to guide {topic}",
                f"Keep {natal_theme} in view while addressing {topic}",
            ])
        if other_topics and any(topic.casefold() in previous for previous in used):
            candidates.insert(0, f"Balance {topic} with {other_topics[0]}")
    for candidate in candidates:
        if candidate.casefold() not in used:
            return candidate
    suffixes = ("with care", "one step at a time", "before adding more")
    return f"{candidates[0]} {suffixes[index % len(suffixes)]}"


def _weekly_overlapping_pairs(
    evidence: list[dict[str, Any]], week: dict[str, Any]
) -> list[tuple[dict[str, Any], dict[str, Any], date, date]]:
    """Find selected contact pairs whose observed windows intersect this week."""
    try:
        week_start = date.fromisoformat(str(week["start_date"])[:10])
        week_end = date.fromisoformat(str(week["end_date"])[:10])
    except (KeyError, TypeError, ValueError):
        return []

    pairs: list[tuple[dict[str, Any], dict[str, Any], date, date]] = []
    for index, first in enumerate(evidence):
        first_range = _sampled_event_bounds(first)
        if not first_range:
            continue
        for second in evidence[index + 1:]:
            second_range = _sampled_event_bounds(second)
            if not second_range:
                continue
            overlap_start = max(first_range[0], second_range[0], week_start)
            overlap_end = min(first_range[1], second_range[1], week_end)
            if overlap_start <= overlap_end:
                pairs.append((first, second, overlap_start, overlap_end))
    pairs.sort(key=lambda pair: (
        -(_event_strength(pair[0]) + _event_strength(pair[1])),
        -(pair[3] - pair[2]).days,
        str(pair[0].get("_peak_date") or ""),
        str(pair[1].get("_peak_date") or ""),
    ))
    return pairs


def _weekly_overlap_summary(
    first: dict[str, Any], second: dict[str, Any], system: str
) -> str:
    """Explain how an actually overlapping pair combines, without predicting outcomes."""
    first_topic = _weekly_overlap_topic(first)
    second_topic = _weekly_overlap_topic(second)
    same_topic = first_topic.casefold() == second_topic.casefold()
    first_background = bool(first.get("_weekly_background"))
    second_background = bool(second.get("_weekly_background"))

    if first_background or second_background:
        background_topic = first_topic if first_background else second_topic
        timed_topic = second_topic if first_background else first_topic
        if first_background and second_background:
            return (
                f"These sign-based themes overlap across {first_topic} and {second_topic}; read them "
                "as a continuing backdrop, not as new timed events."
            )
        return (
            f"The ongoing {background_topic} theme is the backdrop to this {timed_topic} overlap; "
            "read the shorter contact in that wider context."
        )

    first_tone = _event_polarity(first, system)
    second_tone = _event_polarity(second, system)
    if system == "vedic" or first_tone == second_tone == "neutral":
        if same_topic:
            return (
                f"The sign-based influences overlap around {first_topic}; read them together without "
                "a supportive or demanding rating."
            )
        return (
            f"The sign-based influences overlap across {first_topic} and {second_topic}; consider "
            "how the two themes fit together."
        )

    tones = {first_tone, second_tone}
    if "supportive" in tones and "demanding" in tones:
        if same_topic:
            return (
                f"Their observed windows overlap around {first_topic}; one contact offers cooperation "
                "while the other calls for adjustment. Keep both in view when setting priorities."
            )
        supportive_topic = first_topic if first_tone == "supportive" else second_topic
        demanding_topic = first_topic if first_tone == "demanding" else second_topic
        return (
            f"Their observed windows overlap across {first_topic} and {second_topic}; balance the "
            f"cooperative influence in {supportive_topic} with the adjustment in {demanding_topic}."
        )
    if first_tone == second_tone == "supportive":
        joined = first_topic if same_topic else f"{first_topic} and {second_topic}"
        return f"Their observed windows overlap and reinforce a shared focus on {joined}; coordinate the related priorities."
    if first_tone == second_tone == "demanding":
        joined = first_topic if same_topic else f"{first_topic} and {second_topic}"
        return f"Their observed windows overlap and concentrate adjustment around {joined}; set priorities before adding commitments."

    joined = first_topic if same_topic else f"{first_topic} and {second_topic}"
    return f"Their observed windows overlap around {joined}; coordinate these themes before adding commitments."


def _weekly_overlap_topic(event: dict[str, Any]) -> str:
    """Use short, clear life-area names in the overlap synthesis sentence."""
    topics = {
        1: "self-direction", 2: "income and resources", 3: "communication",
        4: "home and family", 5: "creative plans", 6: "work and routines",
        7: "partnerships", 8: "shared commitments", 9: "long-range plans",
        10: "career", 11: "networks", 12: "rest and private work",
    }
    try:
        house = int(event.get("natal_house"))
    except (TypeError, ValueError):
        house = 0
    if house in topics:
        return topics[house]
    return _weekly_focus_topic(event)


def _weekly_pair_contact_clause(event: dict[str, Any], system: str) -> str:
    """Compactly explain one contact before the weekly overlap synthesis."""
    transit = _reader_planet_name(event.get("transit_body") or "The transit")
    natal = _reader_planet_name(event.get("natal_body") or "natal point")
    transit_theme = _weekly_planet_phrase(transit)
    natal_theme = _weekly_planet_phrase(natal)
    if system == "vedic" or event.get("sign_based"):
        return (
            f"The sign-based link from {transit} to natal {natal} connects {transit_theme} "
            f"with {natal_theme}"
        )
    aspect = str(event.get("aspect") or "contact").casefold()
    polarity = _event_polarity(event, system)
    if polarity == "supportive":
        return (
            f"{transit}'s {aspect} to natal {natal} links {transit_theme} with {natal_theme}"
        )
    if polarity == "demanding":
        return (
            f"{transit}'s {aspect} to natal {natal} puts {transit_theme} and {natal_theme} "
            "in tension"
        )
    if polarity == "focused":
        return (
            f"{transit}'s conjunction with natal {natal} brings {transit_theme} and {natal_theme} "
            "into focus"
        )
    return f"{transit}'s contact with natal {natal} connects {transit_theme} and {natal_theme}"


def _weekly_overlap_prompt_data(
    evidence: list[dict[str, Any]], week: dict[str, Any], system: str
) -> list[dict[str, Any]]:
    pairs = _weekly_overlapping_pairs(evidence, week)
    if not pairs:
        return []
    first, second, overlap_start, overlap_end = pairs[0]
    return [{
        "contacts": [
            first.get("contact_label") or _natural_contact_label(first),
            second.get("contact_label") or _natural_contact_label(second),
        ],
        "shared_dates": [overlap_start.isoformat(), overlap_end.isoformat()],
        "themes": [_weekly_focus_topic(first), _weekly_focus_topic(second)],
        "tones": [_event_polarity(first, system), _event_polarity(second, system)],
        "continuing_context": [
            bool(first.get("_weekly_background")), bool(second.get("_weekly_background")),
        ],
    }]


def _weekly_interpretation(
    evidence: list[dict[str, Any]], week: dict[str, Any], stage: str, system: str,
    *, include_overlap_synthesis: bool = False,
) -> str:
    if not evidence:
        stage_note = {
            "Prepare": "Use the interval to gather the information or support one priority needs.",
            "Opportunity": "If a practical opening appears in your circumstances, choose one measured step.",
            "Care": "Check existing duties and capacity before adding another commitment.",
            "Balance": "Decide which existing priority can move now and which needs more time.",
            "Consider": "Use current circumstances to decide what deserves attention first.",
            "Review": "Note what changed and what you want to carry into the next month.",
        }.get(stage, "Continue with the priorities already supported by your circumstances.")
        return f"No distinct short transit-to-natal contact was selected for this window. {stage_note}"
    seen_areas: set[str] = set()

    def contact_sentence(item: dict[str, Any]) -> str:
        transit = _reader_planet_name(item.get("transit_body") or "The transit")
        natal = _reader_planet_name(item.get("natal_body") or "natal point")
        area = _weekly_focus_topic(item)
        transit_theme = _weekly_planet_phrase(transit)
        natal_theme = _weekly_planet_phrase(natal)
        if system == "vedic" or item.get("sign_based"):
            continuing = "continuing " if item.get("_weekly_background") else ""
            return (
                f"This {continuing}sign-based link from {transit} to your natal {natal} ties "
                f"{transit_theme} to {natal_theme} in {area}."
            )
        aspect = str(item.get("aspect") or "").casefold()
        aspect_names = {
            "conjunction": "conjunction", "conjunct": "conjunction",
            "opposition": "opposition", "square": "square", "trine": "trine",
            "sextile": "sextile", "quincunx": "quincunx",
        }
        transit_name = f"the {transit}" if transit in {"Sun", "Moon"} else transit
        contact = f"The {aspect_names.get(aspect, 'contact')} between {transit_name} and your natal {natal}"
        polarity = _event_polarity(item, system)
        is_angle = str(item.get("natal_target_type") or "").casefold() == "angle" or natal in {
            "Midheaven", "MC", "Ascendant", "ASC", "Descendant", "IC"
        }
        repeated_area = area.casefold() in seen_areas
        seen_areas.add(area.casefold())
        if polarity == "supportive":
            if is_angle:
                relation = f"can help align {transit_theme} with your {area}"
            elif repeated_area:
                relation = f"can connect {transit_theme} with {natal_theme} in this same area"
            else:
                relation = f"can connect {transit_theme} with {natal_theme} around {area}"
        elif polarity == "demanding":
            if is_angle:
                relation = f"may put {transit_theme} in tension with your {area}"
            elif repeated_area:
                relation = f"may bring {transit_theme} and {natal_theme} into tension in this same area"
            else:
                relation = f"may bring {transit_theme} and {natal_theme} into tension around {area}"
        else:
            if is_angle:
                relation = f"brings {transit_theme} and your {area} into focus"
            elif repeated_area:
                relation = f"brings {transit_theme} and {natal_theme} into focus in this same area"
            else:
                relation = f"brings {transit_theme} and {natal_theme} into focus around {area}"
        return f"{contact} {relation}."

    overlapping = _weekly_overlapping_pairs(evidence, week) if include_overlap_synthesis else []
    if overlapping:
        first, second, _overlap_start, _overlap_end = overlapping[0]
        second_clause = _weekly_pair_contact_clause(second, system)
        if system == "vedic" and second_clause.startswith("The "):
            second_clause = second_clause[0].lower() + second_clause[1:]
        pair_clause = (
            f"{_weekly_pair_contact_clause(first, system)}, while "
            f"{second_clause}."
        )
        return f"{pair_clause} {_weekly_overlap_summary(first, second, system)}"
    # Contacts without intersecting observed windows remain separate; the
    # report should not imply a combined influence where dates do not overlap.
    return " ".join(contact_sentence(item) for item in evidence[:2])


def _weekly_practical_action(
    evidence: list[dict[str, Any]], index: int, stage: str, used: set[str]
) -> str:
    stage_actions = {
        "Prepare": [
            "Name one outcome for the month and note the time, information or support needed to begin.",
            "Gather the details and support needed for one priority before starting it.",
        ],
        "Opportunity": [
            "Choose one available opening and schedule a manageable next step; do not assume an outcome.",
            "If a useful opening is available, follow up with one clear and timely action.",
        ],
        "Care": [
            "Check capacity, costs and responsibilities before adding a commitment.",
            "Clarify the terms and time required before agreeing to an additional task.",
        ],
        "Balance": [
            "Decide which priority comes first and what can wait until capacity improves.",
            "Compare competing demands and set a realistic limit for this period.",
        ],
        "Consider": [
            "Compare one current commitment with your priorities and available support.",
            "Identify one unanswered question and decide how to get reliable information.",
        ],
        "Review": [
            "Record what worked, what changed and what deserves attention next month.",
            "Close one open task and note what you want to continue or change next month.",
        ],
    }
    if evidence:
        topic = _weekly_focus_topic(evidence[0])
        if topic.casefold() in " ".join(used) and len(evidence) > 1:
            secondary_topic = _weekly_focus_topic(evidence[1])
            if secondary_topic.casefold() != topic.casefold():
                topic = secondary_topic
        stage_templates = {
            "Prepare": f"Gather the information or support that will help with {topic}.",
            "Opportunity": f"If an opening around {topic} appears, take one clear step and confirm the requirements.",
            "Balance": f"Compare demands around {topic} with current commitments; decide what can wait.",
            "Care": f"Check capacity and responsibilities before committing further to {topic}.",
            "Review": f"Review what changed around {topic}, close one open task and note what to carry forward.",
        }
        candidate = stage_templates.get(stage)
        if candidate:
            normalized = re.sub(r"[^a-z0-9]+", " ", candidate.casefold()).strip()
            if normalized not in used:
                return candidate
    for candidate in stage_actions.get(stage, stage_actions["Consider"]):
        normalized = re.sub(r"[^a-z0-9]+", " ", candidate.casefold()).strip()
        if normalized not in used:
            return candidate
    return stage_actions.get(stage, stage_actions["Consider"])[index % 2]


def _natural_narratives(profile: dict[str, Any]) -> dict[str, Any]:
    events = profile["evidence_windows"]
    event_by_key = {item.get("_key"): item for item in events}
    themes = []
    for signature in profile["natal_signatures"]:
        themes.append({**signature, "interpretation": _theme_fallback(signature, event_by_key)})
    areas = [
        _build_life_area_reading(
            area, events, profile["natal"], profile, index=index
        )
        for index, area in enumerate(_AREA_HOUSES)
    ]
    weeks = []
    used_actions: set[str] = set()
    used_titles: set[str] = set()
    section05_weekly_evidence = _assign_weekly_evidence(
        profile["weeks"], events,
        # A long Vedic sign-based relationship is assigned once to the week
        # it best represents. Copying intersecting pairs into a later week
        # made the same month-long contacts look like fresh weekly changes.
        # Western weekly overlap summaries retain their existing behavior.
        include_overlap_context=profile.get("system") != "vedic",
    )
    for week_index, (week, section05_evidence) in enumerate(zip(
        profile["weeks"], section05_weekly_evidence
    )):
        section05_focus_evidence = section05_evidence
        section05_overlaps = _weekly_overlapping_pairs(section05_evidence, week)
        if section05_overlaps:
            first, second, _overlap_start, _overlap_end = section05_overlaps[0]
            if first.get("_weekly_background") and not second.get("_weekly_background"):
                section05_focus_evidence = [second, first]
            else:
                section05_focus_evidence = [first, second]
        # Compute the unchanged planner copy separately from Section 05's
        # Vedic-only weekly narrative refinements.
        stage = _weekly_planning_stage(
            week_index, len(profile["weeks"]), section05_focus_evidence, profile["system"]
        )
        # Preserve the pre-existing Section 06 planner copy. Section 05 can
        # lead with a real Gochar change or an honest no-new-contact synthesis
        # without silently changing the separate planner page.
        planner_focus = _weekly_focus_title(
            section05_focus_evidence, week_index, used_titles, profile["system"]
        )
        planner_action = _weekly_practical_action(
            section05_focus_evidence, week_index, stage, used_actions
        )
        gochar_shift = (
            _vedic_week_gochar_shift(profile, week)
            if profile.get("system") == "vedic" else None
        )
        if gochar_shift:
            # A calculated sign ingress is the actual week-to-week change;
            # lead with it and use a same-graha natal relationship only as
            # supporting context when one is present in that week's evidence.
            focus, section05_text, action = _vedic_gochar_week_copy(
                gochar_shift, section05_focus_evidence
            )
        elif profile.get("system") == "vedic" and section05_evidence:
            focus = planner_focus
            section05_text, action = _vedic_contact_week_copy(section05_focus_evidence)
        elif profile.get("system") == "vedic" and not section05_evidence:
            # Quiet Vedic weeks should explain what is (and is not) changing.
            # The final week gets an explicit month-end synthesis from contacts
            # still active on the scanned month-end date.
            focus, section05_text, action = _vedic_no_new_contact_week_copy(
                profile, week, week_index
            )
        else:
            focus = planner_focus
            section05_text = _weekly_interpretation(
                section05_evidence, week, stage, profile["system"], include_overlap_synthesis=True
            )
            action = planner_action
        used_titles.add(focus.casefold())
        used_actions.add(re.sub(r"[^a-z0-9]+", " ", action.casefold()).strip())
        weeks.append({
            **week, "focus": focus, "planning_stage": stage,
            "section05_focus": focus,
            "interpretation": section05_text, "practical_action": action,
            "evidence": section05_evidence,
            "section05_interpretation": section05_text,
            "section05_evidence": section05_evidence,
            "planner_focus": planner_focus,
            "planner_action": planner_action,
            "gochar_shift": gochar_shift,
            # The general LLM prose schema intentionally removes planet and
            # house names, which would flatten these Vedic week-specific
            # readings. Keep this section's evidence-led copy deterministic
            # for both llm modes.
            "_vedic_editorial_lock": profile.get("system") == "vedic",
        })
    supportive = [item for item in events if item["aspect"] in {"trine", "sextile"}]
    demanding = [item for item in events if item["aspect"] in {"square", "opposition", "quincunx"}]
    if profile.get("system") == "vedic":
        # Traditional sign-based aspects are not assigned Western supportive /
        # demanding polarity. Use the strongest selected context without
        # implying that the configuration is inherently positive or negative.
        supportive = events
        demanding = []
    if profile.get("system") == "vedic":
        opportunity = _natural_fallback(events[0]) if events else (
            "No distinct Vedic transit contact was selected for this month; use the month to review priorities already present in your circumstances."
        )
        if len(events) > 1:
            care = _natural_fallback(events[1])
        elif events:
            care = (
                "Vedic sign-based contacts are read in context rather than given a simple positive or negative label. "
                "Review current duties and capacity before taking on more."
            )
        else:
            care = "No distinct Vedic transit contact was selected; keep current commitments and limits in view."
    else:
        opportunity = _natural_fallback(supportive[0]) if supportive else "No distinct supportive contact was selected; use the month to build on opportunities already available in your circumstances."
        care = _natural_fallback(demanding[0]) if demanding else "No distinct high-friction contact was selected; keep ordinary limits and responsibilities in view."
    priorities = [
        {
            "period": week["period"], "priority": week.get("planner_focus") or week["focus"],
            "stage": week["planning_stage"], "action": week.get("planner_action") or week["practical_action"],
        }
        for week in weeks
    ]
    reflection = "Which action made the clearest difference, what still needs a decision, and what is worth carrying into next month?"
    review_prompts = [
        "What did I complete, and what changed as a result?",
        "Which commitment needs clearer terms, more support or a later date?",
        "What will I continue, adjust or leave for next month?",
    ]
    return {
        "overview": _monthly_overview(profile, themes),
        "themes": themes,
        "section01_house_theme_interpretation": (
            _theme_fallback(profile["section01_house_theme"], event_by_key)
            if profile.get("section01_house_theme") else None
        ),
        "areas": areas,
        "weeks": weeks,
        "opportunity": opportunity,
        "area_for_care": care,
        "priorities": priorities,
        "reflection": reflection,
        "review_prompts": review_prompts,
        "monthly_focus": "Review selected windows against your priorities and real-world commitments. Use the report to plan questions and actions, not to assume an outcome.",
        "event_readings": {
            item["_key"]: _natural_fallback(item) for item in events
        },
    }


def _monthly_overview(profile: dict[str, Any], themes: list[dict[str, Any]]) -> str:
    if not themes:
        return (
            "No close transit-to-natal contact stands out for this month. Use the dates and reflections as prompts to review current priorities, not as predictions of events."
        )
    whole_sign_house_theme = profile.get("section01_house_theme")
    if whole_sign_house_theme:
        selected = list(themes[:2]) + [whole_sign_house_theme]
        topic_names = {
            "identity": "self-direction", "resources": "resources and priorities",
            "communication": "important conversations", "home": "home and family plans",
            "creativity": "creative plans", "daily_work": "daily work and routines",
            "partnerships": "partnership expectations", "shared_matters": "shared responsibilities",
            "wider_plans": "longer-range plans", "career": "professional responsibilities",
            "networks": "networks and longer-term aims", "rest_and_focus": "rest and work behind the scenes",
            "purpose": "purpose and priorities", "emotional_needs": "personal needs",
            "relationships": "relationships and values", "effort": "initiative and effort",
            "growth": "growth and perspective", "responsibility": "responsibility and capacity",
            "change": "change and flexibility", "ideals": "hopes and practical limits",
            "renewal": "significant changes", "direction": "future direction",
            "learning_from_experience": "learning from experience", "general": "personal priorities",
        }
        labels = list(dict.fromkeys(
            topic_names.get(str(item.get("family") or "general"), "personal priorities")
            for item in selected
        ))
        if len(labels) == 1:
            focus = labels[0]
        elif len(labels) == 2:
            focus = f"{labels[0]} and {labels[1]}"
        else:
            focus = f"{', '.join(labels[:-1])}, and {labels[-1]}"
        actions = {
            "communication": "clarify what needs to be agreed",
            "partnerships": "confirm expectations and shared roles",
            "wider_plans": "check the time, cost and support behind a longer-term plan",
            "resources": "review available resources before committing",
            "daily_work": "keep workload and available capacity in view",
            "career": "define one manageable professional priority",
            "home": "agree on responsibilities before adding another task",
            "shared_matters": "make responsibilities and costs explicit",
            "networks": "follow up with people connected to one specific aim",
        }
        action_families = [str(item.get("family") or "general") for item in selected]
        practical = list(dict.fromkeys(actions[family] for family in action_families if family in actions))[:2]
        if len(practical) == 2:
            next_step = f"{practical[0].capitalize()}, and {practical[1]}."
        elif practical:
            next_step = practical[0].capitalize() + "."
        else:
            next_step = "Choose one practical step that fits your current time and responsibilities."
        return f"{profile.get('month_name', 'This month')} brings {focus} into focus. {next_step}"
    labels = [
        _GLANCE_THEME_SUMMARIES.get(
            str(item.get("family") or _theme_family(item.get("house"))),
            "personal priorities",
        )
        for item in themes
    ]
    labels = list(dict.fromkeys(labels))
    if len(labels) == 1:
        focus = labels[0]
    elif len(labels) == 2:
        focus = f"{labels[0]} and {labels[1]}"
    else:
        focus = f"{', '.join(labels[:-1])}, and {labels[-1]}"
    selected = _select_glance_windows(
        profile.get("evidence_windows") or [],
        tz_name=str(profile.get("timezone") or "UTC"),
        limit=4,
        vedic_mode=profile.get("system") == "vedic",
    )
    selected = sorted(selected, key=_event_strength, reverse=True)
    if profile.get("system") == "vedic":
        topical = [
            _GLANCE_THEME_SUMMARIES.get(
                _theme_family(item.get("natal_house"), str(item.get("natal_body") or "")),
                "personal priorities",
            )
            for item in selected[:2]
        ]
        second_sentence = (
            f"Use the sign-based themes around {' and '.join(dict.fromkeys(topical))} as prompts for one measured next step, guided by your current circumstances."
            if topical else "Use the selected chart themes to review current priorities and choose one measured next step."
        )
    else:
        opening = next((item for item in selected if item.get("aspect") in {"trine", "sextile"}), None)
        demanding = sorted(
            (item for item in selected if item.get("aspect") in {"square", "opposition", "quincunx"}),
            key=lambda item: (item.get("natal_house") is None, -_event_strength(item)),
        )
        lead_family = str(themes[0].get("family") or "general") if themes else None
        opening_family = _theme_family(
            opening.get("natal_house"), str(opening.get("natal_body") or "")
        ) if opening else None
        care = next((
            item for item in demanding
            if _theme_family(item.get("natal_house"), str(item.get("natal_body") or ""))
            not in {lead_family, opening_family}
        ), demanding[0] if demanding else None)
        opening_topic = _GLANCE_THEME_SUMMARIES.get(
            _theme_family(opening.get("natal_house"), str(opening.get("natal_body") or "")),
            "one useful priority",
        ) if opening else None
        care_family = _theme_family(care.get("natal_house"), str(care.get("natal_body") or "")) if care else "general"
        care_topics = {
            "career": "added professional responsibilities",
            "wider_plans": "the scope of long-range plans",
            "resources": "new costs and obligations",
            "partnerships": "shared expectations",
            "communication": "what still needs to be agreed",
            "daily_work": "workload and available time",
            "shared_matters": "shared costs and commitments",
            "home": "family and household responsibilities",
            "networks": "promises made to others",
        }
        care_topic = care_topics.get(care_family, "current responsibilities") if care else None
        if opening_topic and care_topic:
            support_actions = {
                "networks": "follow up with someone who can help move a longer-term aim forward",
                "communication": "have one important conversation",
                "wider_plans": "scope a longer-term plan",
                "career": "clarify one professional aim",
                "resources": "organize the resources already available",
                "partnerships": "discuss expectations openly",
            }
            opening_family = _theme_family(opening.get("natal_house"), str(opening.get("natal_body") or ""))
            opening_action = support_actions.get(opening_family, "take one manageable next step")
            second_sentence = f"Use the supportive contact to {opening_action}, while keeping {care_topic} within your capacity."
        elif opening_topic:
            second_sentence = f"Use the constructive link around {opening_topic} to plan one manageable next step."
        elif care_topic:
            second_sentence = f"Review {care_topic} against your capacity before taking on more."
        else:
            second_sentence = "Set one clear priority, check what it requires, and make the next step manageable."
    return f"This month brings {focus} into focus. {second_sentence}"


def _natural_action(
    area: str, event: dict[str, Any] | None, *, period_index: int = 0
) -> str:
    choices = {
        "career": [
            "List current responsibilities and available capacity before accepting a new task.",
            "Clarify who owns the next decision and what a workable result looks like.",
            "Choose one work priority and set a review date before expanding the plan.",
        ],
        "finance": [
            "Check the budget and existing commitments before agreeing to a new expense.",
            "Compare the written terms, timing and obligations before making a money decision.",
            "Set one specific amount or financial question to review this week.",
        ],
        "relationships": [
            "Make expectations explicit and ask what the other person needs before deciding.",
            "Set aside time for a calm conversation about one unresolved agreement.",
            "Confirm shared plans in clear, practical terms.",
        ],
        "family": [
            "Agree on one practical household or family responsibility to review.",
            "Check how a proposed plan affects everyone's time and commitments.",
            "Make one small adjustment to a shared routine and review how it works.",
        ],
        "health and routines": [
            "Review your routine and adjust one manageable part if needed; this is not medical guidance.",
            "Notice whether workload is crowding out rest, and plan a realistic pause.",
            "Choose a steady routine you can maintain; consult a clinician for health concerns.",
        ],
        "personal growth": [
            "Choose one learning goal and identify the next concrete step.",
            "Set aside a short block of time to practice or reflect on one skill.",
            "Compare a new idea with your current priorities before committing more time.",
        ],
    }
    actions = choices.get(area, ["Choose one practical next step based on current circumstances."])
    offset = 1 if event and event.get("aspect") in {"square", "opposition", "quincunx"} else 0
    return actions[(period_index + offset) % len(actions)]


def _event_polarity(event: dict[str, Any], system: str) -> str:
    if system == "vedic" or event.get("sign_based"):
        return "neutral"
    aspect = str(event.get("aspect") or "").casefold()
    if aspect in {"trine", "sextile"}:
        return "supportive"
    if aspect in {"square", "opposition", "quincunx"}:
        return "demanding"
    if aspect in {"conjunction", "conjunct"}:
        return "focused"
    return "neutral"


def _area_event_relevance(event: dict[str, Any], area: str) -> int:
    """Rank direct house links ahead of broader planet-theme associations."""
    try:
        house = int(event.get("natal_house")) if event.get("natal_house") is not None else None
    except (TypeError, ValueError):
        house = None
    if house == _AREA_PRIMARY_HOUSE.get(area):
        return 4
    if house in _AREA_HOUSES.get(area, set()):
        return 3
    target = _reader_planet_name(event.get("natal_body"))
    if target in {"Midheaven", "MC"} and area == "career":
        return 4
    if target in {"Ascendant", "ASC"} and area == "personal growth":
        return 2
    if area in _PLANET_AREAS.get(target, set()):
        return 1
    return 0


def _area_event_candidates(
    events: list[dict[str, Any]], area: str, system: str = "western",
    natal: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if system == "vedic":
        candidates = [
            item for item in events
            if _is_classical_vedic_graha(item.get("natal_body"))
            and _vedic_area_event_relevance(item, area, natal or {}) > 0
        ]
        candidates.sort(key=lambda item: (
            -_vedic_area_event_relevance(item, area, natal or {}),
            -_event_strength(item),
            str(item.get("start_date") or "9999-12-31"),
            str(item.get("natal_body") or ""),
        ))
        return candidates
    candidates = [item for item in events if _area_event_relevance(item, area) > 0]
    candidates.sort(key=lambda item: (
        -_area_event_relevance(item, area),
        -_event_strength(item),
        float(item.get("orb") if item.get("orb") is not None else 99.0),
        str(item.get("_peak_date") or item.get("start_date") or "9999-12-31"),
    ))
    return candidates


def _is_classical_vedic_graha(value: Any) -> bool:
    normalized = re.sub(r"[^a-z]", "", str(value or "").casefold())
    return normalized in {
        "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
        "rahu", "ketu", "truenode", "meannode", "northnode", "southnode",
    }


def _vedic_house_lord(house_row: dict[str, Any] | None) -> str | None:
    sign = str((house_row or {}).get("sign") or "")
    return _VEDIC_SIGN_LORDS.get(sign)


def _vedic_house_lord_context(area: str, natal: dict[str, Any]) -> str:
    """Describe relevant Vedic bhava lords using the calculated D1 placements."""
    if not natal.get("time_known") or natal.get("lagna_sign_index") is None:
        return "Birth time is unavailable, so Vedic house lords are not assigned."
    rows = {
        int(item.get("house")): item
        for item in (natal.get("houses") or [])
        if item.get("house") is not None
    }
    bodies = natal.get("body_by_name") or {}
    relevant = [house for house in _VEDIC_AREA_HOUSES.get(area, ()) if house in rows]
    if not relevant:
        return "No calculated Vedic house context is available for this area."

    details: list[str] = []
    # The primary bhava leads; one additional relevant house is included when
    # it has a natal graha or a distinct lord placement that adds information.
    primary = _AREA_PRIMARY_HOUSE.get(area)
    ordered = ([primary] if primary in relevant else []) + [h for h in relevant if h != primary]
    used_lords: set[str] = set()
    for house in ordered:
        row = rows[house]
        sign = str(row.get("sign") or "")
        lord = _vedic_house_lord(row)
        if not lord or lord in used_lords:
            continue
        used_lords.add(lord)
        lord_body = bodies.get(lord) or {}
        placement = ""
        if lord_body.get("sign"):
            placement = f" in {lord_body['sign']}"
        if lord_body.get("house") is not None:
            placement += f", house {int(lord_body['house'])}"
        if sign:
            details.append(f"House {house} ({sign}) is ruled by {lord}{placement}")
        else:
            details.append(f"House {house} is ruled by {lord}{placement}")
        if len(details) >= 2:
            break

    occupied = []
    for house in ordered:
        row = rows[house]
        grahas = [
            _reader_planet_name(name) for name in (row.get("natal_planets") or [])
            if _is_classical_vedic_graha(name)
        ]
        if grahas:
            occupied.append(f"House {house} contains { _english_names(grahas) }")
        if len(occupied) >= 1:
            break
    sentences = ["; ".join(details) + "."] if details else []
    sentences.extend(occupied)
    if sentences:
        return " ".join(sentences).replace("  ", " ") + ("." if not sentences[-1].endswith(".") else "")
    return f"The relevant Vedic houses for {area} have no listed classical graha occupants; their lords provide the chart context."


def _vedic_area_event_relevance(
    event: dict[str, Any], area: str, natal: dict[str, Any]
) -> int:
    # The natal calculator may expose a solar-house fallback for unknown
    # birth times. It must not be used to infer a Vedic bhava lord or map a
    # planetary contact to a life area.
    if not natal.get("time_known") or natal.get("lagna_sign_index") is None:
        return 0
    target = _reader_planet_name(event.get("natal_body"))
    house = event.get("natal_house")
    try:
        house = int(house) if house is not None else None
    except (TypeError, ValueError):
        house = None
    relevant = set(_VEDIC_AREA_HOUSES.get(area, ()))
    primary = _AREA_PRIMARY_HOUSE.get(area)
    if house == primary:
        return 5
    if house in relevant:
        return 4
    if target:
        rows = {
            int(item.get("house")): item
            for item in (natal.get("houses") or [])
            if item.get("house") is not None
        }
        if any(
            _vedic_house_lord(rows.get(number)) == target
            for number in relevant
        ):
            return 3
    return 0


def _vedic_month_gochar_line(area: str, profile: dict[str, Any]) -> str:
    vedic = profile.get("vedic") or {}
    relevant = set(_VEDIC_AREA_HOUSES.get(area, ()))
    ingresses = [
        item for item in (vedic.get("gochar_ingresses") or [])
        if (
            item.get("to_house_lagna", item.get("house_from_lagna")) in relevant
            or item.get("from_house_lagna") in relevant
        )
    ]
    if ingresses:
        selected = sorted(
            ingresses,
            key=lambda item: (
                -int(item.get("to_house_lagna", item.get("house_from_lagna")) in relevant),
                -_PLANET_IMPORTANCE.get(str(item.get("planet") or ""), 0.5),
                str(item.get("date") or "9999-12-31"),
            ),
        )[0]
        try:
            transit_date = date.fromisoformat(str(selected.get("date")))
            date_text = f"{transit_date.day} {transit_date.strftime('%B')}"
        except (ValueError, TypeError):
            date_text = str(selected.get("date") or "during the month")
        old_house = selected.get("from_house_lagna")
        new_house = selected.get("to_house_lagna", selected.get("house_from_lagna"))
        if old_house is not None and new_house is not None and int(old_house) != int(new_house):
            old_house, new_house = int(old_house), int(new_house)
            line = (
                f"On {date_text}, Gochar {selected.get('planet')} moves from {selected.get('from_sign')}, "
                f"the {old_house}{_ordinal(old_house)} house from Lagna, into {selected.get('to_sign')}, "
                f"the {new_house}{_ordinal(new_house)}."
            )
            if old_house in relevant and new_house not in relevant:
                line += f" Its {old_house}{_ordinal(old_house)}-house reference for {area} applies to the opening part of the month."
            elif new_house in relevant:
                line += f" This brings the {new_house}{_ordinal(new_house)}-house Gochar into the {area} reading."
            return line
        house = int(new_house) if new_house is not None else None
        if house is not None:
            return (
                f"Gochar changes on {date_text}: {selected.get('planet')} enters {selected.get('to_sign')}, "
                f"the {house}{_ordinal(house)} house from Lagna ({_HOUSE_THEMES.get(house, area)})."
            )
    snapshots = vedic.get("gochar_snapshots") or []
    if snapshots:
        first = snapshots[0]
        matching = [
            (planet, house) for planet, house in (first.get("houses_from_lagna") or {}).items()
            if house in relevant
        ]
        if matching:
            planet, house = sorted(
                matching, key=lambda pair: -_PLANET_IMPORTANCE.get(str(pair[0]), 0.5)
            )[0]
            sign = (first.get("signs") or {}).get(planet)
            return (
                f"At the month's opening, Gochar {planet} is in {sign}, the "
                f"{house}{_ordinal(int(house))} house from Lagna, keeping {area} themes in view."
            )
    return "No relevant Gochar house change was recorded for this area during the month."


def _vedic_area_lordship_bridge(target: str, area: str, natal: dict[str, Any]) -> str:
    relevant = set(_VEDIC_AREA_HOUSES.get(area, ()))
    for row in natal.get("houses") or []:
        house = row.get("house")
        if house is None or int(house) not in relevant or _vedic_house_lord(row) != target:
            continue
        house = int(house)
        theme = _HOUSE_THEMES.get(house, "this chart area")
        bridge = _AREA_HOUSE_BRIDGES.get(area, {}).get(house, theme)
        return (
            f"{target} also rules your {house}{_ordinal(house)} house of {theme}, "
            f"linking that house with {bridge}."
        )
    return ""


def _vedic_dasha_context(profile: dict[str, Any], natal: dict[str, Any]) -> str:
    periods = profile.get("vedic", {}).get("dasha_periods") or []
    if not periods:
        if not natal.get("time_known"):
            return "Birth time was not supplied, so Vimshottari period context is omitted."
        return "No Vimshottari period data is available for this month."
    labels: list[str] = []
    for item in periods:
        level = int(item.get("level") or 0)
        lord = str(item.get("lord") or "").strip()
        if not lord:
            continue
        label = f"{lord} " + ("Mahadasha" if level == 1 else "Antardasha" if level == 2 else "Pratyantardasha")
        if label not in labels:
            labels.append(label)
    if not labels:
        return "No Vimshottari period overlapped the selected month."
    sentence = "Active Vimshottari context: " + " and ".join(labels[:2]) + "."
    bodies = natal.get("body_by_name") or {}
    period_lords = list(dict.fromkeys(
        str(item.get("lord") or "") for item in periods if item.get("lord")
    ))
    details = []
    for lord in period_lords[:2]:
        body = bodies.get(lord) or {}
        placement = []
        if body.get("sign"):
            placement.append(str(body["sign"]))
        if body.get("house") is not None:
            placement.append(f"house {int(body['house'])}")
        ruled = [
            int(row["house"]) for row in (natal.get("houses") or [])
            if _vedic_house_lord(row) == lord and row.get("house") is not None
        ]
        if placement or ruled:
            detail = f"Natal {lord}"
            if placement:
                detail += " is in " + ", ".join(placement)
            if ruled:
                detail += " and rules house" + ("s " if len(ruled) > 1 else " ") + ", ".join(map(str, ruled[:3]))
            details.append(detail)
    if details:
        sentence += " " + "; ".join(details) + "."
    return sentence


def _build_vedic_life_area_reading(
    area: str,
    events: list[dict[str, Any]],
    natal: dict[str, Any],
    profile: dict[str, Any],
    *,
    index: int,
) -> dict[str, Any]:
    candidates = _area_event_candidates(events, area, "vedic", natal)
    evidence = candidates[:2]
    has_natal_house_context = bool(
        natal.get("time_known") and natal.get("lagna_sign_index") is not None
    )
    chart_basis = _vedic_house_lord_context(area, natal)
    if not has_natal_house_context:
        chart_basis = (
            "Birth time was not supplied; this reading uses sidereal graha positions and omits Lagna-based houses and lords."
            if not natal.get("time_known") else
            "A Lagna could not be established; this reading uses sidereal graha positions and omits house lords."
        )

    def contact_line(event: dict[str, Any]) -> str:
        transit = str(event.get("transit_body") or "A transiting graha")
        target = _reader_planet_name(event.get("natal_body"))
        house = event.get("natal_house")
        date_label = str(event.get("date_label") or "during the month")
        time_phrase = date_label if date_label.casefold().startswith("throughout ") else f"During {date_label}"
        if house is not None:
            return (
                f"{time_phrase}, {transit}'s {event.get('aspect_number')}{_ordinal(int(event.get('aspect_number') or 7))} sign aspect "
                f"reaches your natal {target} in the {house}{_ordinal(int(house))} house."
            )
        target_sign = event.get("natal_sign") or (natal.get("body_by_name", {}).get(target) or {}).get("sign")
        sign_text = f" in {target_sign}" if target_sign else ""
        return f"{time_phrase}, {transit}'s sign aspect reaches your natal {target}{sign_text}; house context is omitted."

    def contact_group_line(items: list[dict[str, Any]]) -> str:
        if not items:
            return ""
        first = items[0]
        transit = str(first.get("transit_body") or "A transiting graha")
        targets = list(dict.fromkeys(_reader_planet_name(item.get("natal_body")) for item in items))
        houses = {item.get("natal_house") for item in items}
        date_label = str(first.get("date_label") or "during the month")
        time_phrase = date_label if date_label.casefold().startswith("throughout ") else f"During {date_label}"
        aspect = f"{int(first.get('aspect_number') or 7)}{_ordinal(int(first.get('aspect_number') or 7))} sign aspect"
        if len(houses) == 1 and next(iter(houses)) is not None:
            house = int(next(iter(houses)))
            return (
                f"{time_phrase}, {transit}'s {aspect} reaches your natal {_english_names(targets)} "
                f"in the {house}{_ordinal(house)} house."
            )
        return " ".join(contact_line(item) for item in items)

    if evidence:
        primary = evidence[0]
        transit = str(primary.get("transit_body") or "The transiting graha")
        target = _reader_planet_name(primary.get("natal_body"))
        target_house = primary.get("natal_house")
        target_theme = _HOUSE_THEMES.get(int(target_house), area) if target_house is not None else area
        meaning = {
            "Jupiter": "growth, guidance and perspective",
            "Saturn": "duty, patience and sustained effort",
            "Mars": "initiative, effort and assertiveness",
        }.get(transit, transit.casefold())
        primary_group = [
            item for item in evidence
            if item.get("transit_body") == primary.get("transit_body")
            and item.get("aspect_number") == primary.get("aspect_number")
            and item.get("date_label") == primary.get("date_label")
            and item.get("natal_house") == primary.get("natal_house")
        ]
        second_line = contact_line(evidence[1]) if len(evidence) > len(primary_group) else ""
        outlook = (
            f"{contact_group_line(primary_group)} In this Vedic reading, {transit} brings {meaning} to the natal "
            f"{target_theme} theme through {target}."
        )
        lordship_links = list(dict.fromkeys(
            note for body in list(dict.fromkeys(
                _reader_planet_name(item.get("natal_body")) for item in primary_group
            ))
            if (note := _vedic_area_lordship_bridge(body, area, natal))
        ))
        if lordship_links:
            outlook += " " + " ".join(lordship_links)
        if second_line:
            outlook += f" {second_line}"
        gochar_line = _vedic_month_gochar_line(area, profile)
        if not gochar_line.startswith("No relevant Gochar"):
            outlook += f" {gochar_line}"
        practical_bridge = {
            "career": "work priorities and responsibility",
            "finance": "income, spending and shared obligations",
            "relationships": "agreements, trust and mutual expectations",
            "family": "household responsibilities and support",
            "health and routines": "daily workload, rest and sustainable habits",
            "personal growth": "study, perspective and reflection",
        }.get(area, area)
        action = {
            "career": "Set one measurable work priority and check its timeline and ownership.",
            "finance": "Review the numbers and written terms before changing a financial commitment.",
            "relationships": "Make one expectation explicit and agree on a practical next step.",
            "family": "Agree how one shared responsibility will be handled this month.",
            "health and routines": "Choose a sustainable routine and protect time for rest; consult a clinician for health concerns.",
            "personal growth": "Set aside time for one learning or reflection goal and define a small next step.",
        }.get(area, "Choose one manageable action connected to this month's priorities.")
        opportunity_lead = {
            "Saturn": f"Saturn's emphasis favors steady structure around {practical_bridge}.",
            "Jupiter": f"Jupiter's emphasis supports broader reflection on {practical_bridge}.",
            "Mars": f"Mars's emphasis can help mobilize effort around {practical_bridge}.",
        }.get(transit, f"This Gochar emphasis brings {practical_bridge} into view.")
        care_lead = {
            "Saturn": f"Saturn's emphasis can make {practical_bridge} feel weighty; set a realistic limit and confirm responsibilities.",
            "Jupiter": f"Jupiter can enlarge expectations around {practical_bridge}; check the details, costs and available support.",
            "Mars": f"Mars can add urgency to {practical_bridge}; pause before reacting and agree on who does what.",
        }.get(transit, f"Keep capacity, timing and responsibilities around {practical_bridge} in view.")
        opportunity = f"{opportunity_lead} {action}"
        challenge = f"{care_lead}"
    elif not has_natal_house_context:
        outlook = (
            "Without a calculable Lagna, this area cannot be matched to a Lagna-based house, its lord or a house-specific contact. "
            "Treat this as a general reflection rather than a house-specific Vedic forecast."
        )
        opportunity = (
            f"Use current circumstances to identify one practical development point for {area}; it is not inferred from a house-based contact."
        )
        challenge = (
            "No house-based qualification can be assessed without a reliable birth time; this is not evidence for or against this area."
        )
        action = _area_specific_action(area, [])
    else:
        gochar_line = _vedic_month_gochar_line(area, profile)
        outlook = (
            f"No selected classical graha-drishti contact directly links to {area} this month. "
            f"Use the natal house-lord pattern as background. {gochar_line}"
        )
        opportunity = f"A practical development point is to review {area} priorities against your current responsibilities."
        challenge = f"No personal contact was selected as a specific challenge for {area}; avoid reading this as a prediction. Check current commitments before making changes."
        action = _area_specific_action(area, [])

    priority = "Direct Vedic house link" if evidence and any(
        event.get("natal_house") in _VEDIC_AREA_HOUSES.get(area, ()) for event in evidence
    ) else "Vedic period and Gochar context" if evidence or profile.get("vedic") else "General reflection"
    return {
        "area": area.title().replace(" And ", " and "),
        "priority": priority,
        "chart_basis": chart_basis,
        "interpretation": outlook,
        "opportunity": opportunity,
        "challenge": challenge,
        "practical_action": action,
        "evidence": evidence,
        "_index": index,
    }


def _area_chart_basis(
    area: str,
    natal: dict[str, Any],
    evidence: list[dict[str, Any]],
) -> str:
    if not natal.get("time_known"):
        if evidence:
            event = evidence[0]
            target = _reader_planet_name(event.get("natal_body"))
            sign = event.get("natal_sign")
            position = f" in {sign}" if sign else ""
            return f"A selected contact reaches natal {target}{position}; houses and angles are omitted because birth time is unknown."
        return "Birth time is unknown, so house context is unavailable; no close contact was selected for this area."

    relevant_houses = sorted(_AREA_HOUSES.get(area, set()))
    rows = {
        int(item.get("house")): item
        for item in (natal.get("houses") or [])
        if item.get("house") is not None
    }
    primary = _AREA_PRIMARY_HOUSE.get(area)
    house = primary if primary in rows else next((number for number in relevant_houses if number in rows), None)
    if house is None:
        return f"No house-based natal context is available for {area}."
    row = rows.get(house) or {}
    planets = [_reader_planet_name(str(name)) for name in (row.get("natal_planets") or [])]
    theme = _HOUSE_THEMES.get(house, area)
    if planets:
        basis = f"Your {house}{_ordinal(house)} house of {theme} contains natal {_english_names(planets)}."
    elif row.get("sign"):
        basis = f"Your {house}{_ordinal(house)} house of {theme} begins in {row['sign']}."
    else:
        basis = f"Your {house}{_ordinal(house)} house is one of the chart areas connected with {area}."
    if not planets:
        secondary = max(
            (
                number for number in relevant_houses
                if number != house and number in rows and (rows[number].get("natal_planets") or [])
            ),
            key=lambda number: len((rows[number] or {}).get("natal_planets") or []),
            default=None,
        )
        if secondary is not None:
            secondary_row = rows[secondary]
            secondary_planets = [
                _reader_planet_name(str(name)) for name in (secondary_row.get("natal_planets") or [])
            ]
            verb = "occupies" if len(secondary_planets) == 1 else "occupy"
            basis += (
                f" Natal {_english_names(secondary_planets)} {verb} your {secondary}{_ordinal(secondary)} house of "
                f"{_HOUSE_THEMES.get(secondary, area)}."
            )
    return basis


def _area_contact_outlook(event: dict[str, Any], area: str, system: str) -> str:
    transit = str(event.get("transit_body") or "The transiting planet")
    target = _reader_planet_name(event.get("natal_body"))
    concise_meanings = {
        "Sun": "self-expression", "Moon": "emotional needs",
        "Mercury": "communication", "Venus": "values and cooperation",
        "Mars": "initiative and effort", "Jupiter": "growth",
        "Saturn": "responsibility and limits", "Uranus": "change and independence",
        "Neptune": "ideals and uncertainty", "Pluto": "deep change",
        "Chiron": "sensitive experiences",
        "North Node": "longer-term direction", "South Node": "past patterns",
        "Midheaven": "professional direction", "MC": "professional direction",
        "Ascendant": "personal direction", "ASC": "personal direction",
    }
    transit_meaning = concise_meanings.get(transit, "a changing focus")
    natal_meaning = concise_meanings.get(target, "a personal theme")
    polarity = _event_polarity(event, system)
    house = event.get("natal_house")
    house_theme = str(event.get("natal_house_theme") or _HOUSE_THEMES.get(house, "")) if house else ""
    if event.get("sign_based"):
        lead = f"This sign-based link connects {transit_meaning} with {natal_meaning}."
    elif polarity == "supportive":
        lead = f"{transit}'s {event.get('aspect')} to natal {target} may help {transit_meaning} work with {natal_meaning}."
    elif polarity == "demanding":
        lead = f"{transit}'s {event.get('aspect')} to natal {target} may put {transit_meaning} at odds with {natal_meaning}."
    elif polarity == "focused":
        lead = f"{transit}'s conjunction with natal {target} brings {transit_meaning} and {natal_meaning} into focus."
    else:
        lead = f"The contact links {transit_meaning} with {natal_meaning} in the chart."
    if house is not None and house_theme:
        direct = int(house) in _AREA_HOUSES.get(area, set())
        bridge = _AREA_HOUSE_BRIDGES.get(area, {}).get(int(house), house_theme)
        if direct:
            lead += f" Its {int(house)}{_ordinal(int(house))}-house placement links {area} with {bridge}."
        else:
            lead += f" The link is indirect through the house of {house_theme}, not a direct {area}-house activation."
    elif event.get("natal_target_type") == "angle":
        normalized_target = target.replace(" ", "").casefold()
        if normalized_target in {"midheaven", "mc"} and area == "career":
            lead += " It directly engages the Midheaven, which describes public and professional direction."
        elif normalized_target in {"ascendant", "asc"} and area == "personal growth":
            lead += " It directly engages the Ascendant, which describes personal approach and self-direction."
        else:
            lead += " It directly engages a chart angle relevant to this area."
    else:
        lead += f" This is a broader planetary association with {area}; a house connection is not assigned."
    return lead


def _area_connection_context(
    event: dict[str, Any], area: str, natal: dict[str, Any]
) -> str:
    """Explain how this specific natal contact connects to a life-area reading."""
    target = _reader_planet_name(event.get("natal_body"))
    target_meaning = _AREA_CONTACT_MEANINGS.get(target, "a personal theme")
    house = event.get("natal_house")
    try:
        house = int(house) if house is not None else None
    except (TypeError, ValueError):
        house = None

    if house is None:
        if not natal.get("time_known"):
            return (
                f"The contact links {target_meaning} with this area; birth time is unknown, "
                "so a house-based connection is not assigned."
            )
        if event.get("natal_target_type") == "angle":
            normalized = target.replace(" ", "").casefold()
            if normalized in {"midheaven", "mc"} and area == "career":
                return "The contact reaches your Midheaven, directly tying it to public and professional direction."
            if normalized in {"ascendant", "asc"} and area == "personal growth":
                return "The contact reaches your Ascendant, tying it to personal approach and self-direction."
        return f"The contact links {target_meaning} with this area; no house placement is available for the bridge."

    house_theme = str(event.get("natal_house_theme") or _HOUSE_THEMES.get(house, "a chart theme"))
    relevant_houses = _AREA_HOUSES.get(area, set())
    if house in relevant_houses:
        bridge = _AREA_HOUSE_BRIDGES.get(area, {}).get(house, house_theme)
        return (
            f"Your natal {target} is in the {house}{_ordinal(house)} house of {house_theme}; "
            f"that ties {bridge} directly to {area}."
        )

    area_bridge = _AREA_INDIRECT_BRIDGES.get(area, area)
    return (
        f"The link to {area} is indirect: your natal {target} is in the {house}{_ordinal(house)} house "
        f"of {house_theme}, whose themes can shape {area_bridge}."
    )


def _area_opportunity(
    event: dict[str, Any] | None, area: str, system: str, natal: dict[str, Any]
) -> str:
    area_action = _AREA_OPENING_ACTIONS.get(area, "take one manageable next step")
    if not event:
        return (
            f"No cooperative contact was selected for {area}; treat this as a general planning prompt. "
            f"If circumstances allow, {area_action}."
        )
    target = _reader_planet_name(event.get("natal_body"))
    transit = str(event.get("transit_body") or "the transiting planet")
    transit_meaning = _AREA_CONTACT_MEANINGS.get(transit, "a changing focus")
    natal_meaning = _AREA_CONTACT_MEANINGS.get(target, "a personal theme")
    polarity = _event_polarity(event, system)
    if system == "vedic":
        contact_reading = (
            f"This sign-based relationship connects {transit_meaning} with {natal_meaning}; "
            "it is not assigned a supportive or demanding label."
        )
    if polarity == "supportive":
        contact_reading = (
            f"The {event.get('aspect')} from {transit} to your natal {target} links "
            f"{transit_meaning} with {natal_meaning} in a cooperative way."
        )
    elif polarity == "focused":
        contact_reading = (
            f"The conjunction of {transit} and your natal {target} brings "
            f"{transit_meaning} and {natal_meaning} into focus."
        )
    elif system != "vedic":
        contact_reading = (
            f"The {event.get('aspect')} from {transit} to your natal {target} links "
            f"{transit_meaning} with {natal_meaning}."
        )
    connection = _area_connection_context(event, area, natal)
    return f"{contact_reading} {connection} A useful possibility is to {area_action}."


def _area_challenge(
    event: dict[str, Any] | None, area: str, system: str, natal: dict[str, Any]
) -> str:
    area_action = _AREA_REVIEW_ACTIONS.get(area, "check normal constraints before committing")
    if not event:
        return f"No demanding contact was selected for {area}; a general practical check is to {area_action}."
    target = _reader_planet_name(event.get("natal_body"))
    transit = str(event.get("transit_body") or "the transiting planet")
    transit_meaning = _AREA_CONTACT_MEANINGS.get(transit, "a changing focus")
    natal_meaning = _AREA_CONTACT_MEANINGS.get(target, "a personal theme")
    polarity = _event_polarity(event, system)
    if system == "vedic":
        connection = _area_connection_context(event, area, natal)
        return (
            f"Vedic sign-based relationships are not labeled supportive or demanding. {connection} "
            f"For this area, {area_action}."
        )
    if polarity == "demanding":
        connection = _area_connection_context(event, area, natal)
        return (
            f"The {event.get('aspect')} from {transit} to your natal {target} can put "
            f"{transit_meaning} at odds with {natal_meaning}. {connection} "
            f"A practical check is to {area_action}."
        )
    return f"No demanding contact was selected for {area}; a general practical check is to {area_action}."


def _area_specific_action(area: str, events: list[dict[str, Any]]) -> str:
    action_map = {
        "career": "Name one work priority, its owner and its deadline.",
        "finance": "Check one money decision against your budget and current obligations.",
        "relationships": "Confirm one shared expectation and agree on the next step.",
        "family": "Agree who will handle one household task and by when.",
        "health and routines": "Set one sustainable routine or rest goal; consult a clinician for health concerns.",
        "personal growth": "Choose one learning goal and schedule a small step.",
    }
    action = action_map.get(area, "Choose one practical next step that fits your current responsibilities.")
    return action


def _build_life_area_reading(
    area: str,
    events: list[dict[str, Any]],
    natal: dict[str, Any],
    profile: dict[str, Any],
    *,
    index: int,
) -> dict[str, Any]:
    system = str(profile.get("system") or "western")
    if system == "vedic":
        return _build_vedic_life_area_reading(area, events, natal, profile, index=index)
    candidates = _area_event_candidates(events, area, system)
    evidence: list[dict[str, Any]] = []
    if candidates:
        evidence.append(candidates[0])
        first_polarity = _event_polarity(candidates[0], system)
        second = next((
            item for item in candidates[1:]
            if _event_polarity(item, system) != first_polarity
        ), None)
        if second is None and len(candidates) > 1:
            second = candidates[1]
        if second:
            evidence.append(second)
    supportive = next((item for item in candidates if _event_polarity(item, system) == "supportive"), None)
    demanding = next((item for item in candidates if _event_polarity(item, system) == "demanding"), None)
    focused = next((item for item in candidates if _event_polarity(item, system) == "focused"), None)
    if system == "vedic" and evidence:
        supportive = demanding = focused = evidence[0]
    if evidence:
        outlook = _area_contact_outlook(evidence[0], area, system)
    else:
        outlook = (
            f"No close natal contact is selected for {area} this month. Read this area as general practical context, "
            "not as a transit-based forecast."
        )
    priority = (
        "Direct chart link" if evidence and _area_event_relevance(evidence[0], area) >= 2
        else "Broader chart link" if evidence
        else "General reflection"
    )
    return {
        "area": area.title().replace(" And ", " and "),
        "priority": priority,
        "chart_basis": _area_chart_basis(area, natal, evidence),
        "interpretation": outlook,
        "opportunity": _area_opportunity(supportive or focused, area, system, natal),
        "challenge": _area_challenge(demanding, area, system, natal),
        "practical_action": _area_specific_action(area, evidence),
        "evidence": evidence,
        "_index": index,
    }


def _turning_point_rank(event: dict[str, Any]) -> float:
    """Rank personal contacts by calculated strength, target importance, and orb."""
    target = str(event.get("natal_body") or "").replace("_", "").replace(" ", "").casefold()
    target_weight = 1.3 if target in {"sun", "moon", "ascendant", "asc", "midheaven", "mc"} else 1.0
    transit_weight = _PLANET_IMPORTANCE.get(str(event.get("transit_body") or ""), 0.65)
    try:
        orb = abs(float(event.get("orb"))) if event.get("orb") is not None else 3.0
    except (TypeError, ValueError):
        orb = 3.0
    precision_weight = 1.0 + (0.12 / (1.0 + orb))
    return _event_strength(event) * target_weight * transit_weight * precision_weight


def _select_turning_point_events(
    events: list[dict[str, Any]], *, system: str, limit: int = 4,
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Select a small, balanced Section 04 set without changing Section 02 selection."""
    if system == "vedic":
        return _select_vedic_contact_windows(
            events,
            profile=profile or {},
            limit=limit,
            # Section 04 has room for two top-ranked sustained relationships.
            # This lets a significant contact such as Jupiter's aspect to the
            # natal Sun appear beside the leading Saturn contact without
            # filling the page with lower-ranked background links.
            max_sustained=2,
        )
    ranked = sorted(
        events,
        key=lambda item: (
            -_turning_point_rank(item),
            -_event_strength(item),
            str(item.get("_peak_date") or item.get("start_date") or "9999-12-31"),
        ),
    )
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    body_counts: dict[str, int] = {}
    house_counts: dict[Any, int] = {}

    def add(item: dict[str, Any]) -> bool:
        key = str(item.get("_key") or id(item))
        body = str(item.get("transit_body") or "")
        house = item.get("natal_house")
        if key in seen or body_counts.get(body, 0) >= 2:
            return False
        if house is not None and house_counts.get(house, 0) >= 2:
            return False
        selected.append(item)
        seen.add(key)
        body_counts[body] = body_counts.get(body, 0) + 1
        if house is not None:
            house_counts[house] = house_counts.get(house, 0) + 1
        return True

    # Make sure the month does not present every selected contact as a strain.
    # Vedic sign-based relationships remain neutral and use strength ranking only.
    if system != "vedic":
        for polarity in ("supportive", "demanding", "focused"):
            candidate = next(
                (item for item in ranked if _event_polarity(item, system) == polarity),
                None,
            )
            if candidate:
                add(candidate)
    for item in ranked:
        if len(selected) >= limit:
            break
        add(item)
    selected.sort(key=lambda item: (-_turning_point_rank(item), str(item.get("_peak_date") or "9999-12-31")))
    return selected[:limit]


def _turning_point_synthesis(events: list[dict[str, Any]], system: str) -> str:
    if not events:
        return (
            "No personal transit-to-natal window stands out under the selected criteria this month. "
            "Use the calendar markers only as general context, not as personal predictions."
        )
    short_topics = {
        1: "self-direction", 2: "resources", 3: "communication", 4: "home and family",
        5: "creative expression", 6: "daily work", 7: "relationships and agreements",
        8: "shared responsibilities", 9: "wider plans", 10: "career direction",
        11: "networks and longer-term aims", 12: "reflection and behind-the-scenes work",
    }
    topics = list(dict.fromkeys(
        short_topics.get(int(item["natal_house"]), str(item.get("natal_house_theme") or ""))
        for item in events
        if item.get("natal_house") is not None or item.get("natal_house_theme")
    ))[:3]
    topic_text = _english_names(topics) if topics else "several natal themes"
    if system == "vedic" or any(item.get("sign_based") for item in events):
        return (
            f"Taken together, the selected sign-based periods touch {topic_text}. "
            "Read them as a connected backdrop for the month; this method does not classify contacts as supportive or demanding."
        )
    tones = {_event_polarity(item, system) for item in events}
    if "supportive" in tones and "demanding" in tones:
        return (
            f"The selected dates combine cooperative contacts with contacts that call for adjustment across {topic_text}. "
            "Use the easier openings to support thoughtful choices, and check capacity and terms around the more demanding periods."
        )
    if "supportive" in tones:
        return (
            f"The selected contacts offer cooperative themes around {topic_text}. "
            "Use them to prepare a practical next step while checking that it fits your circumstances."
        )
    if "demanding" in tones:
        return (
            f"The selected contacts emphasize review and adjustment around {topic_text}. "
            "Clarify expectations and available support before adding commitments."
        )
    return (
        f"The selected contacts bring {topic_text} into focus. "
        "Treat these periods as prompts to review priorities, not as predictions of an outcome."
    )


def _turning_point_reading(event: dict[str, Any]) -> str:
    """Build a concise event-specific fallback for the Section 04 timeline."""
    meanings = {
        "Sun": "self-expression", "Moon": "emotional needs",
        "Mercury": "communication", "Venus": "values and cooperation",
        "Mars": "initiative", "Jupiter": "expansion",
        "Saturn": "responsibility", "Uranus": "change",
        "Neptune": "ideals", "Pluto": "deep change",
        "Chiron": "sensitive experiences",
        "North Node": "long-term direction", "South Node": "past patterns",
        "Midheaven": "professional direction", "MC": "professional direction",
        "Ascendant": "self-direction", "ASC": "self-direction",
    }
    transit = str(event.get("transit_body") or "The transiting planet")
    target = _reader_planet_name(event.get("natal_body"))
    transit_theme = meanings.get(transit, "a changing focus")
    target_theme = meanings.get(target, "a personal theme")
    system = "vedic" if event.get("sign_based") else "western"
    polarity = _event_polarity(event, system)
    if system == "vedic":
        aspect_number = int(event.get("aspect_number") or 7)
        ordinal = _ordinal(aspect_number)
        house = event.get("natal_house")
        house_theme = str(event.get("natal_house_theme") or "")
        transit_context = {
            "Saturn": "structure, limits and sustained responsibility",
            "Jupiter": "growth, perspective and confidence",
            "Mars": "initiative and how effort is directed",
            "Sun": "focus and purpose",
            "Moon": "changing needs and responses",
            "Venus": "values and cooperation",
            "Mercury": "thinking and communication",
        }.get(transit, transit_theme)
        natal_context = {
            "Sun": "purpose and self-direction",
            "Moon": "emotional needs",
            "Mercury": "communication and learning",
            "Venus": "values and relationships",
            "Mars": "initiative and shared effort",
            "Jupiter": "growth and judgment",
            "Saturn": "responsibility and long-term commitments",
        }.get(target, target_theme)
        house_clause = (
            f" in your {int(house)}{_ordinal(int(house))} house of {house_theme}"
            if house is not None and house_theme else ""
        )
        sentence = (
            f"{transit}'s {aspect_number}{ordinal}-sign aspect reaches the sign containing your natal {target}{house_clause}, "
            f"connecting {transit_context} with {natal_context}."
        )
        reflection_by_house = {
            1: "A wider outlook may surface new directions; consider which possibility fits your sense of purpose.",
            2: "Consider how a wider possibility fits your resources and personal values.",
            3: "Clear information and a measured conversation can help turn the idea into a workable step.",
            4: "Consider how this direction fits the support and responsibilities around home and family.",
            5: "Give one creative or personal aim room to develop without adding more than you can sustain.",
            6: "Check how the idea fits your daily responsibilities and routines.",
            7: "Clarify expectations and make room for the needs of everyone involved.",
            8: "Review shared obligations and terms before taking on more.",
            9: "Long-range learning and travel plans may call for patience and a clearer sense of purpose.",
            10: "Distinguish a meaningful professional goal from responsibilities you can realistically sustain.",
            11: "Use trusted contacts to test a wider aim before committing resources to it.",
            12: "Make sure a larger aim leaves room for focused work and recovery.",
        }
        sentence += " " + reflection_by_house.get(
            int(house) if house is not None else 0,
            "Treat the connection as a reflective prompt, not a promised outcome.",
        )
        practical = {
            1: "Set one personal priority before responding to competing demands.",
            2: "Review resources and needs before expanding a commitment.",
            3: "Clarify information and expectations before making a decision.",
            4: "Agree on responsibilities and support at home before adding more.",
            5: "Give one creative or personal goal a realistic scope.",
            6: "Check how the plan fits your daily workload and routines.",
            7: "Make roles and expectations explicit in an agreement.",
            8: "Review shared obligations and terms before committing.",
            9: "Set a checkpoint for reviewing progress before making a larger commitment.",
            10: "Compare responsibility with available capacity and clear authority.",
            11: "Use one trusted contact or group to clarify a longer-term aim.",
            12: "Protect time for focused work and recovery.",
        }
        if house is not None:
            sentence += " " + practical.get(int(house), "Use the theme to review current priorities.")
        else:
            sentence += " Treat it as symbolic context, not a promised outcome."
        return sentence
    elif polarity == "supportive":
        sentence = f"{transit}'s {event.get('aspect')} to natal {target} may help {transit_theme} work with {target_theme}."
    elif polarity == "demanding":
        sentence = f"{transit}'s {event.get('aspect')} to natal {target} may put {transit_theme} at odds with {target_theme}; check where adjustment is needed."
    elif polarity == "focused":
        sentence = f"{transit}'s conjunction with natal {target} brings {transit_theme} and {target_theme} into focus."
    else:
        sentence = f"This contact connects {transit_theme} with {target_theme} in the monthly picture."
    house = event.get("natal_house")
    house_theme = event.get("natal_house_theme")
    if house is not None and house_theme:
        sentence += f" Natal {target} is in your {int(house)}{_ordinal(int(house))} house of {house_theme}."
    return sentence


def _build_profile(chart: dict[str, Any], options: dict[str, Any], calculated: dict[str, Any]) -> dict[str, Any]:
    start_day, end_day = _local_month_bounds(options)
    tz_name = str((chart.get("place") or {}).get("tz") or "UTC")
    natal = _make_natal_profile(chart)
    if str(chart.get("system") or "").lower() == "vedic":
        vedic = _vedic_month_context(chart, natal, start_day, end_day)
        raw_windows = vedic["graha_drishti_windows"]
        # Vedic interpretation uses sign-based graha drishti and Gochar. The
        # daily angular-contact engine remains available as calculation data,
        # but is not relabeled as classical Vedic aspect doctrine.
        evidence_windows = [
            {
                **item,
                "aspect": f"{item['aspect_number']}{_ordinal(item['aspect_number'])} sign aspect",
                "date_label": (
                    f"Throughout {start_day.strftime('%B')}"
                    if (date.fromisoformat(item["end_date"]) - date.fromisoformat(item["start_date"])).days >= end_day.day - 3 else
                    f"{date.fromisoformat(item['start_date']).strftime('%d %b')}"
                    if item["start_date"] == item["end_date"] else
                    f"{date.fromisoformat(item['start_date']).strftime('%d %b')}-{date.fromisoformat(item['end_date']).strftime('%d %b')}"
                ),
                "zodiac": "sidereal",
                "sign_based": True,
            }
            for item in raw_windows
        ]
    else:
        vedic = None
        evidence_windows = _western_groups(calculated.get("events") or [], natal, options, tz_name)

    for item in evidence_windows:
        if item.get("natal_house") is None and item.get("natal_body"):
            item["natal_house"] = _house_for_body(natal, str(item["natal_body"]))
            item["natal_house_theme"] = _HOUSE_THEMES.get(item["natal_house"], "") if item.get("natal_house") else ""
    evidence_windows.sort(key=lambda item: (-_event_strength(item), str(item.get("start_date") or "")))
    # Give the Vedic sign-based evidence private keys after sorting.
    for index, item in enumerate(evidence_windows, start=1):
        item["_key"] = f"{('V' if vedic else 'M')}{index:03d}"

    raw_events = calculated.get("events") or []
    signatures = _natal_signature_candidates(natal, evidence_windows)
    section01_house_theme = _whole_sign_transit_house_theme(
        natal, raw_events, start_day, end_day
    )
    planetary_climate = _western_planetary_climate(
        chart, natal, start_day, end_day, evidence_windows
    )
    weeks = _weekly_windows(start_day, end_day)
    profile: dict[str, Any] = {
        "year": start_day.year,
        "month": start_day.month,
        "month_name": start_day.strftime("%B"),
        "month_start": start_day.isoformat(),
        "month_end": end_day.isoformat(),
        "timezone": tz_name,
        "system": str(chart.get("system") or "western").lower(),
        "natal": natal,
        "evidence_windows": evidence_windows,
        "raw_events": raw_events,
        "natal_signatures": signatures,
        "section01_house_theme": section01_house_theme,
        "planetary_climate": planetary_climate,
        "weeks": weeks,
        "vedic": vedic,
        "raw_event_count": len(calculated.get("events") or []),
        "contextual_eclipses": _contextual_eclipse_cards(
            calculated.get("events") or [], tz_name, start_day, end_day
        ),
        "birth_time_caveat": _birth_time_note(chart, time_known=natal["time_known"]),
        "calculation_options": {
            "step_days": int(options.get("step_days") or 1),
            "transit_bodies": list(options.get("transit_bodies") or []),
            "aspects": dict(options.get("aspects") or {}),
        },
    }
    narratives = _natural_narratives(profile)
    profile["narratives"] = narratives
    profile["sections"] = _assemble_sections(profile, narratives)
    return profile


def _reader_planet_name(value: Any) -> str:
    raw = str(value or "")
    normalized = raw.replace("_", "").replace(" ", "").casefold()
    if normalized in {"truenode", "meannode", "northnode"}:
        return "North Node"
    if normalized in {"southnode", "ketu"}:
        return "South Node"
    return raw


def _english_names(names: list[str]) -> str:
    names = [name for name in names if name]
    if len(names) < 2:
        return names[0] if names else ""
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{', '.join(names[:-1])}, and {names[-1]}"


def _natal_aspect_readings(natal: dict[str, Any], relationships: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Explain the three closest natal aspects through their actual placements."""
    body_by_name = natal.get("body_by_name") or {}
    output = []
    aspect_words = {
        "conjunction": "conjunct", "opposition": "opposite", "square": "square",
        "trine": "trine", "sextile": "sextile", "quincunx": "quincunx",
    }
    meanings = {
        "Sun": "purpose", "Moon": "emotional needs", "Mercury": "communication",
        "Venus": "values", "Mars": "initiative", "Jupiter": "growth",
        "Saturn": "responsibility", "Uranus": "experimentation",
        "Neptune": "ideals", "Pluto": "transformation",
        "Chiron": "lessons from sensitive experiences",
        "TrueNode": "long-term development", "MeanNode": "long-term development",
        "North Node": "long-term development", "South Node": "past patterns and release",
    }
    def orb_rank(item: dict[str, Any]) -> float:
        try:
            return abs(float(item.get("orb"))) if item.get("orb") is not None else 99.0
        except (TypeError, ValueError):
            return 99.0

    selected = sorted(relationships, key=orb_rank)[:3]
    for item in selected:
        first_raw, second_raw = str(item.get("planet_1") or ""), str(item.get("planet_2") or "")
        first, second = _reader_planet_name(first_raw), _reader_planet_name(second_raw)
        first_body = body_by_name.get(first_raw) or {}
        second_body = body_by_name.get(second_raw) or {}
        first_meaning = meanings.get(first_raw, "a personal theme")
        second_meaning = meanings.get(second_raw, "a personal theme")
        aspect = str(item.get("aspect") or "contact").casefold()
        if aspect == "conjunction":
            opening = f"This conjunction brings {first_meaning} and {second_meaning} together."
        elif aspect == "opposition":
            opening = f"This opposition can create tension between {first_meaning} and {second_meaning}; a balanced response is useful."
        elif aspect == "square":
            opening = f"This square can create friction between {first_meaning} and {second_meaning}, calling for adjustment."
        elif aspect in {"trine", "sextile"}:
            opening = f"This {aspect} can help {first_meaning} and {second_meaning} work together."
        else:
            opening = f"This {aspect} connects {first_meaning} with {second_meaning}; consider how they interact in practice."

        short_house_themes = {
            1: "self-direction", 2: "resources and values", 3: "communication and learning",
            4: "home and foundations", 5: "creativity and self-expression",
            6: "daily work and service", 7: "partnerships and agreements",
            8: "shared commitments", 9: "wider plans and learning",
            10: "career and public responsibilities", 11: "networks and long-term aims",
            12: "reflection and work behind the scenes",
        }
        first_house, second_house = first_body.get("house"), second_body.get("house")
        if first_house and second_house and first_house == second_house:
            house_theme = short_house_themes.get(int(first_house), "the same life area")
            context = (
                f"Both planets are in your {first_house}{_ordinal(int(first_house))} house, "
                f"linking these themes to {house_theme}."
            )
        elif first_house and second_house:
            first_theme = short_house_themes.get(int(first_house), "one life area")
            second_theme = short_house_themes.get(int(second_house), "another life area")
            context = (
                f"In your chart, {first} is in the {first_house}{_ordinal(int(first_house))} house and "
                f"{second} in the {second_house}{_ordinal(int(second_house))}; the aspect links "
                f"{first_theme} with {second_theme}."
            )
        else:
            context = "House context is omitted because the birth time is not available."
        orb = item.get("orb")
        orb_label = f"Orb {float(orb):.2f} degrees" if orb is not None else "Sign-based relationship"
        phase = "Applying" if item.get("applying") is True else "Separating" if item.get("applying") is False else ""
        label = aspect_words.get(aspect, aspect)
        output.append({
            "title": f"{first} {label} {second}",
            "orb_label": f"{orb_label}{f' | {phase.lower()}' if phase else ''}",
            "interpretation": f"{opening} {context}",
            "planet_1": first,
            "planet_2": second,
            "aspect": aspect,
            "orb": orb,
        })
    return output


def _natal_signature_cards(
    natal: dict[str, Any], natal_aspects: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """Select and explain distinct natal anchors from calculated chart data."""
    body_by_name = natal.get("body_by_name") or {}
    signatures: list[dict[str, str]] = []
    time_known = natal.get("time_known") is not False
    house_system = re.sub(
        r"[\s-]+", "_", str(natal.get("house_system") or "").strip().casefold()
    )
    western_placidus = (
        str(natal.get("system") or "").strip().casefold() == "western"
        and house_system == "placidus"
    )
    house_topics = {
        1: "self-direction and personal presence", 2: "security and personal resources",
        3: "everyday communication and decisions", 4: "home, family and belonging",
        5: "creativity, enjoyment and self-expression", 6: "daily work and routines",
        7: "partnerships and one-to-one exchange", 8: "shared commitments and trust",
        9: "study, travel and long-range plans", 10: "responsibility and public contribution",
        11: "communities, ideals and long-term aims", 12: "reflection and private restoration",
    }
    planet_roles = {
        "Sun": "purpose and self-expression", "Moon": "emotional needs",
        "Mercury": "communication and learning", "Venus": "values and cooperation",
        "Mars": "initiative and effort", "Jupiter": "growth and perspective",
        "Saturn": "responsibility and structure", "Uranus": "experimentation and change",
        "Neptune": "ideals and imagination", "Pluto": "deep change and resolve",
        "Chiron": "sensitive experiences and learning",
    }
    aspect_roles = {
        "Sun": "purpose", "Moon": "emotional needs", "Mercury": "communication",
        "Venus": "values", "Mars": "initiative", "Jupiter": "growth",
        "Saturn": "responsibility", "Uranus": "change", "Neptune": "ideals",
        "Pluto": "deep change", "Chiron": "sensitive experiences",
    }
    relationships = list(natal_aspects or natal.get("relationships") or [])
    used_aspects: set[frozenset[str]] = set()

    def canonical(value: Any) -> str:
        return _reader_planet_name(value).replace(" ", "").casefold()

    def house_of(body: dict[str, Any]) -> int | None:
        if not time_known or body.get("house") is None:
            return None
        try:
            return int(body["house"])
        except (TypeError, ValueError):
            return None

    def aspect_pair(item: dict[str, Any]) -> frozenset[str]:
        return frozenset((canonical(item.get("planet_1")), canonical(item.get("planet_2"))))

    def strongest_aspect(planets: set[str], *, both_in_group: bool = False) -> dict[str, Any] | None:
        normalized = {canonical(name) for name in planets}
        candidates: list[tuple[float, dict[str, Any]]] = []
        for item in relationships:
            first, second = canonical(item.get("planet_1")), canonical(item.get("planet_2"))
            if not first or not second or aspect_pair(item) in used_aspects:
                continue
            if both_in_group:
                if first not in normalized or second not in normalized:
                    continue
            elif first not in normalized and second not in normalized:
                continue
            try:
                orb = abs(float(item.get("orb")))
            except (TypeError, ValueError):
                orb = 99.0
            candidates.append((orb, item))
        return min(candidates, key=lambda pair: pair[0])[1] if candidates else None

    def aspect_explanation(item: dict[str, Any]) -> str:
        first = _reader_planet_name(item.get("planet_1"))
        second = _reader_planet_name(item.get("planet_2"))
        first_role = aspect_roles.get(first, "a personal priority")
        second_role = aspect_roles.get(second, "another personal priority")
        aspect = str(item.get("aspect") or "relationship").casefold()
        dynamics = {
            "conjunction": f"brings {first_role} and {second_role} together",
            "trine": f"can help {first_role} and {second_role} work together",
            "sextile": f"offers a useful opening between {first_role} and {second_role}",
            "square": f"can create friction between {first_role} and {second_role}",
            "opposition": f"asks you to balance {first_role} with {second_role}",
            "quincunx": f"may call for adjustment between {first_role} and {second_role}",
        }
        text = (
            f"The natal {aspect} between {first} and {second} "
            f"{dynamics.get(aspect, f'connects {first_role} with {second_role}')}."
        )
        first_body = body_by_name.get(str(item.get("planet_1") or "")) or {}
        second_body = body_by_name.get(str(item.get("planet_2") or "")) or {}
        first_house, second_house = house_of(first_body), house_of(second_body)
        if first_house is not None and second_house is not None:
            first_topic = house_topics.get(first_house, "one life area")
            second_topic = house_topics.get(second_house, "another life area")
            if first_house == second_house:
                text += f" Both are placed in the {first_house}{_ordinal(first_house)} house, anchoring this pattern in {first_topic}."
            else:
                text += f" It links {first_topic} with {second_topic}."
        return text

    rising_copy = {
        "Aries": "Your approach favors direct action, initiative and clear goals.",
        "Taurus": "Your approach favors steadiness, practical choices and dependable values.",
        "Gemini": "Your approach favors curiosity, conversation and learning through variety.",
        "Cancer": "Your approach is guided by care, sensitivity and the need for a secure base.",
        "Leo": "Your approach favors creative expression, warmth and meaningful contribution.",
        "Virgo": "Your approach favors useful skills, careful observation and practical improvement.",
        "Libra": "Your approach values cooperation, fairness and thoughtful exchange.",
        "Scorpio": "Your approach favors focus, privacy and a closer look beneath the surface.",
        "Sagittarius": "Your approach seeks wider perspective, discovery and room to grow.",
        "Capricorn": "Your approach favors structure, responsibility and steady progress.",
        "Aquarius": "Your approach favors independent thought, networks and future-facing ideas.",
        "Pisces": "Your approach is guided by imagination, empathy and sensitivity to context.",
    }
    ruler_by_sign = {
        "Aries": "Mars", "Taurus": "Venus", "Gemini": "Mercury", "Cancer": "Moon",
        "Leo": "Sun", "Virgo": "Mercury", "Libra": "Venus", "Scorpio": "Mars",
        "Sagittarius": "Jupiter", "Capricorn": "Saturn", "Aquarius": "Saturn", "Pisces": "Jupiter",
    }
    rising = natal.get("lagna_sign") if time_known else None
    if rising:
        ruler = ruler_by_sign.get(str(rising))
        ruler_body = body_by_name.get(ruler or "") or {}
        ruler_house = house_of(ruler_body)
        ruler_sign = str(ruler_body.get("sign") or "")
        if ruler and ruler_house is not None:
            ruler_sign_text = f" in {ruler_sign}" if ruler_sign else ""
            ruler_detail = (
                f" Its traditional ruler, {ruler}{ruler_sign_text}, is in the {ruler_house}{_ordinal(ruler_house)} house, "
                f"connecting this approach with {house_topics.get(ruler_house, 'that life area')}. "
                f"This places {planet_roles.get(ruler, 'its central quality')} at the center of how you engage that area; "
                "a deliberate next step can help put that quality to work."
            )
        elif ruler and ruler_sign:
            ruler_detail = (
                f" Its traditional ruler, {ruler} in {ruler_sign}, carries this approach through "
                f"{planet_roles.get(ruler, 'your personal priorities')}."
            )
        else:
            ruler_detail = " This describes a starting style, not a fixed outcome."
        signatures.append({
            "label": str(rising).upper() + " RISING",
            "title": f"{rising} Rising",
            "body": rising_copy.get(
                str(rising), "Your Ascendant describes your first approach to new situations."
            ) + ruler_detail,
        })
    elif body_by_name.get("Sun"):
        sun_body = body_by_name["Sun"]
        sun_sign = str(sun_body.get("sign") or "")
        sun_house = house_of(sun_body)
        house_detail = (
            f" Its placement in the {sun_house}{_ordinal(sun_house)} house connects purpose with "
            f"{house_topics.get(sun_house, 'that life area')}."
            if sun_house is not None else ""
        )
        signatures.append({
            "label": "NATAL SUN",
            "title": f"Sun in {sun_sign}" if sun_sign else "Natal Sun",
            "body": (
                "The Sun describes a central style of purpose and self-expression."
                f"{house_detail} Use it as a clue to what feels meaningful, not as a limit on what you can do."
            ),
        })

    moon = body_by_name.get("Moon")
    if moon:
        moon_sign = str(moon.get("sign") or "")
        moon_house = house_of(moon)
        sign_response = {
            "Aries": "direct and ready to act", "Taurus": "steady and comfort-seeking",
            "Gemini": "curious and responsive to new ideas", "Cancer": "protective and attuned to familiar surroundings",
            "Leo": "warm and expressive", "Virgo": "careful and attentive to practical details",
            "Libra": "aware of fairness and relationship balance", "Scorpio": "intense and focused on trust",
            "Sagittarius": "optimistic and drawn to broader meaning", "Capricorn": "measured and focused on reliability",
            "Aquarius": "independent and idea-oriented", "Pisces": "imaginative and sensitive to atmosphere",
        }
        if moon_house is not None:
            label = f"{moon_sign.upper()} MOON - {moon_house}{_ordinal(moon_house).upper()} HOUSE"
            body = (
                f"Emotionally, you may be {sign_response.get(moon_sign, 'personal and responsive')}. "
                f"In the {moon_house}{_ordinal(moon_house)} house, that response is tied to "
                f"{house_topics.get(moon_house, 'everyday priorities')}."
            )
        else:
            label = f"{moon_sign.upper()} MOON" if moon_sign else "NATAL MOON"
            body = (
                f"Emotionally, you may be {sign_response.get(moon_sign, 'personal and responsive')}. "
                "The birth time does not support a reliable house-specific reading here."
                if moon_sign else "The Moon describes emotional needs and everyday responses."
            )
        moon_aspect = strongest_aspect({"Moon"})
        if moon_aspect:
            body += " " + aspect_explanation(moon_aspect)
            used_aspects.add(aspect_pair(moon_aspect))
        signatures.append({
            "label": label,
            "title": f"{moon_sign} Moon" + (f" - {moon_house}{_ordinal(moon_house)} House" if moon_house is not None else ""),
            "body": body,
        })

    traditional = {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"}
    planets_by_house: dict[int, list[dict[str, Any]]] = {}
    for name in traditional:
        body = body_by_name.get(name)
        house = house_of(body or {})
        if body and house is not None:
            planets_by_house.setdefault(house, []).append(body)
    concentrations = sorted(
        ((len(items), house, items) for house, items in planets_by_house.items() if len(items) >= 3),
        key=lambda row: (-row[0], row[1]),
    )
    if concentrations:
        _, house, items = concentrations[0]
        planet_order = "Sun Moon Mercury Venus Mars Jupiter Saturn".split()
        items.sort(key=lambda item: planet_order.index(str(item.get("name"))) if str(item.get("name")) in planet_order else 99)
        names = [str(item.get("name")) for item in items]
        signs = [str(item.get("sign") or "") for item in items if item.get("sign")]
        sign = max(dict.fromkeys(signs), key=signs.count) if signs else ""
        role_parts = [aspect_roles[name] for name in names if name in aspect_roles]
        roles = _english_names(role_parts) if role_parts else "several personal themes"
        house_topic = house_topics.get(house, "important life themes")
        cluster_aspect = strongest_aspect(set(names), both_in_group=True)
        if cluster_aspect:
            aspect_copy = " " + aspect_explanation(cluster_aspect)
            used_aspects.add(aspect_pair(cluster_aspect))
        else:
            aspect_copy = (
                " These functions share a house, so clarify which commitment deserves the most sustained effort "
                "when priorities compete."
            )

        mixed_or_incomplete_signs = len(signs) != len(items) or len(set(signs)) > 1
        use_neutral_placidus_heading = western_placidus and mixed_or_incomplete_signs
        if use_neutral_placidus_heading:
            grouped_by_sign: dict[str, list[str]] = {}
            missing_sign_names: list[str] = []
            for item in items:
                body_name = str(item.get("name") or "planet")
                body_sign = str(item.get("sign") or "").strip()
                if body_sign:
                    grouped_by_sign.setdefault(body_sign, []).append(body_name)
                else:
                    missing_sign_names.append(body_name)
            placement_parts = [
                f"{_english_names(body_names)} in {body_sign}"
                for body_sign, body_names in grouped_by_sign.items()
            ]
            placement_detail = "; ".join(placement_parts)
            if missing_sign_names:
                missing_detail = f"the sign for {_english_names(missing_sign_names)} is unavailable"
                placement_detail = "; ".join(part for part in (placement_detail, missing_detail) if part)
            group_copy = (
                f"The {house}{_ordinal(house)} house groups these placements: {placement_detail}. "
                f"Together, they bring {roles} into {house_topic}."
            )
            heading_names = (
                f"{', '.join(names[:-1])} & {names[-1]}" if len(names) > 1 else names[0]
            )
            neutral_title = f"{house}{_ordinal(house)} House Emphasis – {heading_names}"
            signature_label = f"{house}{_ordinal(house).upper()} HOUSE EMPHASIS"
        else:
            sign_title = f"{sign} - " if sign else ""
            neutral_title = f"{sign_title}{house}{_ordinal(house)} House"
            signature_label = (
                f"{sign.upper()} - {house}{_ordinal(house).upper()} HOUSE"
                if sign else f"{house}{_ordinal(house).upper()} HOUSE CONCENTRATION"
            )
            group_copy = (
                f"Your {_english_names(names)} bring {roles} into {house_topic}."
            )
        signatures.append({
            "label": signature_label,
            "title": neutral_title,
            "body": (
                f"{group_copy} {aspect_copy.strip()} "
                "Consider which commitments in this area deserve consistent follow-through."
            ),
        })

    # When there is no distinct house concentration, use the strongest unused
    # natal aspect. The relationship itself remains grounded in chart data.
    for aspect in natal_aspects:
        if len(signatures) >= 3:
            break
        pair = aspect_pair(aspect)
        if pair in used_aspects:
            continue
        signatures.append({
            "label": "NATAL ASPECT",
            "title": str(aspect.get("title") or "Natal relationship"),
            "body": aspect_explanation(aspect),
        })
        used_aspects.add(pair)

    if len(signatures) < 3 and rising:
        ruler = ruler_by_sign.get(str(rising))
        placement = body_by_name.get(ruler or "") or {}
        if ruler and placement:
            house = house_of(placement)
            sign = str(placement.get("sign") or "the natal chart")
            location = f" in the {house}{_ordinal(house)} house" if house is not None else ""
            topic = house_topics.get(house, "the broader chart") if house is not None else "the broader chart"
            signatures.append({
                "label": "CHART RULER",
                "title": f"{ruler} in {sign}{location}",
                "body": (
                    f"As ruler of your rising sign, {ruler} carries its approach into {topic}. "
                    f"Its placement gives {planet_roles.get(ruler, 'this chart point')} a central role in how you engage that area."
                ),
            })
    return signatures[:3]

def _house_activation_interpretation(
    house: int, event: dict[str, Any], natal_planets: list[str], natal: dict[str, Any]
) -> str:
    theme = _HOUSE_THEMES.get(house, "this life area")
    target_raw = str(event.get("natal_body") or "")
    target = _reader_planet_name(target_raw)
    transit = str(event.get("transit_body") or "The transit")
    aspect = str(event.get("aspect") or "contact").casefold()
    all_planets = [_reader_planet_name(str(name)) for name in natal_planets]
    body_by_name = natal.get("body_by_name") or {}
    target_body = body_by_name.get(target_raw) or {}
    target_sign = target_body.get("sign")
    short_themes = {
        1: "self-direction", 2: "resources and values", 3: "communication and learning",
        4: "home and foundations", 5: "creativity and self-expression",
        6: "daily work and service", 7: "partnerships and agreements",
        8: "shared commitments", 9: "wider plans and learning",
        10: "career and public responsibilities", 11: "networks and long-term aims",
        12: "reflection and work behind the scenes",
    }
    short_theme = short_themes.get(house, theme)
    if len(all_planets) > 1:
        signs = list(dict.fromkeys(
            str((body_by_name.get(str(name)) or {}).get("sign") or "")
            for name in natal_planets
            if (body_by_name.get(str(name)) or {}).get("sign")
        ))
        sign_note = f" in {_english_names(signs)}" if signs else ""
        foundation = (
            f"Your natal {_english_names(all_planets)}{sign_note} form a cluster in the "
            f"{house}{_ordinal(house)} house, giving {short_theme} a strong place in the chart."
        )
    else:
        planet_meanings = {
            "Sun": "purpose and self-expression", "Moon": "emotional needs",
            "Mercury": "communication and learning", "Venus": "values and cooperation",
            "Mars": "initiative and effort", "Jupiter": "growth and perspective",
            "Saturn": "responsibility and discipline", "Uranus": "independence and change",
            "Neptune": "ideals and imagination", "Pluto": "deep change",
            "Chiron": "learning from sensitive experiences",
            "TrueNode": "long-term development", "MeanNode": "long-term development",
        }
        planet_meaning = planet_meanings.get(target_raw, "personal priorities")
        placement = f" in {target_sign}" if target_sign else ""
        foundation = (
            f"Your natal {target}{placement} ties {planet_meaning} to {short_theme}."
        )

    transit_effects = {
        "Sun": "visibility", "Moon": "emotional responses",
        "Mercury": "clear communication", "Venus": "values and agreements",
        "Mars": "initiative", "Jupiter": "growth", "Saturn": "structure",
        "Uranus": "change", "Neptune": "ideals", "Pluto": "deep change",
    }
    target_effects = {
        "Sun": "purpose", "Moon": "emotional needs", "Mercury": "communication",
        "Venus": "values", "Mars": "initiative", "Jupiter": "plans for growth",
        "Saturn": "responsibility", "Uranus": "independence", "Neptune": "ideals",
        "Pluto": "deep change",
        "Chiron": "lessons from sensitive experiences",
        "TrueNode": "long-term direction",
        "MeanNode": "long-term direction",
    }
    transit_effect = transit_effects.get(transit, "a changing focus")
    target_effect = target_effects.get(target_raw, "personal priorities")
    if aspect == "conjunction":
        link = f"{transit}'s conjunction to your natal {target} brings {transit_effect} and {target_effect} into focus together."
    elif aspect in {"opposition", "square", "quincunx"}:
        link = f"{transit}'s {aspect} to your natal {target} can create tension between {transit_effect} and {target_effect}."
    elif aspect in {"trine", "sextile"}:
        link = f"{transit}'s {aspect} to your natal {target} can make it easier to combine {transit_effect} with {target_effect}."
    else:
        link = f"{transit}'s contact to your natal {target} brings this theme into view."
    actions = {
        3: "Clarify what is expected, then leave room to respond.",
        7: "Clarify roles and terms before making a commitment.",
        9: "Check the time, cost and support before expanding a wider plan.",
        10: "Choose one professional priority and define a manageable next step.",
        11: "Follow up with the people connected to one specific longer-term aim.",
    }
    action = actions.get(house) or _glance_window_action(event)
    return f"{foundation} {link} {action}"


def _house_activation_cards(
    events: list[dict[str, Any]], natal: dict[str, Any], profile: dict[str, Any], limit: int = 4
) -> list[dict[str, Any]]:
    by_house: dict[int, list[dict[str, Any]]] = {}
    for event in events:
        house = event.get("natal_house")
        if house is not None:
            by_house.setdefault(int(house), []).append(event)
    natal_houses = {int(item["house"]): item for item in natal.get("houses") or []}
    ranked = []
    for house, house_events in by_house.items():
        lead = max(house_events, key=_event_strength)
        ranked.append(( _event_strength(lead), house, lead, natal_houses.get(house, {})))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    cards = []
    for _strength, house, event, natal_house in ranked[:limit]:
        cards.append({
            "house": house,
            "theme": _HOUSE_THEMES.get(house, "Natal house theme"),
            "sign": natal_house.get("sign"),
            "natal_planets": [_reader_planet_name(str(name)) for name in (natal_house.get("natal_planets") or [])],
            "selected_contacts": len(house_events),
            "date": _section01_when(event, profile),
            "contact": _section01_contact_label(event),
            "interpretation": _house_activation_interpretation(
                house, event, [str(name) for name in (natal_house.get("natal_planets") or [])], natal
            ),
            "_sort_day": str(event.get("_peak_date") or event.get("start_date") or "9999-12-31"),
        })
    cards.sort(key=lambda item: str(item.get("_sort_day") or "9999-12-31"))
    for item in cards:
        item.pop("_sort_day", None)
    return cards


def _transit_house_focus_interpretation(signature: dict[str, Any]) -> str:
    """Explain a sustained transit-through-house theme without calling it an aspect."""
    house = int(signature.get("house") or 0)
    topics = {
        1: "self-direction and personal priorities", 2: "resources and personal values",
        3: "communication, learning and local commitments", 4: "home and family foundations",
        5: "creative plans and personal interests", 6: "daily work, routines and service",
        7: "partnerships, clients and agreements", 8: "shared resources and responsibilities",
        9: "learning, travel and longer-range plans", 10: "professional direction and public responsibilities",
        11: "networks and longer-term aims", 12: "reflection, recovery and behind-the-scenes work",
    }
    bodies = [str(item) for item in signature.get("transit_bodies") or []]
    retrograde = {str(item) for item in signature.get("retrograde_bodies") or []}
    notes = {
        "Jupiter": "Jupiter can broaden expectations and invite growth.",
        "Saturn": "Saturn emphasizes limits, structure and sustained responsibility.",
        "Mars": (
            "Retrograde Mars makes it useful to reconsider how initiative is shared."
            if "Mars" in retrograde else "Mars emphasizes initiative and how effort is directed."
        ),
    }
    topic = topics.get(house, "this area of life")
    body_notes = " ".join(notes[body] for body in bodies if body in notes)
    actions = {
        3: "Review details and expectations before making promises.",
        7: "Clarify roles, timing and terms before committing.",
        9: "Check timing, cost and practical support before expanding the plan.",
        10: "Compare new responsibilities with the time and support available.",
        11: "Give shared plans clear responsibilities and a workable next step.",
    }
    action = actions.get(house, "Use the period to review priorities and available support.")
    return (
        f"{topic.capitalize()} come into focus in this part of your chart. "
        f"{body_notes} {action}"
    )


def _section02_contact_interpretation(event: dict[str, Any]) -> str:
    """Give Section 02 a concise, chart-linked reading of a selected contact."""
    transit = str(event.get("transit_body") or "This transit")
    target = _reader_planet_name(event.get("natal_body"))
    aspect = str(event.get("aspect") or "contact").casefold()
    focus = {
        "Sun": "visibility and purpose", "Moon": "emotional responses",
        "Mercury": "communication and learning", "Venus": "values and cooperation",
        "Mars": "initiative and effort", "Jupiter": "growth and perspective",
        "Saturn": "responsibility and limits", "Uranus": "change and independence",
        "Neptune": "ideals and imagination", "Pluto": "deep change",
        "Chiron": "learning from sensitive experiences",
        "TrueNode": "long-term direction", "MeanNode": "long-term direction",
        "North Node": "long-term direction", "Ascendant": "personal direction",
        "Midheaven": "public and career direction", "MC": "public and career direction",
    }
    transit_focus = focus.get(transit, "a changing focus")
    natal_focus = focus.get(target, "personal priorities")
    if aspect in {"trine", "sextile"}:
        link = f"{transit}'s {transit_focus} can work constructively with your natal {target}'s {natal_focus}."
    elif aspect in {"square", "opposition", "quincunx"}:
        link = f"{transit}'s {transit_focus} can create tension with your natal {target}'s {natal_focus}."
    elif aspect in {"conjunction", "conjunct"}:
        link = f"{transit} brings its {transit_focus} into contact with your natal {target}'s {natal_focus}."
    else:
        link = f"{transit}'s {transit_focus} connects with your natal {target}'s {natal_focus}."

    house = event.get("natal_house")
    if house is not None:
        house = int(house)
        theme = str(event.get("natal_house_theme") or _HOUSE_THEMES.get(house, "this area of life"))
        actions = {
            1: "Set one clear personal priority before reacting.",
            2: "Review costs and existing commitments before agreeing to more.",
            3: "Clarify what has been said and what remains undecided.",
            4: "Agree on one practical home or family responsibility.",
            5: "Make room for a personal or creative goal without overloading the schedule.",
            6: "Choose a manageable routine and protect time to complete it.",
            7: "Confirm roles and expectations before making a commitment.",
            8: "Check shared costs and responsibilities before deciding.",
            9: "Review the time, cost and support behind a wider plan.",
            10: "Define one visible priority and check its workload and support.",
            11: "Give a shared goal one clear next step.",
            12: "Protect time for focused work and reflection.",
        }
        return (
            f"{link} Since your natal {target} is in the {house}{_ordinal(house)} house, "
            f"this contact relates to {theme}. {actions.get(house, 'Choose one practical next step based on current circumstances.')}"
        )

    if str(event.get("natal_target_type") or "").casefold() == "angle":
        angle_theme = "career and public direction" if target.casefold() in {"mc", "midheaven"} else "personal approach and direction"
        return f"{link} The contact reaches your {target}, an angle associated with {angle_theme}. Use it to review priorities and expectations."
    return f"{link} House context is not assigned, so read this through the two planetary themes rather than a specific life area."


def _planner_window_label(begin: date, finish: date) -> str:
    return f"{begin.day} to {finish.day} {begin.strftime('%B')}"


def _expand_month_end_planner_window(
    weekly_actions: list[dict[str, Any]], month_end_value: str | None
) -> list[dict[str, Any]]:
    """Split a legacy 22-to-month-end planner interval when a short final block exists."""
    if not weekly_actions or not month_end_value:
        return weekly_actions
    last = weekly_actions[-1]
    try:
        begin = date.fromisoformat(str(last.get("start_date") or ""))
        finish = date.fromisoformat(str(month_end_value))
    except (TypeError, ValueError):
        return weekly_actions

    # New reports have a distinct final weekly interval already. Keep this
    # compatibility path for older or externally supplied four-period data.
    if begin.day != 22 or finish.day <= 28:
        return weekly_actions

    split = date(begin.year, begin.month, 28)
    final_begin = date(begin.year, begin.month, 29)
    week_card = {
        **last,
        "date": _planner_window_label(begin, split),
        "period": _planner_window_label(begin, split),
        "start_date": begin.isoformat(),
        "end_date": split.isoformat(),
    }
    month_end_card = {
        **last,
        "date": _planner_window_label(final_begin, finish),
        "period": _planner_window_label(final_begin, finish),
        "start_date": final_begin.isoformat(),
        "end_date": finish.isoformat(),
        "priority": "Review the bigger picture",
        "stage": "Review",
        "action": "Choose one useful priority to carry into next month before adding another commitment.",
        # This is a general planning prompt, not a new astrological contact.
        "chart_factors": [],
    }
    return weekly_actions[:-1] + [week_card, month_end_card]


def _assemble_sections(
    profile: dict[str, Any], narratives: dict[str, Any], *, llm_personalized: bool = False
) -> dict[str, Any]:
    natal = profile["natal"]
    events = profile["evidence_windows"]
    vedic_mode = bool(profile.get("vedic"))
    event_cards = []
    for event in events:
        event_cards.append({
            "date": event.get("date_label") or event.get("start_date"),
            "start_date": event.get("start_date"),
            "end_date": event.get("end_date"),
            "_peak_date": event.get("_peak_date"),
            "contact": event.get("contact_label") or _natural_contact_label(event),
            "transit_body": event.get("transit_body"),
            "aspect": event.get("aspect"),
            "natal_body": event.get("natal_body"),
            "natal_sign": event.get("natal_sign") or (natal.get("body_by_name") or {}).get(event.get("natal_body"), {}).get("sign"),
            "natal_house": event.get("natal_house"),
            "natal_house_theme": event.get("natal_house_theme"),
            "orb": event.get("orb"),
            "exact_hit_time_utc": event.get("exact_hit_time_utc"),
            "sample_count": event.get("sample_count"),
            "interpretation": narratives.get("event_readings", {}).get(event.get("_key"), _natural_fallback(event)),
            "_private_key": event.get("_key"),
        })
    sigs = []
    for item in narratives.get("themes", []):
        sigs.append({
            "title": item.get("title"), "natal_basis": item.get("natal_basis"),
            "theme": item.get("theme"), "date": item.get("date_label"),
            "contact": item.get("month_link"), "interpretation": item.get("interpretation"),
        })
    active_houses = _house_activation_cards(events, natal, profile, limit=4)
    natal_aspects = _natal_aspect_readings(natal, natal.get("relationships") or [])
    natal_signatures = _natal_signature_cards(natal, natal_aspects)
    whole_sign_house_theme = profile.get("section01_house_theme")
    transit_house_focus = None
    if whole_sign_house_theme:
        house = int(whole_sign_house_theme.get("house") or 0)
        house_row = next((item for item in natal.get("houses") or [] if int(item.get("house") or 0) == house), {})
        focus_bodies = list(whole_sign_house_theme.get("transit_bodies") or [])
        focus_body_phrase = _english_names(focus_bodies) if focus_bodies else "The transiting planets"
        focus_sign = whole_sign_house_theme.get("sign")
        focus_contact = (
            f"{focus_body_phrase} transit {focus_sign}, the sign of your {house}{_ordinal(house)} house."
            if focus_sign else str(whole_sign_house_theme.get("evidence_sentence") or "")
        )
        transit_house_focus = {
            "house": house,
            "theme": whole_sign_house_theme.get("theme"),
            "sign": whole_sign_house_theme.get("sign"),
            "date": whole_sign_house_theme.get("date_label"),
            "contact": focus_contact,
            "transit_bodies": list(whole_sign_house_theme.get("transit_bodies") or []),
            "retrograde_bodies": list(whole_sign_house_theme.get("retrograde_bodies") or []),
            "natal_planets": [_reader_planet_name(str(name)) for name in (house_row.get("natal_planets") or [])],
            "interpretation": _transit_house_focus_interpretation(whole_sign_house_theme),
        }
    synthesis_house_ids = list(dict.fromkeys(
        [int(item["house"]) for item in active_houses[:3]]
        + ([int(transit_house_focus["house"])] if transit_house_focus else [])
    ))
    short_house_topics = {
        1: "self-direction", 2: "resources and values", 3: "communication and everyday decisions",
        4: "home and family", 5: "creative expression", 6: "daily work and routines",
        7: "partnerships and agreements", 8: "shared commitments", 9: "wider plans and learning",
        10: "career and public responsibilities", 11: "groups and long-term aims",
        12: "reflection and work behind the scenes",
    }
    synthesis_topics = [short_house_topics[house] for house in synthesis_house_ids if house in short_house_topics]
    if len(synthesis_topics) >= 3:
        synthesis_topics = synthesis_topics[:3]
    if synthesis_topics:
        synthesis_label = _english_names(synthesis_topics)
        house_activation_synthesis = (
            f"Together, these contacts connect {synthesis_label}. Use the dates to clarify expectations and check that larger plans fit the time, support and responsibilities available."
        )
    else:
        house_activation_synthesis = (
            "Read these chart links as a connected set of themes. Use the dates to review priorities and the practical support available."
        )

    selected_turning_events = _select_distinct_windows(events, 7, max_per_body=2, max_per_house=2)
    # Section 04 has its own balanced, ranked selection. Section 02 continues
    # to use selected_turning_events unchanged so its chart reference remains stable.
    contextual_eclipses = profile.get("contextual_eclipses") or []
    if vedic_mode:
        gochar_count = min(2, len((profile.get("vedic") or {}).get("gochar_ingresses") or []))
        eclipse_count = min(len(contextual_eclipses), 2)
        section04_limit = max(1, min(2, 6 - gochar_count - eclipse_count))
    else:
        section04_limit = max(3, 6 - min(len(contextual_eclipses), 2))
    section04_events = _select_turning_point_events(
        events, system=str(profile.get("system") or "western"), limit=section04_limit,
        profile=profile,
    )
    turning_points = []
    for rank, event in enumerate(section04_events, start=1):
        source = next((entry for entry in event_cards if entry.get("_private_key") == event.get("_key")), {})
        card = {key: value for key, value in source.items() if not key.startswith("_")}
        polarity = _event_polarity(event, str(profile.get("system") or "western"))
        polarity_labels = {
            "supportive": "Supportive", "demanding": "Demanding",
            "focused": "Focused", "neutral": "Vedic sign-based",
        }
        target = _reader_planet_name(event.get("natal_body"))
        house = event.get("natal_house")
        sign = event.get("natal_sign")
        if house is not None:
            natal_context = f"Natal {target}" + (f" in {sign}" if sign else "") + (
                f", {int(house)}{_ordinal(int(house))} house: "
                f"{event.get('natal_house_theme') or _HOUSE_THEMES.get(int(house), 'this life area')}"
            )
        else:
            natal_context = f"Natal {target}" + (f" in {sign}" if sign else "")
            if not natal.get("time_known"):
                natal_context += "; house omitted because birth time is unknown"
        display_date = _section01_when(event, profile)
        exact_date = bool(event.get("exact_hit_time_utc")) and not display_date.startswith("Around ")
        card.update({
            "rank": rank,
            "rank_label": "Leading contact" if rank == 1 else "Also notable",
            "date": display_date,
            "date_note": (
                "Sign-based period" if event.get("sign_based") else
                "Calculated exact date" if exact_date else "Closest sampled day"
            ),
            "active_window": event.get("date_label") or "",
            "contact": event.get("contact_label") or card.get("contact"),
            "tone": polarity_labels.get(polarity, "Selected contact"),
            "natal_context": natal_context,
            "interpretation": (
                _turning_point_reading(event)
                if vedic_mode else
                _clean_llm_text(
                    narratives.get("event_readings", {}).get(event.get("_key")),
                    _turning_point_reading(event),
                    max_chars=320,
                )
                if llm_personalized else _turning_point_reading(event)
            ),
            "practical_action": _glance_window_action(event),
        })
        turning_points.append(card)
    if vedic_mode:
        for ingress in _select_vedic_gochar_ingresses(profile.get("vedic"), limit=2):
            gochar_card = _vedic_gochar_turning_card(ingress, natal)
            gochar_card.pop("_sort_date", None)
            turning_points.append(gochar_card)
    contextual_eclipses = [
        {**item, "tone": "Calendar context", "rank_label": "Not a personal contact"}
        for item in (profile.get("contextual_eclipses") or [])
    ]
    turning_points.extend(contextual_eclipses)
    turning_point_synthesis = _turning_point_synthesis(section04_events, str(profile.get("system") or "western"))

    # Section 02 reuses the same selected personal contacts as the turning-
    # points timeline. That keeps the two pages consistent while letting the
    # chart page explain the natal placement and house theme in plain language.
    personal_transit_contacts = []
    dated_personal_contacts = [
        item for item in selected_turning_events
        if item.get("transit_body") and item.get("natal_body") and item.get("aspect")
    ]
    dated_personal_contacts.sort(key=lambda item: str(item.get("_peak_date") or item.get("start_date") or "9999-12-31"))
    for item in dated_personal_contacts[:4]:
        target = _reader_planet_name(item.get("natal_body"))
        house = item.get("natal_house")
        house_theme = item.get("natal_house_theme")
        sign = item.get("natal_sign")
        if house is not None:
            natal_context = (
                f"Natal {target} in {sign or 'your chart'}, {int(house)}{_ordinal(int(house))} house: "
                f"{house_theme or _HOUSE_THEMES.get(int(house), 'this area of life')}"
            )
        else:
            natal_context = f"Natal {target}" + (f" in {sign}" if sign else "")
            if not natal.get("time_known"):
                natal_context += "; house omitted because birth time is unknown"
        label_event = {**item, "natal_body": target}
        calculated_interpretation = _section02_contact_interpretation(item)
        narrative_interpretation = narratives.get("event_readings", {}).get(item.get("_key"))
        interpretation = (
            _clean_llm_text(narrative_interpretation, calculated_interpretation, max_chars=260)
            if llm_personalized else calculated_interpretation
        )
        personal_transit_contacts.append({
            "date": _section01_when(item, profile),
            "contact": _section01_contact_label(label_event),
            "natal_context": natal_context,
            "interpretation": interpretation,
            "natal_house": house,
        })

    planner_windows = _select_distinct_windows(events, 5, max_per_body=2, max_per_house=2)
    key_date_cards = []
    for event in planner_windows:
        card = next((item for item in event_cards if item.get("_private_key") == event.get("_key")), {})
        area_options = _relationship_area_for_event(event)
        key_date_cards.append({
            "date": card.get("date"),
            "priority": card.get("contact"),
            "action": _natural_action(area_options[0] if area_options else "personal growth", event),
        })

    def weekly_event_rows(selected_contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Resolve selected contact evidence to public event cards for one section."""
        by_key = {
            str(item.get("_key")): item for item in selected_contacts
            if item.get("_key")
        }
        rows = []
        for card in event_cards:
            key = str(card.get("_private_key") or "")
            selected = by_key.get(key)
            if selected is None:
                continue
            if selected.get("_weekly_overlap_context"):
                rows.append({
                    **card,
                    "_weekly_background": bool(selected.get("_weekly_background")),
                    "_weekly_overlap_context": True,
                    "_weekly_overlap_start": selected.get("_weekly_overlap_start"),
                    "_weekly_overlap_end": selected.get("_weekly_overlap_end"),
                })
            elif selected.get("_weekly_background"):
                rows.append({**card, "_weekly_background": True})
            else:
                rows.append(card)
        return rows

    def weekly_chart_factors(week_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        factors = []
        for item in week_events:
            target = _reader_planet_name(item.get("natal_body"))
            if item.get("_weekly_overlap_context"):
                try:
                    overlap_start = date.fromisoformat(str(item["_weekly_overlap_start"])[:10])
                    overlap_end = date.fromisoformat(str(item["_weekly_overlap_end"])[:10])
                    if overlap_start == overlap_end:
                        overlap_label = f"{overlap_start.day} {overlap_start.strftime('%b')}"
                    elif overlap_start.month == overlap_end.month:
                        overlap_label = (
                            f"{overlap_start.day}-{overlap_end.day} "
                            f"{overlap_end.strftime('%b')}"
                        )
                    else:
                        overlap_label = (
                            f"{overlap_start.day} {overlap_start.strftime('%b')}-"
                            f"{overlap_end.day} {overlap_end.strftime('%b')}"
                        )
                    event_date = f"Observed overlap: {overlap_label}"
                except (KeyError, TypeError, ValueError):
                    event_date = f"Observed overlap: {item.get('date_label') or 'within this week'}"
            elif item.get("_weekly_background"):
                event_date = f"Ongoing context: {item.get('date') or item.get('date_label') or 'throughout the month'}"
            elif item.get("_peak_date"):
                try:
                    system = str(profile.get("system") or "western")
                    exact_day = _exact_local_hit_date(item, str(profile.get("timezone") or "UTC"))
                    if system == "vedic":
                        peak = date.fromisoformat(str(item["_peak_date"])[:10])
                        date_text = f"{peak.day} {peak.strftime('%b')}"
                        date_prefix = "Sign-based period"
                    elif exact_day:
                        date_text = f"{exact_day.day} {exact_day.strftime('%b')}"
                        date_prefix = "Exact contact"
                    else:
                        peak = date.fromisoformat(str(item["_peak_date"])[:10])
                        date_text = f"{peak.day} {peak.strftime('%b')}"
                        date_prefix = "Closest sampled day"
                    event_date = f"{date_prefix}: {date_text}"
                except (TypeError, ValueError):
                    event_date = f"Observed window: {item.get('date')}"
            else:
                event_date = f"Observed window: {item.get('date')}" if item.get("date") else "During this period"
            natal_context = f"Natal {target}"
            if item.get("natal_sign"):
                natal_context += f" in {item['natal_sign']}"
            if item.get("natal_house") is not None:
                natal_context += (
                    f", {int(item['natal_house'])}{_ordinal(int(item['natal_house']))} house: "
                    f"{item.get('natal_house_theme') or _HOUSE_THEMES.get(int(item['natal_house']), 'chart theme')}"
                )
            factors.append({
                "date": event_date,
                "contact": _section01_contact_label({**item, "natal_body": target}) or str(item.get("contact") or "Selected Vedic sign-based contact"),
                "natal_context": natal_context,
                "house_theme": item.get("natal_house_theme"),
                "tone": _event_polarity(item, str(profile.get("system") or "western")),
                "ongoing_context": bool(item.get("_weekly_background")),
                "overlap_context": bool(item.get("_weekly_overlap_context")),
                "interpretation": narratives.get("event_readings", {}).get(
                    item.get("_private_key"), item.get("interpretation")
                ),
            })
        return factors

    weekly = []
    weekly_plan_cards = []
    for week, narrative in zip(profile["weeks"], narratives.get("weeks", [])):
        # The same selected contacts support the weekly reading and planner row.
        section05_events = weekly_event_rows(
            narrative.get("section05_evidence") or narrative.get("evidence", [])
        )
        planner_factors = weekly_chart_factors(section05_events)
        section05_factors = list(planner_factors)
        gochar_shift = narrative.get("gochar_shift")
        if vedic_mode and gochar_shift:
            gochar_factor = _vedic_week_gochar_factor(gochar_shift)
            transit_name = _reader_planet_name(gochar_shift.get("planet")).casefold()
            matching_shift_contacts = [
                item for item in section05_events
                if _reader_planet_name(item.get("transit_body")).casefold() == transit_name
            ]
            ordered_week_events = matching_shift_contacts + [
                item for item in section05_events if item not in matching_shift_contacts
            ]
            section05_factors = [gochar_factor] + weekly_chart_factors(ordered_week_events)
        section05_interpretation = (
            narrative.get("section05_interpretation") or narrative.get("interpretation")
        )
        week_public_events = [
            {k: v for k, v in item.items() if not k.startswith("_")}
            for item in section05_events
        ]
        if vedic_mode and gochar_shift:
            week_public_events.insert(0, _vedic_week_gochar_factor(gochar_shift))
        weekly.append({
            "period": week["period"], "start_date": week["start_date"], "end_date": week["end_date"],
            "focus": narrative.get("focus"),
            "interpretation": section05_interpretation,
            "planning_stage": narrative.get("planning_stage"),
            "practical_action": narrative.get("practical_action"),
            "chart_factors": section05_factors,
            "events": week_public_events,
        })
        weekly_plan_cards.append({
            "date": week["period"], "period": week["period"],
            "start_date": week["start_date"], "end_date": week["end_date"],
            "priority": narrative.get("planner_focus") or narrative.get("focus"),
            "stage": narrative.get("planning_stage"),
            "action": narrative.get("planner_action") or narrative.get("practical_action"),
            "chart_factors": planner_factors,
        })

    weekly_plan_cards = _expand_month_end_planner_window(
        weekly_plan_cards, profile.get("month_end")
    )

    month_arc = []
    if weekly:
        arc_indices = list(dict.fromkeys((0, len(weekly) // 2, len(weekly) - 1)))
        arc_labels = ("Prepare", "Respond", "Review")
        for arc_index, week_index in enumerate(arc_indices):
            item = weekly[week_index]
            month_arc.append({
                "stage": arc_labels[min(arc_index, len(arc_labels) - 1)],
                "period": item.get("period"),
                "focus": item.get("focus"),
                "summary": item.get("interpretation"),
                "action": item.get("practical_action"),
            })

    chart_settings = {
        "system": natal.get("system"), "zodiac": natal.get("zodiac"),
        "house_system": natal.get("house_system"), "ayanamsha": natal.get("ayanamsha"),
        "time_precision": natal.get("time_precision"),
        "time_known": natal.get("time_known"),
        "timezone": profile["timezone"],
    }
    if profile.get("vedic"):
        vedic = profile["vedic"]
        dasha = vedic.get("dasha_periods") or []
        dasha_summary = []
        for item in dasha:
            level_name = "Mahadasha" if item["level"] == 1 else "Antardasha"
            label = f"{level_name}: {item['lord']} ({item['start']} to {item['end']})"
            if label not in dasha_summary:
                dasha_summary.append(label)
        transit_summary = []
        for row in vedic.get("gochar_snapshots") or []:
            for planet, sign in (row.get("signs") or {}).items():
                houses_lagna = (row.get("houses_from_lagna") or {}).get(planet)
                houses_moon = (row.get("houses_from_moon") or {}).get(planet)
                transit_summary.append({
                    "date": row["date"], "planet": planet, "sign": sign,
                    "house_from_lagna": houses_lagna,
                    "house_from_moon": houses_moon,
                })
        house_label = str(natal.get("house_system") or "whole sign").replace("_", " ").replace("-", " ").title()
        ayanamsha_label = str(natal.get("ayanamsha") or "Lahiri").title()
        methodology = {
            "astronomical_basis": (
                f"Sidereal Vedic astrology with {ayanamsha_label} ayanamsha. "
                f"The selected house framework is {house_label} when birth-time data supports houses. "
                "The ayanamsha sets the sidereal reference; houses are counted from the natal Lagna when available."
            ),
            "interpretive_rules": (
                "Transit relationships use classical Parashari sign-based graha drishti. "
                "Gochar house context is read from the natal Lagna and Moon when available; "
                "Vimshottari Mahadasha and Antardasha context is included when supported by the supplied birth details. "
                "These sign-based relationships are distinct from degree-based Western aspects."
            ),
            "timing_and_orbs": (
                "These are sign-based periods, not degree-orb contacts or exact event dates. "
                "The dates show when the listed sign relationship applies within this monthly forecast; "
                "they do not promise an event on a particular day."
            ),
            "what_this_is_not": (
                "Astrological themes are symbolic prompts for reflection and planning. "
                "They do not guarantee events or replace professional medical, financial or legal advice."
            ),
            "monthly_window_selection": (
                "Repeated observations of the same relationship are grouped into a date window. "
                "The weekly pages summarize selected contacts; the planner turns the themes into practical review steps. "
                "The forecast highlights selected links rather than treating every sky change as a separate event."
            ),
        }
        evidence_window_note = (
            "The dates describe sign-level relationships during the selected period; "
            "they do not identify an exact degree contact or promise an event."
        )
    else:
        dasha_summary = []
        transit_summary = []
        aspects = profile.get("calculation_options", {}).get("aspects") or {}
        aspect_names = {
            "conjunction": "conjunctions", "conjunct": "conjunctions",
            "square": "squares", "trine": "trines", "opposition": "oppositions",
            "sextile": "sextiles", "quincunx": "quincunxes",
        }
        configured_types = [
            aspect_names.get(str(item).casefold(), str(item).replace("_", " "))
            for item in (aspects.get("types") or [])
        ]
        if len(configured_types) > 1:
            aspect_text = ", ".join(configured_types[:-1]) + " and " + configured_types[-1]
        else:
            aspect_text = configured_types[0] if configured_types else "the selected aspects"
        orb = aspects.get("orb_deg")
        orb_text = f" up to {float(orb):g} degrees" if orb is not None else ""
        step_days = max(1, int(profile.get("calculation_options", {}).get("step_days") or 1))
        scan_text = "daily" if step_days == 1 else f"at {step_days}-day intervals"
        house_label = str(natal.get("house_system") or "whole sign").replace("_", " ").replace("-", " ").title()
        methodology = {
            "astronomical_basis": (
                f"Western astrology uses the tropical zodiac. Natal house references follow {house_label} houses "
                "when the birth time supports them. The zodiac identifies planetary signs; the house system organizes "
                "life areas from the Ascendant."
            ),
            "interpretive_rules": (
                f"Transits are compared with natal planets and chart angles using {aspect_text}{orb_text}. "
                "House placements provide life-area context; the aspects describe symbolic relationships, not outcomes. "
                "Only contacts that meet the selected transit, aspect and orb settings appear."
            ),
            "timing_and_orbs": (
                f"Transit positions are checked {scan_text}. Exact contact dates are shown when available; "
                "otherwise the report identifies the closest sampled day. A displayed window shows dates within the selected orb, "
                "not necessarily the full transit duration."
            ),
            "what_this_is_not": (
                "Astrological themes are symbolic prompts for reflection and planning. "
                "They do not guarantee events or replace professional medical, financial or legal advice."
            ),
            "monthly_window_selection": (
                "Repeated observations of the same transit-to-natal contact are grouped into one date window. "
                "The weekly pages summarize selected contacts; the planner turns the themes into practical review steps. "
                "The forecast highlights selected links rather than treating every sky change as a separate event."
            ),
        }
        evidence_window_note = (
            "Observed windows show the dates on which a selected contact met the chosen orb during the scan. "
            "They may not show the full duration of the transit."
        )

    important_windows = (
        _select_vedic_contact_windows(events, profile=profile, limit=4)
        if vedic_mode else
        _select_glance_windows(
            events, tz_name=str(profile.get("timezone") or "UTC"), limit=4
        )
    )
    event_by_key = {item.get("_key"): item for item in events}
    glance_themes = []
    theme_narratives = narratives.get("themes", [])
    whole_sign_house_theme = profile.get("section01_house_theme")
    # A sustained pair of transiting planets in one Whole Sign house is a
    # different kind of monthly theme from a transit-to-natal aspect. Keep the
    # natal signature cards in Section 02 intact and use this extra theme only
    # on the Section 01 summary page.
    section01_direct_themes = theme_narratives[:2] if whole_sign_house_theme else theme_narratives[:3]
    for item in section01_direct_themes:
        evidence = [event_by_key[key] for key in item.get("evidence_keys", []) if key in event_by_key]
        primary_evidence = evidence[0] if evidence else None
        glance_themes.append({
            "title": _GLANCE_THEME_TITLES.get(str(item.get("family") or "general"), _GLANCE_THEME_TITLES["general"]),
            "natal_basis": item.get("natal_basis"),
            "theme": item.get("theme"),
            "family": item.get("family"),
            "when": _section01_when(primary_evidence, profile) if primary_evidence else "This month",
            "contact": primary_evidence.get("contact_label") if primary_evidence else "",
            "evidence_sentence": _glance_evidence_sentence(primary_evidence, natal),
            "interpretation": item.get("interpretation"),
            "_sort_day": (
                str(primary_evidence.get("_peak_date") or primary_evidence.get("start_date") or "9999-12-31")
                if primary_evidence else "9999-12-31"
            ),
        })
    if whole_sign_house_theme:
        month_midpoint = date.fromisoformat(profile["month_start"]) + timedelta(
            days=(date.fromisoformat(profile["month_end"]).day - 1) // 2 + 1
        )
        glance_themes.append({
            "title": _GLANCE_THEME_TITLES.get(
                str(whole_sign_house_theme.get("family") or "general"),
                _GLANCE_THEME_TITLES["general"],
            ),
            "natal_basis": whole_sign_house_theme.get("natal_basis"),
            "theme": whole_sign_house_theme.get("theme"),
            "family": whole_sign_house_theme.get("family"),
            "when": whole_sign_house_theme.get("date_label"),
            "contact": "",
            "evidence_sentence": whole_sign_house_theme.get("evidence_sentence"),
            "interpretation": (
                narratives.get("section01_house_theme_interpretation")
                or _theme_fallback(whole_sign_house_theme, {})
            ),
            "_sort_day": month_midpoint.isoformat(),
        })
    glance_themes.sort(key=lambda item: str(item.get("_sort_day") or "9999-12-31"))
    for item in glance_themes:
        item.pop("_sort_day", None)
    glance_dates = []
    if not vedic_mode:
        glance_dates = _section01_date_cards(
            events, profile.get("natal_signatures") or [],
            profile.get("raw_events") or [], profile,
        )
    else:
        glance_dates = _section01_vedic_date_cards(events, profile)
    strongest_glance_windows = sorted(important_windows, key=_event_strength, reverse=True)
    if vedic_mode:
        opening_event = strongest_glance_windows[0] if strongest_glance_windows else None
        opening_family = _theme_family(
            opening_event.get("natal_house"), str(opening_event.get("natal_body") or "")
        ) if opening_event else None
        care_event = next((
            item for item in strongest_glance_windows[1:]
            if _theme_family(item.get("natal_house"), str(item.get("natal_body") or "")) != opening_family
        ), strongest_glance_windows[1] if len(strongest_glance_windows) > 1 else opening_event)
    else:
        opening_event = next((item for item in strongest_glance_windows if item.get("aspect") in {"trine", "sextile"}), None)
        demanding = sorted(
            (item for item in strongest_glance_windows if item.get("aspect") in {"square", "opposition", "quincunx"}),
            key=lambda item: (item.get("natal_house") is None, -_event_strength(item)),
        )
        lead_theme_family = str(glance_themes[0].get("family")) if glance_themes else None
        opening_family = _theme_family(
            opening_event.get("natal_house"), str(opening_event.get("natal_body") or "")
        ) if opening_event else None
        care_event = next((
            item for item in demanding
            if _theme_family(item.get("natal_house"), str(item.get("natal_body") or ""))
            not in {lead_theme_family, opening_family}
        ), demanding[0] if demanding else None)
    glance_opening_title, glance_opening = _glance_framing(opening_event, role="opening", vedic_mode=vedic_mode)
    glance_care_title, glance_care = _glance_framing(care_event, role="care", vedic_mode=vedic_mode)
    glance_opening_meta = {
        "date": _glance_window_label(opening_event, profile) if opening_event else "",
        "contact": opening_event.get("contact_label") if opening_event else "",
        "natal_context": _glance_natal_context(opening_event, natal) if opening_event else "",
    }
    glance_care_meta = {
        "date": _glance_window_label(care_event, profile) if care_event else "",
        "contact": care_event.get("contact_label") if care_event else "",
        "natal_context": _glance_natal_context(care_event, natal) if care_event else "",
    }
    glance_note = (
        "Exact dates are shown where calculated; otherwise, 'around' marks the closest sampled day. "
        "All dates are symbolic planning context, not promises."
    )
    if whole_sign_house_theme:
        glance_note += " House-transit ranges are approximate."
    if any("calendar context" in str(item.get("contact") or "").casefold() for item in glance_dates):
        glance_note += " Calendar markers are context, not personal natal contacts."
    return {
        "01_month_at_a_glance": {
            "overview": narratives.get("overview"),
            "defining_themes": glance_themes,
            "important_dates": glance_dates,
            "opportunity": narratives.get("opportunity"),
            "area_for_care": narratives.get("area_for_care"),
            "opportunity_label": "A theme to use deliberately" if vedic_mode else "Potential opening",
            "area_for_care_label": "What to monitor" if vedic_mode else "Area for care",
            "glance_opportunity_title": glance_opening_title,
            "glance_opportunity": glance_opening,
            "glance_opportunity_meta": glance_opening_meta,
            "glance_care_title": glance_care_title,
            "glance_care": glance_care,
            "glance_care_meta": glance_care_meta,
            "glance_note": (
                "Graha Drishti cards show sampled sign-based windows; Gochar changes use the first daily scan showing the new sign. Neither is a degree-exact aspect or a promised event."
                if vedic_mode else glance_note
            ),
            "monthly_focus": narratives.get("monthly_focus"),
        },
        "02_birth_chart_and_this_month": {
            "natal_signature": sigs,
            "placements": [
                {
                    "planet": item.get("name"), "sign": item.get("sign"),
                    "degree": item.get("degree_text"), "house": item.get("house"),
                    "retrograde": bool(item.get("retro")),
                    "nakshatra": item.get("nakshatra") if natal.get("system") == "vedic" else None,
                }
                for item in natal.get("bodies", [])
                if item.get("name") not in {"Chiron"} or item.get("lon") is not None
            ],
            "natal_aspects": natal_aspects,
            "natal_signatures": natal_signatures,
            "natal_relationships": natal.get("relationships", [])[:8],
            "personal_transit_contacts": personal_transit_contacts,
            "house_activations": active_houses,
            "transit_house_focus": transit_house_focus,
            "house_activation_synthesis": house_activation_synthesis,
            "planetary_climate": profile.get("planetary_climate") or {},
            "gochar": transit_summary,
            "gochar_ingresses": (profile.get("vedic") or {}).get("gochar_ingresses", []),
            "dasha_periods": dasha_summary,
            "birth_time_note": profile.get("birth_time_caveat"),
        },
        "03_life_this_month": {
            "period_context": _vedic_dasha_context(profile, natal) if vedic_mode else "",
            "opportunity_label": "Area to develop" if vedic_mode else "Potential opportunity",
            "challenge_label": "Point to consider" if vedic_mode else "What may need attention",
            "areas": [
                {
                    "area": item.get("area"), "priority": item.get("priority"),
                    "interpretation": item.get("interpretation"),
                    "monthly_outlook": item.get("interpretation"),
                    "chart_basis": item.get("chart_basis"),
                    "opportunity": item.get("opportunity"),
                    "challenge": item.get("challenge"),
                    "practical_action": item.get("practical_action"),
                    "evidence": [
                        {
                            "date": event.get("date_label"), "contact": event.get("contact_label"),
                            "transit_body": event.get("transit_body"), "aspect": event.get("aspect"),
                            "natal_body": _reader_planet_name(event.get("natal_body")),
                            "natal_sign": event.get("natal_sign"),
                            "natal_house": event.get("natal_house"),
                            "house_theme": event.get("natal_house_theme"),
                            "connection": (
                                "direct Vedic house link"
                                if vedic_mode and event.get("natal_house") in _VEDIC_AREA_HOUSES.get(str(item.get("area") or "").casefold(), ())
                                else "relevant Vedic house lord"
                                if vedic_mode and _vedic_area_event_relevance(event, str(item.get("area") or "").casefold(), natal) == 3
                                else "direct house link"
                                if not vedic_mode and _area_event_relevance(event, str(item.get("area") or "").casefold()) >= 2
                                else "broader planetary association"
                            ),
                        }
                        for event in item.get("evidence", [])
                    ],
                }
                for item in narratives.get("areas", [])
            ],
        },
        "04_major_turning_points": turning_points,
        "04_turning_point_synthesis": turning_point_synthesis,
        "05_week_by_week": weekly,
        "05_monthly_arc": month_arc,
        "06_monthly_personal_planner": {
            "key_dates": key_date_cards,
            "weekly_actions": weekly_plan_cards,
            "weekly_priorities": narratives.get("priorities", []),
            "opportunity_window": narratives.get("opportunity"),
            "period_for_care": narratives.get("area_for_care"),
            "opportunity_label": "A theme to use deliberately" if vedic_mode else "Potential opportunity",
            "care_label": "What to monitor" if vedic_mode else "Area for care",
            "reflection": narratives.get("reflection"),
            "review_prompts": narratives.get("review_prompts", []),
        },
        "07_understanding_the_forecast": {
            "calculation_settings": chart_settings,
            "methodology": methodology,
            "birth_time_note": profile.get("birth_time_caveat"),
            "evidence_window_note": evidence_window_note,
        },
    }


def _event_in_week(event_card: dict[str, Any], week: dict[str, Any]) -> bool:
    try:
        begin, finish = date.fromisoformat(week["start_date"]), date.fromisoformat(week["end_date"])
        if event_card.get("start_date") and event_card.get("end_date"):
            event_start = date.fromisoformat(str(event_card["start_date"]))
            event_end = date.fromisoformat(str(event_card["end_date"]))
            if (event_end - event_start).days > 10:
                return False
            if event_card.get("_peak_date"):
                peak = date.fromisoformat(str(event_card["_peak_date"]))
                return begin <= peak <= finish
            return event_start <= finish and event_end >= begin
        raw = event_card.get("date") or ""
        match = re.search(r"\d{1,2}\s+[A-Za-z]{3}", str(raw))
        if match:
            day_value, month_name = match.group(0).split()
            observed = date(begin.year, datetime.strptime(month_name, "%b").month, int(day_value))
        else:
            observed = date.fromisoformat(str(raw)[:10])
        return begin <= observed <= finish
    except (ValueError, TypeError):
        return False


def _monthly_natal_targets(chart: dict[str, Any], options: dict[str, Any]) -> list[str] | None:
    """Keep noon-fallback Moon/angle data out of unknown-time transit scans."""
    if chart.get("time_known", True) is not False:
        configured = options.get("natal_targets")
        return list(configured) if configured is not None else None
    configured = options.get("natal_targets")
    requested = _TIME_INDEPENDENT_NATAL_TARGETS if configured is None else configured
    if not isinstance(requested, (list, tuple, set)):
        requested = [requested]
    return [
        str(target) for target in requested
        if str(target or "").replace(" ", "").casefold() not in _TIME_DEPENDENT_POINTS
    ]


def _clean_llm_text(value: Any, fallback: str, *, max_chars: int = 520) -> str:
    if not isinstance(value, str):
        return fallback
    text = re.sub(r"\s+", " ", value).strip()
    text = text.replace(chr(0x2014), "-").replace(chr(0x2013), "-").replace(chr(0x2011), "-")
    if not text or len(text) > max_chars:
        return fallback
    if re.search(
        r"\b(?:M|V)\d{3,}\b|selected by (?:the )?(?:shared|monthly) (?:topic|selection) rule|"
        r"aspect style:|primary focus:|\bthis (?:demanding|supportive) contact\b",
        text,
        re.I,
    ):
        return fallback
    return text


def _valid_climate_narrative(
    generated: dict[str, Any], climate: dict[str, Any]
) -> bool:
    expected = len(climate.get("slow_transits") or []) + int(bool(climate.get("timing_context")))
    items = generated.get("climate_interpretations")
    thread = generated.get("climate_thread")
    if not isinstance(items, list) or len(items) != expected:
        return False
    if any(not isinstance(item, str) or not item.strip() or len(item) > 420 for item in items):
        return False
    if not isinstance(thread, str) or not thread.strip() or len(thread) > 520:
        return False
    normalized = [re.sub(r"[^a-z0-9]+", " ", item.casefold()).strip() for item in [*items, thread]]
    if len(set(normalized)) != len(normalized):
        return False
    prose = " ".join([*items, thread])
    if re.search(
        r"\b(?:M|V)\d{3,}\b|selected by (?:the )?(?:shared|monthly) (?:topic|selection) rule|"
        r"aspect style:|primary focus:|\bhouse\s+\d+\b|\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b|"
        r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|"
        r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
        prose,
        re.I,
    ):
        return False
    return True


def _valid_monthly_narrative(value: dict[str, Any], profile: dict[str, Any]) -> bool:
    """Require a complete prose response before labeling a report personalized."""
    expected_arrays = {
        "theme_interpretations": len(profile.get("natal_signatures") or []),
        "area_interpretations": len(_AREA_HOUSES),
        "area_actions": len(_AREA_HOUSES),
        "window_interpretations": min(len(profile.get("evidence_windows") or []), 12),
        "week_focus": len(profile.get("weeks") or []),
        "week_interpretations": len(profile.get("weeks") or []),
        "week_actions": len(profile.get("weeks") or []),
    }
    for key, expected_count in expected_arrays.items():
        items = value.get(key)
        if not isinstance(items, list) or len(items) < expected_count:
            return False
        if any(not isinstance(item, str) or not item.strip() for item in items[:expected_count]):
            return False
    required_strings = (
        "overview", "opportunity", "area_for_care", "reflection", "monthly_focus",
    )
    if any(not isinstance(value.get(key), str) or not value[key].strip() for key in required_strings):
        return False
    prose = [value[key] for key in required_strings]
    for key in expected_arrays:
        prose.extend(value[key][:expected_arrays[key]])
    text = " ".join(prose)
    if re.search(r"\b(?:M|V)\d{3,}\b|selected by (?:the )?(?:shared|monthly) (?:topic|selection) rule|aspect style:|primary focus:", text, re.I):
        return False
    if re.search(
        r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron|Rahu|Ketu|"
        r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)\b",
        text,
        re.I,
    ):
        return False
    if re.search(
        r"\bhouse\s+\d+\b|\b\d{4}-\d{2}-\d{2}\b|"
        r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b",
        text,
        re.I,
    ):
        return False
    if profile.get("natal", {}).get("system") == "vedic" and re.search(
        r"\b(?:positive|negative|supportive|difficult)\b", text, re.I
    ):
        return False
    return True


async def _generate_monthly_narrative(profile: dict[str, Any]) -> dict[str, Any] | None:
    """Generate concise interpretation copy without giving the model authority over facts."""
    from .llm_client import generate_section_text_with_metadata

    sections = profile["sections"]
    climate = profile.get("planetary_climate") or {}
    facts = {
        "month": f"{profile['month_name']} {profile['year']}",
        "system": profile["natal"]["system"],
        "chart_context": {
            "lagna": profile["natal"].get("lagna_sign"),
            "time_known": profile["natal"].get("time_known"),
            "natal_signature_candidates": [
                {key: item.get(key) for key in ("natal_basis", "theme", "month_link", "date_label")}
                for item in profile.get("natal_signatures", [])
            ],
            "sustained_whole_sign_house_focus": (
                {key: profile["section01_house_theme"].get(key) for key in (
                    "theme", "month_link", "date_label", "transit_bodies", "house"
                )}
                if profile.get("section01_house_theme") else None
            ),
            "dasha": (profile.get("vedic") or {}).get("dasha_periods", [])[:6],
            "gochar": (sections.get("02_birth_chart_and_this_month") or {}).get("gochar", [])[:18],
        },
        "selected_contacts": [
            {
                "date_window": item.get("date_label"),
                "contact": item.get("contact_label"),
                "natal_house_theme": item.get("natal_house_theme") or "house not available",
                "aspect_style": (
                    "sign-based Vedic context"
                    if item.get("sign_based") else _aspect_style(str(item.get("aspect") or ""))
                ),
                "natal_sign": (profile["natal"].get("body_by_name") or {}).get(item.get("natal_body"), {}).get("sign"),
            }
            for item in profile["evidence_windows"][:12]
        ],
        "life_areas": [
            {
                "area": item["area"],
                "chart_basis": item.get("chart_basis"),
                "evidence_strength": item.get("priority"),
                "contacts": [
                    {
                        "contact": contact.get("contact_label"),
                        "transit_body": contact.get("transit_body"),
                        "aspect": contact.get("aspect"),
                        "natal_body": _reader_planet_name(contact.get("natal_body")),
                        "natal_sign": contact.get("natal_sign"),
                        "natal_house": contact.get("natal_house"),
                        "natal_house_theme": contact.get("natal_house_theme"),
                        "connection": (
                            "direct house link"
                            if _area_event_relevance(contact, str(item["area"]).casefold()) >= 2
                            else "broader planetary association"
                        ),
                        "tone": _event_polarity(contact, profile["natal"]["system"]),
                    }
                    for contact in item.get("evidence") or []
                ],
            }
            for item in profile["narratives"]["areas"]
        ],
        "week_periods": [
            {
                "period": item["period"],
                "planning_stage": item.get("planning_stage"),
                "calculated_theme": item["focus"],
                "calculated_gochar_change": (
                    {
                        key: item["gochar_shift"].get(key)
                        for key in (
                            "date", "planet", "from_sign", "to_sign",
                            "from_house_lagna", "to_house_lagna",
                            "from_house_moon", "to_house_moon",
                        )
                    }
                    if item.get("gochar_shift") else None
                ),
                "month_end_synthesis": bool(
                    profile["natal"]["system"] == "vedic"
                    and week_index == len(profile["narratives"]["weeks"]) - 1
                    and not item.get("gochar_shift")
                    and not item.get("section05_evidence")
                ),
                "overlapping_influences": _weekly_overlap_prompt_data(
                    item.get("section05_evidence") or [], item, profile["natal"]["system"]
                ),
                "factors": [
                    {
                        "date_window": contact.get("date_label"),
                        "contact": contact.get("contact_label"),
                        "natal_house_theme": contact.get("natal_house_theme") or "house unavailable",
                        "tone": _event_polarity(contact, profile["natal"]["system"]),
                        "ongoing_context": bool(contact.get("_weekly_background")),
                        "overlap_context": bool(contact.get("_weekly_overlap_context")),
                    }
                    for contact in item.get("section05_evidence") or item.get("evidence") or []
                ],
                "section05_factors": [
                    {
                        "date_window": contact.get("date_label"),
                        "contact": contact.get("contact_label"),
                        "natal_house_theme": contact.get("natal_house_theme") or "house unavailable",
                        "tone": _event_polarity(contact, profile["natal"]["system"]),
                        "ongoing_context": bool(contact.get("_weekly_background")),
                        "overlap_context": bool(contact.get("_weekly_overlap_context")),
                    }
                    for contact in item.get("section05_evidence") or []
                ],
            }
            for week_index, item in enumerate(profile["narratives"]["weeks"])
        ],
        "western_planetary_climate": (
            {
                "natal_anchors": climate.get("anchors", []),
                "long_running_transits": [
                    {
                        "calculated_heading": item.get("title"),
                        "period": item.get("date_label"),
                        "calculated_context": item.get("calculated_context"),
                        "transit_house_theme": _HOUSE_THEMES.get(int(item["house"])) if item.get("house") else None,
                        "natal_contacts": [
                            {
                                "planet": contact.get("natal_body"),
                                "aspect": contact.get("aspect"),
                                "peak_date": contact.get("peak_date"),
                                "natal_house": contact.get("natal_house"),
                                "natal_house_theme": (
                                    _HOUSE_THEMES.get(int(contact["natal_house"]))
                                    if contact.get("natal_house") else None
                                ),
                            }
                            for contact in item.get("contacts") or []
                        ],
                    }
                    for item in climate.get("slow_transits") or []
                ],
                "timing_context": (
                    {
                        "calculated_heading": (climate.get("timing_context") or {}).get("title"),
                        "date": (climate.get("timing_context") or {}).get("date_label"),
                        "calculated_context": (climate.get("timing_context") or {}).get("calculated_context"),
                    }
                    if climate.get("timing_context") else None
                ),
                "active_house_themes": climate.get("active_house_themes") or [],
            }
            if profile["natal"]["system"] == "western" and climate else None
        ),
    }
    system_prompt = (
        "You write clear, restrained monthly astrology report prose for non-astrologers. "
        "Interpret only the supplied chart facts and contact relationships. Do not calculate or add placements, "
        "dates, houses, signs, aspects, events, outcomes, or techniques. Do not repeat technical facts already "
        "shown in the report. Make the overview synthesize the month's distinct themes into one clear direction. "
        "When the selected contacts support both, mention one constructive thread and one practical point to review; "
        "do not imply either guarantees an outcome. Keep Vedic sign-based contacts neutral. "
        "When a sustained Whole Sign house focus is supplied, use it as a separate house-transit theme, not as a natal aspect. "
        "For each theme, explain its specific human implication and one practical consideration without repeating "
        "the natal placement or restating the theme label. Give themes distinct openings and implications. "
        "For each life-area interpretation, use that area's chart_basis and only its listed contacts. Explain why "
        "the connection matters to that life area; when the contact is marked broader planetary association, say "
        "that it is indirect rather than presenting it as a direct house activation. Where no contact is listed, "
        "keep the outlook brief and identify it as general reflection. Do not make health, relationship, money or "
        "career predictions. "
        "Use symbolic, conditional language; never promise events or outcomes. "
        "Return one JSON object with keys overview, theme_interpretations (array), "
        "optional section01_house_theme_interpretation, area_interpretations (array), "
        "area_actions (array), window_interpretations (array), week_focus (array), week_interpretations (array), "
        "week_actions (array), opportunity, area_for_care, reflection, monthly_focus. "
        "When western_planetary_climate is supplied, also return climate_interpretations (array, matching the "
        "long_running_transits order followed by timing_context when present) and climate_thread. "
        "Keep all text concise, natural, non-repetitive and specific to its supplied evidence. "
        "Do not put IDs, code, selection rules, or software details in the prose."
    )
    user_prompt = (
        "Write report prose matching the supplied array order exactly. Each theme_interpretations item maps to "
        "one natal signature candidate; area_interpretations and area_actions map to the six life areas; "
        "if sustained_whole_sign_house_focus is present, section01_house_theme_interpretation maps to that distinct transit-through-house theme. "
        "window_interpretations maps to selected_contacts; week arrays map to week_periods. "
        "Use each week's section05_factors as the evidence for week_focus, week_interpretations and week_actions. "
        "For a supplied calculated_gochar_change, explain the dated sign shift and any calculated house change from Lagna; call its date a daily-scan observation, not an exact ingress time or natal contact. "
        "For month_end_synthesis, do not invent a new contact or April forecast; synthesize only calculated contacts that remain active at the end of this month and give a practical carry-forward step. "
        "The same focus and action appear in the Section 06 planner, so keep the title, explanation and action aligned. "
        "Center each interpretation on the supplied calculated_theme, the dominant chart area used by both sections; "
        "keep other influences secondary. "
        "Connect each Section 05 factor to its supplied "
        "natal house theme or chart point, and explain what its aspect relationship adds; do not use generic summaries such as 'themes come into focus'. "
        "When overlapping_influences is supplied, explain how those Section 05 factors combine: say whether they reinforce, contrast, "
        "or place a continuing backdrop around a shorter contact, and name the life themes being connected. Do not merely "
        "list the two factors as unrelated sentences. If no overlap data is supplied, do not claim that the factors overlap. "
        "Keep weekly interpretations to one or two concise sentences (about 200 characters) and actions to one short sentence (about 140 characters); the calculated contacts are listed separately. "
        "If two contacts share a house theme, explain how their different planetary roles change the emphasis instead of repeating the area. "
        "A factor marked ongoing_context is a sustained sign-based backdrop, not a new or exact weekly contact; describe it as continuing context. "
        "If factors is empty, do not invent a transit; "
        "briefly identify the week as a time to work with existing priorities. Do not repeat the factor labels in prose. "
        "Do not call a week an opportunity or difficult period unless the supplied factors support that framing; "
        "planning_stage is a practical planning prompt, not a prediction. "
        "Do not include dates, planet names, sign names, house numbers or exact chart facts in generated prose; "
        "those are printed from calculations separately. The overview should be two concise sentences: synthesize "
        "the distinct life themes, then identify a useful direction and one practical consideration when supported "
        "by the selected contacts. Each theme interpretation should be one "
        "or two sentences explaining a different implication and a practical focus. Do not repeat the natal basis, "
        "the theme label, or the same advice used by another theme. Avoid boilerplate openings. "
        "For life areas with no selected contact, say so briefly and make clear the suggestion is general reflection. "
        "Keep life-area interpretations concise and distinct; do not reuse the same practical advice across areas. "
        "Keep each window_interpretation to one or two short sentences (about 250 characters maximum). Explain the human theme and one practical implication from the supplied contact; the exact contact, date and natal placement are printed separately. "
        "For climate_interpretations, use the supplied calculated contacts and natal/transit house themes to explain "
        "why each specific combination matters and give one relevant practical consideration. The headings and "
        "calculated context line are printed separately, so do not repeat planet names, signs, house numbers or dates. "
        "Make each transit interpretation distinct and chart-specific. climate_thread should synthesize the supplied "
        "themes without repeating the transit cards. "
        + (
            "For Vedic sign-based links, avoid calling a contact positive, negative, supportive or difficult; explain the symbolic theme neutrally.\n\n"
            if profile["natal"]["system"] == "vedic" else
            "Use supportive language for cooperative aspects and measured adjustment language for demanding contacts.\n\n"
        )
        + json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    )
    try:
        response, _model = await generate_section_text_with_metadata(
            system_prompt, user_prompt, max_tokens=4000,
            response_format={"type": "json_object"},
        )
        start, end = response.find("{"), response.rfind("}")
        if start < 0 or end <= start:
            return None
        value = json.loads(response[start:end + 1])
        if not isinstance(value, dict) or not _valid_monthly_narrative(value, profile):
            logger.warning("MONTHLY_HOROSCOPE_LLM_RESPONSE_REJECTED", extra={"reason": "incomplete_or_unsupported_narrative"})
            return None
        return value
    except Exception:
        logger.exception("MONTHLY_HOROSCOPE_LLM_GENERATION_FAILED")
        return None


def _apply_llm_narrative(profile: dict[str, Any], generated: dict[str, Any] | None) -> None:
    if not generated:
        return
    narratives = profile["narratives"]
    fallback = _natural_narratives(profile)
    narratives["overview"] = _clean_llm_text(generated.get("overview"), fallback["overview"], max_chars=320)
    if profile.get("section01_house_theme"):
        cluster_copy = _clean_llm_text(
            generated.get("section01_house_theme_interpretation"),
            str(fallback.get("section01_house_theme_interpretation") or ""),
            max_chars=280,
        )
        if re.search(
            r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|"
            r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces|"
            r"house\s+\d+|Whole Sign)\b",
            cluster_copy,
            re.I,
        ):
            cluster_copy = str(fallback.get("section01_house_theme_interpretation") or "")
        narratives["section01_house_theme_interpretation"] = cluster_copy
    for field, output_key, fallback_key in (
        ("themes", "theme_interpretations", "interpretation"),
        ("areas", "area_interpretations", "interpretation"),
        ("areas", "area_actions", "practical_action"),
        ("weeks", "week_focus", "focus"),
        ("weeks", "week_interpretations", "section05_interpretation"),
        ("weeks", "week_actions", "practical_action"),
    ):
        targets = narratives.get(field) or []
        # The Vedic life-area copy is built from calculated bhava lords,
        # classical grahas, Gochar and Vimshottari context. Keep that grounded
        # text intact rather than replacing it with the generic monthly prose
        # schema (which intentionally omits placements and house numbers).
        if profile.get("natal", {}).get("system") == "vedic" and field == "areas":
            continue
        values = generated.get(output_key)
        if not isinstance(values, list):
            continue
        seen: set[str] = set()
        for index, target in enumerate(targets):
            if index >= len(values):
                continue
            fallback_item = fallback[field][index] if index < len(fallback[field]) else target
            if (
                field == "weeks"
                and profile.get("natal", {}).get("system") == "vedic"
                and fallback_item.get("_vedic_editorial_lock")
            ):
                # Keep Vedic weekly prose calculation-led and consistent in
                # both LLM modes; the shared prose validator strips the planet
                # and house details required for these distinctions.
                target[fallback_key] = fallback_item.get(fallback_key)
                if fallback_key == "focus":
                    target["section05_focus"] = fallback_item.get("focus")
                continue
            max_chars = 280 if field == "themes" else 520
            clean = _clean_llm_text(
                values[index], str(fallback_item.get(fallback_key) or ""), max_chars=max_chars
            )
            if field == "weeks":
                week_limit = 90 if fallback_key == "focus" else 160 if fallback_key == "practical_action" else 250
                clean = _clean_llm_text(
                    clean, str(fallback_item.get(fallback_key) or clean), max_chars=week_limit
                )
                if fallback_key == "section05_interpretation" and _weekly_overlapping_pairs(
                    target.get("section05_evidence") or [], target
                ) and not re.search(
                    r"\b(?:together|overlap(?:ping)?|reinforc\w*|contrast\w*|backdrop|shared|while)\b",
                    clean,
                    re.I,
                ):
                    clean = str(fallback_item.get(fallback_key) or clean)
            key = re.sub(r"[^a-z0-9]+", " ", clean.casefold()).strip()
            if key in seen:
                clean = str(fallback_item.get(fallback_key) or clean)
                key = re.sub(r"[^a-z0-9]+", " ", clean.casefold()).strip()
            seen.add(key)
            target[fallback_key] = clean
            if field == "weeks" and fallback_key == "focus":
                target["section05_focus"] = clean
    for key in ("opportunity", "area_for_care", "reflection", "monthly_focus"):
        narratives[key] = _clean_llm_text(generated.get(key), str(fallback.get(key) or ""), max_chars=620)
    narratives["priorities"] = [
        {
            "period": item.get("period"), "priority": item.get("planner_focus") or item.get("focus"),
            "stage": item.get("planning_stage"),
            "action": item.get("planner_action") or item.get("practical_action"),
        }
        for item in narratives.get("weeks", [])
    ]
    readings = generated.get("window_interpretations")
    if isinstance(readings, list):
        for index, item in enumerate(profile["evidence_windows"][:12]):
            if index < len(readings):
                narratives["event_readings"][item["_key"]] = _clean_llm_text(
                    readings[index], narratives["event_readings"].get(item["_key"], "")
                )
    climate = profile.get("planetary_climate") or {}
    if climate:
        if _valid_climate_narrative(generated, climate):
            climate_copy = list(generated["climate_interpretations"])
            for item, copy_text in zip(climate.get("slow_transits") or [], climate_copy):
                item["interpretation"] = _clean_llm_text(
                    copy_text, str(item.get("interpretation") or ""), max_chars=420
                )
            climate_index = len(climate.get("slow_transits") or [])
            if climate.get("timing_context"):
                timing = climate["timing_context"]
                timing["interpretation"] = _clean_llm_text(
                    climate_copy[climate_index],
                    str(timing.get("interpretation") or ""),
                    max_chars=420,
                )
            climate["interpretive_thread"] = _clean_llm_text(
                generated.get("climate_thread"),
                str(climate.get("interpretive_thread") or ""),
                max_chars=520,
            )
            climate["llm_personalized"] = True
        else:
            logger.warning(
                "MONTHLY_HOROSCOPE_CLIMATE_COPY_REJECTED",
                extra={"reason": "missing_duplicate_or_unsupported_climate_copy"},
            )
            climate["llm_personalized"] = False
    profile["sections"] = _assemble_sections(profile, narratives, llm_personalized=True)


async def build_monthly_horoscope_report(
    chart_input: dict[str, Any],
    options: dict[str, Any],
    *,
    llm: bool = False,
    name: str | None = None,
    place_label: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build raw event response plus personalized Sections 00-07 model."""
    chart = _normalize_month_chart(chart_input)
    if chart.get("time_known", True) is False:
        # Date-only chart calculations use local noon as an explicitly
        # approximate reference; house, angle and time-dependent Dasha content
        # is omitted by the profile builder.
        chart["time"] = "12:00:00"
    calculation_options = dict(options)
    if chart.get("time_known", True) is False:
        # The noon fallback is suitable for date-level planetary positions,
        # but not the Moon or chart angles. Apply this even when callers pass
        # an explicit target list, so they cannot re-enable uncertain points.
        calculation_options["natal_targets"] = _monthly_natal_targets(chart, options)
    calculated = monthly_payload(chart, calculation_options)
    profile = _build_profile(chart, options, calculated)
    if llm:
        generated = await _generate_monthly_narrative(profile)
        _apply_llm_narrative(profile, generated)
        profile["narrative_mode"] = "personalized" if generated else "standard_fallback"
    else:
        profile["narrative_mode"] = "standard"
    report = {
        "meta": {
            "year": int(options["year"]), "month": int(options["month"]),
            "month_label": profile["month_name"], "system": profile["system"],
            "time_known": profile["natal"]["time_known"],
            "narrative_mode": profile.get("narrative_mode", "deterministic"),
        },
        "events": calculated.get("events") or [],
        "highlights": calculated.get("highlights") or [],
        "sections": profile["sections"],
    }
    pdf_context = {
        "month_label": profile["month_name"],
        "year": profile["year"],
        "generated_at": datetime.now(ZoneInfo(profile["timezone"])).strftime("%d %B %Y"),
        "prepared_for": name,
        "place_label": place_label,
        "sections": profile["sections"],
        "natal": profile["natal"],
        "evidence_windows": [
            {key: value for key, value in item.items() if not key.startswith("_")}
            for item in profile["evidence_windows"]
        ],
        "calculated_event_count": len(calculated.get("events") or []),
        "llm_requested": bool(llm),
    }
    return report, pdf_context

