"""Versioned, evidence-linked Jyotisha career-yoga checks.

This module evaluates a deliberately bounded set of D1 Rashi combinations from
positions already calculated by the shared chart engine. It does not calculate
an ephemeris, infer a yoga from prose, score career success, or alter the
profession / achievement signature matcher.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import SIGN_NAMES
from .dignities import RULERS
from .rule_execution import fact_ids_from_evidence, rule_execution_evidence


CAREER_YOGA_RULE_VERSION = "jyotisha-career-yoga-rules-1.2.1"
_CLASSICAL = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn")
_ALL_GRAHAS = (*_CLASSICAL, "Rahu", "Ketu")
_ALIASES = {
    "sun": "Sun", "moon": "Moon", "mars": "Mars", "mercury": "Mercury",
    "jupiter": "Jupiter", "venus": "Venus", "saturn": "Saturn",
    "rahu": "Rahu", "truenode": "Rahu", "meannode": "Rahu", "northnode": "Rahu",
    "ketu": "Ketu", "southnode": "Ketu",
}
_KENDRAS = {1, 4, 7, 10}
_TRIKONAS = {1, 5, 9}
_OWN_SIGNS = {
    planet: {sign for sign, ruler in RULERS.items() if ruler == planet}
    for planet in _CLASSICAL
}
_EXALTATION_SIGNS = {
    "Sun": "Aries", "Moon": "Taurus", "Mars": "Capricorn",
    "Mercury": "Virgo", "Jupiter": "Cancer", "Venus": "Pisces",
    "Saturn": "Libra",
}
_DEBILITATION_SIGNS = {
    "Sun": "Libra", "Moon": "Scorpio", "Mars": "Cancer",
    "Mercury": "Pisces", "Jupiter": "Capricorn", "Venus": "Virgo",
    "Saturn": "Aries",
}
_MAHAPURUSHA = {
    "Mars": "Ruchaka", "Mercury": "Bhadra", "Jupiter": "Hamsa",
    "Venus": "Malavya", "Saturn": "Sasa",
}

CAREER_YOGA_REFERENCES: Dict[str, Dict[str, str]] = {
    "bphs_ch3_planetary_sign_conditions": {
        "title": "Brihat Parashara Hora Shastra, chapter 3: planetary sign conditions",
        "url": "https://parashara.net/index.php?page=chapter3",
    },
    "bphs_ch36_gajakesari_amala": {
        "title": "Brihat Parashara Hora Shastra, chapter 36 in the cited translation: Gajakesari and Amala",
        "url": "https://sanskritdocuments.org/doc_z_misc_sociology_astrology/horaashaastraEng34-45.html",
    },
    "bphs_ch22_dhana": {
        "title": "Brihat Parashara Hora Shastra, chapter 22: 2nd and 11th lord exchange / association",
        "url": "https://vedic-astro.s3.amazonaws.com/books/bhrihat_parasara_hora_shastra.pdf",
    },
    "bphs_ch39_raja": {
        "title": "Brihat Parashara Hora Shastra, chapters 39–40: Raja-yoga relationships",
        "url": "https://vedic-astro.s3.amazonaws.com/books/bhrihat_parasara_hora_shastra.pdf",
    },
    "bphs_ch75_pancha_mahapurusha": {
        "title": "Brihat Parashara Hora Shastra, chapter 75, verses 1–2: Pancha Mahapurusha formations",
        "url": "https://vedic-astro.s3.amazonaws.com/books/bhrihat_parasara_hora_shastra.pdf",
    },
    "bphs_ch26_graha_drishti": {
        "title": "Brihat Parashara Hora Shastra, chapter 26: Graha Drishti",
        "url": "https://www.siva.sh/brihat-parashara-hora-shastra/26/1-5",
    },
    "product_neecha_bhanga_convention": {
        "title": "WhatHoroscope selected debilitation-cancellation checks",
        "url": "",
    },
    "phaladeepika_ch7_26_neecha_bhanga": {
        "title": "Phaladeepika, chapter 7, verse 26: selected debilitation-cancellation condition",
        "url": "https://www.siva.sh/phaladeepika/7/26",
    },
    "product_yoga_method": {
        "title": "WhatHoroscope Jyotisha career-yoga method note",
        "url": "",
    },
    "product_jaimini_method_unimplemented": {
        "title": "WhatHoroscope optional Jaimini layer status",
        "url": "",
    },
}

CAREER_YOGA_LIBRARY: Dict[str, Any] = {
    "version": CAREER_YOGA_RULE_VERSION,
    "tradition": "Jyotisha / Vedic sidereal",
    "chart": "D1 Rashi",
    "house_basis": "Whole-sign Rashi houses counted from the calculated sidereal Ascendant sign. This is a sign-based yoga check and does not reuse quadrant-house cusps.",
    "rules": [
        {"id": "tenth_lord_own_sign", "title": "10th-house ruler in its own sign", "category": "condition_and_career_axis", "rule": "The calculated D1 10th-house ruler occupies one of its own signs. This records a sign-condition only; it does not establish leadership, income, or complete planetary strength."},
        {"id": "eleventh_lord_in_tenth", "title": "11th-house ruler in the 10th with a supported 10th-house ruler", "category": "career_and_gains", "rule": "The 11th-house ruler occupies the D1 10th sign and the 10th-house ruler has a configured own-sign or exaltation sign condition. This is a livelihood association, not a salary forecast."},
        {"id": "dharma_karmadhipati", "title": "Dharma-Karmadhipati connection", "category": "career_direction_and_recognition", "rule": "9th- and 10th-house lords form a same-sign conjunction, mutual Parashari sign aspect, or sign exchange."},
        {"id": "raja_kendra_trikona", "title": "Kendra-trikona Raja-yoga relationship", "category": "authority_and_advancement", "rule": "A distinct lord of houses 4, 7, or 10 and a distinct lord of houses 1, 5, or 9 have a same-sign conjunction, mutual Parashari sign aspect, or sign exchange; alternatively one planet owns a non-Lagna kendra (4/7/10) and a trikona (1/5/9)."},
        {"id": "dhana_2_11", "title": "Selected 2nd–11th Dhana-yoga relationship", "category": "resources_and_gains", "rule": "The 2nd and 11th lords exchange signs or mutually aspect by Parashari sign drishti, or are conjunct in a kendra or trikona from the Ascendant. A one-way aspect or conjunction outside those houses is partial. No monetary outcome is inferred."},
        {"id": "pancha_mahapurusha", "title": "Pancha Mahapurusha candidates", "category": "planetary_formations", "rule": "Mars, Mercury, Jupiter, Venus, or Saturn occupies its own or exaltation sign and a kendra from the Ascendant; the five named candidates are checked separately."},
        {"id": "gajakesari", "title": "Gajakesari Yoga (selected BPHS conditions)", "category": "standing_and_judgment", "rule": "Jupiter is in a kendra from Ascendant or Moon, is conjoined with or aspected by another configured natural benefic, and is not debilitated, combust, or in a naturally inimical sign."},
        {"id": "amala", "title": "Amala Yoga (exclusive benefic in the 10th)", "category": "reputation_and_public_work", "rule": "At least one configured natural benefic and no natural malefic occupies the 10th sign from Ascendant or Moon. Natural benefic status uses the explicit product convention in this library."},
        {"id": "neecha_bhanga", "title": "Neecha-bhanga (selected cancellation conditions)", "category": "condition_and_modification", "rule": "For a debilitated classical planet, the lord of its debilitation sign or the lord of that planet's exaltation sign occupies a kendra from Ascendant or Moon. This does not by itself establish Neecha-bhanga Raja Yoga."},
        {"id": "parivartana", "title": "Parivartana (sign exchange)", "category": "house_lord_relationships", "rule": "Two classical planets occupy each other's owned signs. The report lists the houses each planet rules; interpretation depends on those houses."},
        {"id": "tenth_eleventh_lord", "title": "10th–11th lord connection", "category": "career_and_gains", "rule": "The 10th and 11th lords form a same-sign conjunction, mutual Parashari sign aspect, or sign exchange."},
        {"id": "lagna_tenth_lord", "title": "Ascendant–10th lord connection", "category": "identity_and_vocation", "rule": "The 1st and 10th lords form a same-sign conjunction, mutual Parashari sign aspect, or sign exchange."},
    ],
    "source_references": CAREER_YOGA_REFERENCES,
}


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def _canonical(raw: Any) -> Optional[str]:
    key = "".join(char for char in str(raw or "").casefold() if char.isalpha())
    return _ALIASES.get(key)


def _longitude(item: Dict[str, Any]) -> Optional[float]:
    value = _number(item.get("longitude"))
    return value if value is not None else _number(item.get("lon"))


def _pos_ref(name: str, position: Dict[str, Any]) -> str:
    longitude = _longitude(position)
    if longitude is not None:
        return f"planet:{name.casefold()}:{longitude % 360.0:.4f}"
    return f"planet:{name.casefold()}:sign:{position.get('sign') or 'unknown'}"


def _collect_positions(profile: Dict[str, Any], chart: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in chart.get("bodies") or []:
        if isinstance(item, dict) and _canonical(item.get("name")):
            result[_canonical(item.get("name")) or ""] = dict(item)
    for raw_name, item in (profile.get("career_planet_positions") or {}).items():
        if not isinstance(item, dict):
            continue
        name = _canonical(raw_name)
        if name:
            chart_position = result.get(name) or {}
            # Chart bodies are the D1 source of truth. Profile copies can fill
            # missing metadata, but cannot replace a calculated chart value.
            merged = {**item, **chart_position, "name": name}
            chart_longitude = _longitude(chart_position) if chart_position else None
            if chart_longitude is not None:
                merged["longitude"] = chart_longitude
            result[name] = merged
    positions: Dict[str, Dict[str, Any]] = {}
    for name, item in result.items():
        longitude = _longitude(item)
        raw_sign = item.get("sign")
        if longitude is not None:
            longitude %= 360.0
            sign_index = int(longitude // 30.0) % 12
            sign = SIGN_NAMES[sign_index]
        else:
            try:
                sign_index = SIGN_NAMES.index(str(raw_sign))
                sign = SIGN_NAMES[sign_index]
            except ValueError:
                continue
        positions[name] = {
            **item,
            "name": name,
            "longitude": longitude,
            "sign": sign,
            "sign_index": sign_index,
            "degree_within_sign": round(longitude % 30.0, 4) if longitude is not None else None,
            "calculation_reference": _pos_ref(name, item),
        }
    # The career orchestrator derives Ketu from the same calculated Rahu point.
    if "Rahu" in positions and "Ketu" not in positions:
        rahu = positions["Rahu"]
        longitude = rahu.get("longitude")
        if longitude is not None:
            ketu_longitude = (longitude + 180.0) % 360.0
            sign_index = int(ketu_longitude // 30.0) % 12
            positions["Ketu"] = {
                "name": "Ketu", "longitude": ketu_longitude,
                "sign": SIGN_NAMES[sign_index], "sign_index": sign_index,
                "degree_within_sign": round(ketu_longitude % 30.0, 4),
                "calculation_reference": f"planet:ketu:opposite:{longitude:.4f}",
            }
    return positions


def _house_from(sign_index: int, origin_index: int) -> int:
    return (sign_index - origin_index) % 12 + 1


def _ascendant_evidence(asc_index: Optional[int]) -> Optional[Dict[str, Any]]:
    if asc_index is None:
        return None
    sign = SIGN_NAMES[asc_index % 12]
    reference = f"sidereal_ascendant_sign:{sign.casefold()}"
    return {
        "id": reference,
        "label": f"Sidereal Ascendant in {sign}",
        "calculation_reference": reference,
    }


def _aspect_targets(planet: str, source_sign_index: int) -> set[int]:
    relative_houses = {7}
    if planet == "Mars":
        relative_houses.update({4, 8})
    elif planet == "Jupiter":
        relative_houses.update({5, 9})
    elif planet == "Saturn":
        relative_houses.update({3, 10})
    return {(source_sign_index + house - 1) % 12 for house in relative_houses}


def _relationship(
    first: str, second: str, positions: Dict[str, Dict[str, Any]],
    asc_index: Optional[int] = None,
) -> Dict[str, Any]:
    a, b = positions.get(first), positions.get(second)
    if not a or not b:
        return {"status": "unavailable", "kind": None, "evidence": [], "reason": f"Calculated sidereal signs for {first} and {second} are required."}
    a_sign, b_sign = int(a["sign_index"]), int(b["sign_index"])
    evidence = [
        {"id": a["calculation_reference"], "label": f"{first} in {a['sign']}", "calculation_reference": a["calculation_reference"]},
        {"id": b["calculation_reference"], "label": f"{second} in {b['sign']}", "calculation_reference": b["calculation_reference"]},
    ]
    ascendant = _ascendant_evidence(asc_index)
    if ascendant:
        evidence.append(ascendant)
    if a_sign == b_sign:
        separation = None
        if a.get("longitude") is not None and b.get("longitude") is not None:
            separation = abs((float(a["longitude"]) - float(b["longitude"]) + 180.0) % 360.0 - 180.0)
        return {"status": "matched", "kind": "same_sign_conjunction", "evidence": evidence, "separation_degrees": round(separation, 4) if separation is not None else None}
    a_exchange = RULERS.get(a["sign"]) == second and RULERS.get(b["sign"]) == first
    if a_exchange:
        return {"status": "matched", "kind": "sign_exchange", "evidence": evidence}
    a_to_b = b_sign in _aspect_targets(first, a_sign)
    b_to_a = a_sign in _aspect_targets(second, b_sign)
    if a_to_b and b_to_a:
        return {"status": "matched", "kind": "mutual_parashari_sign_aspect", "evidence": evidence}
    if a_to_b or b_to_a:
        direction = f"{first} aspects {second}" if a_to_b else f"{second} aspects {first}"
        return {"status": "partial", "kind": "one_way_parashari_sign_aspect", "direction": direction, "evidence": evidence}
    return {"status": "not_formed", "kind": None, "evidence": evidence}


def _base_record(
    rule_id: str, status: str, *, evidence: Optional[List[Dict[str, Any]]] = None,
    required: Optional[List[str]] = None, checked: Optional[List[str]] = None,
    unmet: Optional[List[str]] = None, candidates: Optional[List[Dict[str, Any]]] = None,
    note: Optional[str] = None, extra_limits: Optional[List[str]] = None,
) -> Dict[str, Any]:
    rule = next(item for item in CAREER_YOGA_LIBRARY["rules"] if item["id"] == rule_id)
    default_summaries = {
        "formed": "The configured formation conditions are present in the calculated D1 chart. This is a traditional symbolic combination, not a career outcome prediction.",
        "partial": "Some relevant conditions appear, but the full configured formation rule is not met or cannot be confirmed.",
        "not_formed": "The calculated chart does not meet this selected formation rule. This is not a judgment about ability or whether the career is possible.",
        "unavailable": "The required chart data is unavailable, so this formation cannot be confirmed.",
        "not_applicable": "This Jyotisha rule is not applied to the selected chart system.",
    }
    refs = list(rule_id_source_references(rule_id))
    refs.append("product_yoga_method")
    refs = list(dict.fromkeys(refs))
    evidence_records = list(evidence or [])
    unmet_conditions = list(unmet or [])
    return {
        "rule_id": rule_id,
        "title": rule["title"],
        "category": rule["category"],
        "status": status,
        "status_label": {
            "formed": "Formation conditions met",
            "partial": "Partial or incomplete conditions",
            "not_formed": "Not formed under selected rule",
            "unavailable": "Not assessable from available data",
            "not_applicable": "Not applicable",
        }.get(status, status.replace("_", " ").capitalize()),
        "traditional_significance": rule["rule"],
        "summary": note or default_summaries.get(status, ""),
        "required_conditions": list(required or []),
        "checked_conditions": list(checked or []),
        "unmet_conditions": unmet_conditions,
        "evidence": evidence_records,
        "candidates": list(candidates or []),
        "source_reference_ids": refs,
        "source_references": {key: CAREER_YOGA_REFERENCES[key] for key in refs if key in CAREER_YOGA_REFERENCES},
        "calculation_references": list(dict.fromkeys(
            item.get("calculation_reference") or item.get("id")
            for item in (evidence or []) if item.get("calculation_reference") or item.get("id")
        )),
        "interpretation_limits": list(dict.fromkeys([
            "A yoga is a traditional symbolic formation, not a validated measure of aptitude or a prediction of a career result.",
            "A missing or partial formation does not rule out the profession or achievement.",
            *(extra_limits or []),
        ])),
        "used_for_alignment_score": False,
        **rule_execution_evidence(
            rule_id=rule_id,
            status=status,
            tradition="Jyotisha / Vedic sidereal",
            rule_version=CAREER_YOGA_RULE_VERSION,
            source_reference_ids=refs,
            fact_ids=fact_ids_from_evidence(evidence_records),
            disqualifying_conditions=[] if status == "formed" else unmet_conditions,
            enabled=status != "not_applicable",
        ),
    }


def _unique_evidence(items: Iterable[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    unique: Dict[str, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("calculation_reference") or item.get("id") or "")
        if key:
            unique.setdefault(key, item)
    return list(unique.values())


def rule_id_source_references(rule_id: str) -> Sequence[str]:
    refs = {
        "tenth_lord_own_sign": ("bphs_ch3_planetary_sign_conditions",),
        "eleventh_lord_in_tenth": ("bphs_ch22_dhana", "bphs_ch3_planetary_sign_conditions"),
        "dharma_karmadhipati": ("bphs_ch39_raja", "bphs_ch26_graha_drishti"),
        "raja_kendra_trikona": ("bphs_ch39_raja", "bphs_ch26_graha_drishti"),
        "dhana_2_11": ("bphs_ch22_dhana", "bphs_ch26_graha_drishti"),
        "pancha_mahapurusha": ("bphs_ch75_pancha_mahapurusha",),
        "gajakesari": ("bphs_ch36_gajakesari_amala", "bphs_ch3_planetary_sign_conditions", "bphs_ch26_graha_drishti"),
        "amala": ("bphs_ch36_gajakesari_amala",),
        "neecha_bhanga": ("bphs_ch3_planetary_sign_conditions", "phaladeepika_ch7_26_neecha_bhanga", "product_neecha_bhanga_convention"),
        "parivartana": ("bphs_ch39_raja",),
        "tenth_eleventh_lord": ("bphs_ch22_dhana", "bphs_ch26_graha_drishti"),
        "lagna_tenth_lord": ("bphs_ch39_raja", "bphs_ch26_graha_drishti"),
    }
    return refs.get(rule_id, ("product_yoga_method",))


def _house_lords(asc_index: Optional[int]) -> Dict[int, str]:
    if asc_index is None:
        return {}
    return {
        house: RULERS[SIGN_NAMES[(asc_index + house - 1) % 12]]
        for house in range(1, 13)
    }


def _tenth_lord_own_sign_record(
    lords: Dict[int, str], positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
) -> Dict[str, Any]:
    if asc_index is None or not lords.get(10):
        return _base_record(
            "tenth_lord_own_sign", "unavailable",
            required=["Reliable sidereal Ascendant", "Calculated D1 10th-house ruler position"],
            unmet=["Birth-time-dependent 10th-house rulership is unavailable"],
        )
    planet = lords[10]
    position = positions.get(planet)
    if not position:
        return _base_record(
            "tenth_lord_own_sign", "unavailable",
            required=["Calculated D1 10th-house ruler position"],
            unmet=[f"Calculated position for the 10th-house ruler {planet} is unavailable"],
        )
    own_sign = position["sign"] in _OWN_SIGNS.get(planet, set())
    evidence = [
        {"id": f"sidereal_ascendant_sign:{SIGN_NAMES[asc_index]}", "label": f"Sidereal Ascendant in {SIGN_NAMES[asc_index]}"},
        {"id": f"house_lord:10:{position['calculation_reference']}", "label": f"10th-house ruler {planet} in {position['sign']}", "calculation_reference": position["calculation_reference"]},
    ]
    return _base_record(
        "tenth_lord_own_sign", "formed" if own_sign else "not_formed",
        evidence=evidence,
        required=["Calculated D1 10th-house ruler occupies one of its configured own signs"],
        checked=["10th-house ruler is in its own sign"] if own_sign else [],
        unmet=[] if own_sign else [f"10th-house ruler {planet} is in {position['sign']}, not one of its configured own signs"],
        note=(
            f"The 10th-house ruler {planet} is in its own sign, {position['sign']}. This is a limited sign-condition indicator; it does not by itself show leadership, high pay, or complete planetary strength."
            if own_sign else
            f"The 10th-house ruler {planet} is not in its own sign. This single condition does not determine career potential."
        ),
        extra_limits=["Own-sign placement is not a substitute for functional beneficence, Shadbala, or a full house-lord assessment."],
    )


def _eleventh_lord_in_tenth_record(
    lords: Dict[int, str], positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
) -> Dict[str, Any]:
    if asc_index is None or not lords.get(10) or not lords.get(11):
        return _base_record(
            "eleventh_lord_in_tenth", "unavailable",
            required=["Reliable sidereal Ascendant", "Calculated 10th- and 11th-house rulers"],
            unmet=["Birth-time-dependent house rulership is unavailable"],
        )
    tenth_lord, eleventh_lord = lords[10], lords[11]
    tenth_position, eleventh_position = positions.get(tenth_lord), positions.get(eleventh_lord)
    if not tenth_position or not eleventh_position:
        missing = [name for name, position in ((tenth_lord, tenth_position), (eleventh_lord, eleventh_position)) if not position]
        return _base_record(
            "eleventh_lord_in_tenth", "unavailable",
            required=["Calculated 10th- and 11th-house ruler positions"],
            unmet=[f"Calculated position unavailable for {', '.join(missing)}"],
        )
    eleventh_house = _house_from(int(eleventh_position["sign_index"]), asc_index)
    tenth_condition = (
        "own_sign" if tenth_position["sign"] in _OWN_SIGNS.get(tenth_lord, set()) else
        "exaltation" if tenth_position["sign"] == _EXALTATION_SIGNS.get(tenth_lord) else None
    )
    placed_in_tenth = eleventh_house == 10
    condition_met = placed_in_tenth and tenth_condition is not None
    any_signal = placed_in_tenth or tenth_condition is not None
    status = "formed" if condition_met else "partial" if any_signal else "not_formed"
    evidence = [
        {"id": f"sidereal_ascendant_sign:{SIGN_NAMES[asc_index]}", "label": f"Sidereal Ascendant in {SIGN_NAMES[asc_index]}"},
        {"id": f"house_lord:10:{tenth_position['calculation_reference']}", "label": f"10th-house ruler {tenth_lord} in {tenth_position['sign']}", "calculation_reference": tenth_position["calculation_reference"]},
        {"id": f"house_lord:11:{eleventh_position['calculation_reference']}", "label": f"11th-house ruler {eleventh_lord} in {eleventh_position['sign']} (D1 house {eleventh_house})", "calculation_reference": eleventh_position["calculation_reference"]},
    ]
    unmet = []
    if not placed_in_tenth:
        unmet.append(f"11th-house ruler {eleventh_lord} is in house {eleventh_house}, not house 10")
    if tenth_condition is None:
        unmet.append(f"10th-house ruler {tenth_lord} has no configured own-sign or exaltation condition")
    return _base_record(
        "eleventh_lord_in_tenth", status, evidence=evidence,
        required=["11th-house ruler in the D1 10th sign", "10th-house ruler in own or exaltation sign"],
        checked=(
            (["11th-house ruler occupies house 10"] if placed_in_tenth else [])
            + ([f"10th-house ruler has {tenth_condition} condition"] if tenth_condition else [])
        ),
        unmet=unmet,
        note=(
            "The configured 11th-to-10th livelihood conditions are present. This is a traditional gains-and-career association, not an income or salary prediction."
            if condition_met else
            "Some of the configured 11th-to-10th conditions appear, but the full rule is not met. This does not establish financial difficulty."
            if status == "partial" else
            "The configured 11th-to-10th conditions were not found; this is not a prediction about income or career success."
        ),
        extra_limits=["The 10th-house ruler condition is limited to a configured sign condition; functional beneficence and complete strength are not inferred."],
    )


def _lord_evidence(house: int, lord: str, positions: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    position = positions.get(lord)
    if not position:
        return None
    ref = position["calculation_reference"]
    sign = position["sign"]
    return {"id": f"house_lord:{house}:{ref}", "label": f"{house}{_ordinal(house)}-house ruler {lord} in {sign}", "calculation_reference": ref}


def _ordinal(value: int) -> str:
    if value % 100 in {11, 12, 13}:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return suffix


def _pair_candidate(
    first_house: int, second_house: int, lords: Dict[int, str],
    positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
) -> Dict[str, Any]:
    first, second = lords.get(first_house), lords.get(second_house)
    if not first or not second:
        return {"status": "unavailable", "houses": [first_house, second_house], "reason": "House lords need a calculated Ascendant."}
    if first == second:
        # A single planet owning the same house pair is not a planetary sambandha.
        return {"status": "not_formed", "houses": [first_house, second_house], "lords": [first, second], "reason": "The house pair has the same ruler; no distinct-planet relationship is tested."}
    relation = _relationship(first, second, positions, asc_index)
    evidence = list(relation.get("evidence") or [])
    for house, lord in ((first_house, first), (second_house, second)):
        item = _lord_evidence(house, lord, positions)
        if item:
            evidence.append(item)
    kind = relation.get("kind")
    if kind == "same_sign_conjunction":
        evidence.append({"id": f"conjunction:{first.casefold()}:{second.casefold()}:{positions[first]['sign']}", "label": f"Same-sign conjunction in {positions[first]['sign']}"})
    elif kind == "mutual_parashari_sign_aspect":
        evidence.append({"id": f"mutual_drishti:{first.casefold()}:{second.casefold()}", "label": f"Mutual Parashari sign aspect: {first} and {second}"})
    elif kind == "one_way_parashari_sign_aspect":
        evidence.append({"id": f"one_way_drishti:{first.casefold()}:{second.casefold()}", "label": str(relation.get("direction") or "One-way Parashari sign aspect")})
    elif kind == "sign_exchange":
        evidence.append({"id": f"parivartana:{first.casefold()}:{second.casefold()}", "label": f"Sign exchange: {first} in {positions[first]['sign']}; {second} in {positions[second]['sign']}"})
    house_distance = None
    if asc_index is not None and first in positions:
        house_distance = _house_from(int(positions[first]["sign_index"]), asc_index)
    return {
        "status": relation.get("status", "unavailable"),
        "houses": [first_house, second_house],
        "lords": [first, second],
        "relationship": kind,
        "house_of_conjunction": house_distance if kind == "same_sign_conjunction" else None,
        "evidence": evidence,
        "reason": relation.get("reason"),
    }


def _relationship_record(
    rule_id: str, pairs: List[Tuple[int, int]], lords: Dict[int, str],
    positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
    *, require_kendra_trikona_conjunction: bool = False,
) -> Dict[str, Any]:
    candidates = [_pair_candidate(a, b, lords, positions, asc_index) for a, b in pairs]
    full = []
    partial = []
    checked = []
    for candidate in candidates:
        status = candidate.get("status")
        kind = candidate.get("relationship")
        if require_kendra_trikona_conjunction:
            if status == "matched" and kind == "same_sign_conjunction":
                house = candidate.get("house_of_conjunction")
                if house in (_KENDRAS | _TRIKONAS):
                    full.append(candidate)
                    checked.append(f"Conjunction occurs in Rashi house {house}, a kendra/trikona in the selected rule.")
                else:
                    partial.append(candidate)
                    candidate["status"] = "partial"
                    candidate["reason"] = "Conjunction is present, but the selected Dhana rule requires a kendra or trikona from the Ascendant."
            elif status == "matched":
                full.append(candidate)
                checked.append(str(kind).replace("_", " "))
            elif status == "partial":
                partial.append(candidate)
            elif status == "unavailable":
                pass
        elif status == "matched":
            full.append(candidate)
            checked.append(str(kind).replace("_", " "))
        elif status == "partial":
            partial.append(candidate)
    evidence = _unique_evidence(
        item
        for candidate in candidates if candidate.get("status") != "unavailable"
        for item in candidate.get("evidence") or []
    )
    unknown = [item for item in candidates if item.get("status") == "unavailable"]
    if full:
        status = "formed"
        note = "The full selected house-lord relationship is present in the D1 Rashi chart. This is symbolic context, not an outcome prediction."
    elif partial:
        status = "partial"
        note = "A related sign connection appears, but it does not meet the complete relationship condition selected for this report."
    elif unknown or not positions:
        status = "unavailable"
        note = "House-lord relationships need a reliable Ascendant and calculated placements for both rulers."
    else:
        status = "not_formed"
        note = "No complete relationship meeting this selected rule was found among the calculated house lords."
    return _base_record(
        rule_id, status, evidence=evidence,
        required=["Both relevant house lords are calculated", "Conjunction, mutual Parashari sign aspect, or sign exchange"],
        checked=list(dict.fromkeys(checked)),
        unmet=(["No full configured connection between the relevant lords"] if status == "not_formed" else []),
        candidates=candidates, note=note,
    )


def _raja_record(lords: Dict[int, str], positions: Dict[str, Dict[str, Any]], asc_index: Optional[int]) -> Dict[str, Any]:
    if asc_index is None:
        return _base_record("raja_kendra_trikona", "unavailable", required=["Reliable sidereal Ascendant", "Kendra and trikona lords", "Configured lord relationship"], unmet=["Birth-time-dependent Ascendant is unavailable"])
    pairs = [(kendra, trikona) for kendra in (4, 7, 10) for trikona in (1, 5, 9)]
    candidates = [_pair_candidate(a, b, lords, positions, asc_index) for a, b in pairs]
    full = [item for item in candidates if item.get("status") == "matched"]
    partial = [item for item in candidates if item.get("status") == "partial"]
    unknown = [item for item in candidates if item.get("status") == "unavailable"]
    # A planet that owns both a non-Lagna angular house and a trinal house is a
    # configured yogakaraka-type condition. The Ascendant is included as a
    # trikona; it is never treated as a kendra for this selected rule.
    for planet in _CLASSICAL:
        kendra_houses = [h for h in (4, 7, 10) if lords.get(h) == planet]
        trikona_houses = [h for h in (1, 5, 9) if lords.get(h) == planet]
        if kendra_houses and trikona_houses:
            full.append({
                "status": "matched", "relationship": "shared_kendra_trikona_ownership",
                "houses": [*kendra_houses, *trikona_houses], "lords": [planet, planet],
                "evidence": [
                    {"id": f"yogakaraka:{planet.casefold()}:{','.join(map(str, kendra_houses + trikona_houses))}", "label": f"{planet} rules kendra house(s) {', '.join(map(str, kendra_houses))} and trikona house(s) {', '.join(map(str, trikona_houses))}"},
                    _ascendant_evidence(asc_index),
                ],
            })
    evidence = _unique_evidence(
        entry
        for candidate in candidates if candidate.get("status") != "unavailable"
        for entry in candidate.get("evidence") or []
    )
    if full:
        evidence = _unique_evidence([
            *evidence,
            *(entry for candidate in full if candidate.get("relationship") == "shared_kendra_trikona_ownership" for entry in candidate.get("evidence") or []),
        ])
    if full:
        status = "formed"
        note = "At least one configured kendra–trikona lord relationship is present. This is one selected Raja-yoga pattern, not a complete Raja-yoga or strength judgment."
    elif partial:
        status = "partial"
        note = "One or more kendra–trikona lord pairs have a one-way aspect, but the selected rule requires conjunction, mutual aspect, exchange, or shared qualifying lordship."
    elif unknown or not positions:
        status = "unavailable"
        note = "One or more required kendra or trikona lords are unavailable, so the selected Raja-yoga check cannot be ruled out."
    else:
        status = "not_formed"
        note = "No complete kendra–trikona relationship meeting this selected Raja-yoga rule was found. Other Raja-yoga rules are not assessed here."
    return _base_record(
        "raja_kendra_trikona", status, evidence=evidence,
        required=["Kendra houses 4/7/10 and trikona houses 1/5/9 are calculated", "Conjunction, mutual Parashari sign aspect, sign exchange, or one planet owning a non-Lagna kendra and a trikona"],
        checked=[str(item.get("relationship")).replace("_", " ") for item in full],
        unmet=(
            ["No qualifying complete relationship found"] if status == "not_formed"
            else ["One or more relevant house-lord positions are unavailable"] if status == "unavailable"
            else []
        ),
        candidates=candidates + [item for item in full if item.get("relationship") == "shared_kendra_trikona_ownership"],
        note=note,
        extra_limits=["Raja Yoga is a broad category with many school-specific formations; this record evaluates only the exact conditions listed above."],
    )


def _simple_sign_lord_record(
    rule_id: str, left_house: int, right_house: int,
    lords: Dict[int, str], positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
    *, dhana: bool = False,
) -> Dict[str, Any]:
    if asc_index is None:
        return _base_record(rule_id, "unavailable", required=["Reliable sidereal Ascendant", "Calculated positions of both house lords"], unmet=["Birth-time-dependent house lordship is unavailable"])
    left, right = lords.get(left_house), lords.get(right_house)
    if not left or not right or left not in positions or right not in positions:
        return _base_record(rule_id, "unavailable", required=["Calculated positions of both house lords"], unmet=["At least one required planet position is unavailable"])
    candidate = _pair_candidate(left_house, right_house, lords, positions, asc_index)
    full = candidate.get("status") == "matched"
    partial = candidate.get("status") == "partial"
    if dhana and candidate.get("relationship") == "same_sign_conjunction":
        house = candidate.get("house_of_conjunction")
        full = house in (_KENDRAS | _TRIKONAS)
        partial = not full
        if partial:
            candidate["reason"] = "The lords are conjunct, but not in a kendra or trikona required by this selected Dhana rule."
            candidate["status"] = "partial"
    status = "formed" if full else "partial" if partial else "not_formed"
    evidence = list(candidate.get("evidence") or []) if candidate.get("status") != "unavailable" else []
    return _base_record(
        rule_id, status, evidence=evidence,
        required=(
            ["2nd and 11th lords exchange signs, mutually aspect by Parashari sign drishti, or conjoin in a kendra/trikona from the Ascendant"]
            if dhana else
            ["Both relevant house lords are calculated", "Conjunction, mutual Parashari sign aspect, or sign exchange"]
        ),
        checked=[str(candidate.get("relationship")).replace("_", " ")] if full else [],
        unmet=[] if full else [str(candidate.get("reason") or "No complete configured lord relationship found")],
        candidates=[candidate],
        note=(
            "The selected 2nd–11th lord condition is present. It is a traditional livelihood theme, not a prediction of income or wealth."
            if status == "formed" and dhana else
            "The full selected 2nd–11th Dhana condition is not met; this does not establish financial difficulty."
            if status == "not_formed" and dhana else None
        ),
        extra_limits=["The Dhana check is intentionally limited to the documented 2nd–11th exchange, mutual aspect, or kendra/trikona conjunction rule; other wealth combinations are not assessed."] if dhana else None,
    )


def _pancha_record(positions: Dict[str, Dict[str, Any]], asc_index: Optional[int]) -> Dict[str, Any]:
    if asc_index is None:
        return _base_record("pancha_mahapurusha", "unavailable", required=["Reliable sidereal Ascendant", "Calculated sign and house for Mars, Mercury, Jupiter, Venus, and Saturn"], unmet=["Birth-time-dependent Ascendant is unavailable"])
    candidates = []
    all_positions = True
    for planet, yoga_name in _MAHAPURUSHA.items():
        position = positions.get(planet)
        if not position:
            all_positions = False
            candidates.append({"name": yoga_name, "planet": planet, "status": "unavailable", "reason": "Planet sign is unavailable."})
            continue
        house = _house_from(int(position["sign_index"]), asc_index)
        dignity_match = position["sign"] in (_OWN_SIGNS[planet] | {_EXALTATION_SIGNS[planet]})
        angular_match = house in _KENDRAS
        candidate_status = "matched" if dignity_match and angular_match else "partial" if dignity_match or angular_match else "not_formed"
        ref = position["calculation_reference"]
        candidates.append({
            "name": yoga_name, "planet": planet, "status": candidate_status,
            "sign": position["sign"], "rashi_house": house,
            "sign_condition": "own or exaltation sign" if dignity_match else "neither own nor exaltation sign",
            "angular_condition": "kendra from Ascendant" if angular_match else "not in a kendra from Ascendant",
            "evidence": [
                {"id": ref, "label": f"{planet} in {position['sign']}, Rashi house {house}", "calculation_reference": ref},
                _ascendant_evidence(asc_index),
            ],
        })
    formed = [item for item in candidates if item.get("status") == "matched"]
    partial = [item for item in candidates if item.get("status") == "partial"]
    status = "formed" if formed else "partial" if partial else "not_formed" if all_positions else "unavailable"
    evidence = _unique_evidence(
        entry for item in candidates if item.get("evidence") for entry in item.get("evidence") or []
    )
    note = (
        "One or more named Pancha Mahapurusha formation conditions are met. The report identifies the formation only; it does not infer complete planetary strength or promised results."
        if formed else
        "Some planets meet only one of the two required conditions (own/exaltation sign and kendra from Ascendant); no complete named formation is confirmed."
        if partial else
        "None of the five planets meets both configured formation conditions in this D1 chart."
        if status == "not_formed" else None
    )
    return _base_record(
        "pancha_mahapurusha", status, evidence=evidence,
        required=["One of Mars, Mercury, Jupiter, Venus, or Saturn", "Own or exaltation sign", "Kendra from the sidereal Ascendant"],
        checked=[f"{item['name']} ({item['planet']})" for item in formed],
        unmet=[
            f"{item['name']} ({item['planet']}): {item.get('sign_condition')}; {item.get('angular_condition')}"
            if item.get("status") in {"partial", "not_formed"}
            else f"{item['name']} ({item['planet']}): {item.get('reason') or 'required position unavailable'}"
            for item in candidates if item.get("status") in {"partial", "not_formed", "unavailable"}
        ],
        candidates=candidates, note=note,
    )


def _natural_benefic(
    planet: str, positions: Dict[str, Dict[str, Any]],
) -> Optional[bool]:
    if planet in {"Jupiter", "Venus"}:
        return True
    if planet == "Moon":
        sun, moon = positions.get("Sun"), positions.get("Moon")
        if not sun or not moon or sun.get("longitude") is None or moon.get("longitude") is None:
            return None
        elongation = (float(moon["longitude"]) - float(sun["longitude"])) % 360.0
        # Product convention: Moon is treated as waxing/bright in the first
        # half of the phase cycle; the exact conjunction/opposition endpoints
        # are not assigned a benefic class.
        if min(elongation, 360.0 - elongation) < 0.05 or abs(elongation - 180.0) < 0.05:
            return None
        return elongation < 180.0
    if planet == "Mercury":
        mercury = positions.get("Mercury")
        if not mercury:
            return None
        malefics = {"Sun", "Mars", "Saturn", "Rahu", "Ketu"}
        for malefic in malefics:
            other = positions.get(malefic)
            if other and other.get("sign_index") == mercury.get("sign_index"):
                return False
        return None if any(name not in positions for name in malefics) else True
    if planet in {"Sun", "Mars", "Saturn", "Rahu", "Ketu"}:
        return False
    return None


def _jupiter_condition(
    positions: Dict[str, Dict[str, Any]], jyotisha_assessments: Dict[str, Any],
    planet_context: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    jupiter = positions.get("Jupiter")
    if not jupiter:
        return {"status": "unavailable", "reason": "Jupiter's calculated sidereal position is unavailable."}
    diag = ((jyotisha_assessments.get("planet_assessments") or {}).get("Jupiter") or {})
    combustion = diag.get("combustion") or {}
    context = next((item for item in planet_context if str(item.get("planet") or "").casefold() == "jupiter"), {})
    dignity = context.get("dignity_assessment") or {}
    sign_relationship = (dignity.get("relationship_to_sign_dispositor") or {})
    natural_relationship = str(sign_relationship.get("natural") or "").casefold()
    return {
        "status": "calculated" if combustion.get("status") == "calculated" and dignity.get("sign_status") else "partial",
        "debilitated": jupiter["sign"] == _DEBILITATION_SIGNS["Jupiter"],
        "combustion_status": combustion.get("classification"),
        "enemy_sign_status": natural_relationship in {"enemy", "great_enemy"},
        "enemy_sign_assessment_status": "calculated" if natural_relationship in {"friend", "enemy", "neutral", "great_friend", "great_enemy", "same_planet"} else "unavailable",
        "calculation_references": [jupiter["calculation_reference"], *([combustion.get("calculation_reference")] if combustion.get("calculation_reference") else []), *([dignity.get("calculation_reference")] if dignity.get("calculation_reference") else [])],
    }


def _gajakesari_record(
    positions: Dict[str, Dict[str, Any]], asc_index: Optional[int],
    jyotisha_assessments: Dict[str, Any], planet_context: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    jupiter, moon = positions.get("Jupiter"), positions.get("Moon")
    if not jupiter:
        return _base_record("gajakesari", "unavailable", required=["Calculated Jupiter sign", "Calculated Ascendant or Moon sign"], unmet=["Jupiter position is unavailable"])
    jupiter_sign = int(jupiter["sign_index"])
    moon_sign = int(moon["sign_index"]) if moon else None
    from_moon = _house_from(jupiter_sign, moon_sign) in _KENDRAS if moon_sign is not None else False
    from_asc = _house_from(jupiter_sign, asc_index) in _KENDRAS if asc_index is not None else False
    kendra_met = from_moon or from_asc
    kendra_assessable = from_moon or asc_index is not None
    benefic_influences = []
    influence_checks = []
    for planet in ("Moon", "Mercury", "Venus"):
        if planet not in positions:
            influence_checks.append({
                "planet": planet, "natural_benefic": None,
                "conjunction": None, "graha_drishti_to_jupiter": None,
            })
            continue
        benefic = _natural_benefic(planet, positions)
        conjunct = int(positions[planet]["sign_index"]) == jupiter_sign
        aspects = jupiter_sign in _aspect_targets(planet, int(positions[planet]["sign_index"]))
        influenced = conjunct or aspects
        influence_checks.append({"planet": planet, "natural_benefic": benefic, "conjunction": conjunct, "graha_drishti_to_jupiter": aspects})
        if benefic is True and influenced:
            benefic_influences.append(planet)
    jupiter_condition = _jupiter_condition(positions, jyotisha_assessments, planet_context)
    unknown_influence = any(
        check["conjunction"] is None
        or (check["natural_benefic"] is None and (check["conjunction"] or check["graha_drishti_to_jupiter"]))
        for check in influence_checks
    )
    combustion_status = jupiter_condition.get("combustion_status")
    friendship_known = jupiter_condition.get("enemy_sign_assessment_status") == "calculated"
    condition_checks = {
        "jupiter_in_kendra_from_moon_or_ascendant": kendra_met if kendra_assessable else None,
        "another_natural_benefic_conjoins_or_aspects_jupiter": True if benefic_influences else None if unknown_influence else False,
        "jupiter_not_debilitated": not jupiter_condition.get("debilitated", True),
        "jupiter_not_combust": combustion_status == "not_combust" if combustion_status in {"combust", "not_combust"} else None,
        "jupiter_not_in_natural_enemy_sign": not jupiter_condition.get("enemy_sign_status") if friendship_known else None,
    }
    all_data = all(value is not None for value in condition_checks.values())
    formed = all(value is True for value in condition_checks.values())
    any_signal = kendra_met or bool(benefic_influences)
    status = "formed" if formed else "partial" if any_signal else "not_formed" if all_data and kendra_assessable else "unavailable"
    evidence = [
        {"id": jupiter["calculation_reference"], "label": f"Jupiter in {jupiter['sign']}", "calculation_reference": jupiter["calculation_reference"]},
    ]
    if moon:
        evidence.append({"id": moon["calculation_reference"], "label": f"Moon in {moon['sign']}", "calculation_reference": moon["calculation_reference"]})
    for planet in ("Sun", "Mercury", "Venus", "Mars", "Saturn", "Rahu", "Ketu"):
        position = positions.get(planet)
        if position:
            evidence.append({"id": position["calculation_reference"], "label": f"{planet} in {position['sign']}", "calculation_reference": position["calculation_reference"]})
    if from_moon:
        evidence.append({"id": f"gajakesari:kendra_from_moon:{_house_from(jupiter_sign, moon_sign)}", "label": f"Jupiter is in house {_house_from(jupiter_sign, moon_sign)} from the Moon"})
    if from_asc:
        evidence.append({"id": f"gajakesari:kendra_from_asc:{_house_from(jupiter_sign, int(asc_index))}", "label": f"Jupiter is in Rashi house {_house_from(jupiter_sign, int(asc_index))} from the Ascendant"})
        ascendant = _ascendant_evidence(asc_index)
        if ascendant:
            evidence.append(ascendant)
    evidence.extend({"id": f"gajakesari:benefic:{planet.casefold()}:to:jupiter", "label": f"{planet} ({'conjunct' if check['conjunction'] else 'Parashari aspect'}) influences Jupiter"} for planet in benefic_influences for check in influence_checks if check["planet"] == planet)
    unmet = [name.replace("_", " ") for name, passed in condition_checks.items() if passed is not True]
    if combustion_status not in {"combust", "not_combust"} or not friendship_known:
        unmet.extend(["Jupiter's configured combustion or sign-friendship check is unavailable"])
    note = (
        "The selected BPHS formation conditions are met. This confirms a symbolic formation only; the word ‘powerful’ would require fuller strength and functional-role assessment."
        if formed else
        "Jupiter or benefic-contact indicators are present, but one or more required BPHS conditions are missing or unavailable. Gajakesari is not confirmed."
        if status == "partial" else
        "The required Jupiter dignity or condition data is incomplete, so the selected formation cannot be confirmed or ruled out."
        if status == "unavailable" else None
    )
    return _base_record(
        "gajakesari", status, evidence=evidence,
        required=["Jupiter in a kendra from Ascendant or Moon", "Conjunction with or aspect from another configured natural benefic", "Jupiter not debilitated", "Jupiter not combust", "Jupiter not in a naturally inimical sign"],
        checked=[name.replace("_", " ") for name, passed in condition_checks.items() if passed],
        unmet=unmet, candidates=[{"condition_checks": condition_checks, "benefic_influences": benefic_influences, "benefic_influence_checks": influence_checks, "jupiter_condition": jupiter_condition}],
        note=note,
        extra_limits=["Natural-benefic handling for Mercury and the Moon follows this library's explicit product convention; other lineages may classify them differently."],
    )


def _amala_record(positions: Dict[str, Dict[str, Any]], asc_index: Optional[int]) -> Dict[str, Any]:
    origin_checks = []
    missing = []
    complete_chart = all(name in positions for name in _ALL_GRAHAS)
    for origin_name, origin_index in (("Ascendant", asc_index), ("Moon", positions.get("Moon", {}).get("sign_index"))):
        if origin_index is None:
            missing.append(f"{origin_name}-based tenth sign unavailable")
            continue
        tenth_sign = (int(origin_index) + 9) % 12
        occupants = [name for name, item in positions.items() if int(item["sign_index"]) == tenth_sign]
        if not occupants:
            origin_checks.append({
                "origin": origin_name,
                "tenth_sign": SIGN_NAMES[tenth_sign],
                "status": "not_formed" if complete_chart else "partial",
                "occupants": [],
                "reason": None if complete_chart else "Some planetary positions are unavailable, so exclusivity cannot be confirmed.",
            })
            continue
        kinds = {name: _natural_benefic(name, positions) for name in occupants}
        has_benefic = any(value is True for value in kinds.values())
        has_malefic = any(value is False for value in kinds.values())
        unknown = any(value is None for value in kinds.values())
        origin_status = (
            "formed" if has_benefic and not has_malefic and not unknown and complete_chart
            else "partial" if has_benefic or unknown or (not complete_chart and not has_malefic)
            else "not_formed"
        )
        origin_checks.append({"origin": origin_name, "tenth_sign": SIGN_NAMES[tenth_sign], "status": origin_status, "occupants": occupants, "natural_benefic_classification": kinds})
    formed = [item for item in origin_checks if item["status"] == "formed"]
    partial = [item for item in origin_checks if item["status"] == "partial"]
    status = "formed" if formed else "partial" if partial else "not_formed" if not missing and complete_chart else "unavailable"
    evidence = []
    for item in origin_checks:
        if item.get("origin") == "Ascendant":
            ascendant = _ascendant_evidence(asc_index)
            if ascendant:
                evidence.append(ascendant)
        elif item.get("origin") == "Moon" and positions.get("Moon"):
            moon = positions["Moon"]
            evidence.append({"id": moon["calculation_reference"], "label": f"Moon in {moon['sign']}", "calculation_reference": moon["calculation_reference"]})
        for planet in _ALL_GRAHAS:
            pos = positions.get(planet)
            if not pos:
                continue
            occupying = planet in (item.get("occupants") or [])
            qualifier = f"occupies the 10th sign from {item['origin']}" if occupying else f"checked against the 10th sign from {item['origin']}"
            evidence.append({
                "id": pos["calculation_reference"],
                "label": f"{planet} in {pos['sign']} ({qualifier}: {item['tenth_sign']})",
                "calculation_reference": pos["calculation_reference"],
            })
    evidence = _unique_evidence(evidence)
    if formed:
        note = "The selected exclusive-benefic condition is present from " + " and ".join(item["origin"] for item in formed) + ". This is symbolic reputation context, not a fame prediction."
    elif partial and any(
        any(kind is True for kind in item.get("natural_benefic_classification", {}).values())
        for item in partial
    ):
        note = "A benefic occupies a relevant 10th sign, but a malefic, an unclassified occupant, or incomplete chart data prevents confirmation of the exclusive-benefic condition."
    elif partial:
        note = "Occupant positions or natural-benefic classifications are incomplete; no exclusive-benefic formation is confirmed."
    elif status == "not_formed":
        note = "Neither checked 10th sign meets the selected exclusive-benefic condition. This does not imply poor reputation or career prospects."
    else:
        note = "The 10th-from-Ascendant and/or 10th-from-Moon occupant data is incomplete, so exclusivity cannot be confirmed."
    return _base_record(
        "amala", status, evidence=evidence,
        required=["One or more configured natural benefics in the 10th sign from Ascendant or Moon", "No natural malefic or unclassified occupant in that same sign"],
        checked=[f"10th from {item['origin']} in {item['tenth_sign']}" for item in formed],
        unmet=missing + (["The tenth sign is empty or not exclusively occupied by configured benefics"] if status in {"partial", "not_formed"} else []),
        candidates=origin_checks, note=note,
        extra_limits=["Product convention: Jupiter and Venus are natural benefics; waxing Moon is benefic; Mercury is treated as benefic only when not co-located with a configured natural malefic. Sun, Mars, Saturn, Rahu, and Ketu are treated as natural malefics for this exclusivity check."],
    )


def _neecha_bhanga_record(positions: Dict[str, Dict[str, Any]], asc_index: Optional[int]) -> Dict[str, Any]:
    debilitated = [
        (planet, item) for planet, item in positions.items()
        if planet in _DEBILITATION_SIGNS and item["sign"] == _DEBILITATION_SIGNS[planet]
    ]
    if not debilitated:
        chart_evidence = [
            {"id": item["calculation_reference"], "label": f"{planet} in {item['sign']}", "calculation_reference": item["calculation_reference"]}
            for planet, item in positions.items() if planet in _CLASSICAL
        ]
        if any(planet not in positions for planet in _CLASSICAL):
            return _base_record("neecha_bhanga", "unavailable", evidence=chart_evidence, required=["Complete classical-planet positions", "Configured cancellation condition from Ascendant or Moon"], unmet=["One or more classical planetary positions are unavailable; no debilitation could be ruled out for those planets"])
        return _base_record("neecha_bhanga", "not_formed", evidence=chart_evidence, required=["A classical planet in its debilitation sign", "A selected cancellation condition"], unmet=["No calculated classical planet occupies its debilitation sign"])
    candidates = []
    formed = []
    partial = []
    for planet, position in debilitated:
        debil_sign = _DEBILITATION_SIGNS[planet]
        debil_sign_lord = RULERS[debil_sign]
        # Phaladeepika 7.26 uses the lord of this planet's exaltation sign,
        # not the planet that happens to be exalted in its debilitation sign.
        exaltation_lord = RULERS[_EXALTATION_SIGNS[planet]]
        conditions = []
        for check_name, cancellation_lord in (("debilitation_sign_lord", debil_sign_lord), ("exaltation_sign_lord", exaltation_lord)):
            cancellation_planet = positions.get(cancellation_lord)
            if not cancellation_planet:
                conditions.append({"condition": check_name, "lord": cancellation_lord, "status": "unavailable"})
                continue
            origins = [("Ascendant", asc_index)]
            if positions.get("Moon"):
                origins.append(("Moon", int(positions["Moon"]["sign_index"])))
            kendra_from = [origin for origin, origin_index in origins if origin_index is not None and _house_from(int(cancellation_planet["sign_index"]), int(origin_index)) in _KENDRAS]
            conditions.append({
                "condition": check_name, "lord": cancellation_lord,
                "status": "matched" if kendra_from else "unavailable" if asc_index is None or not positions.get("Moon") else "not_formed",
                "kendra_from": kendra_from,
                "position": cancellation_planet["sign"],
            })
        complete = any(item["status"] == "matched" for item in conditions)
        unknown = any(item["status"] == "unavailable" for item in conditions) or (asc_index is None and positions.get("Moon") is None)
        candidate_status = "matched" if complete else "partial" if unknown else "not_formed"
        evidence = [{"id": position["calculation_reference"], "label": f"{planet} debilitated in {position['sign']}", "calculation_reference": position["calculation_reference"]}]
        ascendant = _ascendant_evidence(asc_index)
        if ascendant:
            evidence.append(ascendant)
        if positions.get("Moon"):
            moon = positions["Moon"]
            evidence.append({"id": moon["calculation_reference"], "label": f"Moon in {moon['sign']}", "calculation_reference": moon["calculation_reference"]})
        for condition in conditions:
            lord_position = positions.get(condition["lord"])
            if lord_position:
                evidence.append({"id": lord_position["calculation_reference"], "label": f"{condition['lord']} in {lord_position['sign']}" + (f", kendra from {' / '.join(condition['kendra_from'])}" if condition.get("kendra_from") else ""), "calculation_reference": lord_position["calculation_reference"]})
            if "Ascendant" in condition.get("kendra_from"):
                ascendant = _ascendant_evidence(asc_index)
                if ascendant:
                    evidence.append(ascendant)
            if "Moon" in condition.get("kendra_from") and positions.get("Moon"):
                moon = positions["Moon"]
                evidence.append({"id": moon["calculation_reference"], "label": f"Moon in {moon['sign']}", "calculation_reference": moon["calculation_reference"]})
        candidate = {"planet": planet, "status": candidate_status, "conditions": conditions, "evidence": evidence}
        candidates.append(candidate)
        (formed if complete else partial if candidate_status == "partial" else []).append(candidate)
    missing_planets = [planet for planet in _CLASSICAL if planet not in positions]
    status = "formed" if formed else "partial" if partial or missing_planets else "not_formed"
    evidence = _unique_evidence(entry for item in candidates for entry in item["evidence"])
    note = (
        "A selected cancellation condition is present for a debilitated planet. This report does not label it a full Neecha-bhanga Raja Yoga or infer its strength or results."
        if formed else
        "A debilitated placement is present, but one or more cancellation checks are unavailable. No cancellation is confirmed."
        if status == "partial" else
        "A debilitated placement is present, but neither selected cancellation condition is met. Other school-specific cancellation rules are not assessed."
    )
    return _base_record(
        "neecha_bhanga", status, evidence=evidence,
        required=["A classical planet in its configured debilitation sign", "Debilitation-sign lord or the lord of that planet's exaltation sign in a kendra from Ascendant or Moon"],
        checked=[f"Cancellation condition for {item['planet']}" for item in formed],
        unmet=(
            [f"No selected cancellation condition confirmed for {item['planet']}" for item in candidates if item not in formed]
            + ([f"Classical planetary positions unavailable: {', '.join(missing_planets)}"] if missing_planets else [])
        ),
        candidates=candidates, note=note,
        extra_limits=["Only the two cancellation checks listed in the versioned rule are assessed. The broader and disputed Neecha-bhanga / Neecha-bhanga Raja Yoga literature is not treated as exhaustive."],
    )


def _parivartana_record(lords: Dict[int, str], positions: Dict[str, Dict[str, Any]], asc_index: Optional[int]) -> Dict[str, Any]:
    complete_positions = all(name in positions for name in _CLASSICAL)
    candidates = []
    seen = set()
    for first in _CLASSICAL:
        for second in _CLASSICAL:
            if first == second or tuple(sorted((first, second))) in seen:
                continue
            seen.add(tuple(sorted((first, second))))
            relation = _relationship(first, second, positions, asc_index)
            if relation.get("kind") != "sign_exchange":
                continue
            houses_first = [house for house, lord in lords.items() if lord == first]
            houses_second = [house for house, lord in lords.items() if lord == second]
            evidence = list(relation.get("evidence") or [])
            evidence.append({"id": f"parivartana:houses:{','.join(map(str, houses_first))}:{','.join(map(str, houses_second))}", "label": f"{first} rules houses {', '.join(map(str, houses_first))}; {second} rules houses {', '.join(map(str, houses_second))}" if houses_first and houses_second else f"House assignments unavailable for {first} and {second}"})
            if houses_first and houses_second:
                ascendant = _ascendant_evidence(asc_index)
                if ascendant:
                    evidence.append(ascendant)
            candidates.append({"status": "matched", "planets": [first, second], "houses_ruled": {first: houses_first, second: houses_second}, "evidence": evidence})
    if candidates:
        status = "formed"
        evidence = [item for candidate in candidates for item in candidate.get("evidence") or []]
        note = "One or more exact sign exchanges are present. The houses ruled by both planets are shown because the interpretation depends on those house topics."
    else:
        evidence = [
            {"id": positions[name]["calculation_reference"], "label": f"{name} in {positions[name]['sign']}", "calculation_reference": positions[name]["calculation_reference"]}
            for name in _CLASSICAL if name in positions
        ]
        if complete_positions:
            status = "not_formed"
            note = "No exact mutual sign exchange among the seven classical lords was found. Other relationship types are not Parivartana Yoga."
        else:
            status = "unavailable"
            note = "One or more classical planetary signs are unavailable, so all possible sign exchanges cannot be checked."
    return _base_record(
        "parivartana", status, evidence=evidence,
        required=["Two distinct classical planets occupy signs ruled by each other"],
        unmet=(
            ["No exact sign exchange found"] if status == "not_formed"
            else ["One or more classical planetary positions are unavailable"] if status == "unavailable"
            else []
        ),
        candidates=candidates, note=note,
        extra_limits=["No Maha, Khala, or Dainya Parivartana subtype is assigned; subtype classification requires an additional house-combination convention."],
    )


def evaluate_career_yogas(
    profile: Dict[str, Any], chart: Dict[str, Any], system: str,
    *, jyotisha_assessments: Optional[Dict[str, Any]] = None,
    career_planet_context: Optional[Sequence[Dict[str, Any]]] = None,
    jaimini_enabled: bool = False,
) -> Dict[str, Any]:
    """Evaluate selected career-relevant D1 Jyotisha combinations from known data."""
    system = str(system or "").casefold()
    if system != "vedic":
        jaimini_status = "not_applicable" if jaimini_enabled else "disabled"
        return {
            "status": "not_applicable", "version": CAREER_YOGA_RULE_VERSION,
            "tradition": "Jyotisha / Vedic sidereal", "chart": "D1 Rashi",
            "house_basis": CAREER_YOGA_LIBRARY["house_basis"],
            "records": [], "summary": {"formed": 0, "partial": 0, "not_formed": 0, "unavailable": 0},
            "optional_methods": {
                "jaimini": {
                    "status": jaimini_status,
                    **rule_execution_evidence(
                        rule_id="jaimini.amatyakaraka_a10",
                        status="not_applicable" if jaimini_enabled else "unavailable",
                        tradition="Jaimini astrology",
                        rule_version="jaimini-career-method-not-implemented-0.0.0",
                        source_reference_ids=["product_jaimini_method_unimplemented"],
                        fact_ids=[],
                        disqualifying_conditions=["Jaimini methods are not applied to Western tropical charts."],
                        enabled=False,
                    ),
                    "reason": "Jaimini methods are not applied to Western tropical charts.",
                }
            },
            "limitations": ["Classical Jyotisha yoga rules are not applied to Western tropical reports."],
            "used_for_alignment_score": False,
        }
    positions = _collect_positions(profile, chart)
    house_data_available = bool(profile.get("house_data_available"))
    asc_sign = profile.get("ascendant_sign")
    asc_index = None
    if house_data_available and asc_sign in SIGN_NAMES:
        asc_index = SIGN_NAMES.index(asc_sign)
    elif house_data_available:
        angles = chart.get("angles") or {}
        asc_longitude = _number(angles.get("ascendant"))
        if asc_longitude is not None:
            asc_index = int((asc_longitude % 360.0) // 30.0)
    lords = _house_lords(asc_index)
    if asc_index is not None:
        for item in positions.values():
            item["rashi_house"] = _house_from(int(item["sign_index"]), asc_index)
    jyotisha_assessments = jyotisha_assessments or {}
    planet_context = list(career_planet_context or [])

    if asc_index is None:
        relationship_unavailable = lambda rule_id: _base_record(rule_id, "unavailable", required=["Reliable sidereal Ascendant", "Calculated house-lord positions"], unmet=["Birth-time-dependent house lordship is unavailable"])
        dharma = relationship_unavailable("dharma_karmadhipati")
        tenth_eleventh = relationship_unavailable("tenth_eleventh_lord")
        lagna_tenth = relationship_unavailable("lagna_tenth_lord")
        dhana = _base_record("dhana_2_11", "unavailable", required=["Reliable sidereal Ascendant", "Calculated 2nd and 11th lords"], unmet=["Birth-time-dependent house lordship is unavailable"])
        tenth_lord_own_sign = _base_record("tenth_lord_own_sign", "unavailable", required=["Reliable sidereal Ascendant", "Calculated D1 10th-house ruler position"], unmet=["Birth-time-dependent 10th-house rulership is unavailable"])
        eleventh_lord_in_tenth = _base_record("eleventh_lord_in_tenth", "unavailable", required=["Reliable sidereal Ascendant", "Calculated 10th- and 11th-house rulers"], unmet=["Birth-time-dependent house rulership is unavailable"])
    else:
        tenth_lord_own_sign = _tenth_lord_own_sign_record(lords, positions, asc_index)
        eleventh_lord_in_tenth = _eleventh_lord_in_tenth_record(lords, positions, asc_index)
        dharma = _relationship_record("dharma_karmadhipati", [(9, 10)], lords, positions, asc_index)
        tenth_eleventh = _simple_sign_lord_record("tenth_eleventh_lord", 10, 11, lords, positions, asc_index)
        lagna_tenth = _simple_sign_lord_record("lagna_tenth_lord", 1, 10, lords, positions, asc_index)
        dhana = _simple_sign_lord_record("dhana_2_11", 2, 11, lords, positions, asc_index, dhana=True)
    raja = _raja_record(lords, positions, asc_index)
    pancha = _pancha_record(positions, asc_index)
    gajakesari = _gajakesari_record(positions, asc_index, jyotisha_assessments, planet_context)
    amala = _amala_record(positions, asc_index)
    neecha = _neecha_bhanga_record(positions, asc_index)
    parivartana = _parivartana_record(lords, positions, asc_index)
    records = [tenth_lord_own_sign, eleventh_lord_in_tenth, dharma, raja, dhana, pancha, gajakesari, amala, neecha, parivartana, tenth_eleventh, lagna_tenth]
    counts = {status: sum(1 for item in records if item.get("status") == status) for status in ("formed", "partial", "not_formed", "unavailable")}
    present_records = [item for item in records if item.get("status") == "formed"]
    partial_records = [item for item in records if item.get("status") == "partial"]
    if present_records:
        summary_text = "Selected classical combinations met their full configured conditions: " + ", ".join(item["title"] for item in present_records[:4]) + ("." if len(present_records) <= 4 else ", and other listed combinations.")
    elif partial_records:
        summary_text = "Some relevant factors are present, but no listed combination has yet met every configured formation condition."
    elif any(item.get("status") == "unavailable" for item in records):
        summary_text = "No listed combination was confirmed, and some checks could not be completed from the available chart data. See each result for what is unavailable."
    elif asc_index is None:
        summary_text = "Several combinations need a reliable Ascendant; Moon-based combinations are assessed separately where possible."
    else:
        summary_text = "No listed combination met its full configured formation rule in the calculated chart."
    section_rule_ids = {
        "executive": [item["rule_id"] for item in records if item.get("status") in {"formed", "partial"}],
        "identity": [
            "dharma_karmadhipati", "raja_kendra_trikona", "lagna_tenth_lord",
            "tenth_lord_own_sign", "pancha_mahapurusha", "gajakesari", "amala",
        ],
        "career_astrology": [item["rule_id"] for item in records],
        "career_capital": ["dhana_2_11", "tenth_eleventh_lord", "eleventh_lord_in_tenth"],
        "methodology": [item["rule_id"] for item in records],
    }
    return {
        "status": "calculated" if len(positions) >= 5 else "partial_chart_data",
        "version": CAREER_YOGA_RULE_VERSION,
        "tradition": "Jyotisha / Vedic sidereal",
        "chart": "D1 Rashi",
        "house_basis": CAREER_YOGA_LIBRARY["house_basis"],
        "ascendant_sign": SIGN_NAMES[asc_index] if asc_index is not None else None,
        "records": records,
        "optional_methods": {
            "jaimini": {
                "status": "unsupported" if jaimini_enabled else "disabled",
                **rule_execution_evidence(
                    rule_id="jaimini.amatyakaraka_a10",
                    status="unavailable" if jaimini_enabled else "not_formed",
                    tradition="Jaimini astrology",
                    rule_version="jaimini-career-method-not-implemented-0.0.0",
                    source_reference_ids=["product_jaimini_method_unimplemented"],
                    fact_ids=[],
                    disqualifying_conditions=(
                        ["Amatyakaraka and Arudha Dasamsa calculations are not implemented; no result is inferred."]
                        if jaimini_enabled else []
                    ),
                    enabled=jaimini_enabled,
                ),
                "reason": (
                    "The requested Jaimini layer is not implemented; no degrees, karakas, A10, or interpretation are inferred."
                    if jaimini_enabled else
                    "The optional Jaimini layer is disabled; no Jaimini fields are read or emitted."
                ),
            }
        },
        "section_rule_ids": section_rule_ids,
        "summary": {**counts, "text": summary_text},
        "reference_library": CAREER_YOGA_LIBRARY,
        "limitations": [
            "Yoga formation uses D1 Rashi signs and whole-sign houses counted from the calculated sidereal Ascendant. The configured D1 quadrant-house system is not substituted.",
            "D9 and D10 are separate chart contexts; no D1 yoga is automatically confirmed, strengthened, or cancelled by a divisional placement.",
            "Planetary strength, functional beneficence, complete yoga phala, and yoga timing are not inferred from formation alone. Selected planet-condition measures appear separately.",
            "A yoga that is not formed, partial, or unavailable is not a negative prediction and does not disqualify a career.",
            "The listed rules are a selected, versioned subset of Jyotisha combinations; they are not an exhaustive assessment of every yoga or textual lineage.",
        ],
        "used_for_alignment_score": False,
    }

