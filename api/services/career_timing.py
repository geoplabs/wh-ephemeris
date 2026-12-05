"""Ambition-linked timing records built from existing calculation services.

Western transit contacts are calculated by ``transits_engine``. This module
only selects the chart factors and formats those calculated contacts; it does
not calculate planetary positions or infer event dates itself.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from math import isfinite
import re
from typing import Any, Dict, List, Optional, Tuple

from .career_signatures import (
    CAREER_SIGNATURE_LIBRARY, _chart_facts, _house_number, _longitude, _matches_any,
    normalize_planning_horizon,
)
from . import ephem
from .constants import SIGN_NAMES


_HORIZON_MONTHS = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}
_PLANETARY_TRANSIT_BODIES = {
    "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
    "uranus", "neptune", "pluto", "truenode", "chiron",
}
_RULE_HOUSE_PROFILE_KEYS = {
    str(number): "career_houses" for number in range(1, 13)
}
_LEGACY_HOUSE_PROFILE_KEYS = {
    "1": "first_house", "2": "second_house", "5": "fifth_house",
    "6": "sixth_house", "7": "seventh_house", "9": "ninth_house",
    "10": "tenth_house", "11": "eleventh_house", "12": "twelfth_house",
}
_ANGLE_NAMES = {
    "mc": "Midheaven", "midheaven": "Midheaven",
    "asc": "Ascendant", "ascendant": "Ascendant",
    "dsc": "Descendant", "descendant": "Descendant",
    "ic": "IC",
}
_ASPECT_MODE = {
    "conjunction": "the conjunction combines these symbols",
    "sextile": "the sextile is traditionally supportive",
    "trine": "the trine is traditionally supportive",
    "square": "the square is traditionally challenging",
    "opposition": "the opposition is traditionally challenging",
}
WESTERN_CAREER_TIMING_VERSION = "western-career-timing-1.1.1"


def _key(value: Any) -> str:
    key = re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
    return {"rahu": "truenode", "meannode": "truenode", "northnode": "truenode", "southnode": "ketu"}.get(key, key)


def _house_section(profile: Dict[str, Any], house_number: Any) -> Dict[str, Any]:
    key = str(house_number)
    house_map = profile.get("career_houses") or {}
    section = None
    if key.isdigit():
        section = house_map.get(key) or house_map.get(int(key))
    if isinstance(section, dict):
        return section
    legacy = _LEGACY_HOUSE_PROFILE_KEYS.get(key)
    value = profile.get(legacy) if legacy else None
    return value if isinstance(value, dict) else {}


def _add_months(start: date, months: int) -> date:
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def _utc_period_interval(period: Dict[str, Any]) -> Optional[Tuple[datetime, datetime]]:
    """Parse a dasha interval as UTC [start, end), preserving precise bounds."""
    start_value = period.get("start_utc") or period.get("start_date") or period.get("start")
    end_value = period.get("end_utc") or period.get("end_date") or period.get("end")
    try:
        period_start = datetime.fromisoformat(str(start_value).replace("Z", "+00:00"))
        period_end = datetime.fromisoformat(str(end_value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if period_start.tzinfo is None:
        period_start = period_start.replace(tzinfo=timezone.utc)
    else:
        period_start = period_start.astimezone(timezone.utc)
    if period_end.tzinfo is None:
        period_end = period_end.replace(tzinfo=timezone.utc)
    else:
        period_end = period_end.astimezone(timezone.utc)
    return (period_start, period_end) if period_end > period_start else None


def _periods_overlapping_horizon(periods: List[Dict[str, Any]], horizon: Optional[str], today: date) -> List[Dict[str, Any]]:
    start, end, _ = _horizon_dates(horizon, today)
    if start is None or end is None:
        return []
    # Treat both the horizon and each dasha as half-open UTC intervals. The
    # report horizon includes its final calendar day; Vimshottari records use
    # [start_utc, end_utc), so a dasha ending at midnight is never assigned to
    # the next period as well.
    horizon_start = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    horizon_end = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)

    result = []
    for period in periods:
        if not isinstance(period, dict):
            continue
        period_interval = _utc_period_interval(period)
        if period_interval is None:
            continue
        period_start, period_end = period_interval
        if period_start < horizon_end and period_end > horizon_start:
            result.append(period)
    return result


def _requested_job_change_dimensions(context: Dict[str, Any]) -> Dict[str, List[str]]:
    """Return only explicitly stated job-change dimensions; never infer one."""
    raw = context.get("raw_context") or {}
    text = " ".join(str(context.get(key) or raw.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "target_industry",
    )).casefold()
    definitions = {
        "internal_transfer": ("transfer", "internal move", "internal transfer"),
        "new_employer": ("new employer", "change employer", "different company", "new company", "change companies"),
        "new_function": ("new function", "different function", "new role", "different role", "change industry"),
        "relocation": ("relocate", "relocation", "move abroad", "move overseas", "move to another country"),
    }
    specified = [name for name, terms in definitions.items() if _matches_any(text, terms)]
    return {
        "specified": specified,
        "not_specified": [name for name in definitions if name not in specified],
    }


def _horizon_dates(horizon: Optional[str], today: date) -> Tuple[Optional[date], Optional[date], str]:
    normalized, label = normalize_planning_horizon(horizon)
    months = _HORIZON_MONTHS.get(normalized or "")
    if months is None:
        return None, None, label or "Not supplied"
    return today, _add_months(today, months), label


# Event-house associations supplied for this product. These are a versioned
# interpretive index for selecting chart factors, not event triggers.
VEDIC_EVENT_HOUSE_RULES: Dict[str, Dict[str, Any]] = {
    "first_employment": {"title": "First employment", "houses": [2, 6, 10, 11]},
    "promotion": {"title": "Promotion", "houses": [1, 9, 10, 11]},
    "salary_increase": {"title": "Salary increase", "houses": [2, 10, 11]},
    "job_change": {"title": "Job or career change", "houses": [3, 6, 10, 12], "additional_houses": [8]},
    "entrepreneurship": {"title": "Entrepreneurship", "houses": [3, 7, 10, 11]},
    "international_assignment": {"title": "International assignment", "houses": [9, 12, 10]},
    "public_recognition": {"title": "Public recognition", "houses": [1, 5, 9, 10, 11]},
    "professional_disruption": {"title": "Professional disruption", "houses": [6, 8, 12], "condition_house": 10},
}
VEDIC_EVENT_TIMING_VERSION = "jyotisha-career-event-timing-1.2.1"
VEDIC_EVENT_HOUSE_RULE_VERSION = "career-event-house-associations-1.0.0"
VEDIC_TRANSIT_METHOD = {
    "id": "jyotisha_sidereal_sign_graha_drishti",
    "version": "jyotisha-career-gochara-1.0.0",
    "bodies": ["Jupiter", "Saturn"],
    "aspects": {"Jupiter": {1: "same sign", 5: "5th-sign aspect", 7: "7th-sign aspect", 9: "9th-sign aspect"},
                "Saturn": {1: "same sign", 3: "3rd-sign aspect", 7: "7th-sign aspect", 10: "10th-sign aspect"}},
    "sampling_step_days": 1,
    "source_reference_ids": ["bphs_graha_drishti_ch26", "library_method"],
}


def _requested_vedic_events(context: Dict[str, Any]) -> List[str]:
    """Select only event profiles indicated by the supplied goal/context."""
    raw = context.get("raw_context") or {}
    text = " ".join(str(context.get(key) or raw.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "target_industry", "transition_type",
    )).casefold()
    achievements = set(context.get("achievement_archetype") or [])
    transitions = set(context.get("transition_type") or [])
    selected: List[str] = []
    def add(key: str) -> None:
        if key not in selected:
            selected.append(key)

    if _matches_any(text, ("disruption", "career setback", "sudden career", "professional crisis")):
        add("professional_disruption")
    if _matches_any(text, ("first job", "first employment", "find a job", "secure a job", "get a job", "employment after")) or _matches_any(
        str(context.get("current_profession") or ""), ("unemployed", "between jobs", "job seeker")
    ):
        add("first_employment")
    if "professional_advancement" in achievements or "leadership_authority" in achievements or _matches_any(
        text, ("promotion", "promoted", "leadership", "team lead", "manager", "become ceo", "chief executive")
    ):
        add("promotion")
    if "financial_growth" in achievements or _matches_any(text, ("salary increase", "pay rise", "raise", "higher salary", "earn more", "income growth")):
        add("salary_increase")
    if "major_professional_transition" in achievements or "career_change" in transitions or _matches_any(
        text, (
            "job change", "change jobs", "change career", "career change", "move from",
            "transition into", "move into", "switch career", "transfer", "new employer",
            "change employer", "new role", "new function", "change function", "new department",
        )
    ):
        add("job_change")
    if "independent_career_development" in achievements or _matches_any(
        text, ("entrepreneur", "founder", "start a business", "own business", "self-employed", "business owner")
    ):
        add("entrepreneurship")
    if "international_expansion" in achievements or _matches_any(text, ("international", "abroad", "overseas", "global assignment")):
        add("international_assignment")
    if "public_recognition" in achievements or "creative_recognition" in achievements or _matches_any(
        text, ("recognition", "fame", "famous", "award", "public profile", "successful movie", "successful film")
    ):
        add("public_recognition")
    return selected


def _vedic_d1_house_facts(profile: Dict[str, Any], career_chart: Dict[str, Any]) -> Tuple[Dict[int, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    houses = {number: _house_section(profile, number) for number in range(1, 13)}
    bodies, _, _ = _chart_facts(profile, career_chart)
    if not profile.get("house_data_available"):
        houses = {}
        bodies = {key: {**body, "house": None} for key, body in bodies.items()}
    return houses, bodies


def _vedic_d10_crosscheck(profile: Dict[str, Any], lord: str) -> Dict[str, Any]:
    divisional = profile.get("divisional_charts") or {}
    d10 = (divisional.get("charts") or {}).get("d10") or {}
    if d10.get("house_data_status") not in {
        "stable_within_supplied_uncertainty", "point_calculated_time_precision_unspecified", "calculated"
    }:
        return {
            "status": "unavailable",
            "reason": d10.get("house_data_status") or "D10 house data is unavailable or withheld for birth-time sensitivity.",
            "calculation_references": [],
        }
    lord_key = _key(lord)
    placements = { _key(item.get("name")): item for item in d10.get("placements") or [] if isinstance(item, dict) }
    placement = placements.get(lord_key) or {}
    houses = {_house_number(item.get("number")): item for item in d10.get("houses") or [] if isinstance(item, dict) and _house_number(item.get("number")) is not None}
    d10_lords = {
        int(number): str((houses.get(int(number)) or {}).get("ruler") or "")
        for number in (1, 10) if number in houses
    }
    roles = []
    if _house_number(placement.get("house")) in {1, 10, 11}:
        roles.append(f"occupies D10 house {placement['house']}")
    for number, name in d10_lords.items():
        if _key(name) == lord_key:
            roles.append(f"rules D10 house {number}")
    if not placement and not roles:
        return {"status": "no_direct_link", "reason": "No direct D10 1st/10th-house role was identified for this period lord.", "calculation_references": []}
    if placement.get("near_division_boundary"):
        return {
            "status": "unavailable_near_division_boundary",
            "reason": "The period lord is near a D10 division boundary, so this cross-check is withheld.",
            "placement": placement,
            "calculation_references": [],
        }
    return {
        "status": "symbolic_career_structure_link" if roles else "no_direct_link",
        "placement": placement,
        "roles": roles,
        "reason": "This is a D10 structural cross-check, not proof of an event or outcome.",
        "reliability_note": (
            "D10 house structure was calculated at the supplied time; no birth-time uncertainty interval was supplied."
            if d10.get("house_data_status") == "point_calculated_time_precision_unspecified"
            else "D10 house structure was stable within the supplied birth-time uncertainty interval."
            if d10.get("house_data_status") == "stable_within_supplied_uncertainty"
            else "D10 house structure was calculated; no sensitivity result was supplied."
        ),
        "calculation_references": [placement.get("calculation_reference")] if placement.get("calculation_reference") else [],
    }


def _vedic_event_period_links(
    periods: List[Dict[str, Any]], event_houses: List[int], profile: Dict[str, Any],
    career_chart: Dict[str, Any], condition_house: Optional[int] = None,
    *, include_unlinked: bool = False,
) -> List[Dict[str, Any]]:
    houses, bodies = _vedic_d1_house_facts(profile, career_chart)
    general_career_houses = [1, 6, 9, 10, 11]
    analysis_houses = list(dict.fromkeys(event_houses + general_career_houses + ([condition_house] if condition_house else [])))
    links = []
    for period in periods:
        lord = str(period.get("lord") or "")
        if not lord.strip():
            continue
        lord_key = _key(lord)
        body = bodies.get(lord_key) or {}
        placement_house = body.get("house")
        house_roles = []
        general_roles = []
        condition_role = False
        for number in analysis_houses:
            ruler = (houses.get(number) or {}).get("ruler") or {}
            ruler_name = ruler.get("name") if isinstance(ruler, dict) else ruler
            if _key(ruler_name) == lord_key:
                if number in event_houses:
                    house_roles.append(number)
                if number in general_career_houses:
                    general_roles.append(number)
                if number == condition_house:
                    condition_role = True
        placement_relevant = placement_house in event_houses
        placement_general_relevant = placement_house in general_career_houses
        d10 = _vedic_d10_crosscheck(profile, lord)
        directly_relevant = (
            placement_relevant or placement_general_relevant or house_roles or general_roles
            or d10.get("status") == "symbolic_career_structure_link"
        )
        if not directly_relevant and not include_unlinked:
            continue
        interval = _utc_period_interval(period)
        start_date = period.get("start_date") or period.get("start") or (interval[0].date().isoformat() if interval else None)
        end_date = period.get("end_date") or period.get("end") or (interval[1].date().isoformat() if interval else None)
        relevance = (
            "event_house_link" if placement_relevant or house_roles else
            "general_career_link" if placement_general_relevant or general_roles else
            "d10_crosscheck_only" if d10.get("status") == "symbolic_career_structure_link" else
            "no_direct_link"
        )
        links.append({
            "level": period.get("level"),
            "lord": lord,
            "start_date": start_date,
            "end_date": end_date,
            "start_utc": period.get("start_utc"),
            "end_utc": period.get("end_utc"),
            "mahadasha": period.get("mahadasha") or (lord if period.get("level") == 1 else None),
            "antardasha": period.get("antardasha") or (lord if period.get("level") == 2 else None),
            "pratyantardasha": period.get("pratyantardasha") or (lord if period.get("level") == 3 else None),
            "mahadasha_start": period.get("mahadasha_start"),
            "antardasha_start": period.get("antardasha_start"),
            "pratyantardasha_start": period.get("pratyantardasha_start"),
            "d1_placement_house": placement_house,
            "d1_placement_relevant": bool(placement_relevant),
            "d1_placement_general_career_relevant": bool(placement_general_relevant),
            "rules_event_houses": house_roles,
            "rules_general_career_houses": general_roles,
            "rules_condition_house": condition_role,
            "event_house_link": bool(placement_relevant or house_roles),
            "period_relevance": relevance,
            "has_direct_chart_link": bool(directly_relevant),
            "d10_crosscheck": d10,
            "period_calculation_reference": f"vimshottari:{period.get('level')}:{start_date}:{lord_key}",
            "calculation_references": ([f"planet:{lord_key}"] if body else []) + [f"ruler:{number}" for number in sorted(set(house_roles + general_roles + ([condition_house] if condition_role and condition_house else [])))],
            "interpretation_limit": "A period-lord connection is a traditional symbolic association; it does not predict or guarantee an event.",
        })
    return links


def _select_vedic_period_chain(periods: List[Dict[str, Any]], as_of: date | datetime) -> List[Dict[str, Any]]:
    """Return the Maha -> Antar -> Pratyantar active on the report date.

    Select the calculated hierarchy first, then assess each ruler. This keeps
    an unlinked Pratyantardasha visible as checked rather than silently omitting it.
    """
    # A date-only report uses midnight UTC as its explicit selection instant.
    # Comparing calendar-day overlaps can incorrectly select a period that
    # begins later that day, or select different parents for the same chain.
    if isinstance(as_of, datetime):
        instant = as_of.replace(tzinfo=timezone.utc) if as_of.tzinfo is None else as_of.astimezone(timezone.utc)
    else:
        instant = datetime.combine(as_of, datetime.min.time(), tzinfo=timezone.utc)

    def active_on_date(item: Dict[str, Any]) -> bool:
        interval = _utc_period_interval(item)
        if interval is None:
            return False
        start, end = interval
        return start <= instant < end

    active = [item for item in periods if isinstance(item, dict) and active_on_date(item)]
    mahadashas = [item for item in active if item.get("level") == 1]
    if not mahadashas:
        return []
    maha = max(mahadashas, key=lambda item: _utc_period_interval(item)[0])
    chain = [maha]

    def belongs_to(item: Dict[str, Any], parent: Dict[str, Any], field: str) -> bool:
        child_start, child_end = _utc_period_interval(item)
        parent_start, parent_end = _utc_period_interval(parent)
        if not parent_start <= child_start < child_end <= parent_end:
            return False
        declared_start = item.get(field)
        if declared_start:
            return str(declared_start) in {
                str(parent.get("start_date") or parent.get("start") or ""),
                str(parent.get("start_utc") or ""), parent_start.isoformat(), parent_start.date().isoformat(),
            }
        parent_lord = item.get("mahadasha" if parent.get("level") == 1 else "antardasha")
        if not parent_lord and item.get("level") == parent.get("level", 0) + 1:
            parent_lord = item.get("parent")
        return not parent_lord or _key(parent_lord) == _key(parent.get("lord"))

    antardashas = [
        item for item in active
        if item.get("level") == 2 and belongs_to(item, maha, "mahadasha_start")
    ]
    if not antardashas:
        return chain
    antar = max(antardashas, key=lambda item: _utc_period_interval(item)[0])
    chain.append(antar)

    pratyantardashas = [
        item for item in active
        if item.get("level") == 3
        and belongs_to(item, maha, "mahadasha_start")
        and belongs_to(item, antar, "antardasha_start")
    ]
    if pratyantardashas:
        pratyantar = max(pratyantardashas, key=lambda item: _utc_period_interval(item)[0])
        chain.append(pratyantar)
    return chain


def _vedic_graha_drishti_transits(
    chart_input: Dict[str, Any], profile: Dict[str, Any], career_chart: Dict[str, Any],
    event_houses: List[int], start: date, end: date,
) -> Dict[str, Any]:
    houses, bodies = _vedic_d1_house_facts(profile, career_chart)
    if not chart_input.get("time_known", True) or not profile.get("house_data_available"):
        return {"status": "unavailable", "reason": "Reliable birth-time-based D1 house data is required to select event-related transit targets.", "windows": []}
    targets: Dict[str, Dict[str, Any]] = {}
    def ordinal(number: int) -> str:
        if 10 <= number % 100 <= 20:
            suffix = "th"
        else:
            suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return f"{number}{suffix}"

    for house_number in event_houses:
        house = houses.get(house_number) or {}
        sign = str(house.get("sign") or "")
        if sign in SIGN_NAMES:
            target_id = f"house:{house_number}"
            targets[target_id] = {"label": f"D1 {ordinal(house_number)} house", "sign_index": SIGN_NAMES.index(sign), "house": house_number}
        ruler = house.get("ruler") or {}
        ruler_name = ruler.get("name") if isinstance(ruler, dict) else ruler
        ruler_body = bodies.get(_key(ruler_name)) or {}
        ruler_sign = str(ruler_body.get("sign") or "")
        if ruler_name and ruler_sign in SIGN_NAMES:
            ruler_id = f"ruler:{house_number}:{_key(ruler_name)}"
            targets[ruler_id] = {
                "label": f"lord of D1 {ordinal(house_number)} house ({ruler_name})",
                "sign_index": SIGN_NAMES.index(ruler_sign), "house": house_number,
            }
    for body in bodies.values():
        if body.get("house") not in event_houses or not body.get("sign"):
            continue
        sign_name = str(body["sign"])
        if sign_name not in SIGN_NAMES:
            continue
        target_id = f"planet:{_key(body.get('name'))}"
        targets[target_id] = {"label": f"natal {body.get('name')}", "sign_index": SIGN_NAMES.index(sign_name), "house": body.get("house")}
    if not targets:
        return {"status": "unavailable", "reason": "No calculated D1 signs for the selected event houses are available.", "windows": []}
    ayanamsha = str((chart_input.get("options") or {}).get("ayanamsha") or "lahiri")
    natal_moon_sign = str((bodies.get("moon") or {}).get("sign") or "")
    daily_hits: Dict[Tuple[str, str, str, int], List[date]] = {}
    try:
        current = start
        while current <= end:
            jd = ephem.to_jd_utc(current.isoformat(), "12:00:00", "UTC")
            positions = ephem.positions_ecliptic(jd, sidereal=True, ayanamsha=ayanamsha)
            for body in VEDIC_TRANSIT_METHOD["bodies"]:
                longitude = _longitude(positions.get(body) or {})
                if longitude is None:
                    raise ValueError(f"Missing calculated sidereal position for {body}")
                transit_sign = int(longitude // 30.0)
                aspects = VEDIC_TRANSIT_METHOD["aspects"][body]
                for target_id, target in targets.items():
                    counted_sign = (int(target["sign_index"]) - transit_sign) % 12 + 1
                    relation = aspects.get(counted_sign)
                    if relation:
                        daily_hits.setdefault((body, target_id, relation, transit_sign), []).append(current)
            current += timedelta(days=VEDIC_TRANSIT_METHOD["sampling_step_days"])
    except Exception:
        return {"status": "unavailable", "reason": "The shared ephemeris did not complete the configured sidereal transit calculation.", "windows": []}

    windows = []
    for (body, target_id, relation, transit_sign), samples in daily_hits.items():
        samples.sort()
        clusters: List[List[date]] = []
        for sample in samples:
            if not clusters or (sample - clusters[-1][-1]).days > VEDIC_TRANSIT_METHOD["sampling_step_days"]:
                clusters.append([sample])
            else:
                clusters[-1].append(sample)
        for cluster in clusters:
            target = targets[target_id]
            transit_theme = (
                "Jupiter is traditionally considered through themes of guidance, growth and opportunity"
                if body == "Jupiter"
                else "Saturn is traditionally considered through themes of duty, structure and sustained effort"
            )
            windows.append({
                "transit_body": body,
                "transit_sign": SIGN_NAMES[transit_sign],
                "natal_moon_sign": natal_moon_sign or None,
                "moon_relative_house": ((transit_sign - SIGN_NAMES.index(natal_moon_sign)) % 12 + 1
                                        if natal_moon_sign in SIGN_NAMES else None),
                "target": target["label"],
                "target_id": target_id,
                "event_house": target.get("house"),
                "relation": relation,
                "start_date": cluster[0].isoformat(),
                "end_date": cluster[-1].isoformat(),
                "sample_count": len(cluster),
                "technique": "Sidereal sign-based Jyotisha Graha Drishti",
                "exact_calculation": f"{body} in a sign-counted {relation} relationship to {target['label']} sign; daily samples from the shared sidereal ephemeris ({ayanamsha}).",
                "calculation_references": [f"transit:vedic:{_key(body)}:{target_id}:{relation}", target_id],
                "traditional_interpretation": f"{transit_theme}. This sign-based contact to a career-related D1 factor may be considered alongside the selected event houses; it does not establish that the event will occur.",
                "limitations": "Sign-based and sampled daily; dates mark sampled sign relationships, not exact event dates. D10 transits and degree-sensitive transit strength are not calculated by this method.",
                "source_reference_ids": list(VEDIC_TRANSIT_METHOD["source_reference_ids"]),
            })
    windows.sort(key=lambda item: (item["start_date"], item["transit_body"], item["target_id"]))
    return {
        "status": "calculated" if windows else "calculated_no_relevant_contacts",
        "method": dict(VEDIC_TRANSIT_METHOD),
        "windows": windows,
        "reason": None if windows else "Transit calculation completed; no configured Saturn/Jupiter sign-based contacts to the selected D1 event houses were found during this period.",
    }


def _dasha_transit_convergence(
    period_links: List[Dict[str, Any]], transit_windows: List[Dict[str, Any]],
    *, dasha_status: str,
) -> Dict[str, Any]:
    """Intersect event-linked Vimshottari intervals with calculated transit windows."""
    base = {
        "status": "unavailable",
        "windows": [],
        "interpretation": "Dasha and transit date overlap was not assessed.",
        "method": "Intersection of directly event-linked D1 Vimshottari intervals and sampled sidereal Saturn/Jupiter transit windows.",
    }
    if dasha_status == "not_requested":
        base.update(status="not_requested", interpretation="Vimshottari was not requested, so Dasha-transit convergence was not assessed.")
        return base
    if dasha_status == "unavailable_birth_time_unknown":
        base.update(status="unavailable_birth_time_unknown", interpretation="Birth time is marked unknown, so Dasha-transit convergence could not be assessed reliably.")
        return base
    if dasha_status == "unavailable_no_periods":
        base.update(status=dasha_status, interpretation="No valid Vimshottari periods were supplied for this horizon; Dasha-transit convergence is unavailable.")
        return base
    event_linked_periods = [item for item in period_links if item.get("event_house_link")]
    if not event_linked_periods:
        base.update(status="no_event_linked_dasha", interpretation="No directly event-linked Dasha interval was calculated for this event profile; no Dasha-transit convergence is reported.")
        return base
    if not transit_windows:
        base.update(status="no_relevant_transit_windows", interpretation="Dasha links were calculated, but no relevant Saturn/Jupiter transit window was available to compare.")
        return base

    intersections = []
    for period in event_linked_periods:
        # Only a direct link to this event's candidate houses counts. A broad
        # career link or D10-only cross-check is not an event-level convergence.
        try:
            period_start_dt = datetime.fromisoformat(str(period.get("start_utc") or period.get("start_date")).replace("Z", "+00:00"))
            period_end_dt = datetime.fromisoformat(str(period.get("end_utc") or period.get("end_date")).replace("Z", "+00:00"))
            if period_start_dt.tzinfo is None:
                period_start_dt = period_start_dt.replace(tzinfo=timezone.utc)
            else:
                period_start_dt = period_start_dt.astimezone(timezone.utc)
            if period_end_dt.tzinfo is None:
                period_end_dt = period_end_dt.replace(tzinfo=timezone.utc)
            else:
                period_end_dt = period_end_dt.astimezone(timezone.utc)
            if period_end_dt <= period_start_dt:
                continue
            period_start = period_start_dt.date()
            # Convert the half-open end to its last included calendar date.
            period_end = (period_end_dt - timedelta(microseconds=1)).date()
        except (TypeError, ValueError):
            continue
        for transit in transit_windows:
            try:
                transit_start = date.fromisoformat(str(transit.get("start_date")))
                transit_end = date.fromisoformat(str(transit.get("end_date")))
            except (TypeError, ValueError):
                continue
            overlap_start = max(period_start, transit_start)
            overlap_end = min(period_end, transit_end)
            if overlap_start > overlap_end:
                continue
            intersections.append({
                "start_date": overlap_start.isoformat(),
                "end_date": overlap_end.isoformat(),
                "dasha_level": period.get("level"),
                "dasha_lord": period.get("lord"),
                "dasha_period_start": period_start.isoformat(),
                "dasha_period_end": period_end.isoformat(),
                "transit_body": transit.get("transit_body"),
                "transit_relation": transit.get("relation"),
                "transit_target": transit.get("target"),
                "dasha_calculation_reference": period.get("period_calculation_reference"),
                "dasha_start_utc": period.get("start_utc"),
                "dasha_end_utc_exclusive": period.get("end_utc"),
                "transit_calculation_references": transit.get("calculation_references") or [],
                "d10_crosscheck": period.get("d10_crosscheck") or {},
                "interpretation": (
                    f"A directly event-linked {period.get('lord')} Vimshottari period overlaps a sampled "
                    f"{transit.get('transit_body')} transit contact to {transit.get('target')}. "
                    "This is a traditional symbolic timing overlap, not a prediction that the event will occur."
                ),
                "limitations": "Transit dates are daily sampled sign-based windows; the overlap describes timing-method concurrence only and does not predict an event.",
            })
    intersections.sort(key=lambda item: (item["start_date"], item["end_date"], int(item.get("dasha_level") or 0)))
    if intersections:
        base.update(
            status="convergent_symbolic_windows",
            windows=intersections,
            interpretation=f"{len(intersections)} date overlap(s) were found between directly event-linked Dasha periods and calculated Saturn/Jupiter transit windows. This is symbolic method concurrence, not an event prediction.",
        )
    else:
        base.update(
            status="no_temporal_overlap",
            windows=[],
            interpretation="Direct event-linked Dasha periods and transit windows were calculated, but their date ranges do not overlap. No combined timing window is reported.",
        )
    return base


def calculate_vedic_event_timing(
    normalized_context: Dict[str, Any], chart_input: Dict[str, Any], profile: Dict[str, Any],
    career_chart: Dict[str, Any], periods: List[Dict[str, Any]], include_dasha: bool,
    *, today: Optional[date] = None,
) -> Dict[str, Any]:
    """Calculate aspiration-selected Jyotisha dasha links and sign-based gochara.

    This returns chart-derived timing context only. It never interprets a house
    combination as a promised career event.
    """
    as_of = today or datetime.now(timezone.utc).date()
    from .dashas_vimshottari import (
        SIDEREAL_YEAR_DAYS, VIMSHOTTARI_METHOD_VERSION,
        VIMSHOTTARI_SOURCE_REFERENCE_IDS,
    )
    start, end, horizon_label = _horizon_dates(normalized_context.get("planning_horizon"), as_of)
    base = {
        "status": "unavailable", "available": False, "version": VEDIC_EVENT_TIMING_VERSION,
        "technique": "Jyotisha Vimshottari periods and sidereal Saturn/Jupiter sign transits",
        "generated_on": as_of.isoformat(), "window_start": start.isoformat() if start else None,
        "window_end": end.isoformat() if end else None,
        "selected_horizon": normalized_context.get("planning_horizon_label") or horizon_label,
        "event_assessments": [],
        "dasha_method": {
            "id": "vimshottari_dasha",
            "version": VIMSHOTTARI_METHOD_VERSION,
            "sidereal_year_days": SIDEREAL_YEAR_DAYS,
            "source_reference_ids": list(VIMSHOTTARI_SOURCE_REFERENCE_IDS),
        } if include_dasha else None,
        "transit_method": dict(VEDIC_TRANSIT_METHOD),
        "limitations": "Event houses are candidate associations only. Dasha and transit links provide symbolic timing context; they do not predict definite events. D10 roles are a structural cross-check, not an outcome guarantee.",
    }
    if start is None or end is None:
        base["unavailable_reason"] = "No supported planning horizon was supplied for Jyotisha career timing."
        return base
    if str(chart_input.get("system") or "").casefold() != "vedic":
        base["unavailable_reason"] = "Jyotisha career timing requires a Vedic sidereal chart."
        return base
    event_ids = _requested_vedic_events(normalized_context)
    if not event_ids:
        base["unavailable_reason"] = "The stated ambition does not identify a supported career-event timing profile; no event category was inferred."
        return base
    horizon_periods = []
    if include_dasha and chart_input.get("time_known", True):
        horizon_periods = _periods_overlapping_horizon(
            periods, normalized_context.get("planning_horizon"), as_of
        )
    dasha_status = (
        "not_requested" if not include_dasha
        else "unavailable_birth_time_unknown" if not chart_input.get("time_known", True)
        else "calculated" if horizon_periods else "unavailable_no_periods"
    )
    base["active_period_reference_utc"] = datetime.combine(as_of, datetime.min.time(), tzinfo=timezone.utc).isoformat()
    event_assessments = []
    all_dasha_links = 0
    all_transit_windows = 0
    transit_calculated = False
    for event_id in event_ids:
        rule = VEDIC_EVENT_HOUSE_RULES[event_id]
        event_houses = list(rule.get("houses") or []) + list(rule.get("additional_houses") or [])
        event_houses = list(dict.fromkeys(event_houses))
        period_links = _vedic_event_period_links(
            horizon_periods, event_houses, profile, career_chart, rule.get("condition_house")
        ) if include_dasha else []
        active_period_chain = _select_vedic_period_chain(horizon_periods, as_of) if include_dasha else []
        period_highlights = _vedic_event_period_links(
            active_period_chain, event_houses, profile, career_chart,
            rule.get("condition_house"), include_unlinked=True,
        ) if include_dasha else []
        converging = {int(item.get("level") or 0) for item in period_highlights if item.get("event_house_link")}
        convergence_status = (
            "three_level_symbolic_links" if {1, 2, 3}.issubset(converging)
            else "multiple_level_symbolic_links" if len(converging) > 1
            else "single_level_symbolic_link" if converging
            else "no_multiple_level_event_link"
        )
        if dasha_status != "calculated":
            convergence_status = dasha_status
        d10_linked_levels = sorted(
            int(item.get("level") or 0) for item in period_highlights
            if (item.get("d10_crosscheck") or {}).get("status") == "symbolic_career_structure_link"
        )
        general_only_levels = sorted(
            int(item.get("level") or 0) for item in period_highlights
            if not item.get("event_house_link") and (
                item.get("d1_placement_general_career_relevant")
                or item.get("rules_general_career_houses")
            )
        )
        dasha_convergence = {
            "status": convergence_status,
            "linked_levels": sorted(level for level in converging if level),
            "assessed_levels": sorted(int(item.get("level") or 0) for item in period_highlights if item.get("level")),
            "d10_linked_levels": d10_linked_levels,
            "general_career_only_levels": general_only_levels,
            "interpretation": (
                "The active Mahadasha, Antardasha, and Pratyantardasha were all calculated. Each has a direct D1 event-house link under the selected rules; this is symbolic convergence, not an event prediction."
                if convergence_status == "three_level_symbolic_links" else
                f"The active nested periods were calculated. D1 event-house links appear at levels {', '.join(str(level) for level in sorted(converging)) or 'none'}; broader career-only links at levels {', '.join(str(level) for level in general_only_levels) or 'none'}; D10 structural links at levels {', '.join(str(level) for level in d10_linked_levels) or 'none'}. A missing link is not evidence that an event cannot occur."
            ) if dasha_status == "calculated" else (
                "Vimshottari was not requested, so multi-level period agreement was not assessed."
                if dasha_status == "not_requested" else
                "Vimshottari periods were unavailable, so multi-level period agreement was not assessed."
            ),
        }
        transit_houses = event_houses + ([int(rule["condition_house"])] if rule.get("condition_house") else [])
        transit_result = _vedic_graha_drishti_transits(chart_input, profile, career_chart, transit_houses, start, end)
        convergence = _dasha_transit_convergence(
            period_links,
            transit_result.get("windows") or [],
            dasha_status=dasha_status,
        )
        transit_windows = transit_result.get("windows") or []
        event_linked_periods = [item for item in period_links if item.get("event_house_link")]
        if convergence.get("status") == "convergent_symbolic_windows":
            timing_result_status = "convergent_symbolic_timing"
            timing_result_summary = (
                "A directly event-linked Vimshottari period overlaps a calculated Saturn/Jupiter contact. "
                "This is symbolic timing concurrence, not a prediction that the event will occur."
            )
        elif convergence.get("status") == "unavailable_birth_time_unknown":
            timing_result_status = "unavailable_birth_time_unknown"
            timing_result_summary = (
                "Birth time is marked unknown, so a reliable event-timing comparison is unavailable."
            )
        elif transit_windows and not event_linked_periods:
            timing_result_status = "transit_only_context"
            timing_result_summary = (
                "A Saturn/Jupiter contact was calculated as background context, but no event-linked Vimshottari period "
                "confirms it. This is not a promotion or opportunity window."
            )
        elif event_linked_periods and transit_result.get("status") == "unavailable":
            timing_result_status = "dasha_only_transit_unavailable"
            timing_result_summary = (
                "An event-linked Vimshottari period was calculated, but the configured transit check was unavailable. "
                "No combined timing interval can be assessed."
            )
        elif event_linked_periods and not transit_windows:
            timing_result_status = "dasha_only_context"
            timing_result_summary = (
                "An event-linked Vimshottari period was calculated, but no relevant Saturn/Jupiter contact was found. "
                "This is a single-technique theme, not a dated event window."
            )
        elif event_linked_periods and transit_windows:
            timing_result_status = "separate_contacts_no_convergence"
            timing_result_summary = (
                "Dasha and transit contacts were calculated separately, but their date ranges do not overlap. "
                "No combined timing interval is identified."
            )
        elif transit_result.get("status") == "unavailable":
            timing_result_status = "timing_data_unavailable"
            timing_result_summary = str(transit_result.get("reason") or "Transit data was unavailable.")
        else:
            timing_result_status = (
                "general_career_dasha_only_context" if period_links else "no_calculated_event_window"
            )
            if period_links:
                timing_result_summary = (
                    "A Vimshottari period has a broad career link, but it does not link directly to the selected event houses. "
                    "No event-specific timing window is indicated."
                )
            elif not include_dasha:
                timing_result_summary = (
                    "No relevant transit contact was found in the selected horizon, and Vimshottari was not requested. "
                    "No timed event window is indicated under this method; this does not rule out the event."
                )
            else:
                timing_result_summary = (
                    "No event-linked Dasha period or relevant transit contact was found in the selected horizon. "
                    "No timed event window is indicated under this method; this does not rule out the event."
                )
        all_dasha_links += len(period_links)
        all_transit_windows += len(transit_windows)
        transit_calculated = transit_calculated or str(transit_result.get("status") or "").startswith("calculated")
        event_assessments.append({
            "event_id": event_id,
            "title": rule["title"],
            "candidate_houses": event_houses,
            "additional_house_links": list(rule.get("additional_houses") or []),
            "condition_house": rule.get("condition_house"),
            "house_rule_version": VEDIC_EVENT_HOUSE_RULE_VERSION,
            "house_rule_note": "Curated candidate associations used to select chart factors, not event triggers or classical numerical rankings.",
            "dasha_status": dasha_status,
            "period_links": period_links,
            "period_highlights": period_highlights,
            "dasha_convergence": dasha_convergence,
            "transit_assessment": transit_result,
            "dasha_transit_convergence": convergence,
            "timing_result_status": timing_result_status,
            "timing_result_summary": timing_result_summary,
            "assessment_note": "House combinations organize which chart factors to inspect. They cannot by themselves trigger or guarantee the named event.",
            **({
                "international_limit": "The selected houses can be discussed as a traditional cross-border work theme; they do not establish a visa, relocation, assignment, or job offer."
            } if event_id == "international_assignment" else {}),
            **({
                "requested_change_dimensions": _requested_job_change_dimensions(normalized_context),
                "change_dimension_note": "Only dimensions explicitly named by the user are listed as specified; unlisted dimensions remain open questions, not chart-derived conclusions.",
            } if event_id == "job_change" else {}),
        })
    base.update({
        "event_assessments": event_assessments,
        "calculation_status": "calculated" if horizon_periods or transit_calculated else "not_available",
        "available": bool(all_dasha_links or all_transit_windows),
        "status": "available" if (all_dasha_links or all_transit_windows) else "unavailable",
        "calculated_period_count": len(horizon_periods),
        "interpretable_period_link_count": all_dasha_links,
        "transit_window_count": all_transit_windows,
        "dasha_transit_convergence_window_count": sum(
            len(item.get("dasha_transit_convergence", {}).get("windows") or [])
            for item in event_assessments
        ),
        "unavailable_reason": None if all_dasha_links or all_transit_windows else (
            "Vimshottari timing was not requested." if not include_dasha and not transit_calculated
            else "Timing calculations completed or were attempted, but no relevant dasha or transit link was established for the selected event and horizon."
        ),
    })
    return base


def _rule_reference(
    *, scope: str, assessment: Dict[str, Any], indicator: Dict[str, Any]
) -> Dict[str, Any]:
    return {
        "scope": scope,
        "archetype_id": assessment.get("archetype_id"),
        "archetype_title": assessment.get("title"),
        "rule_id": indicator.get("rule_id"),
        "title": indicator.get("title"),
        "status": indicator.get("status"),
        "polarity": indicator.get("polarity"),
        "traditional_rationale": indicator.get("traditional_rationale"),
        "source_reference_ids": list(indicator.get("reference_ids") or []),
    }


def _western_target_rules(
    profile: Dict[str, Any],
    career_chart: Dict[str, Any],
    signature_assessment: Dict[str, Any],
    time_known: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """Map actual natal targets to the selected signature rules that use them."""
    body_by_key = {
        _key(body.get("name")): str(body.get("name"))
        for body in career_chart.get("bodies") or []
        if isinstance(body, dict) and body.get("name")
        and _key(body.get("name")) in _PLANETARY_TRANSIT_BODIES
    }
    angles = career_chart.get("angles") or {}
    targets: Dict[str, Dict[str, Any]] = {}

    def add(target_name: Optional[str], rule: Dict[str, Any]) -> None:
        if not target_name:
            return
        normalized = _key(target_name)
        if not time_known and normalized == "moon":
            return
        actual_name = body_by_key.get(normalized)
        if not actual_name:
            angle_name = _ANGLE_NAMES.get(normalized)
            if angle_name and time_known and profile.get("house_data_available"):
                angle_available = (
                    _longitude({"lon": angles.get("mc")}) is not None if angle_name == "Midheaven"
                    else _longitude({"lon": angles.get("ascendant")}) is not None if angle_name == "Ascendant"
                    else _longitude({"lon": angles.get(normalized)}) is not None
                )
                actual_name = angle_name if angle_available else None
        if not actual_name:
            return
        entry = targets.setdefault(actual_name, {"rules": []})
        rule_identity = (rule.get("scope"), rule.get("archetype_id"), rule.get("rule_id"))
        if not any((item.get("scope"), item.get("archetype_id"), item.get("rule_id")) == rule_identity for item in entry["rules"]):
            entry["rules"].append(rule)

    def add_reference(reference_id: str, rule: Dict[str, Any]) -> None:
        parts = reference_id.split(":")
        if len(parts) < 2:
            return
        prefix = parts[0].casefold()
        if prefix == "planet":
            add(parts[1], rule)
        elif prefix == "angle":
            add(parts[1], rule)
        elif prefix == "ruler":
            ruler_key = parts[1].casefold()
            if ruler_key in _RULE_HOUSE_PROFILE_KEYS:
                house = _house_section(profile, ruler_key)
                add((house.get("ruler") or {}).get("name"), rule)
            elif ruler_key in {"mc", "midheaven"}:
                add((profile.get("midheaven_ruler") or {}).get("name"), rule)
            elif ruler_key in {"chart", "asc"}:
                add((profile.get("chart_ruler") or {}).get("name"), rule)
        elif prefix == "aspect" and len(parts) >= 4:
            add(parts[1], rule)
            add(parts[2], rule)

    assessments = [
        ("profession", item)
        for item in signature_assessment.get("profession_assessments") or []
    ] + [
        ("achievement", item)
        for item in signature_assessment.get("achievement_assessments") or []
    ] + [
        ("growth", item)
        for item in signature_assessment.get("career_growth_assessments") or []
    ]
    for scope, assessment in assessments:
        for indicator in assessment.get("evaluated_indicators") or []:
            # A moving planet can only be described as activating a career
            # signature when that natal rule actually matched (or partially
            # matched). Merely mentioning a factor in a reference rule must
            # not turn a non-prominent natal configuration into a timed
            # promotion, income, or profession window.
            if indicator.get("status") not in {"matched", "partial"}:
                continue
            rule = _rule_reference(scope=scope, assessment=assessment, indicator=indicator)
            evidence_records = indicator.get("evidence") or indicator.get("observed_evidence") or []
            for evidence in evidence_records:
                reference_id = str(evidence.get("id") or "")
                add_reference(reference_id, rule)
            if evidence_records:
                # Evidence identifies the factors that actually matched an OR
                # rule. Its remaining candidate planets/rulers must not become
                # timed targets just because they occur in the rule definition.
                continue
            # For a qualifying rule, include its actual chart-linked factors
            # where the reference record names them explicitly.
            criteria = indicator.get("reference_criteria") or {}
            kind = criteria.get("kind")
            if kind == "angle_available":
                add(criteria.get("angle"), rule)
            elif kind in {"ruler_available", "ruler_in_houses"}:
                house_key = str(criteria.get("ruler_house") or criteria.get("house") or "")
                house = _house_section(profile, house_key)
                ruler = house.get("ruler") or {}
                if profile.get("house_data_available") and (kind == "ruler_available" or ruler.get("house") in (criteria.get("houses") or [])):
                    add(ruler.get("name"), rule)
            elif kind == "house_lord_connection":
                for house_key in criteria.get("house_lord_houses") or criteria.get("houses") or []:
                    house = _house_section(profile, house_key)
                    ruler = house.get("ruler") or {}
                    group = criteria.get("house_lord_houses") or criteria.get("houses") or []
                    if profile.get("house_data_available") and ruler.get("house") in group and ruler.get("house") != int(house_key):
                        add(ruler.get("name"), rule)
            elif kind == "mc_ruler_in_houses":
                add("Midheaven", rule)
                add((profile.get("midheaven_ruler") or {}).get("name"), rule)
            elif kind == "planet_in_houses":
                for planet in criteria.get("planets") or []:
                    placement = next((body for body in career_chart.get("bodies") or [] if _key(body.get("name")) == _key(planet)), {})
                    if profile.get("house_data_available") and placement.get("house") in (criteria.get("houses") or []):
                        add(str(planet), rule)
            # Aspect rules need their calculated evidence to identify the
            # actual matching pair; a list of candidate pairs is insufficient.
    return targets


def _symbolic_transit_interpretation(
    transit_body: str, aspect: str, natal_target: str,
    linked_theme_titles: Optional[List[str]] = None,
) -> str:
    planet_themes = {
        "jupiter": "growth, judgment and wider scope",
        "saturn": "responsibility, limits and sustained effort",
        "uranus": "change, independence and innovation",
        "neptune": "imagination, ideals and ambiguity",
        "pluto": "power, intensity and transformation",
    }
    theme = planet_themes.get(_key(transit_body), "change and development")
    aspect_mode = _ASPECT_MODE.get(aspect.casefold(), "relates")
    themes = set(linked_theme_titles or [])
    growth_topics = []
    if "Career advancement" in themes:
        growth_topics.append("professional advancement and responsibility")
    if "Earnings and livelihood" in themes:
        growth_topics.append("livelihood and financial resources")
    if growth_topics:
        topic_text = " and ".join(growth_topics)
        return (
            f"Transiting {transit_body} {aspect} natal {natal_target} links {theme} themes with {topic_text}; "
            f"{aspect_mode}. This is symbolic timing, not a forecast of promotion or earnings."
        )
    return (
        f"Transiting {transit_body} {aspect} natal {natal_target} links {theme} themes to a factor used by the selected career signature; "
        f"{aspect_mode}. This is symbolic timing, not a predicted career event."
    )


def calculate_western_career_timing(
    normalized_context: Dict[str, Any],
    chart_input: Dict[str, Any],
    profile: Dict[str, Any],
    career_chart: Dict[str, Any],
    signature_assessment: Dict[str, Any],
    *,
    today: Optional[date] = None,
    calculated_targets: Optional[Dict[str, Dict[str, Any]]] = None,
    window_end_exclusive: Optional[date] = None,
) -> Dict[str, Any]:
    """Calculate ambition-linked Western transit windows using the shared engine."""
    as_of = today or datetime.now(timezone.utc).date()
    generated_on = as_of.isoformat()
    planning_horizon = normalized_context.get("planning_horizon")
    start, end, horizon_label = _horizon_dates(
        planning_horizon, as_of
    )
    if window_end_exclusive is not None and start is not None and end is not None:
        if window_end_exclusive <= start:
            raise ValueError("A transit window must end after its start.")
        end = min(end, window_end_exclusive - timedelta(days=1))
    base = {
        "status": "unavailable",
        "available": False,
        "calculation_status": "not_available",
        "version": WESTERN_CAREER_TIMING_VERSION,
        "timing_method_id": signature_assessment.get("timing_method_id"),
        "technique": None,
        "generated_on": generated_on,
        "window_start": start.isoformat() if start else None,
        "window_end": end.isoformat() if end else None,
        "selected_horizon": normalized_context.get("planning_horizon_label") or horizon_label,
        "items": [],
        "all_items": [],
        "unavailable_reason": None,
        "limitations": (
            "Western transit timing uses calculated tropical contacts to chart factors selected by the career-signature rules. "
            "Daily sample-window boundaries are approximate; no job, promotion, recognition, income or event is predicted."
        ),
    }
    if not bool(chart_input.get("time_known", True)):
        base["limitations"] += " Birth time is marked unknown; angles and Moon-sensitive natal targets are excluded."
    if start is None or end is None:
        base["unavailable_reason"] = (
            "No supported planning horizon was supplied; Western timing is available for six months, 12 months, two years or three years."
        )
        return base
    if str(chart_input.get("system") or "").casefold() != "western":
        base["unavailable_reason"] = "Western tropical transit rules cannot be applied to this chart system."
        return base

    # A separate event engine may supply structurally calculated house/ruler
    # targets. Default goal-linked selection remains unchanged.
    selected_targets = calculated_targets if calculated_targets is not None else _western_target_rules(
        profile,
        career_chart,
        signature_assessment,
        time_known=bool(chart_input.get("time_known", True)),
    )
    if not selected_targets:
        base["unavailable_reason"] = (
            "No calculated natal planet or angle was linked to the selected profession or achievement rules; "
            "no ambition-specific transit timing can be assessed."
        )
        return base

    timing_method_id = signature_assessment.get("timing_method_id")
    timing_method = (CAREER_SIGNATURE_LIBRARY.get("timing_methods") or {}).get(timing_method_id)
    if not timing_method or timing_method.get("technique") != "transits":
        base["unavailable_reason"] = "No compatible Western transit method is configured for the selected chart tradition."
        return base
    if timing_method.get("chart_system") != "western":
        base["unavailable_reason"] = "The selected timing method is not a Western transit method."
        return base
    transit_bodies = list(timing_method.get("transit_bodies") or [])
    aspect_types = list(timing_method.get("aspect_types") or [])
    max_orb = float(timing_method.get("maximum_orb_degrees") or 1.0)
    step_days = int(timing_method.get("sampling_step_days") or 1)
    source_reference_ids = list(timing_method.get("source_reference_ids") or ["library_method"])
    base.update({
        "technique": "Western tropical transits",
        "timing_method_id": timing_method_id,
        "transit_body_set": transit_bodies,
        "natal_targets": list(selected_targets),
        "orb_policy_degrees": max_orb,
        "sampling_step_days": step_days,
    })
    try:
        from .transits_engine import compute_transits

        events = compute_transits(chart_input, {
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "step_days": step_days,
            "transit_bodies": transit_bodies,
            "natal_targets": list(selected_targets),
            "require_complete_positions": True,
            "aspects": {"types": aspect_types, "orb_deg": max_orb},
        })
    except Exception:
        base["unavailable_reason"] = (
            "The configured ephemeris did not return a complete Western transit calculation for this horizon."
        )
        return base

    valid_events = []
    allowed_aspects = {str(item).casefold() for item in aspect_types}
    for event in events or []:
        if not isinstance(event, dict):
            continue
        target = str(event.get("natal_body") or "")
        try:
            event_date = date.fromisoformat(str(event.get("date") or ""))
            orb = float(event.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        if (
            target not in selected_targets
            or str(event.get("transit_body") or "") not in transit_bodies
            or not start <= event_date <= end
            or not isfinite(orb) or not 0 <= orb <= max_orb
            or str(event.get("aspect") or "").casefold() not in allowed_aspects
        ):
            continue
        event = dict(event)
        event["_event_date"] = event_date
        event["_orb"] = orb
        valid_events.append(event)

    grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for event in valid_events:
        key = (
            str(event.get("transit_body") or ""),
            str(event.get("natal_body") or ""),
            str(event.get("aspect") or "").casefold(),
        )
        grouped.setdefault(key, []).append(event)

    contacts = []
    for (transit_body, natal_target, aspect), samples in grouped.items():
        samples.sort(key=lambda item: item["_event_date"])
        clusters: List[List[Dict[str, Any]]] = []
        for sample in samples:
            if not clusters or (sample["_event_date"] - clusters[-1][-1]["_event_date"]).days > step_days:
                clusters.append([sample])
            else:
                clusters[-1].append(sample)
        for cluster in clusters:
            closest = min(cluster, key=lambda item: item["_orb"])
            sample_date = closest["_event_date"].isoformat()
            start_date = cluster[0]["_event_date"].isoformat()
            end_date = cluster[-1]["_event_date"].isoformat()
            rule_refs = selected_targets[natal_target]["rules"]
            theme_priority = {
                "professional_advancement": 0,
                "financial_growth": 1,
                "leadership_authority": 2,
                "public_recognition": 3,
                "creative_recognition": 4,
                "major_professional_transition": 5,
            }
            rule_refs = sorted(
                rule_refs,
                key=lambda item: (
                    theme_priority.get(str(item.get("archetype_id") or ""), 9),
                    item.get("title") or "",
                ),
            )
            all_rule_titles = list(dict.fromkeys(
                f"{item.get('archetype_title')}: {item.get('title')}"
                for item in rule_refs if item.get("archetype_title") and item.get("title")
            ))
            rule_titles = all_rule_titles[:2]
            theme_labels = {
                "professional_advancement": "Career advancement",
                "financial_growth": "Earnings and livelihood",
                "leadership_authority": "Leadership and authority",
                "public_recognition": "Visibility and recognition",
                "creative_recognition": "Creative recognition",
                "major_professional_transition": "Career transition",
            }
            theme_titles = list(dict.fromkeys(
                theme_labels.get(str(item.get("archetype_id") or ""), str(item.get("archetype_title") or ""))
                for item in rule_refs
                if item.get("archetype_title") and item.get("archetype_id")
            ))
            target_ref = (
                f"angle:{'mc' if natal_target == 'Midheaven' else 'asc'}"
                if natal_target in {"Midheaven", "Ascendant"}
                else f"planet:{_key(natal_target)}"
            )
            exact_calculation = (
                f"Transiting {transit_body} {aspect} natal {natal_target}; closest daily sample {sample_date} "
                f"at {closest['_orb']:.2f} deg orb (maximum {max_orb:.2f} deg)."
            )
            if closest.get("exact_hit_time_utc"):
                exact_calculation += f" Calculated exact contact: {closest['exact_hit_time_utc']}."
            ambition = (
                normalized_context.get("primary_aspiration")
                or normalized_context.get("preferred_path")
                or normalized_context.get("target_profession")
                or "the selected career question"
            )
            contacts.append({
                "id": f"transit:{_key(transit_body)}:{_key(natal_target)}:{aspect}:{sample_date}",
                "start_date": start_date,
                "end_date": end_date,
                "planet_or_point": f"{transit_body} {aspect} natal {natal_target}",
                "transit_body": transit_body,
                "natal_factor": natal_target,
                "aspect": aspect,
                "technique": "Western tropical transit",
                "period_level": None,
                "exact_calculation": exact_calculation,
                "orb": round(closest["_orb"], 2),
                "orb_status": f"Calculated at the closest daily sample; {max_orb:.2f}-degree maximum orb.",
                "calculated_natal_placement": (
                    f"Calculated natal {natal_target}"
                    + (f" in {closest.get('natal_sign')}" if closest.get("natal_sign") else "")
                ),
                "linked_career_rules": rule_refs,
                "linked_career_rule_titles": rule_titles,
                "linked_theme_titles": theme_titles[:3],
                "calculation_references": [
                    f"transit:{_key(transit_body)}:{_key(natal_target)}:{aspect}:{sample_date}",
                    target_ref,
                ],
                "source_reference_ids": source_reference_ids,
                "traditional_interpretation": _symbolic_transit_interpretation(
                    transit_body, aspect, natal_target, theme_titles
                ),
                "ambition_relevance": (
                    f"The calculated contact reaches {natal_target}, which is referenced by "
                    f"{'; '.join(rule_titles[:2]) or 'the selected career-signature rules'} for the stated goal, \"{ambition}\"."
                ),
                "limitations": (
                    "Start and end dates mark sampled dates within the configured orb, not guaranteed event dates. "
                    "The contact is symbolic context and does not establish a professional outcome."
                ),
                "sample_count": len(cluster),
                "relevance_rule_count": len(rule_refs),
                "_sort_orb": closest["_orb"],
            })

    contacts.sort(key=lambda item: (
        -int(item.get("relevance_rule_count") or 0),
        float(item.get("_sort_orb") or 0),
        item.get("start_date") or "",
    ))
    for evidence_rank, contact in enumerate(contacts, start=1):
        contact["evidence_rank"] = evidence_rank
        contact["evidence_rank_basis"] = (
            "Ordered by the number of matched or partial selected chart rules linked to the contact, "
            "then by closer sampled orb and earlier date. This is an evidence ordering, not an outcome score."
        )
    if not contacts:
        base.update({
            "calculation_status": "calculated_no_relevant_contacts",
            "unavailable_reason": (
                f"Transit calculations completed, but found no contacts within {max_orb:.2f} deg to the selected natal career factors "
                "during this horizon; no ambition-specific timing interpretation is available."
            ),
        })
        return base

    requested_ids = {
        str(item.get("archetype_id"))
        for field in ("profession_assessments", "achievement_assessments")
        for item in signature_assessment.get(field) or []
        if item.get("archetype_id")
    }

    def has_theme(contact: Dict[str, Any], *, scopes: Optional[set] = None, archetypes: Optional[set] = None) -> bool:
        return any(
            (scopes is None or rule.get("scope") in scopes)
            and (archetypes is None or rule.get("archetype_id") in archetypes)
            for rule in contact.get("linked_career_rules") or []
        )

    selected_contacts: List[Dict[str, Any]] = []
    goal_contacts = [
        item for item in contacts
        if has_theme(item, scopes={"profession", "achievement"}, archetypes=requested_ids)
    ]
    # Keep at most two calculated contacts visible in the executive section.
    # Prefer goal-linked evidence, then advancement/earnings evidence; this
    # keeps the timing summary compact and its selection rule deterministic.
    for candidate in goal_contacts[:2]:
        if all(item["id"] != candidate["id"] for item in selected_contacts):
            selected_contacts.append(candidate)
    selectors = [
        ("advancement", lambda item: has_theme(item, scopes={"growth"}, archetypes={"professional_advancement"})),
        ("earnings", lambda item: has_theme(item, scopes={"growth"}, archetypes={"financial_growth"})),
    ]
    for _, predicate in selectors:
        if len(selected_contacts) >= 2:
            break
        candidate = next((item for item in contacts if predicate(item)), None)
        if candidate and all(item["id"] != candidate["id"] for item in selected_contacts):
            selected_contacts.append(candidate)
    for candidate in contacts:
        if len(selected_contacts) >= 2:
            break
        if all(item["id"] != candidate["id"] for item in selected_contacts):
            selected_contacts.append(candidate)
    for contact in contacts:
        contact.pop("_sort_orb", None)
    base.update({
        "status": "available",
        "available": True,
        "calculation_status": "calculated",
        "technique": "Western tropical transits",
        "calculated_contact_count": len(contacts),
        "omitted_interpretable_contact_count": max(0, len(contacts) - len(selected_contacts)),
        "items": selected_contacts,
        "all_items": contacts,
        "unavailable_reason": None,
        "timing_method_id": timing_method_id,
    })
    return base
