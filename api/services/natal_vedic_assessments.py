"""Focused, chart-derived Vedic checks for the natal report.

This module is deliberately Vedic-only. It reuses the calculated sidereal
positions and the shared Jyotisha combustion and Navamsa conventions; it does
not alter chart positions or Western report interpretation.
"""

from __future__ import annotations

import re
from typing import Any

from .constants import SIGN_NAMES
from .divisional_charts import _varga_position
from .dignities import RULERS
from .jyotisha_assessments import _combustion

_CLASSICAL = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn")
_NODE_ALIASES = {
    "rahu": ("rahu", "northnode", "truenode", "meannode"),
    "ketu": ("ketu", "southnode"),
}
_KENDRAS = {1, 4, 7, 10}
_VENUS_OWN_SIGNS = {"Taurus", "Libra"}
_VENUS_EXALTATION_SIGN = "Pisces"
_NAVAMSA_BOUNDARY_NOTE_DEGREES = 0.1
_MAHAPURUSHA_RULES = (
    ("Ruchaka", "Mars", {"Aries", "Scorpio"}, "Capricorn"),
    ("Bhadra", "Mercury", {"Gemini", "Virgo"}, "Virgo"),
    ("Hamsa", "Jupiter", {"Sagittarius", "Pisces"}, "Cancer"),
    ("Malavya", "Venus", {"Taurus", "Libra"}, "Pisces"),
    ("Sasa", "Saturn", {"Capricorn", "Aquarius"}, "Libra"),
)


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def assess_natal_vedic_conditions(
    core: dict[str, Any], chart_input: dict[str, Any]
) -> dict[str, Any]:
    """Assess selected Vedic conditions without changing natal calculations."""
    if str(chart_input.get("system") or "").casefold() != "vedic":
        return {"status": "not_applicable", "tradition": "Vedic sidereal"}

    bodies = {
        re.sub(r"[ _-]", "", str(item.get("name") or "")).casefold(): item
        for item in core.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
    }
    precision = str(chart_input.get("birth_time_precision") or "").casefold()
    time_available = (
        chart_input.get("time_known", True) is not False
        and precision != "unknown"
    )
    time_reliable = time_available and precision != "approximate"
    time_quality = (
        "approximate" if precision == "approximate"
        else "unknown" if not time_available
        else "unverified" if not time_reliable
        else None
    )
    time_basis = {
        "approximate": "the supplied birth time is approximate",
        "unknown": "the birth time is unknown",
        "unverified": "the birth-time reliability is unverified",
    }.get(time_quality, "the Ascendant is unavailable")
    sun = bodies.get("sun") or {}
    sun_longitude = _finite_number(sun.get("lon"))
    combustion: dict[str, dict[str, Any]] = {}
    for planet in _CLASSICAL:
        body = bodies.get(planet.casefold())
        if body:
            combustion[planet] = _combustion(planet, body, sun_longitude)

    d1_close_yutis: list[dict[str, Any]] = []
    for index, left_name in enumerate(_CLASSICAL):
        left = bodies.get(left_name.casefold())
        if not left:
            continue
        left_lon = _finite_number(left.get("lon"))
        for right_name in _CLASSICAL[index + 1:]:
            right = bodies.get(right_name.casefold())
            if not right or str(left.get("sign") or "") != str(right.get("sign") or ""):
                continue
            right_lon = _finite_number(right.get("lon"))
            if left_lon is None or right_lon is None:
                continue
            separation = _angle(left_lon, right_lon)
            d1_close_yutis.append({
                "first": left_name,
                "second": right_name,
                "sign": str(left.get("sign") or ""),
                "first_house": left.get("house"),
                "second_house": right.get("house"),
                "separation_degrees": round(separation, 4),
                "close_degree_contact": separation <= 1.0,
                "rule_note": (
                    "Same-sign conjunction (yuti) is the Vedic relationship; the degree gap is a separate proximity detail."
                ),
            })
    d1_close_yutis.sort(key=lambda item: (item["separation_degrees"], item["first"], item["second"]))

    # Some chart calculations retain a noon-based Ascendant when time is
    # unknown. Never use that placeholder for Lagna-based yoga or D9 houses.
    asc_longitude = (
        _finite_number((core.get("angles") or {}).get("ascendant"))
        if time_available else None
    )
    asc_index = int((asc_longitude % 360.0) // 30.0) if asc_longitude is not None else None
    venus = bodies.get("venus") or {}
    venus_sign = str(venus.get("sign") or "")
    venus_lon = _finite_number(venus.get("lon"))
    venus_sign_index = int((venus_lon % 360.0) // 30.0) if venus_lon is not None else None
    venus_rashi_house = (
        (venus_sign_index - asc_index) % 12 + 1
        if venus_sign_index is not None and asc_index is not None else None
    )
    venus_sign_condition = (
        "own_sign" if venus_sign in _VENUS_OWN_SIGNS
        else "exaltation" if venus_sign == _VENUS_EXALTATION_SIGN
        else "not_met" if venus_sign else "unavailable"
    )
    venus_kendra = venus_rashi_house in _KENDRAS if venus_rashi_house is not None else None
    moon = bodies.get("moon") or {}
    moon_lon = _finite_number(moon.get("lon"))
    moon_sign_index = int((moon_lon % 360.0) // 30.0) if moon_lon is not None else None
    venus_rashi_house_from_moon = (
        (venus_sign_index - moon_sign_index) % 12 + 1
        if venus_sign_index is not None and moon_sign_index is not None else None
    )
    venus_kendra_from_moon = (
        venus_rashi_house_from_moon in _KENDRAS
        if venus_rashi_house_from_moon is not None else None
    )
    if venus_sign_condition == "unavailable":
        malavya_status = "unavailable"
    elif venus_sign_condition not in {"own_sign", "exaltation"}:
        malavya_status = "not_formed"
    elif venus_kendra is None or not time_reliable:
        malavya_status = "conditional"
    elif venus_kendra:
        malavya_status = "formed"
    else:
        malavya_status = "partial"

    asc_sign = SIGN_NAMES[asc_index] if asc_index is not None else None
    venus_owned_houses: list[int] = []
    if asc_index is not None:
        for house in range(1, 13):
            sign = SIGN_NAMES[(asc_index + house - 1) % 12]
            if RULERS.get(sign) == "Venus":
                venus_owned_houses.append(house)

    # Evaluate the five classical Mahapurusha formations under one explicit,
    # Lagna-based rule: the named planet must be in its own or exaltation sign
    # and occupy a kendra (1, 4, 7, or 10) from the D1 sidereal Ascendant.
    # A failed sign condition or a non-kendra placement rules out formation at
    # the supplied chart. If the sign qualifies and the kendra cannot be
    # established (or the time is approximate), keep the result conditional.
    # This is intentionally not a general yoga catalog.
    mahapurusha_yogas: list[dict[str, Any]] = []
    for yoga_name, planet, own_signs, exaltation_sign in _MAHAPURUSHA_RULES:
        body = bodies.get(planet.casefold()) or {}
        longitude = _finite_number(body.get("lon"))
        sign = (
            SIGN_NAMES[int((longitude % 360.0) // 30.0)]
            if longitude is not None else str(body.get("sign") or "") or None
        )
        house = None
        if asc_index is not None and longitude is not None:
            planet_index = int((longitude % 360.0) // 30.0)
            house = (planet_index - asc_index) % 12 + 1
        sign_condition = (
            "own_sign" if sign in own_signs
            else "exaltation" if sign == exaltation_sign
            else "not_met" if sign else "unavailable"
        )
        kendra_condition = house in _KENDRAS if house is not None else None
        if sign_condition == "unavailable":
            yoga_status = "unavailable"
        elif sign_condition == "not_met":
            yoga_status = "not_formed"
        elif kendra_condition is False:
            # A known non-kendra house must not be promoted to conditional or
            # formed just because the supplied time is approximate. The PDF
            # can separately explain that the house itself is provisional.
            yoga_status = "partial"
        elif kendra_condition is None or not time_reliable:
            yoga_status = "conditional"
        elif kendra_condition:
            yoga_status = "formed"
        else:
            yoga_status = "partial"
        mahapurusha_yogas.append({
            "name": yoga_name,
            "planet": planet,
            "status": yoga_status,
            "sign": sign,
            "house": house,
            "sign_condition": sign_condition,
            "kendra_condition": kendra_condition,
            "formed_at_supplied_time": (
                sign_condition in {"own_sign", "exaltation"} and kendra_condition is True
            ),
            "rule": (
                f"{planet} in its own or exaltation sign and a D1 kendra from the sidereal Lagna; "
                "selected Lagna-based version"
            ),
            "birth_time_quality": time_quality,
        })

    d9_asc = _varga_position(asc_longitude, 9) if asc_longitude is not None else None
    d9_placements: dict[str, dict[str, Any]] = {}
    d9_longitudes: dict[str, float] = {}

    def add_d9_placement(label: str, longitude: float | None) -> None:
        if longitude is None:
            return
        placement = _varga_position(longitude, 9)
        d9_house = None
        if d9_asc:
            d9_house = (int(placement["sign_index"]) - int(d9_asc["sign_index"])) % 12 + 1
        d9_longitudes[label] = (
            int(placement["sign_index"]) * 30.0
            + float(placement["degree_within_sign"])
        )
        d9_placements[label] = {
            "sign": placement["sign"],
            "degree_within_sign": placement["degree_within_sign"],
            "house": d9_house,
            "distance_to_boundary_degrees": placement["distance_to_part_boundary_degrees"],
            "boundary_sensitive_at_0_1_degree": (
                placement["distance_to_part_boundary_degrees"] <= _NAVAMSA_BOUNDARY_NOTE_DEGREES
            ),
            "calculation_reference": placement["calculation_reference"],
        }

    for planet in _CLASSICAL:
        body = bodies.get(planet.casefold())
        longitude = _finite_number(body.get("lon")) if body else None
        add_d9_placement(planet, longitude)

    # Rahu/Ketu are part of the standard nine-graha Rashi/Navamsha reference.
    # Accept the engine's node aliases and derive Ketu only when it is absent.
    node_body = next((
        bodies.get(alias)
        for alias in _NODE_ALIASES["rahu"]
        if bodies.get(alias) is not None
    ), None)
    rahu_lon = _finite_number(node_body.get("lon")) if node_body else None
    ketu_body = next((
        bodies.get(alias)
        for alias in _NODE_ALIASES["ketu"]
        if bodies.get(alias) is not None
    ), None)
    ketu_lon = _finite_number(ketu_body.get("lon")) if ketu_body else None
    if rahu_lon is not None:
        add_d9_placement("Rahu", rahu_lon)
    if ketu_lon is not None:
        add_d9_placement("Ketu", ketu_lon)
    elif rahu_lon is not None:
        add_d9_placement("Ketu", (rahu_lon + 180.0) % 360.0)

    d9_asc_house_status = "unavailable" if d9_asc is None else "point_calculated"
    if not time_available:
        d9_asc_house_status = "conditional_unknown_birth_time"
    elif d9_asc is not None and precision == "approximate":
        d9_asc_house_status = "conditional_approximate_birth_time"

    venus_combustion = combustion.get("Venus") or {}
    sun_saturn = next((
        item for item in d1_close_yutis
        if {item["first"], item["second"]} == {"Sun", "Saturn"}
    ), None)
    saturn_combustion = combustion.get("Saturn") or {}

    return {
        "status": "calculated",
        "tradition": "Vedic sidereal",
        "d1_yutis": d1_close_yutis,
        "combustion": combustion,
        "sun_saturn_yuti": {
            **(sun_saturn or {"status": "not_present"}),
            "saturn_combustion": saturn_combustion,
        },
        "malavya_yoga": {
            "status": malavya_status,
            "birth_time_available": time_available,
            "planet": "Venus",
            "d1_ascendant_sign": asc_sign,
            "d1_sign": venus_sign or None,
            "d1_rashi_house": venus_rashi_house,
            "d1_rashi_house_from_moon": venus_rashi_house_from_moon,
            "sign_condition": venus_sign_condition,
            "kendra_condition": venus_kendra,
            "kendra_from_moon": venus_kendra_from_moon,
            "venus_owns_houses": venus_owned_houses,
            "combustion": venus_combustion,
            "formed_at_supplied_time": (
                venus_sign_condition in {"own_sign", "exaltation"} and venus_kendra is True
            ),
            "rule": "Venus in its own sign or exaltation sign and in a kendra from the D1 sidereal Ascendant (Lagna-based check).",
            "qualification": (
                (
                    f"Venus meets the own-sign and Lagna-kendra conditions at the supplied time, but the birth time is {time_quality}; "
                    "treat the house criterion as conditional. Venus is not in a kendra from the Moon in this chart. This is not a promise of status, wealth, or a specific result."
                    if venus_kendra is True else
                    f"Venus meets the {venus_sign_condition.replace('_', '-')} condition, but the Lagna-kendra condition cannot be assessed because {time_basis}. Treat this as conditional, not as a formed yoga."
                    if venus_kendra is None else
                    f"Venus meets the own-sign condition, but it is not in a Lagna kendra at the supplied time. Because the birth time is {time_quality}, verify the house condition before treating this as a formed yoga. This is not a prediction."
                ) if malavya_status == "conditional" else
                "The selected Lagna-based conditions are met. Venus is not in a kendra from the Moon in this chart; the yoga is therefore specifically identified by the Lagna-based rule. It is not a promise of status, wealth, or a specific result."
                if malavya_status == "formed" else
                "The Venus sign condition is present, but the selected Lagna-kendra condition is not met; this is a partial check, not a formed Malavya yoga."
                if malavya_status == "partial" else
                "Venus does not meet the selected own-sign or exaltation condition for this yoga. No Malavya formation is identified by this check."
                if malavya_status == "not_formed" else
                "The available chart data is insufficient to assess the selected Malavya conditions."
            ),
        },
        "mahapurusha_yogas": mahapurusha_yogas,
        "d9_navamsa": {
            "status": "calculated" if d9_placements else "unavailable",
            "ascendant_sign": d9_asc.get("sign") if d9_asc else None,
            "ascendant_house_status": d9_asc_house_status,
            "ascendant_distance_to_boundary_degrees": (
                d9_asc.get("distance_to_part_boundary_degrees") if d9_asc else None
            ),
            "placements": d9_placements,
            "planet_longitudes": d9_longitudes,
            "venus_d1_sign": venus_sign or None,
            "venus_d1_house": venus_rashi_house,
            "venus_d9": d9_placements.get("Venus"),
            "moon_d9": d9_placements.get("Moon"),
            "sun_saturn_yuti_d9": (
                d9_placements.get("Sun", {}).get("sign")
                if d9_placements.get("Sun", {}).get("sign") == d9_placements.get("Saturn", {}).get("sign")
                else None
            ),
            "limitation": (
                "The birth time is unknown, so the D9 Ascendant and houses are not assessed; planetary Navamsha placements use the chart's reference time and should be treated as provisional."
                if not time_available else
                "D9 planet signs are calculated separately from D1. D9 Ascendant and houses are point calculations at the supplied time; "
                "because the time is approximate and no uncertainty interval was supplied, treat D9 house-based cross-checks as conditional."
                if precision == "approximate" else
                "D9 is a supplementary chart and does not replace the D1 Rashi reading."
            ),
        },
    }
