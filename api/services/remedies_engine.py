"""Chart-grounded, non-prescriptive symbolic practices for natal reports."""

from __future__ import annotations

from typing import Any, Dict, List

from . import ephem
from .aspects import find_aspects
from .chart_settings import normalize_chart_settings
from .constants import SIGN_NAMES, sign_name_from_lon
from .dignities import RULERS, dignity_for
from .ephem import normalize_ayanamsha
from .houses import house_of, houses as houses_svc


# Used only for Vedic reports. Western reports use a separately named
# Renaissance planetary correspondence source below.
JYOTISH_GEMSTONES = {
    "Sun": "Ruby",
    "Moon": "Pearl",
    "Mars": "Red Coral",
    "Mercury": "Emerald",
    "Jupiter": "Yellow Sapphire",
    "Venus": "Diamond",
    "Saturn": "Blue Sapphire",
    "Rahu": "Hessonite",
    "Ketu": "Cat's Eye",
}
# Retain the previous public constant name for any external imports.
GEMSTONES = JYOTISH_GEMSTONES

# Selected historical Western planetary stone associations. These are optional
# symbolic correspondences, not a universal Western standard.
WESTERN_RENAISSANCE_GEMSTONES = {
    "Sun": "Chrysolite",
    "Moon": "Pearl",
    "Mars": "Diamond",
    "Mercury": "Agate",
    "Jupiter": "Sapphire",
    "Venus": "Emerald",
    "Saturn": "Onyx",
}
WESTERN_GEMSTONE_RATIONALES = {
    "Sun": "A historical Western correspondence associates chrysolite with the Sun.",
    "Moon": "A historical Western correspondence associates pearl with the Moon.",
    "Mars": "A historical Western correspondence associates diamond with Mars.",
    "Mercury": "A historical Western correspondence associates agate with Mercury.",
    "Jupiter": "A historical Western correspondence associates sapphire with Jupiter.",
    "Venus": "A historical Western correspondence associates emerald with Venus.",
    "Saturn": "A historical Western correspondence associates onyx with Saturn.",
}

VEDIC_EXALTATION = {
    "Sun": "Aries", "Moon": "Taurus", "Mars": "Capricorn", "Mercury": "Virgo",
    "Jupiter": "Cancer", "Venus": "Pisces", "Saturn": "Libra",
}
VEDIC_DEBILITATION = {
    planet: SIGN_NAMES[(SIGN_NAMES.index(sign) + 6) % 12]
    for planet, sign in VEDIC_EXALTATION.items()
}

WESTERN_PLANET_THEMES = {
    "Sun": "agency and purpose", "Moon": "emotional needs and daily responses",
    "Mercury": "learning, communication and decisions", "Venus": "values, cooperation and relationships",
    "Mars": "initiative, effort and boundaries", "Jupiter": "growth, judgment and perspective",
    "Saturn": "responsibility, limits and sustained effort",
}
HOUSE_THEMES = {
    1: "self-direction", 2: "resources", 3: "communication and learning", 4: "home and foundations",
    5: "creativity", 6: "daily work and routines", 7: "partnerships", 8: "shared resources and change",
    9: "study and wider horizons", 10: "career and public contribution", 11: "networks and shared aims",
    12: "rest, reflection and work behind the scenes",
}

# A deliberately conservative Jyotish functional-lordship screen. Classical
# schools differ; this tool only lists a gemstone when the chart has a known
# Lagna, the planet is debilitated, and its ownership has no listed difficult
# or maraka houses under this explicit rule.
VEDIC_SUPPORTIVE_HOUSES = {1, 5, 9}
VEDIC_DIFFICULT_HOUSES = {2, 3, 6, 7, 8, 11, 12}


def _vedic_condition(planet: str, sign: str) -> str:
    if VEDIC_EXALTATION.get(planet) == sign:
        return "exalted"
    if VEDIC_DEBILITATION.get(planet) == sign:
        return "debilitated"
    if RULERS.get(sign) == planet:
        return "in own sign"
    return "ordinary sign placement"


def _ordinal(value: int) -> str:
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def _ordinal_list(values: list[int]) -> str:
    labels = [_ordinal(value) for value in sorted(values)]
    if len(labels) <= 1:
        return labels[0] if labels else ""
    return ", ".join(labels[:-1]) + " and " + labels[-1]


def _functional_lordship(houses: list[int] | None) -> tuple[str, bool]:
    """Return the disclosed rule outcome and whether it passes the gem screen."""
    if not houses:
        return "unassessed because reliable Lagna-based house ownership is unavailable", False
    owned = set(houses)
    helpful = owned & VEDIC_SUPPORTIVE_HOUSES
    difficult = owned & VEDIC_DIFFICULT_HOUSES
    if helpful and not difficult:
        return "supportive under a conservative Lagna-based approach", True
    if difficult:
        return "mixed under this conservative approach because one or more ruled houses are treated as challenging", False
    return "not clearly supportive because it has no 1st, 5th, or 9th house rulership under this approach", False


