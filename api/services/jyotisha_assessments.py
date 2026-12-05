"""Versioned Jyotisha chart diagnostics used as context by the career report.

These calculations are deliberately kept separate from the career-signature
matcher. They describe chart conditions; they do not establish aptitude or
change a career-alignment verdict.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import SIGN_NAMES
from .dignities import RULERS


JYOTISHA_ASSESSMENT_VERSION = "jyotisha-chart-assessments-1.1.0"
FUNCTIONAL_LORDSHIP_VERSION = "jyotisha-functional-lordship-context-1.1.0"
COMBUSTION_VERSION = "jyotisha-combustion-thresholds-1.0.0"
GRAHA_YUDDHA_VERSION = "jyotisha-graha-yuddha-contact-1.0.0"
AVASTHA_VERSION = "bphs-avastha-baladi-jagradadi-1.1.0"
ASHTAKAVARGA_VERSION = "phaladipika-ashtakavarga-23-3-to-8-1.0.0"
SHADBALA_COMPONENT_VERSION = "bphs-shadbala-components-1.0.0"

CLASSICAL_PLANETS = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn")
WAR_PLANETS = ("Mars", "Mercury", "Jupiter", "Venus", "Saturn")

SOURCE_REFERENCES = {
    "bphs_ch27_strengths": "https://www.siva.sh/brihat-parashara-hora-shastra/27/1-5",
    "bphs_ch27_motion_and_war": "https://vedicpupil.in/library/books/brihat-parashara-hora-shastra/chapter-27",
    "bphs_ch45_avastha": "https://www.siva.sh/brihat-parashara-hora-shastra/45/5",
    "bphs_graha_drishti_ch26": "https://www.siva.sh/brihat-parashara-hora-shastra/26/1-5",
    "phaladipika_ch23_ashtakavarga": "https://www.siva.sh/phaladeepika/23",
    "jyotisha_functional_lordship_product_method": "Versioned WhatHoroscope house-ownership grouping; it does not claim a complete functional beneficence or yoga judgment.",
    "jyotisha_combustion_product_method": "Versioned WhatHoroscope combustion thresholds; traditional sources and lineages vary.",
    "product_method": "Versioned WhatHoroscope calculation conventions documented in docs/career-signature-library.md.",
}


# Traditional angular-distance limits adopted for this product's Jyotisha
# combustion context. Sources and lineages vary, so the table is versioned and
# shown as a method convention, never as a career outcome or strength score.
COMBUSTION_LIMITS_DEGREES = {
    "Moon": {"direct": 12.0, "retrograde": 12.0},
    "Mars": {"direct": 17.0, "retrograde": 17.0},
    "Mercury": {"direct": 14.0, "retrograde": 12.0},
    "Jupiter": {"direct": 11.0, "retrograde": 11.0},
    "Venus": {"direct": 10.0, "retrograde": 8.0},
    "Saturn": {"direct": 15.0, "retrograde": 15.0},
}


# BPHS/Phaladeepika-style Bhinna Ashtakavarga contribution positions.
# House counts are relative to each contributor's sign, not the Ascendant.
# This is the unreduced table; no trikona or ekadhipatya reductions are applied.
ASHTAKAVARGA_RULES: Dict[str, Dict[str, Tuple[int, ...]]] = {
    "Sun": {
        "Sun": (1, 2, 4, 7, 8, 9, 10, 11),
        "Moon": (3, 6, 10, 11),
        "Mars": (1, 2, 4, 7, 8, 9, 10, 11),
        "Mercury": (3, 5, 6, 9, 10, 11, 12),
        "Jupiter": (5, 6, 9, 11),
        "Venus": (6, 7, 12),
        "Saturn": (1, 2, 4, 7, 8, 9, 10, 11),
        "Ascendant": (3, 4, 6, 10, 11, 12),
    },
    "Moon": {
        "Sun": (3, 6, 7, 8, 10, 11),
        "Moon": (1, 3, 6, 7, 10, 11),
        "Mars": (2, 3, 5, 6, 9, 10, 11),
        "Mercury": (1, 3, 4, 5, 7, 8, 10, 11),
        "Jupiter": (1, 2, 4, 7, 8, 10, 11),
        "Venus": (3, 4, 5, 7, 9, 10, 11),
        "Saturn": (3, 5, 6, 11),
        "Ascendant": (3, 6, 10, 11),
    },
    "Mars": {
        "Sun": (3, 5, 6, 10, 11),
        "Moon": (3, 6, 11),
        "Mars": (1, 2, 4, 7, 8, 10, 11),
        "Mercury": (3, 5, 6, 11),
        "Jupiter": (6, 10, 11, 12),
        "Venus": (6, 8, 11, 12),
        "Saturn": (1, 4, 7, 8, 9, 10, 11),
        "Ascendant": (1, 3, 6, 10, 11),
    },
    "Mercury": {
        "Sun": (5, 6, 9, 11, 12),
        "Moon": (2, 4, 6, 8, 10, 11),
        "Mars": (1, 2, 4, 7, 8, 9, 10, 11),
        "Mercury": (1, 3, 5, 6, 9, 10, 11, 12),
        "Jupiter": (6, 8, 11, 12),
        "Venus": (1, 2, 3, 4, 5, 8, 9, 11),
        "Saturn": (1, 2, 4, 7, 8, 9, 10, 11),
        "Ascendant": (1, 2, 4, 6, 8, 10, 11),
    },
    "Jupiter": {
        "Sun": (1, 2, 3, 4, 7, 8, 9, 10, 11),
        "Moon": (2, 5, 7, 9, 11),
        "Mars": (1, 2, 4, 7, 8, 10, 11),
        "Mercury": (1, 2, 4, 5, 6, 9, 10, 11),
        "Jupiter": (1, 2, 3, 4, 7, 8, 10, 11),
        "Venus": (2, 5, 6, 9, 10, 11),
        "Saturn": (3, 5, 6, 12),
        "Ascendant": (1, 2, 4, 5, 6, 7, 9, 10, 11),
    },
    "Venus": {
        "Sun": (8, 11, 12),
        "Moon": (1, 2, 3, 4, 5, 8, 9, 11, 12),
        # The Mars row is the standard seven-position reading of Phaladeepika
        # 23.8; some scans/translations leave part of this encoded line unclear.
        "Mars": (3, 4, 5, 8, 9, 11, 12),
        "Mercury": (3, 5, 6, 9, 11),
        "Jupiter": (5, 8, 9, 11),
        "Venus": (1, 2, 3, 4, 5, 8, 9, 10, 11),
        "Saturn": (3, 4, 5, 8, 9, 10, 11),
        "Ascendant": (1, 2, 3, 4, 5, 8, 9, 11),
    },
    "Saturn": {
        "Sun": (1, 2, 4, 7, 8, 10, 11),
        "Moon": (3, 6, 11),
        "Mars": (3, 5, 6, 10, 11, 12),
        "Mercury": (6, 8, 9, 10, 11, 12),
        "Jupiter": (5, 6, 11, 12),
        "Venus": (6, 11, 12),
        "Saturn": (3, 5, 6, 11),
        "Ascendant": (1, 3, 4, 6, 10, 11),
    },
}

EXPECTED_ASHTAKAVARGA_TOTALS = {
    "Sun": 48, "Moon": 49, "Mars": 39, "Mercury": 54,
    "Jupiter": 56, "Venus": 52, "Saturn": 39,
}

DEBILITATION_LONGITUDES = {
    "Sun": 190.0,       # Libra 10°
    "Moon": 213.0,      # Scorpio 3°
    "Mars": 118.0,      # Cancer 28°
    "Mercury": 345.0,   # Pisces 15°
    "Jupiter": 275.0,   # Capricorn 5°
    "Venus": 177.0,     # Virgo 27°
    "Saturn": 20.0,     # Aries 20°
}

NATURAL_STRENGTH_VIRUPAS = {
    "Sun": 60.0,
    "Moon": 60.0 * 6 / 7,
    "Venus": 60.0 * 5 / 7,
    "Jupiter": 60.0 * 4 / 7,
    "Mercury": 60.0 * 3 / 7,
    "Mars": 60.0 * 2 / 7,
    "Saturn": 60.0 / 7,
}


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _longitude(position: Dict[str, Any]) -> Optional[float]:
    for key in ("longitude", "lon"):
        value = _number(position.get(key))
        if value is not None:
            return value % 360.0
    return None


def _latitude(position: Dict[str, Any]) -> Optional[float]:
    return _number(position.get("ecliptic_latitude", position.get("lat")))


def _sign_index(position: Dict[str, Any]) -> Optional[int]:
    longitude = _longitude(position)
    return int(longitude // 30.0) % 12 if longitude is not None else None


def _canonical_positions(positions: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    aliases = {"truenode": "rahu", "northnode": "rahu", "southnode": "ketu"}
    result: Dict[str, Dict[str, Any]] = {}
    for raw_name, raw_position in (positions or {}).items():
        if not isinstance(raw_position, dict):
            continue
        key = "".join(char for char in str(raw_name).casefold() if char.isalpha())
        key = aliases.get(key, key)
        result[key] = raw_position
    return result


def _functional_lordship(planet: str, owned_houses: Sequence[int], ascendant_known: bool) -> Dict[str, Any]:
    if not ascendant_known:
        return {
            "status": "unavailable",
            "reason": "A birth-time-derived Ascendant is required to calculate house lordships.",
            "calculation_reference": None,
            "source_reference_ids": ["jyotisha_functional_lordship_product_method"],
        }
    owned = sorted(set(int(house) for house in owned_houses))
    kendra = set(owned) & {1, 4, 7, 10}
    trikona = set(owned) & {1, 5, 9}
    dusthana = set(owned) & {6, 8, 12}
    upachaya = set(owned) & {3, 6, 10, 11}
    maraka = set(owned) & {2, 7}
    return {
        "status": "calculated_context_only",
        "houses_ruled": owned,
        "kendra_houses": sorted(kendra),
        "trikona_houses": sorted(trikona),
        "dusthana_houses": sorted(dusthana),
        "upachaya_houses": sorted(upachaya),
        "maraka_houses": sorted(maraka),
        "functional_beneficence_status": "not_assessed",
        "rule_version": FUNCTIONAL_LORDSHIP_VERSION,
        "calculation_reference": f"functional_lordship:{planet.casefold()}:{','.join(map(str, owned))}",
        "source_reference_ids": ["jyotisha_functional_lordship_product_method"],
        "limitation": "House ownership groups are calculated. Overall functional beneficence requires a fuller, explicitly selected school-specific assessment and is not inferred here.",
    }


def _combustion(planet: str, position: Dict[str, Any], sun_longitude: Optional[float]) -> Dict[str, Any]:
    if planet == "Sun":
        return {"status": "not_applicable", "reason": "The Sun is not classified as combust relative to itself."}
    if planet not in COMBUSTION_LIMITS_DEGREES:
        return {"status": "not_configured", "reason": "The selected Jyotisha combustion table covers the seven classical planets only."}
    longitude = _longitude(position)
    if longitude is None or sun_longitude is None:
        return {"status": "unavailable", "reason": "A calculated sidereal longitude for this planet and the Sun is required."}
    retrograde_value = position.get("retrograde", position.get("retro"))
    if retrograde_value is None:
        return {"status": "unavailable", "reason": "Planet motion is required because configured Mercury and Venus combustion limits vary with retrograde motion."}
    retrograde = bool(retrograde_value)
    mode = "retrograde" if retrograde else "direct"
    threshold = COMBUSTION_LIMITS_DEGREES[planet][mode]
    separation = _angle(longitude, sun_longitude)
    return {
        "status": "calculated",
        "classification": "combust" if separation < threshold else "not_combust",
        "solar_separation_degrees": round(separation, 4),
        "threshold_degrees": threshold,
        "motion_class": mode,
        "method_version": COMBUSTION_VERSION,
        "calculation_reference": f"combustion:{planet.casefold()}:{separation:.4f}:{threshold:.2f}:{mode}",
        "source_reference_ids": ["jyotisha_combustion_product_method"],
        "limitation": "Combustion thresholds vary by source and school; this is a configured Jyotisha convention and does not independently imply failure or weakness.",
    }


def _avasthas(planet: str, position: Dict[str, Any], sign_condition: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    longitude = _longitude(position)
    if longitude is None:
        return {"status": "unavailable", "reason": "A calculated sidereal longitude is required."}
    sign_index = int(longitude // 30.0) % 12
    degree = longitude % 30.0
    bands = ("bala", "kumara", "yuva", "vriddha", "mrita")
    band_index = min(4, int(degree // 6.0))
    # Odd signs use the ascending order; even signs use the reverse order.
    baladi = bands[band_index if sign_index % 2 == 0 else 4 - band_index]
    dignity_status = str((sign_condition or {}).get("sign_status") or "")
    natural_relationship = str(
        ((sign_condition or {}).get("relationship_to_sign_dispositor") or {}).get("natural") or ""
    )
    if dignity_status in {"exaltation_sign", "own_sign", "moolatrikona"}:
        jagradadi = "jagrat"
    elif dignity_status == "debilitation_sign" or natural_relationship == "enemy":
        jagradadi = "sushupti"
    elif natural_relationship in {"friend", "neutral"}:
        jagradadi = "swapna"
    else:
        jagradadi = "unavailable"
    return {
        "status": "calculated_context_only",
        "baladi": {
            "state": baladi,
            "degree_within_sign": round(degree, 4),
            "sign_parity": "odd" if sign_index % 2 == 0 else "even",
            "method_version": AVASTHA_VERSION,
            "calculation_reference": f"avastha:baladi:{planet.casefold()}:{degree:.4f}:{baladi}",
        },
        "jagradadi": {
            "state": jagradadi,
            "dignity_input": dignity_status or "unavailable",
            "natural_relationship_input": natural_relationship or "unavailable",
            "method_version": AVASTHA_VERSION,
            "calculation_reference": f"avastha:jagradadi:{planet.casefold()}:{jagradadi}",
        },
        "source_reference_ids": ["bphs_ch45_avastha"],
        "limitation": "Baladi and Jagradadi are two named Avastha systems. Deeptadi, Lajjitadi and Sayanaadi are not calculated by this version.",
    }


def _graha_yuddha(positions: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    result = []
    for index, first in enumerate(WAR_PLANETS):
        first_position = positions.get(first.casefold())
        first_lon = _longitude(first_position) if first_position else None
        if first_lon is None:
            continue
        for second in WAR_PLANETS[index + 1:]:
            second_position = positions.get(second.casefold())
            second_lon = _longitude(second_position) if second_position else None
            if second_lon is None:
                continue
            separation = _angle(first_lon, second_lon)
            if separation >= 1.0:
                continue
            first_lat = _latitude(first_position or {})
            second_lat = _latitude(second_position or {})
            result.append({
                "status": "war_contact_calculated",
                "planets": [first, second],
                "longitude_separation_degrees": round(separation, 6),
                "threshold_degrees": 1.0,
                "first_ecliptic_latitude_degrees": round(first_lat, 6) if first_lat is not None else None,
                "second_ecliptic_latitude_degrees": round(second_lat, 6) if second_lat is not None else None,
                "winner": None,
                "winner_status": "not_assessed",
                "method_version": GRAHA_YUDDHA_VERSION,
                "calculation_reference": f"graha_yuddha:{first.casefold()}:{second.casefold()}:{separation:.6f}",
                "source_reference_ids": ["bphs_ch27_motion_and_war"],
                "limitation": "The close-longitude contact is identified. This implementation does not choose a victor because the selected source rule for victory is not configured.",
            })
    return result


def _node_graha_drishti(positions: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Calculate nodes under the selected general fractional aspect convention."""
    records = []
    fractional_aspects = {3: 0.25, 4: 0.75, 5: 0.50, 7: 1.0, 8: 0.75, 9: 0.50, 10: 0.25}
    for node in ("Rahu", "Ketu"):
        position = positions.get(node.casefold())
        source_sign = _sign_index(position) if position else None
        if source_sign is None:
            continue
        for target, target_position in positions.items():
            if target == node.casefold():
                continue
            target_sign = _sign_index(target_position)
            if target_sign is None:
                continue
            relative_sign = (target_sign - source_sign) % 12 + 1
            strength = fractional_aspects.get(relative_sign, 0.0)
            if strength <= 0:
                continue
            target_name = "Rahu" if target == "rahu" else "Ketu" if target == "ketu" else next(
                (planet for planet in CLASSICAL_PLANETS if planet.casefold() == target), target.title()
            )
            records.append({
                "status": "calculated_context_only",
                "source_planet": node,
                "target_planet": target_name,
                "source_sign": SIGN_NAMES[source_sign],
                "target_sign": SIGN_NAMES[target_sign],
                "relative_sign_count": relative_sign,
                "strength_fraction": strength,
                "strength_label": {0.25: "quarter", 0.5: "half", 0.75: "three_quarters", 1.0: "full"}[strength],
                "method_version": "bphs-graha-drishti-general-node-aspects-1.0.0",
                "calculation_reference": f"drishti:{node.casefold()}:{target}:{relative_sign}:{strength:.2f}",
                "source_reference_ids": ["bphs_graha_drishti_ch26"],
                "used_for_alignment_score": False,
                "limitation": "This explicitly selected BPHS chapter 26 reading applies the general fractional sign-aspect series to nodes; no additional Mars/Jupiter/Saturn special aspects or intrinsic node dignity are assigned.",
            })
    return records


