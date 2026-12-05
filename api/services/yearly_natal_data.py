"""Western natal chart references used by the yearly report."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List

from .constants import sign_name_from_lon
from .yearly_interpretation_layer import verified_exact_contact_time
from .yearly_natal_interpretation import build_natal_interpretation_profile


HOUSE_THEMES = {
    1: "Identity, approach and self-direction",
    2: "Income, possessions and personal values",
    3: "Communication, learning and local connections",
    4: "Home, family and foundations",
    5: "Creativity, pleasure and self-expression",
    6: "Daily work, routines and service",
    7: "Partnerships, clients and agreements",
    8: "Shared resources, commitments and change",
    9: "Higher learning, travel and wider perspectives",
    10: "Career, responsibility and public role",
    11: "Friends, networks and long-term aims",
    12: "Rest, reflection and work behind the scenes",
}

SIGN_RULERS = {
    "Aries": "Mars", "Taurus": "Venus", "Gemini": "Mercury", "Cancer": "Moon",
    "Leo": "Sun", "Virgo": "Mercury", "Libra": "Venus", "Scorpio": "Mars",
    "Sagittarius": "Jupiter", "Capricorn": "Saturn", "Aquarius": "Saturn", "Pisces": "Jupiter",
}


def _aspect_orb_sort_key(item: Dict[str, Any]) -> float:
    """Sort valid natal aspects by orb, preserving exact zero-orb contacts."""
    try:
        orb = float(item.get("orb"))
    except (TypeError, ValueError, OverflowError):
        return math.inf
    if not math.isfinite(orb) or orb < 0:
        return math.inf
    return orb


def _position_text(position: Dict[str, Any] | None) -> str:
    if not position:
        return "placement unavailable"
    sign = str(position.get("sign") or "")
    degree = position.get("degree")
    house = position.get("house")
    parts = [f"{sign} {degree}°" if sign and degree is not None else sign]
    if house is not None:
        parts.append(f"house {house}")
    return ", ".join(part for part in parts if part)


def build_western_natal_section_data(
    chart_input: Dict[str, Any],
    core: Dict[str, Any],
    raw_events: Iterable[Dict[str, Any]] = (),
    target_year: int | str | None = None,
) -> Dict[str, Any]:
    """Normalize calculated chart data and yearly transit activations for display.

    Unknown-time charts retain date-level planetary references, calculated at
    local noon, while angle and house placements are intentionally suppressed.
    """
    known_time = chart_input.get("time_known", True) is not False
    options = chart_input.get("options") or {}
    house_system = (core.get("meta") or {}).get("house_system") or options.get("house_system") or "Placidus"
    positions_by_name: Dict[str, Dict[str, Any]] = {}
    positions: List[Dict[str, Any]] = []
    for raw in core.get("bodies") or []:
        try:
            longitude = float(raw.get("lon")) % 360
        except (TypeError, ValueError, OverflowError):
            continue
        sign = str(raw.get("sign") or sign_name_from_lon(longitude))
        position = {
            "name": str(raw.get("name") or "Planet"),
            "longitude": round(longitude, 4),
            "sign": sign,
            "degree": round(longitude % 30, 2),
            "house": raw.get("house") if known_time else None,
            "retrograde": bool(raw.get("retro")),
            "speed": raw.get("speed"),
        }
        positions.append(position)
        positions_by_name[position["name"].casefold()] = position

    angles = {}
    if known_time:
        for key, label in (("ascendant", "Ascendant"), ("mc", "Midheaven")):
            value = (core.get("angles") or {}).get(key)
            if value is None:
                continue
            longitude = float(value) % 360
            angles[key] = {
                "name": label,
                "longitude": round(longitude, 4),
                "sign": sign_name_from_lon(longitude),
                "degree": round(longitude % 30, 2),
            }

    houses = []
    house_planets: Dict[int, List[str]] = {number: [] for number in range(1, 13)}
    if known_time:
        for position in positions:
            house = position.get("house")
            if isinstance(house, int) and 1 <= house <= 12:
                house_planets[house].append(position["name"])
        for index, raw_house in enumerate(core.get("houses") or [], start=1):
            try:
                number = int(raw_house.get("num", index))
                longitude = float(raw_house.get("cusp_lon")) % 360
            except (AttributeError, TypeError, ValueError, OverflowError):
                continue
            if not 1 <= number <= 12:
                continue
            sign = sign_name_from_lon(longitude)
            ruler_name = SIGN_RULERS.get(sign)
            ruler_position = positions_by_name.get(str(ruler_name or "").casefold())
            houses.append({
                "number": number,
                "theme": HOUSE_THEMES[number],
                "cusp_longitude": round(longitude, 4),
                "cusp_sign": sign,
                "cusp_degree": round(longitude % 30, 2),
                "ruler": ruler_name,
                "ruler_placement": _position_text(ruler_position),
                "planets": sorted(house_planets[number]),
                "activations": [],
            })
        houses.sort(key=lambda row: row["number"])

    house_by_number = {row["number"]: row for row in houses}
    best_by_contact: Dict[tuple, Dict[str, Any]] = {}
    # Preserve distinct verified passes for Section 02. Sampled observations
    # are collapsed later to the closest sample for each contact family.
    section02_candidates: List[Dict[str, Any]] = []
    for event in raw_events:
        if not isinstance(event, dict):
            continue
        stream = event.get("stream")
        note = str(event.get("note") or "").casefold()
        event_type = str(event.get("type") or "")
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        is_house_ingress = stream == "houses" and event_type == "house_change"
        if not known_time and (
            stream == "houses"
            or event_type in {"house_change", "house_blueprint"}
            or str(event.get("aspect") or "").casefold() in {"house_change", "house_setup"}
        ):
            continue
        if stream not in (None, "transit") and not is_house_ingress:
            continue
        if stream is None and ("progressed" in note or "solar return" in note):
            continue
        target = str(event.get("natal_body") or "").strip()
        aspect = str(event.get("aspect") or "").strip()
        transit = str(event.get("transit_body") or "").strip()
        midpoint_reference = str(
            event.get("midpoint_of")
            or details.get("midpoint_of")
            or (target if event_type.casefold() == "midpoint" else "")
        ).strip()
        is_midpoint_event = event_type.casefold() == "midpoint" or bool(midpoint_reference)
        if (
            not known_time
            and is_midpoint_event
            and re.search(r"(?<![a-z])moon(?![a-z])", midpoint_reference, re.IGNORECASE)
        ):
            # The yearly event list is the source of Section 02 activations.
            # Keep this renderer-side guard so a stale or externally supplied
            # noon-reference Moon midpoint cannot be presented as reliable.
            continue
        if is_house_ingress:
            target_house_value = details.get("to_house") or event.get("house")
            try:
                target_house = int(str(target_house_value).strip())
            except (TypeError, ValueError):
                continue
            if not 1 <= target_house <= 12:
                continue
            target = f"House {target_house}"
            aspect = "enters"
        if not target or target in {"—", "-"} or not aspect or not transit:
            continue
        if not known_time and target.casefold() in {"moon", "asc", "ascendant", "mc", "midheaven"}:
            continue
        timestamp = str(event.get("timestamp") or event.get("date") or "")
        date = timestamp[:10]
        if not date:
            continue
        if target_year is not None:
            try:
                if int(date[:4]) != int(target_year):
                    continue
            except (TypeError, ValueError):
                continue
        target_position = positions_by_name.get(target.casefold())
        natal_house = target_house if is_house_ingress else (target_position.get("house") if target_position else None)
        midpoint_of = str(
            event.get("midpoint_of")
            or details.get("midpoint_of")
            or ""
        ).strip()
        natal_point_type = str(
            event.get("natal_point_type")
            or details.get("natal_point_type")
            or ""
        ).strip().casefold()
        midpoint_axis = bool(
            event.get("midpoint_axis") or details.get("midpoint_axis")
        )
        if event_type.casefold() == "midpoint" or midpoint_of:
            natal_point_type = "midpoint"
        line = {
            "date": date,
            "timestamp": event.get("timestamp"),
            "event_id": event.get("event_id") or details.get("event_id"),
            # Preserve the source event's identity and calculated geometry.
            # Section 02 is a view of the same event, not a newly synthesized
            # contact; dropping these fields makes the shared evidence registry
            # treat the copy as an unverified transit.
            "stream": stream or details.get("stream"),
            "event_type": event_type or details.get("event_type"),
            "transit_body": transit,
            "natal_body": target,
            "canonical_natal_body": target,
            "aspect": aspect,
            "orb": details.get("orb") if details.get("orb") is not None else event.get("orb"),
            "orb_limit": (
                details.get("orb_limit")
                if details.get("orb_limit") is not None
                else event.get("orb_limit")
            ),
            "transit_longitude": (
                details.get("transit_longitude")
                if details.get("transit_longitude") is not None
                else event.get("transit_longitude")
            ),
            "natal_target_longitude": (
                details.get("natal_target_longitude")
                if details.get("natal_target_longitude") is not None
                else event.get("natal_target_longitude")
            ),
            "contacted_axis_point": (
                details.get("contacted_axis_point")
                if details.get("contacted_axis_point") is not None
                else event.get("contacted_axis_point")
            ),
            "midpoint_longitude": (
                details.get("midpoint_longitude")
                if details.get("midpoint_longitude") is not None
                else event.get("midpoint_longitude")
            ),
            "exact_hit_time_utc": (
                details.get("exact_hit_time_utc")
                if details.get("exact_hit_time_utc") is not None
                else event.get("exact_hit_time_utc")
            ),
            "sample_time_utc": (
                details.get("sample_time_utc")
                if details.get("sample_time_utc") is not None
                else event.get("sample_time_utc")
            ),
            "timing_method": (
                event.get("timing_method")
                or event.get("resolved_timing_method")
                or details.get("timing_method")
                or details.get("resolved_timing_method")
            ),
            "date_basis": (
                event.get("date_basis")
                or event.get("resolved_date_basis")
                or details.get("date_basis")
                or details.get("resolved_date_basis")
            ),
            "exact_contact_verified": (
                event.get("exact_contact_verified")
                if event.get("exact_contact_verified") is not None
                else details.get("exact_contact_verified")
            ),
            "contact_timing": event.get("contact_timing") or details.get("contact_timing"),
            "window": event.get("window") or details.get("window"),
            "calculated_window_days": (
                event.get("calculated_window_days")
                if event.get("calculated_window_days") is not None
                else details.get("calculated_window_days")
            ),
            "window_duration_days": (
                event.get("window_duration_days")
                if event.get("window_duration_days") is not None
                else details.get("window_duration_days")
            ),
            "duration_days": (
                event.get("duration_days")
                if event.get("duration_days") is not None
                else details.get("duration_days")
            ),
            "score": float(event.get("score") or 0),
            "natal_house": natal_house,
            "natal_point_type": natal_point_type,
            "midpoint_of": midpoint_of,
            "midpoint_axis": midpoint_axis,
            "summary": str(details.get("note") or event.get("note") or f"{transit} {aspect} natal {target}"),
        }
        key = (transit.casefold(), target.casefold(), aspect.casefold())
        previous = best_by_contact.get(key)
        if previous is None or abs(line["score"]) > abs(previous["score"]):
            best_by_contact[key] = line

        # Section 02 has its own evidence pool. Keep calculated personal
        # aspects, explicit natal midpoints, and house-entry events, while
        # leaving the legacy activation list used by the other yearly
        # sections unchanged.
        event_type_key = event_type.casefold()
        aspect_key = aspect.casefold()
        supported_personal_contact = (
            stream in (None, "transit")
            and event_type_key in {"", "transit", "midpoint"}
            and aspect_key in {
                "conjunction", "conjunct", "square", "opposition",
                "trine", "sextile", "quincunx", "inconjunct",
            }
        )
        if is_house_ingress or supported_personal_contact:
            section02_line = dict(line)
            section02_line["exact_contact_verified"] = (
                verified_exact_contact_time(section02_line) is not None
            )
            if section02_line["natal_point_type"] == "midpoint":
                midpoint_label = section02_line["midpoint_of"] or target
                section02_line["natal_body"] = (
                    re.sub(r"\s+midpoint(?:\s+axis)?$", "", midpoint_label, flags=re.IGNORECASE)
                    + (" midpoint axis" if section02_line["midpoint_axis"] else " midpoint")
                )
                # Preserve the engine target for stable calculated-event joins.
                section02_line["canonical_natal_body"] = target
                section02_line["natal_house"] = None
            section02_candidates.append(section02_line)

    activations = sorted(
        best_by_contact.values(), key=lambda row: (-abs(row["score"]), row["date"])
    )[:18]
    section02_activations = sorted(
        section02_candidates,
        key=lambda row: (row["date"], row["transit_body"].casefold(), row["natal_body"].casefold(), row["aspect"].casefold()),
    )
    for activation in activations:
        house = activation.get("natal_house")
        if house in house_by_number:
            house_by_number[house]["activations"].append(activation)

    aspects = []
    for item in core.get("aspects") or []:
        if not isinstance(item, dict):
            continue
        if not known_time and (
            str(item.get("p1") or "").casefold() == "moon"
            or str(item.get("p2") or "").casefold() == "moon"
        ):
            continue
        aspects.append(dict(item))

    warnings = list(core.get("warnings") or [])
    if not known_time:
        warnings = [
            "Birth time is unknown. Planetary positions use a local-noon reference; the Moon and faster planets can vary during the day.",
            "Ascendant, Midheaven, house cusps, house placements, and house-ruler interpretations are omitted because the birth time is unknown.",
            "Contacts to the natal Moon and chart angles are omitted; exact 2027 contact dates to other fast-moving natal planets may shift from the noon reference.",
        ]
    result = {
        "system": "western",
        "zodiac": "tropical",
        "house_system": house_system,
        "time_known": known_time,
        "birth_time_precision": chart_input.get("birth_time_precision"),
        "birth_time_uncertainty_minutes": chart_input.get("birth_time_uncertainty_minutes"),
        "positions_reference": "birth time" if known_time else "local noon on the birth date",
        "angles": angles,
        "positions": positions,
        "houses": houses,
        "house_themes": [
            {"number": number, "theme": theme} for number, theme in HOUSE_THEMES.items()
        ],
        "aspects": sorted(aspects, key=_aspect_orb_sort_key)[:20],
        "activations": activations,
        "section02_activations": section02_activations,
        "target_year": int(target_year) if target_year is not None and str(target_year).isdigit() else target_year,
        "warnings": warnings,
        "calculation_notes": [
            f"Tropical zodiac; {house_system} houses when the birth time is known.",
            "Planetary longitudes and natal aspects are calculated from the supplied birth details.",
            "2027 activations list selected calculated transit contacts; their dates are planning context.",
        ],
    }
    result["natal_interpretation_profile"] = build_natal_interpretation_profile(result)
    return result
