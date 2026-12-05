"""Jyotisha D1, D9 and D10 transformations and birth-time sensitivity checks.

This module transforms positions already calculated by the shared chart engine;
it does not calculate a second natal ephemeris. Divisional-chart houses use whole
signs from the divisional Ascendant, while D1 retains the selected house system.
"""

from __future__ import annotations

from bisect import bisect_right
from math import ceil, isfinite
from typing import Any, Dict, Iterable, List, Optional

from . import ephem
from .constants import SIGN_NAMES
from .dignities import RULERS
from .houses import house_of, houses


DIVISIONAL_CHART_VERSION = "jyotisha-career-divisional-charts-1.0.2"
DIVISIONAL_GRAHAS = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu")
_ALIASES = {
    "sun": "Sun", "moon": "Moon", "mars": "Mars", "mercury": "Mercury",
    "jupiter": "Jupiter", "venus": "Venus", "saturn": "Saturn",
    "rahu": "Rahu", "truenode": "Rahu", "meannode": "Rahu", "northnode": "Rahu",
    "ketu": "Ketu", "southnode": "Ketu",
}
_SIGN_INDEX = {sign.casefold(): index for index, sign in enumerate(SIGN_NAMES)}


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def _longitude(item: Dict[str, Any]) -> Optional[float]:
    value = _number(item.get("longitude"))
    return value if value is not None else _number(item.get("lon"))