def _ashtakavarga(positions: Dict[str, Dict[str, Any]], ascendant_longitude: Optional[float]) -> Dict[str, Any]:
    if ascendant_longitude is None:
        return {
            "status": "unavailable",
            "reason": "A birth-time-derived Ascendant is required for the eighth contributor and complete BAV tables.",
            "method_version": ASHTAKAVARGA_VERSION,
        }
    contributor_signs: Dict[str, int] = {}
    for name in CLASSICAL_PLANETS:
        position = positions.get(name.casefold())
        sign_index = _sign_index(position) if position else None
        if sign_index is None:
            return {"status": "unavailable", "reason": f"Calculated sidereal sign for {name} is missing."}
        contributor_signs[name] = sign_index
    contributor_signs["Ascendant"] = int((ascendant_longitude % 360.0) // 30.0)

    tables: Dict[str, Dict[str, int]] = {}
    totals: Dict[str, int] = {}
    for target, rules in ASHTAKAVARGA_RULES.items():
        cells = [0] * 12
        counts = {}
        for contributor, relative_houses in rules.items():
            source_sign = contributor_signs[contributor]
            counts[contributor] = len(relative_houses)
            for relative_house in relative_houses:
                target_sign = (source_sign + relative_house - 1) % 12
                cells[target_sign] += 1
        tables[target] = {SIGN_NAMES[index]: cells[index] for index in range(12)}
        totals[target] = sum(cells)

    sav = {
        sign: sum(tables[planet][sign] for planet in CLASSICAL_PLANETS)
        for sign in SIGN_NAMES
    }
    totals_valid = totals == EXPECTED_ASHTAKAVARGA_TOTALS and sum(sav.values()) == 337
    return {
        "status": "calculated_context_only" if totals_valid else "reference_total_validation_failed",
        "method_version": ASHTAKAVARGA_VERSION,
        "tradition": "Jyotisha sidereal, unreduced Bhinna Ashtakavarga and Sarvashtakavarga",
        "bhinna_ashtakavarga": tables,
        "bhinna_totals": totals,
        "sarvashtakavarga": sav,
        "sarvashtakavarga_total": sum(sav.values()),
        "expected_bhinna_totals": EXPECTED_ASHTAKAVARGA_TOTALS,
        "totals_validation": {
            "matches_reference_totals": totals == EXPECTED_ASHTAKAVARGA_TOTALS,
            "matches_337_sarvashtakavarga_total": sum(sav.values()) == 337,
        },
        "source_reference_ids": ["phaladipika_ch23_ashtakavarga"],
        "calculation_reference": f"ashtakavarga:{ASHTAKAVARGA_VERSION}",
        "limitation": "Unreduced natal sign counts only. The supplied table is versioned and its totals are checked against reference totals; no Shodhana, transit interpretation or career-alignment score is applied.",
    }


def _shadbala_components(
    positions: Dict[str, Dict[str, Any]],
    ascendant_longitude: Optional[float],
    midheaven_longitude: Optional[float],
    house_data_available: bool,
) -> Dict[str, Any]:
    planets: Dict[str, Any] = {}
    directions = {
        "Sun": "midheaven", "Mars": "midheaven",
        "Jupiter": "ascendant", "Mercury": "ascendant",
        "Moon": "imum_coeli", "Venus": "imum_coeli",
        "Saturn": "descendant",
    }
    for planet in CLASSICAL_PLANETS:
        position = positions.get(planet.casefold())
        longitude = _longitude(position) if position else None
        if longitude is None:
            planets[planet] = {"status": "unavailable", "reason": "Calculated sidereal longitude is missing."}
            continue
        house = position.get("house") if position else None
        uchcha = _angle(longitude, DEBILITATION_LONGITUDES[planet]) / 3.0
        components: Dict[str, Any] = {
            "uchcha_bala_virupas": round(uchcha, 4),
            "naisargika_bala_virupas": round(NATURAL_STRENGTH_VIRUPAS[planet], 4),
        }
        missing = ["saptavargaja_bala", "ojayugmarasyamsa_bala", "kala_bala", "drik_bala", "cheshta_bala"]
        if isinstance(house, int) and 1 <= house <= 12:
            components["kendradi_bala_virupas"] = 60.0 if house in {1, 4, 7, 10} else 30.0 if house in {2, 5, 8, 11} else 15.0
            sign_index = _sign_index(position)
            degree = longitude % 30.0
            decan_index = min(2, int(degree // 10.0))
            planet_gender = {
                "Sun": "masculine", "Moon": "feminine", "Mars": "masculine",
                "Mercury": "neuter", "Jupiter": "masculine", "Venus": "feminine", "Saturn": "neuter",
            }[planet]
            decan_gender = ("masculine", "neuter", "feminine")[decan_index]
            components["drekkana_bala_virupas"] = 15.0 if planet_gender == decan_gender else 0.0
            components["partial_sthana_bala_virupas"] = round(
                components["uchcha_bala_virupas"]
                + components["kendradi_bala_virupas"]
                + components["drekkana_bala_virupas"], 4
            )
        else:
            missing.extend(["kendradi_bala", "drekkana_bala"])
        direction = directions[planet]
        if direction == "midheaven":
            direction_longitude = midheaven_longitude
        elif direction == "ascendant":
            direction_longitude = ascendant_longitude
        elif direction == "imum_coeli":
            direction_longitude = (midheaven_longitude + 180.0) % 360.0 if midheaven_longitude is not None else None
        else:
            direction_longitude = (ascendant_longitude + 180.0) % 360.0 if ascendant_longitude is not None else None
        if direction_longitude is not None and house_data_available:
            components["dig_bala_virupas"] = round((180.0 - _angle(longitude, direction_longitude)) / 3.0, 4)
        else:
            missing.append("dig_bala")
        planets[planet] = {
            "status": "partial_components_calculated",
            "components_virupas": components,
            "full_shadbala_total_virupas": None,
            "missing_components": list(dict.fromkeys(missing)),
            "method_version": SHADBALA_COMPONENT_VERSION,
            "source_reference_ids": ["bphs_ch27_strengths"],
            "calculation_reference": f"shadbala_components:{planet.casefold()}:{SHADBALA_COMPONENT_VERSION}",
            "limitation": "These are individually calculated components, not a complete Shadbala total. No minimum-strength judgment is made.",
        }
    return {
        "status": "partial_components_calculated",
        "method_version": SHADBALA_COMPONENT_VERSION,
        "unit": "virupas (60 virupas = 1 rupa)",
        "planets": planets,
        "source_reference_ids": ["bphs_ch27_motion_and_war"],
        "limitation": "Complete Shadbala is not yet calculated: Saptavargaja, Ojayugmarasyamsa, Kala, Drik and Cheshta components are absent; partial component sums must not be presented as total strength.",
    }


def calculate_jyotisha_assessments(
    profile: Dict[str, Any], chart: Dict[str, Any]
) -> Dict[str, Any]:
    """Calculate separately versioned Jyotisha diagnostic context from chart data."""
    positions = _canonical_positions(profile.get("career_planet_positions") or {})
    for body in chart.get("bodies") or []:
        if not isinstance(body, dict) or not body.get("name"):
            continue
        key = "".join(char for char in str(body["name"]).casefold() if char.isalpha())
        key = {"truenode": "rahu", "northnode": "rahu"}.get(key, key)
        if key not in positions:
            positions[key] = body
    angles = chart.get("angles") or {}
    ascendant = _number(angles.get("ascendant")) if profile.get("house_data_available") else None
    midheaven = _number(angles.get("mc")) if profile.get("house_data_available") else None
    ascendant_known = ascendant is not None

    signs_to_owners: Dict[str, List[int]] = {}
    if ascendant_known:
        asc_sign_index = int((ascendant % 360.0) // 30.0)
        for house in range(1, 13):
            sign = SIGN_NAMES[(asc_sign_index + house - 1) % 12]
            ruler = RULERS.get(sign)
            if ruler:
                signs_to_owners.setdefault(ruler, []).append(house)

    sun_position = positions.get("sun")
    sun_longitude = _longitude(sun_position) if sun_position else None
    planet_assessments: Dict[str, Any] = {}
    for planet in CLASSICAL_PLANETS:
        position = positions.get(planet.casefold())
        if not position:
            planet_assessments[planet] = {
                "status": "unavailable",
                "combustion": {"status": "unavailable"},
                "functional_lordship": _functional_lordship(planet, [], ascendant_known),
                "avasthas": {"status": "unavailable"},
                "shadbala_components": {"status": "unavailable"},
            }
            continue
        sign_index = _sign_index(position)
        sign = SIGN_NAMES[sign_index] if sign_index is not None else None
        degree = _longitude(position)
        combustion = _combustion(planet, position, sun_longitude)
        # Keep lordship, condition and professional relevance as distinct axes.
        planet_assessments[planet] = {
            "status": "calculated_context_only",
            "functional_lordship": _functional_lordship(planet, signs_to_owners.get(planet, []), ascendant_known),
            "combustion": combustion,
            "avasthas": {"status": "not_configured_for_nodes"} if planet not in CLASSICAL_PLANETS else {"status": "pending_sign_condition"},
            "calculation_reference": f"jyotisha_assessment:{planet.casefold()}:{JYOTISHA_ASSESSMENT_VERSION}",
        }

    # Sign condition is passed separately so Jagradadi does not have to infer
    # planetary dignity or relationships from a career assessment.
    sign_conditions = profile.get("jyotisha_sign_conditions") or {}
    for planet in CLASSICAL_PLANETS:
        position = positions.get(planet.casefold())
        if not position:
            continue
        planet_assessments[planet]["avasthas"] = _avasthas(
            planet, position, sign_conditions.get(planet)
        )

    ashtakavarga = _ashtakavarga(positions, ascendant)
    shadbala = _shadbala_components(
        positions, ascendant, midheaven, bool(profile.get("house_data_available"))
    )
    wars = _graha_yuddha(positions)
    war_positions_available = all(
        _longitude(positions.get(planet.casefold()) or {}) is not None
        for planet in WAR_PLANETS
    )
    node_aspects = _node_graha_drishti(positions)
    for planet in CLASSICAL_PLANETS:
        planet_wars = [war for war in wars if planet in war.get("planets", [])]
        planet_assessments[planet]["graha_yuddha"] = {
            "status": (
                "not_applicable" if planet not in WAR_PLANETS
                else "contact_detected" if planet_wars
                else "no_contact_within_configured_orb" if war_positions_available
                else "unavailable_incomplete_planet_positions"
            ),
            "contacts": planet_wars,
            "method_version": GRAHA_YUDDHA_VERSION,
            "winner_assessment": "not_configured",
        }
        planet_assessments[planet]["shadbala_components"] = shadbala["planets"].get(planet) or {"status": "unavailable"}
        planet_assessments[planet]["ashtakavarga"] = {
            "status": ashtakavarga.get("status"),
            "planet_total": (ashtakavarga.get("bhinna_totals") or {}).get(planet),
            "sign_bindus": (ashtakavarga.get("bhinna_ashtakavarga") or {}).get(planet),
            "method_version": ASHTAKAVARGA_VERSION,
            "used_for_alignment_score": False,
        }

    for node_name in ("Rahu", "Ketu"):
        sign = SIGN_NAMES[_sign_index(positions[node_name.casefold()])] if positions.get(node_name.casefold()) and _sign_index(positions[node_name.casefold()]) is not None else None
        dispositor = RULERS.get(sign) if sign else None
        node_links = [item for item in node_aspects if item.get("source_planet") == node_name]
        planet_assessments[node_name] = {
            "status": "calculated_position_only",
            "dignity": {"status": "not_assigned", "reason": "No intrinsic Rahu/Ketu sign-dignity table is selected. The node's sign dispositor is reported as separate context.", "sign_dispositor": dispositor, "dispositor_sign_condition": sign_conditions.get(dispositor) if dispositor else None},
            "aspects": {"status": "calculated_context_only", "method_version": "bphs-graha-drishti-general-node-aspects-1.0.0", "records": node_links, "used_for_alignment_score": False},
            "functional_lordship": {"status": "not_applicable", "reason": "The selected sign-ownership scheme does not assign signs to the nodes."},
            "used_for_alignment_score": False,
        }

    return {
        "status": "calculated",
        "version": JYOTISHA_ASSESSMENT_VERSION,
        "tradition": "Jyotisha / sidereal; calculations only run for Vedic charts",
        "planet_assessments": planet_assessments,
        "graha_yuddha_contacts": wars,
        "graha_yuddha_status": "calculated_context_only" if war_positions_available else "unavailable_incomplete_planet_positions",
        "node_graha_drishti": node_aspects,
        "node_aspect_method": {
            "status": "configured_context_only",
            "version": "bphs-graha-drishti-general-node-aspects-1.0.0",
            "rule": "Rahu and Ketu use the general fractional sign-aspect series in BPHS chapter 26; the extra special full aspects are assigned only to Mars, Jupiter and Saturn.",
            "source_reference_ids": ["bphs_graha_drishti_ch26"],
            "used_for_career_alignment_score": False,
        },
        "ashtakavarga": ashtakavarga,
        "shadbala": shadbala,
        "degree_sensitive_drishti_bala": {
            "status": "not_calculated",
            "reason": "The exact BPHS aspect-strength equations have not been implemented; existing sign-counted Graha Drishti remains separate.",
        },
        "source_references": SOURCE_REFERENCES,
        "policy": {
            "used_for_career_alignment_score": False,
            "note": "These calculated conditions may contextualize a selected traditional career factor. They do not create a signature match or change the deterministic career verdict.",
        },
    }