def _western_sect(
    jd: float,
    chart: dict[str, Any],
    sun_lon: float,
) -> str | None:
    """Return day/night sect from the Sun's position relative to the horizon.

    Sect is determined from the actual horizon, independent of whether the
    requested display houses are Whole Sign or quadrant houses. If the birth
    time is explicitly unknown or the horizon calculation is unavailable, we
    leave it unassessed rather than infer it from Whole Sign house placement.
    """
    if chart.get("time_known", True) is False:
        return None
    if str(chart.get("birth_time_precision") or "").casefold() == "unknown":
        return None
    place = chart.get("place") or {}
    try:
        horizon_chart = houses_svc(
            jd,
            float(place["lat"]),
            float(place["lon"]),
            "placidus",
            sidereal=False,
        )
        sun_house = house_of(float(sun_lon), horizon_chart["cusps"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return "day" if 7 <= sun_house <= 12 else "night"


def _reflection(planet: str, house: int | None, system: str) -> str:
    theme = WESTERN_PLANET_THEMES.get(planet, "its planetary themes")
    area = f" in {HOUSE_THEMES[house]}" if house in HOUSE_THEMES else ""
    if system == "vedic":
        return f"Optional reflection: consider how {theme}{area} are expressed in ordinary choices. No result is promised."
    return f"Optional reflection: review how {theme}{area} show up in your choices. This is symbolic, not causal advice."


def compute_remedies(chart_input: Dict[str, Any], allow_gemstones: bool = True) -> List[Dict[str, Any]]:
    """Build optional symbolic practices without treating stones as remedies.

    Western selection is based on calculated essential dignity (fall/detriment),
    then explains placements, rulerships, retrograde motion and close aspects.
    Its stone references use selected historical Renaissance correspondences.

    Vedic selection uses sidereal debilitation and a conservative, disclosed
    Lagna-based functional-lordship screen before showing a stone reference.
    """
    chart = normalize_chart_settings(chart_input)
    system = chart["system"]
    sidereal = system == "vedic"
    options = chart.get("options") or {}
    ayanamsha = normalize_ayanamsha(options.get("ayanamsha")) if sidereal else None
    jd = ephem.to_jd_utc(chart["date"], chart["time"], chart["place"]["tz"])
    positions = ephem.positions_ecliptic(jd, sidereal=sidereal, ayanamsha=ayanamsha)
    planets = ["Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"]

    time_known = (
        chart.get("time_known", True) is not False
        and str(chart.get("birth_time_precision") or "").casefold() != "unknown"
    )
    planet_houses: dict[str, int] = {}
    house_lords: dict[str, list[int]] = {}
    asc_sign: str | None = None
    if time_known:
        try:
            house_chart = houses_svc(
                jd,
                float(chart["place"]["lat"]),
                float(chart["place"]["lon"]),
                chart["house_system"],
                sidereal=sidereal,
                ayanamsha=ayanamsha or "lahiri",
            )
            asc_sign = sign_name_from_lon(float(house_chart["asc"]))
            if system == "vedic":
                asc_index = SIGN_NAMES.index(asc_sign)
                for number in range(1, 13):
                    sign = SIGN_NAMES[(asc_index + number - 1) % 12]
                    lord = RULERS.get(sign)
                    if lord:
                        house_lords.setdefault(lord, []).append(number)
            else:
                for number, cusp in enumerate(house_chart["cusps"], start=1):
                    sign = sign_name_from_lon(float(cusp))
                    lord = RULERS.get(sign)
                    if lord:
                        house_lords.setdefault(lord, []).append(number)
            for planet, position in positions.items():
                if system == "vedic":
                    # Jyotish functional ownership is sign-based from Lagna.
                    asc_index = SIGN_NAMES.index(asc_sign)
                    sign_index = int(float(position["lon"]) // 30) % 12
                    planet_houses[planet] = (sign_index - asc_index) % 12 + 1
                else:
                    planet_houses[planet] = house_of(float(position["lon"]), house_chart["cusps"])
        except (KeyError, TypeError, ValueError, OverflowError):
            # Do not fail report creation or invent house ownership if the
            # supplied time/location cannot produce valid house data.
            planet_houses.clear()
            house_lords.clear()
            asc_sign = None

    aspects = find_aspects(positions) if positions else []
    western_sect = (
        _western_sect(jd, chart, float(positions["Sun"]["lon"]))
        if system == "western" and positions.get("Sun")
        else None
    )
    out: list[dict[str, Any]] = []
    for planet in planets:
        position = positions.get(planet)
        if not position:
            continue
        sign = sign_name_from_lon(float(position["lon"]))
        if system == "vedic":
            condition = _vedic_condition(planet, sign)
            # Only debilitated grahas are considered for this conservative
            # optional-practice pathway; no stone is inferred from a lookup alone.
            if condition != "debilitated":
                continue
            owned_houses = house_lords.get(planet, []) if asc_sign else []
            functional_status, functionally_supportive = _functional_lordship(owned_houses)
            eligible_for_gem = bool(allow_gemstones and functionally_supportive)
            gemstone = JYOTISH_GEMSTONES.get(planet) if eligible_for_gem else None
            selection_basis = [f"{planet} is debilitated in sidereal {sign} in the D1 chart."]
            if owned_houses:
                owned_text = _ordinal_list(owned_houses)
                noun = "house" if len(owned_houses) == 1 else "houses"
                selection_basis.append(f"From {asc_sign} Lagna, it rules the {owned_text} {noun}.")
            else:
                selection_basis.append("Reliable Lagna-based house ownership is unavailable, so no gemstone is selected.")
            selection_basis.append(f"Functional-lordship assessment: {functional_status}.")
            recommendation = _reflection(planet, planet_houses.get(planet), system)
            tradition = "Jyotish planetary gemstone correspondence" if gemstone else None
            stone_reason = (
                f"One commonly used Jyotish graha-gemstone mapping pairs {gemstone} with {planet}."
                if gemstone else None
            )
            cautions = [
                "This is an optional cultural-symbolic reference, not a scientifically established treatment or outcome guarantee.",
                "No gemstone purchase is necessary; consult a qualified Jyotish practitioner for a tradition-specific assessment.",
            ]
        else:
            condition = dignity_for(planet, sign)
            if condition not in {"fall", "detriment"}:
                continue
            gemstone = WESTERN_RENAISSANCE_GEMSTONES.get(planet) if allow_gemstones else None
            selection_basis = [
                f"{planet} is in {condition} in tropical {sign} under Western essential dignity."
            ]
            if western_sect:
                selection_basis.append(
                    "The Sun is below the horizon at the supplied birth time (night chart)."
                    if western_sect == "night" else
                    "The Sun is above the horizon at the supplied birth time (day chart)."
                )
            else:
                selection_basis.append("Chart sect is not assessed because a reliable birth-time horizon is unavailable.")
            if planet in planet_houses:
                selection_basis.append(f"It is placed in the { _ordinal(planet_houses[planet])} house.")
            ruled_houses = house_lords.get(planet, [])
            if ruled_houses:
                selection_basis.append(
                    "It rules houses " + ", ".join(_ordinal(number) for number in ruled_houses) + "."
                )
            if position.get("retro"):
                selection_basis.append("It is retrograde in the calculated chart.")
            close_aspects = [
                aspect for aspect in aspects
                if planet in {aspect.get("p1"), aspect.get("p2")} and float(aspect.get("orb", 99)) <= 2.0
            ][:2]
            for aspect in close_aspects:
                other = aspect["p2"] if aspect["p1"] == planet else aspect["p1"]
                selection_basis.append(
                    f"It forms a close {aspect['type']} with {other} (orb {float(aspect['orb']):.2f} degrees)."
                )
            recommendation = _reflection(planet, planet_houses.get(planet), system)
            tradition = "Historical Western planetary correspondence" if gemstone else None
            stone_reason = WESTERN_GEMSTONE_RATIONALES.get(planet) if gemstone else None
            cautions = [
                "The chart-based reason explains why this planet is noted; it does not establish that a gemstone changes planetary influences.",
                "The stone is an optional historical symbol, not a required purchase or a proven way to change traits or outcomes.",
            ]

        out.append({
            "planet": planet,
            "issue": f"{planet} {condition} in {sign}",
            "recommendation": recommendation,
            "gemstone": gemstone,
            "selection_basis": selection_basis,
            "functional_beneficence": functional_status if system == "vedic" else None,
            "gemstone_tradition": tradition,
            "gemstone_rationale": stone_reason,
            "cautions": cautions,
        })

    if not out:
        if system == "vedic":
            basis = (
                "No debilitated classical planet met the selected condition and Lagna-based functional-lordship criteria."
                if asc_sign else
                "No gemstone is listed because a reliable Lagna-based functional-lordship assessment is unavailable."
            )
            issue = "No gemstone met the selected Vedic chart criteria"
            recommendation = "No gemstone is recommended by this report."
        else:
            basis = "No classical planet is in fall or detriment under the selected Western essential-dignity rules."
            issue = "No planet met the Western selection rule"
            recommendation = "No targeted planetary symbol or gemstone reference is suggested."
        out.append({
            "planet": "Overall", "issue": issue, "recommendation": recommendation,
            "gemstone": None, "selection_basis": [basis],
            "functional_beneficence": None, "gemstone_tradition": None,
            "gemstone_rationale": None,
            "cautions": ["No purchase or remedy is needed to use this report."],
        })
    return out