def _canonical_positions(chart: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in chart.get("bodies") or []:
        if not isinstance(item, dict):
            continue
        key = _ALIASES.get("".join(char for char in str(item.get("name") or "").casefold() if char.isalpha()))
        longitude = _longitude(item)
        if key and longitude is not None:
            result[key] = {**item, "longitude": longitude % 360.0}
    # Profile fields may add metadata, but the calculated chart is the source
    # of truth for D1 longitudes and placements.
    for raw_name, item in (profile.get("career_planet_positions") or {}).items():
        if not isinstance(item, dict):
            continue
        key = _ALIASES.get("".join(char for char in str(raw_name).casefold() if char.isalpha()))
        longitude = _longitude(item)
        if key and longitude is not None:
            existing = result.get(key) or {}
            result[key] = {
                **item,
                **existing,
                "name": key,
                "longitude": _longitude(existing) % 360.0 if _longitude(existing) is not None else longitude % 360.0,
            }
    if "Rahu" in result and "Ketu" not in result:
        result["Ketu"] = {
            "name": "Ketu",
            "longitude": (result["Rahu"]["longitude"] + 180.0) % 360.0,
            "derived_from": "calculated Rahu longitude + 180 degrees",
        }
    return {name: result[name] for name in DIVISIONAL_GRAHAS if name in result}


def validate_vedic_d1_placement_consistency(
    chart: Dict[str, Any], profile: Dict[str, Any]
) -> None:
    """Reject conflicting copies of D1 placements while keeping vargas separate.

    ``career_chart.bodies`` is authoritative for D1. The career profile repeats
    some of those positions for interpretation; this check prevents a stale or
    incorrectly merged profile from silently changing a planet's D1 sign,
    longitude, or house in downstream sections. D9/D10 records are excluded:
    their distinct placements are expected and are validated in their own scope.
    """
    source_positions: Dict[str, Dict[str, Any]] = {}
    for item in chart.get("bodies") or []:
        if not isinstance(item, dict):
            continue
        name = _ALIASES.get("".join(char for char in str(item.get("name") or "").casefold() if char.isalpha()))
        if not name:
            continue
        longitude = _longitude(item)
        source = {**item}
        if longitude is not None:
            source["longitude"] = longitude % 360.0
            source["sign"] = SIGN_NAMES[int((longitude % 360.0) // 30.0) % 12]
        source_positions.setdefault(name, source)

    if not source_positions:
        return

    def canonical_sign(position: Dict[str, Any]) -> Optional[str]:
        longitude = _longitude(position)
        if longitude is not None:
            return SIGN_NAMES[int((longitude % 360.0) // 30.0) % 12]
        raw_sign = position.get("sign")
        if raw_sign is None:
            return None
        normalized = str(raw_sign).strip().casefold()
        return next((sign for sign in SIGN_NAMES if sign.casefold() == normalized), None)

    def stated_sign(position: Dict[str, Any]) -> Optional[str]:
        raw_sign = position.get("sign")
        if raw_sign is None:
            return canonical_sign(position)
        normalized = str(raw_sign).strip().casefold()
        return next((sign for sign in SIGN_NAMES if sign.casefold() == normalized), None)

    def walk(value: Any, path: str = "career_profile") -> None:
        if isinstance(value, dict):
            # Divisional positions are deliberately different chart contexts.
            if path.endswith(".divisional_charts") or path == "career_profile.divisional_charts":
                return
            raw_name = value.get("name")
            name = _ALIASES.get("".join(char for char in str(raw_name or "").casefold() if char.isalpha()))
            source = source_positions.get(name or "")
            if source is not None:
                source_longitude = _longitude(source)
                profile_longitude = _longitude(value)
                if source_longitude is not None and profile_longitude is not None:
                    delta = abs((source_longitude - profile_longitude + 180.0) % 360.0 - 180.0)
                    if delta > 0.0001:
                        raise ValueError(
                            f"Vedic D1 placement conflict for {name} at {path}: "
                            f"profile longitude {profile_longitude % 360.0:.4f} does not match "
                            f"calculated chart longitude {source_longitude % 360.0:.4f}."
                        )
                source_sign = canonical_sign(source)
                # Use the stored sign when present. A D1 reference longitude is
                # rounded for display and can land across a sign boundary even
                # though its source longitude and sign are consistent.
                profile_sign = stated_sign(value)
                if source_sign and profile_sign and source_sign != profile_sign:
                    raise ValueError(
                        f"Vedic D1 placement conflict for {name} at {path}: "
                        f"profile sign {profile_sign} does not match calculated chart sign {source_sign}."
                    )
                source_house, profile_house = source.get("house"), value.get("house")
                if source_house is not None and profile_house is not None:
                    try:
                        source_house_number, profile_house_number = int(source_house), int(profile_house)
                    except (TypeError, ValueError, OverflowError):
                        source_house_number = profile_house_number = None
                    if source_house_number is not None and profile_house_number is not None and source_house_number != profile_house_number:
                        raise ValueError(
                            f"Vedic D1 placement conflict for {name} at {path}: "
                            f"profile house {profile_house_number} does not match calculated chart house {source_house_number}."
                        )
            for key, item in value.items():
                walk(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(profile)
    # The D1 reference table is copied into the divisional-chart bundle for
    # consistent rendering. Validate that copy against the source chart while
    # intentionally leaving D9/D10 placements in their own scopes.
    divisional = profile.get("divisional_charts") or {}
    d1 = ((divisional.get("charts") or {}).get("d1") or {})
    walk(d1.get("placements") or [], "career_profile.divisional_charts.charts.d1.placements")


def _varga_position(longitude: float, division: int) -> Dict[str, Any]:
    """Map a sidereal longitude into Parashari Navamsa (D9) or Dashamsa (D10)."""
    if division not in (9, 10):
        raise ValueError("Only D9 and D10 are supported by this career-chart module.")
    longitude = _number(longitude)
    if longitude is None:
        raise ValueError("A finite sidereal longitude is required.")
    longitude %= 360.0
    source_sign = int(longitude // 30.0) % 12
    within_sign = longitude % 30.0
    segment_size = 30.0 / division
    # Compare absolute boundaries: subtracting the sign start can round an
    # exact Navamsa boundary down into the preceding part in later signs.
    boundaries = [source_sign * 30.0 + part * 30.0 / division for part in range(1, division)]
    part_index = bisect_right(boundaries, longitude)
    if division == 9:
        # Movable signs start from themselves, fixed signs from the ninth,
        # and dual signs from the fifth sign counted inclusively.
        modality_offset = {0: 0, 1: 8, 2: 4}[source_sign % 3]
        starting_sign = (source_sign + modality_offset) % 12
        method = "movable from itself; fixed from the 9th; dual from the 5th"
    elif division == 10:
        # Odd signs start from themselves; even signs start from the ninth.
        starting_sign = source_sign if source_sign % 2 == 0 else (source_sign + 8) % 12
        method = "odd signs from themselves; even signs from the 9th"
    target_sign = (starting_sign + part_index) % 12
    part_start = source_sign * 30.0 + part_index * 30.0 / division
    degree_in_part = max(0.0, min(segment_size, longitude - part_start))
    degree_in_varga_sign = (degree_in_part / segment_size) * 30.0
    boundary_distance = min(degree_in_part, segment_size - degree_in_part)
    # A display rounded to 30 degrees would contradict the selected sign and
    # make downstream dignity checks use the following sign.
    display_degree = min(round(degree_in_varga_sign, 4), 29.9999)
    return {
        "sign": SIGN_NAMES[target_sign],
        "sign_index": target_sign,
        "part": part_index + 1,
        # The existing chart engine exposes natal longitudes to four decimals;
        # derived displays retain that source precision instead of implying more.
        "degree_within_sign": display_degree,
        "varga_longitude": round(target_sign * 30.0 + display_degree, 4),
        "natal_sign": SIGN_NAMES[source_sign],
        "natal_degree_within_sign": round(within_sign, 4),
        "part_size_degrees": round(segment_size, 4),
        "distance_to_part_boundary_degrees": round(boundary_distance, 4),
        "near_division_boundary": boundary_distance <= 0.005,
        "calculation_reference": f"D{division}:{longitude:.4f}:{part_index + 1}:{SIGN_NAMES[target_sign]}",
        "method": method,
    }


def _houses_for_ascendant(ascendant_sign_index: int, placements: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_house: Dict[int, List[str]] = {number: [] for number in range(1, 13)}
    for name, placement in placements.items():
        sign_index = placement.get("sign_index")
        if isinstance(sign_index, int):
            by_house[(sign_index - ascendant_sign_index) % 12 + 1].append(name)
    return [
        {
            "number": number,
            "sign": SIGN_NAMES[(ascendant_sign_index + number - 1) % 12],
            "ruler": RULERS[SIGN_NAMES[(ascendant_sign_index + number - 1) % 12]],
            "occupants": by_house[number],
        }
        for number in range(1, 13)
    ]


def _chart_time_status(
    chart_key: str,
    time_known: bool,
    sensitivity: Dict[str, Any],
) -> str:
    if not time_known:
        return "unavailable_birth_time_unknown"
    chart_result = (sensitivity.get("charts") or {}).get(chart_key) or {}
    if chart_result.get("house_placements_stable") is False or chart_result.get("ascendant_stable") is False:
        return "withheld_birth_time_sensitive"
    if (
        sensitivity.get("status") == "evaluated"
        and chart_result.get("ascendant_stable") is True
        and chart_result.get("house_placements_stable") is True
    ):
        return "stable_within_supplied_uncertainty"
    return "point_calculated_time_precision_unspecified"


def assess_birth_time_sensitivity(chart_input: Dict[str, Any], chart: Dict[str, Any]) -> Dict[str, Any]:
    """Check D1/D9/D10 Ascendants and house assignments across a supplied interval.

    The scan reuses Swiss Ephemeris through the existing ephemeris and house
    services. Planet longitudes are held at the calculated central chart time;
    this check concerns Ascendants and house assignments only.
    """
    if str(chart_input.get("system") or "").casefold() != "vedic":
        return {
            "status": "not_applicable",
            "reason": "D1/D9/D10 birth-time sensitivity checks apply to Jyotisha charts only.",
            "uncertainty_minutes": None, "sample_count": 0, "charts": {},
        }
    time_known = bool(chart_input.get("time_known", True))
    if not time_known:
        return {
            "status": "unavailable",
            "reason": "Birth time is marked unknown; D1, D9 and D10 Ascendants and houses are not assessed.",
            "uncertainty_minutes": None,
            "sample_count": 0,
            "charts": {},
        }
    uncertainty = chart_input.get("birth_time_uncertainty_minutes")
    if uncertainty is None:
        precision = str(chart_input.get("birth_time_precision") or "unknown").casefold()
        if precision == "verified":
            reason = (
                "A clock time was supplied and marked verified by the caller. Point-time "
                "Ascendants and houses use it; sensitivity was not checked because no "
                "uncertainty interval was supplied."
            )
        elif precision == "approximate":
            reason = (
                "A clock time was supplied and marked approximate by the caller. Point-time "
                "Ascendants and houses use it; sensitivity was not checked because no "
                "uncertainty interval was supplied."
            )
        else:
            reason = (
                "A clock time was supplied and is used for point-time Ascendants and houses, "
                "but its accuracy was not specified. Sensitivity was not checked because no "
                "uncertainty interval was supplied."
            )
        return {
            "status": "not_evaluated",
            "reason": reason,
            "uncertainty_minutes": None,
            "sample_count": 0,
            "charts": {},
        }
    numeric_uncertainty = _number(uncertainty)
    if (
        isinstance(uncertainty, bool) or numeric_uncertainty is None
        or not numeric_uncertainty.is_integer() or not 0 <= numeric_uncertainty <= 720
    ):
        return {
            "status": "not_evaluated",
            "reason": "The supplied birth-time uncertainty value is invalid; sensitivity was not assessed.",
            "uncertainty_minutes": None,
            "sample_count": 0,
            "charts": {},
        }
    uncertainty = int(numeric_uncertainty)
    if uncertainty == 0:
        offsets = [0]
    else:
        step = max(1, ceil((2 * uncertainty) / 720))
        offsets = list(range(-uncertainty, uncertainty + 1, step))
        if offsets[-1] != uncertainty:
            offsets.append(uncertainty)
        offsets = sorted(set(offsets) | {0})

    options = chart_input.get("options") or {}
    sidereal = str(chart_input.get("system") or "").casefold() == "vedic"
    ayanamsha = str(options.get("ayanamsha") or "lahiri")
    house_system = str(options.get("house_system") or ("whole_sign" if sidereal else "placidus"))
    place = chart_input.get("place") or {}
    positions = {
        str(item.get("name")): _longitude(item)
        for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
    }
    positions = {name: value % 360.0 for name, value in positions.items() if value is not None}
    try:
        center_jd = ephem.to_jd_utc(
            str(chart_input["date"]), str(chart_input["time"]), str(place["tz"])
        )
        sampled: Dict[str, Dict[str, set]] = {
            key: {"ascendant_signs": set(), "houses_by_planet": {}} for key in ("d1", "d9", "d10")
        }
        sample_count = 0
        for offset in offsets:
            current_jd = center_jd + offset / 1440.0
            angles = houses(
                current_jd,
                float(place["lat"]),
                float(place["lon"]),
                house_system,
                sidereal=sidereal,
                ayanamsha=ayanamsha,
            )
            asc = float(angles["asc"]) % 360.0
            if not isfinite(asc) or len(angles["cusps"]) != 12 or not all(
                _number(cusp) is not None for cusp in angles["cusps"]
            ):
                raise ValueError("Incomplete Ascendant or house-cusp calculation")
            asc_sign_index = int(asc // 30.0) % 12
            sampled["d1"]["ascendant_signs"].add(SIGN_NAMES[asc_sign_index])
            sampled["d9"]["ascendant_signs"].add(_varga_position(asc, 9)["sign"])
            sampled["d10"]["ascendant_signs"].add(_varga_position(asc, 10)["sign"])
            for name, longitude in positions.items():
                house_number = house_of(longitude, angles["cusps"])
                sampled["d1"]["houses_by_planet"].setdefault(name, set()).add(house_number)
            sample_count += 1
    except Exception as exc:
        return {
            "status": "not_evaluated",
            "reason": f"Birth-time sensitivity could not be calculated from the supplied location and time: {type(exc).__name__}.",
            "uncertainty_minutes": uncertainty,
            "sample_count": 0,
            "charts": {},
        }

    charts: Dict[str, Dict[str, Any]] = {}
    for key, record in sampled.items():
        asc_signs = sorted(record["ascendant_signs"], key=lambda value: _SIGN_INDEX[value.casefold()])
        ascendant_stable = len(asc_signs) <= 1
        if key == "d1":
            house_sets = record["houses_by_planet"]
            house_placements_stable = all(len(values) <= 1 for values in house_sets.values())
            variable_planets = sorted(name for name, values in house_sets.items() if len(values) > 1)
        else:
            house_placements_stable = ascendant_stable
            variable_planets = []
        charts[key] = {
            "ascendant_signs_in_interval": asc_signs,
            "ascendant_stable": ascendant_stable,
            "house_placements_stable": house_placements_stable,
            "variable_d1_house_planets": variable_planets,
        }
    overall_stable = all(
        value.get("ascendant_stable") and value.get("house_placements_stable")
        for value in charts.values()
    )
    return {
        "status": "evaluated",
        "result": "stable_within_supplied_uncertainty" if overall_stable else "birth_time_sensitive",
        "reason": (
            "D1, D9 and D10 Ascendant signs and sampled house assignments were stable at the tested times in the supplied interval."
            if overall_stable else
            "At least one tested time produced a different Ascendant sign or D1 house assignment; affected house-based interpretation is withheld."
        ),
        "uncertainty_minutes": uncertainty,
        "sample_count": sample_count,
        "sampling_step_minutes": max((b - a for a, b in zip(offsets, offsets[1:])), default=0),
        "charts": charts,
        "scope": "Sampled Ascendant signs and house assignments only; calculated planet longitudes and divisional signs use the recorded chart time. A finite sample does not guarantee every instant between samples was checked.",
    }


def build_vedic_divisional_charts(
    chart_input: Dict[str, Any],
    chart: Dict[str, Any],
    profile: Dict[str, Any],
    time_sensitivity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build D1, D9 and D10 career-context records from already calculated positions."""
    system = str(chart_input.get("system") or "").casefold()
    if system != "vedic":
        return {
            "status": "not_applicable",
            "method_version": DIVISIONAL_CHART_VERSION,
            "reason": "D1/D9/D10 Jyotisha divisions are not applied to Western tropical charts.",
            "charts": {},
        }
    if str((chart.get("meta") or {}).get("zodiac") or "sidereal").casefold() != "sidereal":
        return {
            "status": "unavailable", "method_version": DIVISIONAL_CHART_VERSION,
            "reason": "Jyotisha divisions require a sidereal source chart.", "charts": {},
        }
    validate_vedic_d1_placement_consistency(chart, profile)
    sensitivity = time_sensitivity or assess_birth_time_sensitivity(chart_input, chart)
    time_known = bool(chart_input.get("time_known", True))
    positions = _canonical_positions(chart, profile)
    if not positions:
        return {
            "status": "unavailable", "method_version": DIVISIONAL_CHART_VERSION,
            "reason": "No calculated sidereal graha longitudes are available.", "charts": {},
        }
    angle = _number((chart.get("angles") or {}).get("ascendant")) if time_known else None
    angle = angle % 360.0 if angle is not None else None
    placement_sets: Dict[str, Dict[str, Dict[str, Any]]] = {"d1": {}, "d9": {}, "d10": {}}
    for name, source in positions.items():
        longitude = source["longitude"]
        placement_sets["d1"][name] = {
            "name": name,
            "sign": SIGN_NAMES[int(longitude // 30.0) % 12],
            "degree_within_sign": round(longitude % 30.0, 4),
            "longitude": round(longitude, 4),
            "house": source.get("house"),
            "calculation_reference": f"planet:{name.casefold()}",
        }
        placement_sets["d9"][name] = {"name": name, **_varga_position(longitude, 9)}
        placement_sets["d10"][name] = {"name": name, **_varga_position(longitude, 10)}

    charts: Dict[str, Dict[str, Any]] = {}
    for key, division, title in (("d1", 1, "Rashi"), ("d9", 9, "Navamsa"), ("d10", 10, "Dashamsa")):
        placements = placement_sets[key]
        if key == "d1":
            asc_lon = angle
            asc_sign_index = int(asc_lon // 30.0) % 12 if asc_lon is not None else None
        else:
            transformed_asc = _varga_position(angle, division) if angle is not None else None
            asc_lon = transformed_asc.get("varga_longitude") if transformed_asc else None
            asc_sign_index = transformed_asc.get("sign_index") if transformed_asc else None
        house_status = _chart_time_status(key, time_known, sensitivity)
        if time_known and asc_sign_index is None:
            house_status = "unavailable_ascendant_calculation"
        ascendant_status = house_status
        can_show_houses = asc_sign_index is not None and house_status != "withheld_birth_time_sensitive"
        for placement in placements.values():
            if key != "d1" and can_show_houses:
                placement["house"] = (int(placement["sign_index"]) - int(asc_sign_index)) % 12 + 1
            elif key == "d1" and not can_show_houses:
                placement.pop("house", None)
        house_rows = (
            _houses_for_ascendant(int(asc_sign_index), placements)
            if can_show_houses and key != "d1" else []
        )
        if key == "d1":
            if can_show_houses:
                for item in chart.get("houses") or []:
                    if not isinstance(item, dict):
                        continue
                    number, cusp = _number(item.get("num")), _number(item.get("cusp_lon"))
                    if number is None or not number.is_integer() or not 1 <= number <= 12 or cusp is None:
                        continue
                    sign = SIGN_NAMES[int((cusp % 360.0) // 30.0)]
                    house_rows.append({
                        "number": int(number), "cusp_longitude": cusp % 360.0,
                        "sign": sign, "ruler": RULERS[sign],
                        "occupants": [name for name, placement in placements.items() if placement.get("house") == number],
                    })
                if len(house_rows) != 12 or {row["number"] for row in house_rows} != set(range(1, 13)):
                    house_rows = []
                    house_status = "unavailable_house_calculation"
                    for placement in placements.values():
                        placement.pop("house", None)
        houses_by_number = {item["number"]: item for item in house_rows}
        tenth_house = houses_by_number.get(10)
        charts[key] = {
            "id": key.upper(),
            "title": title,
            "status": "calculated",
            "division": division,
            "zodiac": "sidereal",
            "ayanamsha": (chart.get("meta") or {}).get("ayanamsha"),
            "house_system": (
                (chart.get("meta") or {}).get("house_system") if key == "d1" else "whole_sign"
            ),
            "ascendant": {
                "longitude": round(float(asc_lon), 4) if asc_lon is not None else None,
                "sign": SIGN_NAMES[int(asc_sign_index)] if asc_sign_index is not None else None,
                "status": (
                    ascendant_status if asc_sign_index is not None
                    else "unavailable_birth_time_unknown" if not time_known
                    else "unavailable_ascendant_calculation"
                ),
                "calculation_reference": f"angle:ascendant:{asc_lon:.4f}" if asc_lon is not None else None,
            },
            "house_data_status": house_status,
            "houses": house_rows,
            "tenth_house": tenth_house,
            "tenth_lord": (
                placements.get(str((tenth_house or {}).get("ruler") or ""))
                if tenth_house else None
            ),
            "placements": list(placements.values()),
            "position_time_basis": (
                "Existing sidereal ephemeris positions at the recorded chart time."
                if time_known else
                "Existing sidereal ephemeris positions at the supplied clock value; birth time is marked unknown, so time-sensitive placements require caution."
            ),
            "calculation_reference": f"divisional_chart:{key}:{DIVISIONAL_CHART_VERSION}",
        }

    d1_tenth_lord = (profile.get("tenth_house") or {}).get("ruler") or {}
    d1_tenth_lord_name = str(d1_tenth_lord.get("name") or "")
    d1_tenth_lord_key = _ALIASES.get("".join(char for char in d1_tenth_lord_name.casefold() if char.isalpha()))
    return {
        "status": "calculated",
        "method_version": DIVISIONAL_CHART_VERSION,
        "tradition": "Jyotisha sidereal",
        "reference_rule_version": "jyotisha-career-varga-rules-1.0.0",
        "d1_tenth_lord": d1_tenth_lord_name or None,
        "d1_tenth_lord_d9_position": next((
            item for item in charts["d9"]["placements"] if item.get("name") == d1_tenth_lord_key
        ), None),
        "d1_tenth_lord_d10_position": next((
            item for item in charts["d10"]["placements"] if item.get("name") == d1_tenth_lord_key
        ), None),
        "birth_time_sensitivity": sensitivity,
        "charts": charts,
        "limitations": [
            "D9 and D10 planet signs are transformed from the existing sidereal chart positions; no separate ephemeris is run.",
            "D9 and D10 houses use whole signs from their divisional Ascendant; they are not derived from the selected D1 quadrant-house cusps.",
            "D10 Ascendant and house conclusions are withheld when birth time is unknown or the supplied uncertainty interval changes the D10 Ascendant. D1 house conclusions are withheld separately when the D1 Ascendant or sampled planet-house assignments change.",
            "No complete classical yoga evaluation is inferred from these chart factors.",
        ],
    }

