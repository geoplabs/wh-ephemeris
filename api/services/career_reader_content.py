"""Customer-facing career fields, dated astrology phases and closing synthesis.

All selections reuse the chart-only matcher and calculated timing evidence.
There are no new success scores, hidden monthly verdicts or assumed events.
The Vedic planning section summarizes the selected horizon and dated forecast.
"""

from __future__ import annotations

from datetime import date, timedelta
import logging
import re
from typing import Any, Dict, List

from .aspects import DEFAULT_ORB, MAJOR
from .career_house_system import midheaven_house_relationship, normalize_house_system

from .career_signatures import (
    CAREER_EXPRESSION_GUIDANCE,
    CAREER_SIGNATURE_LIBRARY,
    _assess,
    _chart_archetype_ranking,
)
from .career_text_quality import collapse_adjacent_duplicate_phrases


# This version is part of the API report fingerprint. Increment it when reader
# content changes so an identical request cannot keep serving a stale section.
CAREER_READER_VERSION = "career-reader-1.3.39"
logger = logging.getLogger(__name__)
_ROLES = {
    "Sun": "authority, visibility and responsibility for decisions",
    "Moon": "responding to people and changing needs",
    "Mars": "initiative, technical action and handling competition",
    "Mercury": "analysis, communication and commercial judgment",
    "Jupiter": "learning, guidance and wider judgment",
    "Venus": "quality, cooperation, design and agreements",
    "Saturn": "structure, patience and long-term responsibility",
    "Rahu": "unfamiliar methods, ambition and experimentation",
    "Ketu": "specialist depth, independence and reassessing priorities",
}
_ASPECT_FUNCTIONS = {
    "Sun": "ownership and visible responsibility", "Moon": "responsiveness to changing needs",
    "Mars": "initiative and decisive action", "Mercury": "analysis and communication",
    "Jupiter": "learning and wider judgment", "Venus": "cooperation and agreements",
    "Saturn": "structure and sustained responsibility", "Uranus": "experimentation and change",
    "Neptune": "imagination and ambiguity", "Pluto": "depth and major change",
    "Chiron": "learning through difficulty", "TrueNode": "developmental direction",
    "MeanNode": "developmental direction", "Rahu": "experimentation and ambition",
    "Ketu": "specialist focus and reassessment",
}
_FIELD_MEANINGS = {
    "corporate_management_leadership": "bringing people, decisions and responsibilities together within an organisation",
    "law_government_public": "working with rules, institutions, policy or public responsibility",
    "finance_commerce": "handling resources, business information, transactions or commercial decisions",
    "education_academia": "explaining ideas, teaching, mentoring or organising learning",
    "performing_arts_entertainment": "performance, presentation and connecting with an audience",
    "creative_arts_media": "writing, design, visual communication or producing creative work",
    "business_entrepreneurship": "independent enterprise, clients, agreements and commercial responsibility",
    "technology_engineering": "technical systems, analysis and building practical solutions",
    "science_research": "investigation, careful testing and developing specialist knowledge",
    "medicine_healthcare": "care, diagnosis, service and responsibility within health settings",
    "sports_athletics": "competition, disciplined practice and performance",
    "public_leadership_communication": "representation, public communication and working around shared concerns",
    "skilled_professions_independent_practice": "applied expertise, client work and independent specialist service",
    "organizational_employment": "sustained work within an established organisation",
}
_HOUSE_MEANINGS = {
    1: "personal initiative", 2: "income, resources and speech", 3: "communication and self-directed effort",
    4: "foundations and institutional support", 5: "ideas, judgment and creative work",
    6: "employment, service and daily demands", 7: "clients and partnerships",
    8: "research, shared obligations and change", 9: "advanced knowledge and guidance",
    10: "professional responsibility and reputation", 11: "professional networks and gains",
    12: "work behind the scenes and distant connections",
}
_SIGN_WORK_THEMES = {
    "Aries": "initiative and direct action", "Taurus": "stability and tangible results",
    "Gemini": "communication and exchange of ideas", "Cancer": "care and continuity",
    "Leo": "visibility and ownership", "Virgo": "analysis and improvement",
    "Libra": "cooperation and agreements", "Scorpio": "research and depth",
    "Sagittarius": "learning and wider reach", "Capricorn": "structure and responsibility",
    "Aquarius": "systems and collective goals", "Pisces": "imagination and service",
}


def _unique(values):
    return list(dict.fromkeys(v for v in values if v))


def _date(value: str) -> str:
    return date.fromisoformat(value[:10]).strftime("%d %b %Y")


def _method_status(method: Dict[str, Any], label: str) -> str:
    if not method:
        return "no calculation result saved"
    status = str(method.get("status") or "unavailable")
    if status == "unavailable":
        reason = str(method.get("unavailable_reason") or "required chart data was unavailable.")
        return "unavailable — " + reason
    if status == "calculated_no_contacts":
        return "calculated; no contact met the configured orb"
    if status == "calculated_no_return_in_window":
        return "calculated; no annual return date fell in this horizon"
    if label == "Annual profections":
        return "calculated as birthday-year background context"
    return "calculated for this report horizon"


def _western_methodology_subsections(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Expose the configured calculation rules and saved timing-method status."""
    calculation = report.get("calculation") or {}
    house_system = str(calculation.get("house_system") or report.get("house_system_display") or "not recorded")
    house_relationship = midheaven_house_relationship(house_system)
    house_system = house_system.replace("_", " ").replace("-", " ").title()
    house_system = re.sub(r"\s+houses?$", "", house_system, flags=re.IGNORECASE)
    zodiac = str(calculation.get("zodiac") or "tropical").title()
    birth_details = report.get("birth_details") or {}
    time_known = bool(birth_details.get("time_known", True))
    house_data_available = bool(report.get("house_data_available"))
    if time_known and house_data_available:
        chart_basis = f"The natal chart uses the {zodiac} zodiac and {house_system} house cusps calculated from the supplied birth date, time, timezone and birthplace."
    else:
        chart_basis = f"Planetary positions use the {zodiac} zodiac and supplied birth data. The configured house system is {house_system}, but house-based conclusions and angles are withheld because reliable birth-time house data is unavailable."
    event_forecast = report.get("event_forecast") or {}
    complementary = event_forecast.get("complementary_timing") or {}
    methods = complementary.get("methods") or {}

    orb_groups: Dict[float, List[str]] = {}
    default_orb = float(DEFAULT_ORB["default"])
    for endpoint, raw_limit in DEFAULT_ORB.items():
        if endpoint == "default":
            continue
        limit = float(raw_limit)
        if limit != default_orb:
            orb_groups.setdefault(limit, []).append(str(endpoint))
    orb_limits = []
    for limit, names in sorted(orb_groups.items()):
        ordered_names = sorted(names, key=lambda name: {"Sun": 0, "Moon": 1}.get(name, 2))
        orb_limits.append(f"{' or '.join(ordered_names)} endpoint: {limit:.1f}°")
    orb_detail = "; ".join(orb_limits)
    orb_detail = (orb_detail + "; " if orb_detail else "") + f"all other endpoints: {default_orb:.1f}°"

    return [
        {
            "title": "Chart conventions and calculation provenance",
            "paragraphs": [
                chart_basis + " Traditional sign rulers govern houses; outer planets are supplementary. " + house_relationship,
                "Chart positions and natal contacts are calculated from the supplied birth details and selected chart settings. Forecast dates use the timing techniques described below, with their availability stated for this report.",
            ],
        },
        {
            "title": "Natal aspects, orb limits and applying/separating phase",
            "paragraphs": [
                "Natal charts check " + ", ".join(name.title() for name in MAJOR) + ". Orb is the gap from exactness: " + orb_detail + ". Each pair uses its wider endpoint limit, regardless of aspect type.",
                "At birth, relative planetary speeds show whether a planet-to-planet orb is narrowing (applying) or widening (separating). Exact contacts, contacts with no relative motion and angle contacts are unclassified. This describes natal motion, not future timing or career outcomes.",
            ],
        },
        {
            "title": "Supplementary timing techniques and limits",
            "paragraphs": [
                "Secondary progressions use one mean solar day after birth for each tropical year (365.2422 days). Positions are sampled at 12:00 UTC on each forecast date. When angles can be calculated, houses are recalculated for the progressed Julian day using the natal birthplace coordinates and selected house system; no later residence is assumed. Weekly candidates are refined daily at a 1.0° maximum orb.",
                "Solar arcs apply the progressed Sun's longitude change to natal planets and available angles, then check directed contacts with career factors. Candidates are sampled weekly and refined daily at a 1.0° maximum orb.",
                "Solar returns calculate the exact annual return of the natal Sun; return-chart houses use the supplied birthplace and selected house system. Annual profections advance one whole-sign house each birthday and provide background, not transit dates.",
                "Progression, solar-arc and return-to-natal contacts use conjunction, sextile, square, trine and opposition at 1.0°; they exclude quincunx.",
                "Saved status — " + "; ".join(
                    f"{label}: {_method_status(methods.get(key) or {}, label)}"
                    for key, label in (("secondary_progressions", "Progressions"), ("solar_arcs", "Solar arcs"),
                                       ("solar_returns", "Solar returns"), ("annual_profections", "Annual profections"))
                ) + ".",
                "These are symbolic techniques, not scientifically validated career forecasts. They do not change transit-based assessments, establish event probabilities or predict offers, promotions, pay increases or other outcomes; weigh them against real-world evidence.",
            ],
        },
    ]


def _optional_practices_subsection(report: Dict[str, Any]) -> Dict[str, Any]:
    remedies = [item for item in report.get("remedies") or [] if isinstance(item, dict)]
    paragraphs = [
        "Optional symbolic practices are separate from chart calculations. They are not required for career outcomes and should not replace practical steps, qualified advice or personal judgment."
    ]
    for item in remedies:
        planet = str(item.get("planet") or "Optional practice")
        issue = str(item.get("issue") or "").strip()
        recommendation = str(item.get("recommendation") or "").strip()
        reflection = str(item.get("reflection") or "").strip()
        line = planet + (" — " + issue if issue else "")
        if recommendation:
            line += ": " + recommendation
        if reflection:
            line += " " + reflection
        paragraphs.append(line)
    if not remedies:
        monthly = report.get("monthly_forecast") or {}
        requested = monthly.get("remedies_enabled")
        if requested is False or "not requested" in str(report.get("remedy_note") or "").casefold():
            paragraphs.append("Optional practices were not requested for this report.")
        else:
            paragraphs.append("No optional symbolic practice was selected for this report.")
    return {"title": "Optional practices", "paragraphs": paragraphs}


def _vedic_methodology_subsections(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Explain the Vedic chart settings and timing rules used in this report."""
    calculation = report.get("calculation") or {}
    chart_method = report.get("chart_method") or {}
    header = report.get("header") or {}
    monthly = report.get("monthly_forecast") or {}
    event_forecast = report.get("event_forecast") or {}
    birth = report.get("birth_details") or {}
    sensitivity = report.get("birth_time_sensitivity") or (
        (report.get("divisional_charts") or {}).get("birth_time_sensitivity") or {}
    )

    def display_setting(value: Any, fallback: str = "not recorded") -> str:
        text = str(value or fallback).replace("_", " ").replace("-", " ").strip()
        return re.sub(r"\s+", " ", text).title()

    zodiac = display_setting(
        calculation.get("zodiac") or chart_method.get("zodiac") or header.get("zodiac"),
        "sidereal",
    )
    if zodiac.casefold() == "sidereal":
        zodiac = "sidereal"
    ayanamsha = display_setting(
        calculation.get("ayanamsha_used") or chart_method.get("ayanamsha_used") or header.get("ayanamsha")
    )
    house_system = display_setting(
        calculation.get("house_system") or chart_method.get("house_system") or header.get("house_system")
    )
    if house_system.casefold() not in {"not recorded", "unavailable"} and not house_system.casefold().endswith("houses"):
        house_system += " houses"

    chart_data = report.get("divisional_charts") or {}
    divisional_status = str(chart_data.get("status") or "unavailable").replace("_", " ")
    if divisional_status == "calculated":
        divisional_text = (
            "D1 is the primary career chart. D9 (Navamsa) and D10 (Dashamsa) are secondary checks that can reinforce, qualify or leave a D1 theme unchanged; they do not replace the birth chart. "
            "They are derived from the same sidereal birth positions, and each varga's houses are counted by whole signs from that varga's Ascendant when available."
        )
    else:
        divisional_text = (
            "D1 is the primary career chart. D9 (Navamsa) and D10 (Dashamsa) are secondary checks only when their placements can be calculated reliably; unavailable or boundary-sensitive placements are not treated as firm evidence."
        )

    dasha_status = str(monthly.get("dasha_status") or "unavailable")
    event_uses_dasha = bool(event_forecast.get("include_dasha"))
    if dasha_status == "calculated":
        if event_uses_dasha:
            dasha_availability = (
                "Vimshottari periods were calculated and are included where the event assessment combines career-linked Maha, Antar and Pratyantar periods with transit activations."
            )
        else:
            dasha_availability = (
                "Vimshottari periods were calculated for period context, but the dated event assessments do not combine them with transits in this report."
            )
    elif dasha_status == "not_requested":
        dasha_availability = (
            "Dasha timing was not requested. Dated assessments therefore use available transit evidence without a Dasha cross-check."
        )
    else:
        reason = {
            "unavailable_birth_time_unknown": "the birth time was marked unknown",
            "unavailable_birth_time_sensitive": "the relevant birth-time-sensitive chart data was not dependable",
            "unavailable_house_data": "required house data was unavailable",
            "unavailable_no_periods": "no usable period sequence was available",
        }.get(dasha_status, "the required timing data was unavailable")
        dasha_availability = "Dasha timing was not available because " + reason + "."

    transit_method = monthly.get("transit_method") or {}
    transit_aspects = transit_method.get("aspects") or {}
    def ordinal(value: str) -> str:
        number = int(value)
        suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return str(number) + suffix

    jupiter_aspects = [ordinal(str(key)) for key in transit_aspects.get("Jupiter", {}) if str(key).isdigit() and str(key) != "1"]
    saturn_aspects = [ordinal(str(key)) for key in transit_aspects.get("Saturn", {}) if str(key).isdigit() and str(key) != "1"]

    if jupiter_aspects or saturn_aspects:
        aspect_details = []
        if jupiter_aspects:
            aspect_details.append("Jupiter's " + ", ".join(jupiter_aspects) + " sign aspects")
        if saturn_aspects:
            aspect_details.append("Saturn's " + ", ".join(saturn_aspects) + " sign aspects")
        aspect_text = "The transit layer checks the same sign and " + " and ".join(aspect_details) + "."
    else:
        aspect_text = (
            "The transit layer checks Jupiter and Saturn sign-based contacts to the selected D1 career factors."
        )

    label_basis = monthly.get("label_basis") or {}
    supportive_houses = label_basis.get("supportive_houses") or {}
    supportive_text = "; ".join(
        f"{planet}: houses {', '.join(str(value) for value in houses)}"
        for planet, houses in supportive_houses.items() if houses
    )
    sample_step = transit_method.get("sampling_step_days") or (event_forecast.get("method") or {}).get("sampling_step_days")
    if sample_step == 1:
        sample_text = " Transit boundaries are sampled daily, so dates have day-level resolution."
    elif sample_step:
        sample_text = f" Transit boundaries are sampled every {sample_step} days, so dates are estimates at that resolution."
    else:
        sample_text = " Transit dates are estimates within the saved calculation's sampling resolution."
    monthly_scope = (
        "Monthly labels use a limited Jupiter/Saturn transit check counted from the natal Moon. "
        + aspect_text
        + (" The selected supportive houses are " + supportive_text + "." if supportive_text else "")
        + " This is not a full Gochara assessment: Vedha, Ashtakavarga and transit dignity or strength modifiers are not included. Dasha periods, natal yogas and D9/D10 do not change the monthly label."
    )
    event_scope = (
        "Promotion, job-change and financial windows are assessed separately from the monthly label. They use calculated Jupiter and Saturn contacts to selected D1 career houses, rulers and related chart factors; where requested and available, the event assessment also checks relevant Vimshottari periods."
        + sample_text
        + " These windows describe symbolic planning periods, not the probability or guarantee of an event."
    )

    time_known = bool(birth.get("time_known", True))
    sensitivity_status = str(sensitivity.get("status") or "not_evaluated")
    sensitivity_result = str(sensitivity.get("result") or "")
    precision = str(birth.get("birth_time_precision") or "unknown").casefold()
    uncertainty = birth.get("birth_time_uncertainty_minutes")
    if not time_known:
        birth_time_text = (
            "Birth time was marked unknown. Ascendant, house-based and birth-time-dependent D9/D10 conclusions are withheld or kept broad, and precise personal timing is not treated as reliable."
        )
    elif sensitivity_status == "evaluated" and sensitivity_result == "birth_time_sensitive":
        birth_time_text = (
            "Birth-time sensitivity was evaluated over the supplied uncertainty range. Any house, Ascendant or divisional placements marked sensitive are conditional and are not used as firm career evidence."
        )
    elif sensitivity_status == "evaluated":
        birth_time_text = (
            "The tested birth-time range did not change the placements used for this sensitivity check. This is a finite check over the supplied interval, not independent verification of the recorded time."
        )
    else:
        precision_note = (
            " The supplied clock time is marked " + precision + "."
            if precision not in {"unknown", ""} else " The accuracy of the supplied clock time was not specified."
        )
        uncertainty_note = f" The tested interval was plus or minus {uncertainty} minutes." if uncertainty is not None else " No uncertainty interval was supplied, so sensitivity was not evaluated."
        birth_time_text = (
            "A supplied clock time is used as recorded, but its accuracy has not been independently verified. Planetary longitudes are generally less time-sensitive than the Ascendant, house placements and divisional-chart boundaries; conclusions depending on those factors should be read conditionally."
            + precision_note + uncertainty_note
        )

    yoga_context = report.get("career_yoga_assessment") or {}
    if yoga_context:
        yoga_limit = (
            "Yoga findings are limited to the named combinations checked by this report's rules. A missing finding does not establish that a complete review of every classical yoga has been made."
        )
    else:
        yoga_limit = (
            "The career reading is selective rather than an exhaustive assessment of every classical combination or interpretive tradition."
        )
    modern_text = (
        "Uranus, Neptune, Pluto and Chiron, when discussed, are supplementary modern symbols. They are separate from the classical Jyotisha analysis and are not counted as classical grahas for Vimshottari periods, graha drishti or the named yoga checks. Their symbolism does not change those calculations."
    )

    return [
        {
            "title": "Sidereal zodiac, ayanamsha and house system",
            "paragraphs": [
                f"This Vedic chart uses the {zodiac} zodiac, {ayanamsha} ayanamsha and {house_system}, calculated from the supplied birth date, time, timezone and birthplace. The ayanamsha is the angular offset between the tropical reference and sidereal zodiac; a different setting can change sign and nakshatra placements and the starting point used for Vimshottari Dasha.",
                "The selected house system determines how signs and planets are assigned to houses. Changing it can alter house-based interpretations even when the underlying planetary longitudes are unchanged.",
            ],
        },
        {
            "title": "D1, D9 and D10 chart conventions",
            "paragraphs": [divisional_text],
        },
        {
            "title": "Vimshottari Dasha method",
            "paragraphs": [
                "Vimshottari begins from the Moon's sidereal longitude at birth. The Moon's nakshatra and the fraction already traversed determine the balance of the opening Mahadasha; the nine-lord, 120-year cycle then provides Maha, Antar and, when calculated, Pratyantar periods in nested proportions.",
                dasha_availability + " A period describes a traditional timing emphasis; its career meaning is interpretive and does not establish an outcome.",
            ],
        },
        {
            "title": "Transit rules and timing limits",
            "paragraphs": [monthly_scope, event_scope],
        },
        {
            "title": "Birth-time sensitivity and interpretive limits",
            "paragraphs": [birth_time_text, yoga_limit + " Astrology is symbolic guidance, not a scientifically established way to predict hiring, promotion, income or employer decisions."],
        },
        {
            "title": "Modern planetary symbolism",
            "paragraphs": [modern_text],
        },
    ]


def _vedic_optional_practices_subsection(report: Dict[str, Any]) -> Dict[str, Any]:
    """Keep Vedic remedies voluntary and separate from chart/timing calculations."""
    monthly = report.get("monthly_forecast") or {}
    remedies = [item for item in report.get("remedies") or [] if isinstance(item, dict)]
    paragraphs = [
        "Practices in this report are optional cultural or reflective suggestions. They do not alter planetary calculations, improve a forecast label or guarantee a career result; practical choices should rest on evidence about the role and the reader's circumstances."
    ]
    for item in remedies:
        planet = str(item.get("planet") or "Optional practice")
        issue = str(item.get("issue") or "").strip()
        recommendation = str(item.get("recommendation") or "").strip()
        reflection = str(item.get("reflection") or "").strip()
        line = planet + (" (" + issue + ")" if issue else "")
        if recommendation:
            line += ". Optional suggestion: " + recommendation
        if reflection:
            line += " " + reflection
        paragraphs.append(line)

    monthly_enabled = monthly.get("remedies_enabled")
    monthly_note = str(monthly.get("remedy_note") or report.get("remedy_note") or "").strip()
    if monthly_enabled:
        paragraphs.append(
            "Monthly suggestions, when present, are attached to selected calculated transit-pressure periods and appear with their dates. Choose only a practice that fits your beliefs; a non-religious alternative is provided where available. You may ignore any suggestion, and no practice is required. They do not change the monthly assessment."
        )
    elif monthly_enabled is False:
        paragraphs.append("Monthly remedies were not requested for this report.")
    elif monthly_note:
        paragraphs.append(monthly_note)
    if not remedies and not monthly_enabled and not monthly_note:
        paragraphs.append("No optional practice was selected for this report.")
    return {"title": "Optional practices and monthly remedies", "paragraphs": paragraphs}


def _ordinal(number: int) -> str:
    return str(number) + ("th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th"))


def _position(body: Dict[str, Any], houses: bool) -> str:
    return str(body.get("name")) + " in " + str(body.get("sign") or "an unavailable sign") + (
        ", house " + str(body["house"]) if houses and body.get("house") else "")


def _stated_direction_for_synthesis(value: Any) -> str:
    """Keep a numeric pay target recognizable as the reader's goal, not a forecast."""
    text = str(value or "").strip()
    has_numeric_pay_target = re.search(
        r"\b(?:salary|pay|income|compensation|earnings)\b[^.!?]{0,80}\b\d+(?:\.\d+)?\s*%",
        text,
        re.I,
    )
    if not has_numeric_pay_target:
        return text
    rewritten, count = re.subn(
        r"\b(?:and\s+)?(?:have\s+)?(?:a\s+)?(?:stated\s+)?(?:goal|ambition)\s+(?:of|is|to)\s+[^.!?]*\b\d+(?:\.\d+)?\s*%[^.!?]*",
        "and are seeking higher compensation",
        text,
        count=1,
        flags=re.I,
    )
    if not count:
        rewritten = re.sub(
            r"\b(?:increase|raise|grow|boost)\s+(?:my\s+|your\s+)?(?:salary|pay|income|compensation)\s+by\s+\d+(?:\.\d+)?\s*%",
            "higher compensation",
            text,
            count=1,
            flags=re.I,
        )
    return re.sub(r"\s+([,.!?])", r"\1", rewritten).strip()


def _chart_aspects(forecast: Dict[str, Any], report: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .career_story import _angle_contacts, _aspect_id

    chart = forecast.get("career_chart") or {}
    aspects = [item for item in chart.get("aspects") or [] if isinstance(item, dict)]
    aspects.extend(_angle_contacts(forecast, report))
    if not (report.get("birth_details") or {}).get("time_known", True):
        aspects = [item for item in aspects if "moon" not in {
            str(item.get("p1") or "").casefold(), str(item.get("p2") or "").casefold()
        }]
    result, seen = [], set()
    for aspect in aspects:
        try:
            identity = _aspect_id(aspect)
        except (KeyError, TypeError, ValueError):
            continue
        if identity not in seen:
            seen.add(identity)
            result.append(aspect)
    return result


def _aspect_id(aspect: Dict[str, Any]) -> str:
    from .career_story import _aspect_id as story_aspect_id

    return story_aspect_id(aspect)


def _aspect_work_text(aspect: Dict[str, Any]) -> str:
    first, second = str(aspect.get("p1") or ""), str(aspect.get("p2") or "")
    relation = str(aspect.get("type") or "contact").casefold()

    def function(name: str) -> str:
        if name.casefold() in {"mc", "midheaven"}:
            return "the public role"
        if name.casefold() == "ascendant":
            return "personal direction and approach"
        return _ASPECT_FUNCTIONS.get(name, "the work theme of " + name)

    label = f"{first} {relation} {second}"
    if relation in {"trine", "sextile"}:
        return (f"Supporting contact: {label} links {function(first)} with {function(second)} through a cooperative contact; "
                "it describes a route for bringing both themes into a real work task.")
    if relation in {"square", "opposition", "quincunx"}:
        return (f"Qualifying contact: {label} connects {function(first)} with {function(second)} in a way that calls for adjustment; "
                "clear roles, expectations and follow-through help keep both demands in view.")
    if relation == "conjunction":
        return (f"Combined contact: {label} concentrates {function(first)} and {function(second)} in one chart theme; "
                "the houses and the rest of the chart show how it is expressed.")
    return f"Calculated contact: {label} connects {function(first)} with {function(second)}."


def _relevant_aspects(aspects: List[Dict[str, Any]], names: List[str]) -> List[Dict[str, Any]]:
    focus = {str(name).casefold() for name in names if name}
    if not focus:
        return []
    traditional = {"sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn", "ascendant", "midheaven"}

    def priority(item: Dict[str, Any]):
        endpoints = {str(item.get("p1") or "").casefold(), str(item.get("p2") or "").casefold()}
        return (-len(endpoints & focus), -len(endpoints & traditional),
                float(item.get("orb", 999.0)), _aspect_id(item))

    return sorted(
        [item for item in aspects if {str(item.get("p1") or "").casefold(),
                                      str(item.get("p2") or "").casefold()} & focus],
        key=priority,
    )


def _supporting_qualifying_aspects(aspects: List[Dict[str, Any]], *, prefer_midheaven: bool = True):
    # Prefer contacts to the public-role angle when they are available. This
    # keeps the career-axis conclusion tied to its direct chart evidence.
    direct = [item for item in aspects if "midheaven" in {
        str(item.get("p1") or "").casefold(), str(item.get("p2") or "").casefold()
    }] if prefer_midheaven else []
    supporting = next((item for item in direct if item.get("type") in {"trine", "sextile"}), None)
    qualifying = next((item for item in direct if item.get("type") in {"square", "opposition", "quincunx"}), None)
    supporting = supporting or next((item for item in aspects if item.get("type") in {"trine", "sextile"}), None)
    qualifying = qualifying or next((item for item in aspects if item.get("type") in {"square", "opposition", "quincunx"}), None)
    return supporting, qualifying


def _house_ruler_sentence(profile: Dict[str, Any], number: int, label: str, houses_available: bool):
    if not houses_available:
        return None, []
    key = {2: "second_house", 6: "sixth_house", 10: "tenth_house", 11: "eleventh_house"}[number]
    section = profile.get(key) or {}
    sign = section.get("sign")
    ruler = section.get("ruler") or {}
    if not sign and not ruler.get("name"):
        return None, []
    parts = [f"The {number}{'nd' if number == 2 else 'th'} house of {label}"]
    if sign:
        parts.append("begins in " + str(sign))
    text = " ".join(parts)
    refs = [f"house:{number}"]
    if ruler.get("name"):
        name = str(ruler["name"])
        position = _position(ruler, houses_available)
        house = ruler.get("house") if houses_available else None
        area = _HOUSE_MEANINGS.get(house) if house else None
        text += "; its ruler, " + position
        if area:
            text += ", connects this topic with " + area
        text += "."
        refs.extend([f"ruler:{number}", "planet:" + re.sub(r"[^a-z0-9]", "", name.casefold())])
    else:
        text += "."
    return text, refs


def _western_direction_summary(forecast: Dict[str, Any], report: Dict[str, Any]):
    profile = forecast.get("career_profile") or {}
    chart = forecast.get("career_chart") or {}
    bodies = {str(item.get("name")): item for item in chart.get("bodies") or [] if item.get("name")}
    houses = bool(profile.get("house_data_available") and (report.get("birth_details") or {}).get("time_known", True))
    paragraphs, refs = [], []
    ascendant = profile.get("ascendant_sign")
    chart_ruler = profile.get("chart_ruler") or {}
    time_known = bool((report.get("birth_details") or {}).get("time_known", True))
    sun, moon = bodies.get("Sun"), bodies.get("Moon")
    personal_parts = []
    if houses and ascendant:
        refs.append("angle:ascendant")
        if chart_ruler.get("name"):
            personal_parts.append("With " + str(ascendant) + " rising, " + str(chart_ruler["name"]) +
                                  " is the chart ruler. " + _position(chart_ruler, houses) +
                                  " connects personal direction with " + _HOUSE_MEANINGS.get(chart_ruler.get("house"), "its house themes") + ".")
            refs.append("planet:" + re.sub(r"[^a-z0-9]", "", str(chart_ruler["name"]).casefold()))
        else:
            personal_parts.append(str(ascendant) + " rising sets the chart's personal starting point.")
    if sun:
        sun_text = "The Sun in " + _position(sun, houses).removeprefix("Sun in ") + " brings ownership and responsibility for decisions"
        if houses and sun.get("house"):
            sun_text += " into " + _HOUSE_MEANINGS.get(sun["house"], "its house themes")
        sun_text += "."
        personal_parts.append(sun_text)
        refs.append("planet:sun")
    if moon and time_known:
        if chart_ruler.get("name") != "Moon":
            moon_text = "The Moon in " + _position(moon, houses).removeprefix("Moon in ") + " adds responsiveness to changing needs"
            if houses and moon.get("house"):
                moon_text += " in " + _HOUSE_MEANINGS.get(moon["house"], "its house themes")
            moon_text += "."
            personal_parts.append(moon_text)
        refs.append("planet:moon")
    if personal_parts:
        personal_parts.append("Together, these links frame a work pattern to compare with actual responsibilities; they are not claims about ability.")
        paragraphs.append(" ".join(personal_parts))

    mc_sign = profile.get("midheaven_sign") if houses else None
    mc_ruler = (profile.get("midheaven_ruler") or {}) if houses else {}
    tenth = (profile.get("tenth_house") or {}) if houses else {}
    tenth_ruler = tenth.get("ruler") or {}
    if mc_sign or tenth.get("sign") or mc_ruler.get("name") or tenth_ruler.get("name"):
        parts = []
        if mc_sign:
            cue = _SIGN_WORK_THEMES.get(str(mc_sign), "its sign's work themes")
            parts.append("The Midheaven in " + str(mc_sign) + " frames public direction around " + cue + ".")
            refs.append("angle:mc")
        if tenth.get("sign"):
            parts.append("The 10th house begins in " + str(tenth["sign"]) + ".")
        if mc_sign or tenth.get("sign"):
            calculation = report.get("calculation") or {}
            house_system = calculation.get("house_system") or (forecast.get("header") or {}).get("house_system")
            parts.append(midheaven_house_relationship(house_system))
        if mc_ruler.get("name") and tenth_ruler.get("name") and mc_ruler.get("name") == tenth_ruler.get("name"):
            position = _position(tenth_ruler, houses)
            area = _HOUSE_MEANINGS.get(tenth_ruler.get("house")) if houses else None
            sign_theme = _SIGN_WORK_THEMES.get(str(tenth_ruler.get("sign") or ""))
            parts.append("Both indicators are ruled by " + position + ".")
            if area:
                parts.append("Its house placement links public direction and career responsibility with " + area + ".")
            if sign_theme:
                parts.append("Its sign adds the theme of " + sign_theme + ".")
            refs.extend(["house:10", "ruler:10", "planet:" + re.sub(r"[^a-z0-9]", "", str(tenth_ruler["name"]).casefold())])
        else:
            if mc_ruler.get("name"):
                parts.append("The Midheaven ruler is " + _position(mc_ruler, houses) + ".")
                refs.append("planet:" + re.sub(r"[^a-z0-9]", "", str(mc_ruler["name"]).casefold()))
            if tenth_ruler.get("name"):
                position = _position(tenth_ruler, houses)
                area = _HOUSE_MEANINGS.get(tenth_ruler.get("house")) if houses else None
                parts.append("The 10th-house ruler is " + position + (", linking career responsibility with " + area if area else "") + ".")
                refs.extend(["house:10", "ruler:10", "planet:" + re.sub(r"[^a-z0-9]", "", str(tenth_ruler["name"]).casefold())])
        paragraphs.extend(parts)

    focus_names = ["Midheaven", "Ascendant", "Sun", *(["Moon"] if time_known else []), chart_ruler.get("name"),
                   mc_ruler.get("name"), tenth_ruler.get("name")]
    aspects = _relevant_aspects(_chart_aspects(forecast, report), focus_names)
    supporting, qualifying = _supporting_qualifying_aspects(aspects, prefer_midheaven=True)
    if supporting:
        paragraphs.append(_aspect_work_text(supporting))
        refs.append(_aspect_id(supporting))
    if qualifying:
        paragraphs.append(_aspect_work_text(qualifying))
        refs.append(_aspect_id(qualifying))
    if not houses:
        paragraphs.append("Birth-time-dependent houses and angles are not used because reliable house data is unavailable.")
    return paragraphs, refs


def _western_field_summary(fields: Dict[str, Any]):
    cards = fields.get("cards") or []
    refs = [ref for card in cards for ref in card.get("calculation_references") or []]
    if not cards:
        return ["No field-specific theme met the report's selection rules. This leaves practical options open; it is not a finding of low ability or a reason to rule out a field."], refs
    names = [card["title"] for card in cards]
    paragraphs = ["The chart's selected field themes are " + "; ".join(names) +
                  ". Treat them as areas to explore, not as a ranking of occupations or evidence of qualification."]
    for card in cards:
        def factor_labels(factors):
            selected = []
            for factor in factors:
                labels = [str(label) for label in factor.get("evidence_labels") or [] if label]
                if not labels:
                    continue
                # Prefer the house-ruler relationship to its repeated raw
                # placement label. Different rulerships of the same planet
                # remain visible as separate chart roles.
                preferred = next((label for label in labels if label.casefold().startswith("calculated house ")), labels[0])
                selected.append(preferred)
            return _unique(selected)

        support = factor_labels(card.get("supporting_factors") or [])
        qualify = factor_labels(card.get("conflicting_factors") or [])
        support_text = "; ".join(re.sub(r",\s*orb\s+[\d.]+\s+degrees?", "", label, flags=re.I) for label in support)
        qualify_text = "; ".join(re.sub(r",\s*orb\s+[\d.]+\s+degrees?", "", label, flags=re.I) for label in qualify)
        text = card["title"] + ": the selected support links this theme with " + (support_text or "the broad work pattern in the chart") + "."
        repeated_planets = [
            name for name in _ROLES
            if sum(bool(re.search(r"\b" + re.escape(name) + r"\b", label, re.I)) for label in support) > 1
        ]
        if repeated_planets:
            names_text = ", ".join(repeated_planets)
            text += f" {names_text} appears in more than one house-ruler link because the same placement serves multiple roles; it is not separate planetary evidence."
        if card.get("exploratory"):
            text += " This is an exploratory theme because its selected support does not reach the stronger field-support threshold."
        if qualify_text:
            text += " A qualifying factor is " + qualify_text + "; read it as a condition to understand and test, not as a disqualification."
        else:
            text += " No field-specific tension was selected by these rules; that does not remove ordinary practical requirements."
        paragraphs.append(text)
    return paragraphs, refs


def _western_livelihood_summary(forecast: Dict[str, Any], report: Dict[str, Any]):
    profile = forecast.get("career_profile") or {}
    houses_available = bool(profile.get("house_data_available") and (report.get("birth_details") or {}).get("time_known", True))
    paragraphs, refs = [], []
    for number, label in ((2, "income and resources"), (6, "daily work and service"),
                          (10, "career responsibility and public role"), (11, "professional networks and gains")):
        text, source_refs = _house_ruler_sentence(profile, number, label, houses_available)
        if text:
            paragraphs.append(text)
            refs.extend(source_refs)
    if not paragraphs:
        return ["Reliable birth-time-based house data is unavailable, so this reading cannot connect income, daily work, career responsibility and gains through house rulers."], []
    ruler_names = [((profile.get(key) or {}).get("ruler") or {}).get("name") for key in
                   ("second_house", "sixth_house", "tenth_house", "eleventh_house")]
    aspects = _relevant_aspects(_chart_aspects(forecast, report), ruler_names + ["Midheaven"])
    aspects = [item for item in aspects if "midheaven" not in {
        str(item.get("p1") or "").casefold(), str(item.get("p2") or "").casefold()
    }]
    supporting, qualifying = _supporting_qualifying_aspects(aspects, prefer_midheaven=False)
    if supporting:
        paragraphs.append(_aspect_work_text(supporting))
        refs.append(_aspect_id(supporting))
    if qualifying:
        paragraphs.append(_aspect_work_text(qualifying))
        refs.append(_aspect_id(qualifying))
    paragraphs.append("Together these houses connect earning, daily duties, reputation and professional networks. Check compensation, workload, costs and written terms directly; the chart does not forecast a salary or guarantee gains.")
    return paragraphs, refs


def _western_timing_summary(planning: Dict[str, Any], report: Dict[str, Any]):
    phases = planning.get("phases") or []
    if not phases:
        return ["No reliable timing contact is available for the selected horizon, so no dated career conclusion is assigned."], [], "unavailable"
    monthly = report.get("monthly_forecast") or {}
    evidence = {item.get("id"): item for item in monthly.get("evidence") or [] if item.get("id")}
    first = phases[0]

    def phase_contacts(phase: Dict[str, Any]):
        selected = []
        for ref in phase.get("calculation_references") or []:
            item = evidence.get(ref) or {}
            if item.get("theme") == "period_context":
                continue
            body, relation, target = item.get("transit_body"), item.get("relation"), item.get("target")
            if body and relation and target:
                selected.append((ref, item))
        return selected

    phase_contact_map = {phase.get("id"): phase_contacts(phase) for phase in phases}
    all_contact_refs = {
        ref for contacts in phase_contact_map.values() for ref, _ in contacts
    }
    if not all_contact_refs:
        return ["No career-linked transit contact was identified in the selected horizon, so this timing method provides no dated career conclusion."], [], "unavailable"

    first_contacts = phase_contact_map.get(first.get("id"), [])
    first_contact_ids = {ref for ref, _ in first_contacts}
    later = next((phase for phase in phases[1:]
                  if phase_contact_map.get(phase.get("id"))
                  and {ref for ref, _ in phase_contact_map[phase.get("id")]} != first_contact_ids), None)

    def phase_text(phase: Dict[str, Any], label: str, contacts_for_phase) -> str:
        contacts = []
        for _, item in contacts_for_phase:
            body, relation, target = item["transit_body"], item["relation"], item["target"]
            target_name = str(target).removeprefix("natal ").strip()
            body_theme = _ASPECT_FUNCTIONS.get(str(body), "the planet's work theme")
            target_theme = _ASPECT_FUNCTIONS.get(target_name, "public direction and reputation" if target_name.casefold() in {"mc", "midheaven"} else "personal direction" if target_name.casefold() == "ascendant" else "the natal work theme")
            tone = ("a development-oriented theme" if item.get("theme") in {"growth", "development"} else
                    "a review-oriented theme" if item.get("theme") == "review" else
                    "a neutral timing contact")
            contact_dates = ""
            if item.get("start_date") and item.get("end_date"):
                contact_dates = f" ({_date(item['start_date'])} to {_date(item['end_date'])})"
            contacts.append(f"{body} {relation} natal {target}{contact_dates} links {body_theme} with {target_theme} as {tone}")
        contacts = _unique(contacts)[:2]
        if contacts:
            return f"{label}: " + "; ".join(contacts) + "."
        start = _date(phase["start_date"])
        end = _date(phase["end_date"])
        return f"{label} ({start} to {end}) has no separately identified career transit contact in the monthly evidence."

    paragraphs = [phase_text(first, "The opening calculated transit contact window", first_contacts)]
    refs = [ref for ref, _ in first_contacts]
    if later:
        later_contacts = phase_contact_map[later.get("id")]
        label = "A later contact window with a different pattern" if first_contacts else "The first later window with an active career contact"
        paragraphs.append(phase_text(later, label, later_contacts))
        refs.extend(ref for ref, _ in later_contacts)
    else:
        if first_contacts and all(phase_contact_map.get(phase.get("id")) for phase in phases[1:]):
            paragraphs.append("The same calculated contact pattern continues across the active phases shown here.")
        else:
            paragraphs.append("No later distinct active career-contact pattern is identified in the selected horizon.")
    paragraphs.append("Use these dates to review applications, role conditions or pay terms; a timing contact describes symbolic emphasis, not an employer decision or guaranteed change.")
    return paragraphs, _unique(refs), "available" if refs else "unavailable"


def _career_goal_focus(normalization: Dict[str, Any]) -> str:
    raw = normalization.get("raw_context") or {}
    if not isinstance(raw, dict):
        raw = {}
    goal_text = " ".join(str(raw.get(key) or normalization.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "desired_profession",
        "desired_role", "target_role", "target_industry", "location_preference",
    )).casefold()
    values = normalization.get("achievement_archetype") or []
    achievement_ids = {str(values)} if isinstance(values, str) else {str(value) for value in values}
    preferred = str(normalization.get("preferred_path_category") or "").casefold()
    if "professional_advancement" in achievement_ids or re.search(
        r"\b(?:promot\w*|advanc\w*|greater responsibility|career\s+(?:grow\w*|progress\w*)|move\s+up)\b", goal_text
    ):
        return "promotion"
    if preferred == "entrepreneurship" or re.search(
        r"\b(?:entrepreneur\w*|self[- ]employ\w*|freelanc\w*|independent|business)\b", goal_text
    ):
        return "independent"
    if preferred == "employment" or re.search(
        r"\b(?:search\w*|look\w*\s+for|apply\w*|job|employment|career\s+change|new role|translator|interpreter|locali[sz]\w*)\b", goal_text
    ):
        return "job_search"
    return "general"


def _goal_relevant_timing_windows(windows: List[Dict[str, Any]], normalization: Dict[str, Any]) -> List[Dict[str, Any]]:
    focus = _career_goal_focus(normalization)
    topic_patterns = {
        "promotion": r"promot|advanc|responsibil|leadership",
        "job_search": r"job|career change|employment|transition",
        "independent": r"income|money|financial|earnings|business",
    }
    pattern = topic_patterns.get(focus)
    if not pattern:
        return [item for item in windows if isinstance(item, dict) and item.get("date_range")][:1]
    return [
        item for item in windows
        if isinstance(item, dict) and item.get("date_range")
        and re.search(pattern, str(item.get("topic") or ""), re.I)
    ][:1]


def _western_closing_conclusion(
    forecast: Dict[str, Any], report: Dict[str, Any], fields: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Build Section 11 as a chart-grounded conclusion with practical context."""
    reading = report.get("executive_reading") or {}
    normalization = (
        report.get("career_normalization")
        or (report.get("visuals") or {}).get("career_normalization")
        or (reading.get("career_normalization") or {})
        or {}
    )
    assessments = reading.get("profession_assessments") or []
    target_ids = list(normalization.get("target_career_archetypes") or [])
    specific_target_ids = [item for item in target_ids if item != "organizational_employment"]
    preferred_ids = specific_target_ids or target_ids
    target_assessments = [
        item for item in assessments
        if item.get("archetype_id") in preferred_ids
    ]
    primary = target_assessments[0] if target_assessments else {}
    goal_supplied = bool(reading.get("career_goal_supplied") or normalization.get("goal_supplied"))
    category = str(
        primary.get("alignment_category")
        or ("insufficient_data" if goal_supplied else reading.get("alignment") or "insufficient_data")
    )
    guidance = fields.get("ambition_guidance") or {}
    profile = forecast.get("career_profile") or {}
    house_data = bool(profile.get("house_data_available") and (report.get("birth_details") or {}).get("time_known", True))
    chart = forecast.get("career_chart") or {}
    bodies = {str(item.get("name")): item for item in chart.get("bodies") or [] if item.get("name")}

    def planet_ref(body: Dict[str, Any]) -> str:
        return "planet:" + re.sub(r"[^a-z0-9]", "", str(body.get("name") or "").casefold())

    chart_factors: List[str] = []
    chart_refs: List[str] = []
    if house_data:
        mc_sign = profile.get("midheaven_sign")
        tenth = profile.get("tenth_house") or {}
        tenth_ruler = tenth.get("ruler") or {}
        house_system = normalize_house_system(
            (report.get("calculation") or {}).get("house_system")
            or (forecast.get("header") or {}).get("house_system")
        )
        whole_sign = house_system == "whole_sign"
        career_parts = []
        if mc_sign:
            career_parts.append(
                f"The Midheaven in {mc_sign} frames public direction around "
                f"{_SIGN_WORK_THEMES.get(str(mc_sign), 'its sign themes')}"
            )
            chart_refs.append("angle:mc")
        career_parts.append(
            "the 10th house is separate from the Midheaven angle"
            if whole_sign else
            "the Midheaven also forms the 10th-house cusp"
        )
        if tenth.get("sign") and (whole_sign or tenth.get("sign") != mc_sign):
            house_label = "the separate 10th house begins in" if whole_sign else "the 10th-house cusp is in"
            career_parts.append(f"{house_label} {tenth['sign']}")
            chart_refs.append("house:10")
        if tenth_ruler.get("name"):
            ruler_position = _position(tenth_ruler, True)
            ruler_house = tenth_ruler.get("house")
            ruler_theme = _HOUSE_MEANINGS.get(ruler_house)
            ruler_sign_theme = _SIGN_WORK_THEMES.get(str(tenth_ruler.get("sign") or ""))
            link = f"its ruler, {ruler_position}, links career responsibility"
            if ruler_house in _HOUSE_MEANINGS:
                link += " with " + str(ruler_theme)
            if ruler_sign_theme:
                link += " through " + str(ruler_sign_theme)
            career_parts.append(link)
            chart_refs.extend(["ruler:10", planet_ref(tenth_ruler)])
        if career_parts:
            chart_factors.append("Career direction: " + "; ".join(career_parts) + ".")

        sixth = profile.get("sixth_house") or {}
        sixth_ruler = sixth.get("ruler") or {}
        daily_parts = []
        if sixth.get("sign"):
            daily_parts.append(f"the 6th house begins in {sixth['sign']}")
            chart_refs.append("house:6")
        if sixth_ruler.get("name"):
            ruler_position = _position(sixth_ruler, True)
            ruler_house = sixth_ruler.get("house")
            daily_parts.append(
                f"its ruler, {ruler_position}, connects service and daily duties with "
                + _HOUSE_MEANINGS.get(ruler_house, _ROLES.get(str(sixth_ruler.get("name")), "its work themes"))
            )
            chart_refs.extend(["ruler:6", planet_ref(sixth_ruler)])
        moon = bodies.get("Moon") or {}
        if moon.get("house") == 6:
            moon_position = _position(moon, True).removeprefix("Moon in ")
            daily_parts.append(
                "the Moon in " + moon_position
                + " adds responsiveness to this daily-work picture"
            )
            chart_refs.append(planet_ref(moon))
        if daily_parts:
            chart_factors.append("Daily professional work: " + "; ".join(daily_parts) + ".")

        personal_parts = []
        ascendant = profile.get("ascendant_sign")
        chart_ruler = profile.get("chart_ruler") or {}
        if ascendant and chart_ruler.get("name"):
            personal_parts.append(
                f"{ascendant} rising makes {chart_ruler['name']} the chart ruler; "
                f"{_position(chart_ruler, True)} connects personal approach with "
                + _HOUSE_MEANINGS.get(chart_ruler.get("house"), "its house themes")
            )
            chart_refs.extend(["angle:ascendant", planet_ref(chart_ruler)])
        elif ascendant:
            personal_parts.append(f"{ascendant} rising frames personal approach")
            chart_refs.append("angle:ascendant")
        sun = bodies.get("Sun") or {}
        if sun.get("sign"):
            sun_position = _position(sun, house_data)
            personal_parts.append(f"the Sun in {sun_position.removeprefix('Sun in ')} brings ownership and responsibility")
            chart_refs.append(planet_ref(sun))
        moon = bodies.get("Moon") or {}
        if moon.get("sign") and chart_ruler.get("name") != "Moon":
            moon_position = _position(moon, house_data)
            personal_parts.append(f"the Moon in {moon_position.removeprefix('Moon in ')} adds responsiveness to changing needs")
            chart_refs.append(planet_ref(moon))
        if personal_parts:
            chart_factors.append("Personal approach: " + "; ".join(personal_parts) + ".")

    # When house data is missing or incomplete, keep the synthesis chart-based
    # without inventing angles or house placements.
    for name in ("Sun", "Moon", "Mercury", "Jupiter", "Mars", "Saturn", "Venus"):
        if len(chart_factors) >= 3:
            break
        body = bodies.get(name) or {}
        if not body.get("sign"):
            continue
        reference = planet_ref(body)
        if reference in chart_refs:
            continue
        position = _position(body, house_data)
        theme = _ROLES.get(name, "its planetary work theme")
        chart_factors.append(f"{name}'s placement: {position} brings the chart's work themes of {theme} into the reading.")
        chart_refs.append(reference)

    if not chart_factors:
        chart_factors = ["Reliable planetary placement data is unavailable, so the chart cannot support a detailed natal synthesis."]

    aim = str(guidance.get("aim") or reading.get("reader_stated_direction") or "").strip()
    if not goal_supplied:
        aim = "No specific career direction was supplied; the chart themes below are broad prompts to compare with real roles."
    elif not aim:
        aim = "Your stated career direction is the question being considered here."

    conclusion_card = _record(
        "reader:summary:section11:career_conclusion",
        "A. Your career conclusion",
        [
            aim,
            "Three natal chart anchors frame this question:" if len(chart_factors) >= 3 else "The available natal chart evidence is:",
            *chart_factors[:3],
        ],
        _unique(chart_refs),
        status="available" if chart_refs else "unavailable",
    )

    matched = list(primary.get("matched_indicators") or [])
    partial = list(primary.get("partial_indicators") or [])
    tensions = list(primary.get("contrasting_indicators") or [])
    non_prominent = list(primary.get("non_prominent_indicators") or [])
    support_refs = [ref for item in matched + partial for ref in item.get("calculation_references") or []]
    support_refs.extend(
        str(evidence.get("id") or "")
        for item in matched + partial
        for evidence in item.get("evidence") or item.get("observed_evidence") or []
        if isinstance(evidence, dict)
    )
    if goal_supplied and not target_assessments:
        support_text = (
            "The supplied direction did not map to an available profession-specific assessment, so this report cannot give a goal-specific support verdict. That is inconclusive, not evidence that the direction is unsuitable."
        )
    elif goal_supplied and category == "limited_conventional_support":
        if matched or partial:
            prominent_label = "prominent support rule" if len(matched) == 1 else "prominent support rules"
            partial_label = "partial match" if len(partial) == 1 else "partial matches"
            support_text = (
                f"The selected profession-specific rules found {len(matched)} {prominent_label} and "
                f"{len(partial)} {partial_label}. Together, they did not reach the method's stronger-match threshold. "
                "Limited support therefore means this rule set is inconclusive for the stated ambition; it does not mean the goal is unsuitable."
            )
        else:
            support_text = (
                "No profession-specific rule reached a prominent supporting match. "
                "Limited support means this comparison is inconclusive under the selected rule set; it does not mean the ambition is unsuitable."
            )
    elif goal_supplied and category == "insufficient_data":
        support_text = (
            "There is not enough reliable information for the selected profession-specific rules to assess this ambition. "
            "This is an unavailable or inconclusive comparison, not a negative judgment."
        )
    elif goal_supplied and category == "mixed_indications":
        support_text = (
            f"The selected comparison contains {len(matched)} prominent supporting indicator(s), "
            f"{len(partial)} partial indicator(s), and {len(tensions)} qualifying indicator(s). "
            "Its verdict is mixed because supportive and challenging rule evidence both appear."
        )
    elif goal_supplied:
        support_text = (
            f"The selected profession-specific rules found {len(matched)} prominent supporting indicator(s) "
            f"and {len(partial)} partial indicator(s). The overall result is {category.replace('_', ' ')}; "
            "this describes symbolic rule matches, not ability, suitability or hiring prospects."
        )
    else:
        support_text = "The chart themes above are general foundations; no profession-specific verdict was calculated because no career direction was supplied."
    support_paragraphs = [
        "The chart themes above are broad symbolic work patterns. They do not independently establish that a particular occupation or industry is astrologically favored.",
        support_text,
    ]
    if matched or partial:
        selected_titles = _unique(str(item.get("title") or "") for item in (matched + partial)[:2])
        if selected_titles:
            support_paragraphs.append("Selected support evidence: " + "; ".join(selected_titles) + ".")
    if non_prominent:
        support_paragraphs.append("Rules marked not prominent are simply not strong matches under this method; they are not negative evidence.")
    support_card = _record(
        "reader:summary:section11:supports_ambition",
        "B. What supports your ambition?",
        support_paragraphs,
        _unique(support_refs),
        [str(item.get("rule_id")) for item in matched + partial if item.get("rule_id")],
        status="available" if support_refs else "unavailable",
    )

    attention_paragraphs: List[str] = []
    aspect_items = _relevant_aspects(
        _chart_aspects(forecast, report),
        ["Midheaven", "Ascendant", "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
         *[str(((profile.get(key) or {}).get("ruler") or {}).get("name") or "") for key in
           ("second_house", "sixth_house", "tenth_house", "eleventh_house")]],
    ) if house_data else []
    supportive_aspect, qualifying_aspect = _supporting_qualifying_aspects(aspect_items, prefer_midheaven=True)
    attention_refs: List[str] = []
    if qualifying_aspect:
        attention_paragraphs.append(_aspect_work_text(qualifying_aspect))
        attention_refs.append(_aspect_id(qualifying_aspect))
    if supportive_aspect:
        attention_paragraphs.append(_aspect_work_text(supportive_aspect))
        attention_refs.append(_aspect_id(supportive_aspect))
    for indicator in tensions[:1]:
        evidence = indicator.get("evidence") or indicator.get("observed_evidence") or []
        labels = _unique(
            re.sub(r",\s*orb\s+[\d.]+\s+degrees?", "", str(item.get("label") or "").strip(), flags=re.I)
            for item in evidence if isinstance(item, dict)
        )
        text = "A goal-specific qualification is " + str(indicator.get("title") or "a selected tension")
        if labels:
            text += ", linked to " + "; ".join(labels[:2])
        text += ". Treat it as a condition to understand, not a reason to dismiss the direction."
        attention_paragraphs.append(text)
        attention_refs.extend(str(item.get("id") or "") for item in evidence if isinstance(item, dict))
        attention_refs.extend(str(ref) for ref in indicator.get("calculation_references") or [])
    if not tensions:
        attention_paragraphs.append(
            "No profession-specific obstruction was selected. That is neutral and adds no support; broader natal aspects can still qualify how a work theme is handled."
            if goal_supplied else
            "Read any demanding natal contacts as conditions to understand, not as career disqualifications."
        )

    raw_context = normalization.get("raw_context") or {}
    context_text = " ".join(str(raw_context.get(key) or normalization.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "target_industry", "location_preference",
    )).casefold()
    if re.search(r"\b(overseas|abroad|international|foreign|global|relocat\w*)\b", context_text):
        attention_paragraphs.append(
            "For an overseas move, verify role responsibilities, compensation, employer sponsorship, work authorization, relocation costs and long-term progression."
        )
    else:
        attention_paragraphs.append(
            "For each opportunity, verify responsibilities, decision authority, compensation, working conditions, manager support and the route for progression."
        )
    attention_card = _record(
        "reader:summary:section11:requires_attention",
        "C. What requires attention?",
        attention_paragraphs,
        _unique(attention_refs),
        [str(item.get("rule_id")) for item in tensions if item.get("rule_id")],
        status="available" if attention_refs else "unavailable",
    )

    directions_paragraphs = [
        (
            "Let your stated direction, experience and practical requirements determine which opportunities you pursue. "
            "Use chart themes as questions to compare with actual duties, qualifications, working conditions and progression; "
            "they do not confirm a profession."
        )
        if goal_supplied else
        "Use chart-derived themes as prompts to research real duties, qualifications and working conditions; they do not rank occupational suitability."
    ]
    directions_card = _record(
        "reader:summary:section11:professional_directions",
        "D. Professional directions worth investigating",
        directions_paragraphs,
        [],
        status="context_only",
    )

    if re.search(r"\b(?:promot\w*|advanc\w*|greater responsibility|senior role)\b", context_text):
        next_step = (
            "Define the scope, decision authority, resources and success measures you would accept; confirm responsibilities and compensation in writing before agreeing."
        )
    elif re.search(r"\b(business|entrepreneur|self.employ|freelance|independent practice)\b", context_text):
        next_step = (
            "Test demand with prospective clients, estimate start-up costs and cash flow, and stage commitments until the commercial assumptions are checked."
        )
    elif re.search(r"\b(job|employment|employ|work|position|role|career change|career move|new field|overseas|abroad|international)\b", context_text):
        next_step = (
            "Prioritize roles that use your demonstrated experience. Compare duties and qualifications, prepare application and interview examples, and confirm written offer terms before resigning."
        )
    else:
        next_step = (
            "Choose two or three role families to investigate, compare daily duties and qualifications, then use current openings and employer conversations to decide what to pursue."
        )
    next_steps_paragraphs = [next_step]
    timing = report.get("executive_summary_timing_windows") or {}
    windows = [item for item in timing.get("windows") or [] if isinstance(item, dict) and item.get("date_range")][:2]
    if windows:
        next_steps_paragraphs.append("Most relevant calculated forecast windows:")
        next_steps_paragraphs.extend(
            f"{item.get('topic') or 'Career timing'} — {item['date_range']}. {item.get('practical_focus') or 'Use this as a review period.'}"
            for item in windows
        )
        next_steps_paragraphs.append(
            "Use these dates to review applications and professional decisions; they are not guaranteed hiring or promotion dates."
        )
    else:
        next_steps_paragraphs.append(
            "No topic-specific event window was calculated for the selected horizon. Use any broader monthly contacts as symbolic planning context, not as event dates."
        )
    timing_refs = [
        str(ref)
        for event in (report.get("event_forecast") or {}).get("reading") or []
        for highlight in event.get("highlights") or []
        for ref in highlight.get("calculation_references") or []
    ]
    next_steps_card = _record(
        "reader:summary:section11:next_steps",
        "E. Your next steps",
        next_steps_paragraphs,
        _unique(timing_refs),
        status="context_only" if not timing_refs else "available",
    )

    return [conclusion_card, support_card, attention_card, directions_card, next_steps_card]


def _vedic_closing_synthesis(
    forecast: Dict[str, Any], report: Dict[str, Any], fields: Dict[str, Any], planning: Dict[str, Any]
) -> Dict[str, Any]:
    """Integrate existing Vedic chart, path, cross-check and timing evidence for Section 11."""
    profile = forecast.get("career_profile") or {}
    chart = forecast.get("career_chart") or {}
    bodies = {
        str(item.get("name")): item for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
    }
    groups = (report.get("career_inferences") or {}).get("groups") or {}
    executive = report.get("executive_reading") or {}
    signature_assessment = report.get("career_signature_assessment") or {}
    achievement_assessments = (
        signature_assessment.get("achievement_assessments")
        or executive.get("achievement_assessments")
        or []
    )
    normalization = (
        report.get("career_normalization")
        or (report.get("visuals") or {}).get("career_normalization")
        or executive.get("career_normalization")
        or {}
    )
    visuals = report.get("visuals") or {}
    ambition = visuals.get("career_ambition") or {}
    preferred = str(ambition.get("preferred_path") or normalization.get("preferred_path") or "").strip()
    if preferred.casefold() in {"not specified", "none", "unspecified"}:
        preferred = ""
    preferred_key = str(normalization.get("preferred_path_category") or preferred.casefold())
    achievement_ids = set(normalization.get("achievement_archetype") or [])
    current_archetype_ids = set(normalization.get("current_career_archetypes") or [])
    promotion_preference = (
        "professional_advancement" in achievement_ids
        or bool(re.search(r"\b(?:promot\w*|advanc\w*|career progress\w*)\b", preferred_key))
    )
    if preferred_key == "leadership":
        preferred_display = (
            "promotion and professional growth"
            if re.search(r"\b(?:promot\w*|advanc\w*|grow\w*|growth)\b", preferred.casefold())
            else "leadership or management"
        )
    elif re.search(r"\b(?:promot\w*|advanc\w*)\b", preferred.casefold()):
        preferred_display = "promotion and professional growth" if re.search(r"\b(?:grow\w*|growth)\b", preferred.casefold()) else "career advancement"
    elif preferred_key == "employment":
        preferred_display = (
            "a role in an organization's learning department"
            if re.search(r"\b(learning|training|education)\b", preferred, re.I)
            else "organizational employment"
        )
    elif preferred_key == "entrepreneurship":
        preferred_display = "independent work"
    elif preferred_key == "specialist":
        preferred_display = "specialist work"
    else:
        preferred_display = preferred
    stated = _stated_direction_for_synthesis(executive.get("reader_stated_direction"))
    context_supplied = bool(normalization.get("professional_context_supplied"))
    goal_supplied = bool(executive.get("career_goal_supplied") or normalization.get("goal_supplied"))
    house_data = bool(profile.get("house_data_available") and (report.get("birth_details") or {}).get("time_known", True))
    paragraphs: List[str] = []
    references: List[str] = []
    source_sections: List[str] = []

    # Start from the D1 career ruler, then connect daily work and livelihood
    # rulers. This keeps the narrative anchored in the natal chart.
    anchor_parts = []
    tenth = profile.get("tenth_house") or {}
    tenth_ruler = tenth.get("ruler") or {}
    if house_data and tenth_ruler.get("name"):
        name = str(tenth_ruler["name"])
        placement = _position(tenth_ruler, True)
        role = _ROLES.get(name, "its calculated work theme")
        house_theme = _HOUSE_MEANINGS.get(tenth_ruler.get("house"))
        sentence = f"The D1 career direction is anchored by {placement}, the ruler of the 10th house."
        sentence += f" This brings {role} into {house_theme or 'career and public responsibilities'}"
        anchor_parts.append(sentence + ".")
        references.extend(["ruler:10", "planet:" + re.sub(r"[^a-z0-9]", "", name.casefold())])
        source_sections.extend(["04", "05"])

        for key, label in (("sixth_house", "daily work"), ("second_house", "livelihood"), ("eleventh_house", "professional gains and networks")):
            house = profile.get(key) or {}
            planet = house.get("ruler") or {}
            planet_name = str(planet.get("name") or "")
            if not planet_name or planet_name == name:
                continue
            anchor_parts.append(
                f"The ruler of {label}, {_position(planet, True)}, brings "
                f"{_ROLES.get(planet_name, 'its planetary work theme')} into the same career picture."
            )
            references.extend(["ruler:" + str(house.get("number") or {"sixth_house": 6, "second_house": 2, "eleventh_house": 11}[key]),
                               "planet:" + re.sub(r"[^a-z0-9]", "", planet_name.casefold())])
            if key == "sixth_house":
                source_sections.extend(["04", "07"])
            else:
                source_sections.append("07")
            if len(anchor_parts) >= 3:
                break

    if anchor_parts:
        if stated:
            paragraphs.append(stated)
        paragraphs.append(
            "Three D1 career, daily-work and livelihood anchors frame this question:"
            if len(anchor_parts) >= 3 else
            "The available D1 career anchors frame this question:"
        )
        paragraphs.extend(anchor_parts[:3])
    else:
        available = [
            f"{name} in {body.get('sign')}" + (f", house {body['house']}" if house_data and body.get("house") else "")
            for name in ("Sun", "Moon", "Mercury", "Mars", "Jupiter", "Saturn")
            if (body := bodies.get(name)) and body.get("sign")
        ][:3]
        if available:
            if stated:
                paragraphs.append(stated)
            paragraphs.append(
                "Reliable house rulerships are unavailable, so the synthesis stays with these calculated placements: "
                + "; ".join(available) + "."
            )
            references.extend("planet:" + re.sub(r"[^a-z0-9]", "", name.casefold()) for name in ("Sun", "Moon", "Mercury", "Mars", "Jupiter", "Saturn") if name in bodies)
            source_sections.append("04")
        else:
            paragraphs.append(stated or "The available chart data does not support a detailed natal career synthesis.")

    evidence_paragraphs: List[str] = []
    route_paragraphs: List[str] = []
    qualification_paragraphs: List[str] = []
    practical_paragraphs: List[str] = []

    target_ids = [str(item) for item in normalization.get("target_career_archetypes") or []]
    raw_context = normalization.get("raw_context") or {}
    named_target = any(str(value or "").strip() for value in (
        normalization.get("target_profession"), normalization.get("target_industry"),
        raw_context.get("target_profession"), raw_context.get("desired_profession"),
        raw_context.get("desired_role"), raw_context.get("target_industry"),
    ))
    # Use one field result only when it is relevant to the supplied direction.
    # The field ranking is chart-only; an unrelated top field must not be made
    # to sound like evidence for the reader's preferred route.
    field_cards = fields.get("cards") or []
    field = (
        next((item for item in field_cards if item.get("archetype_id") in target_ids), None)
        if target_ids and named_target else
        None
        if goal_supplied else
        next(iter(field_cards), None)
    )
    if field:
        category = str(field.get("alignment_category") or "")
        category_label = {
            "strong_symbolic_alignment": "a strong symbolic theme",
            "moderate_symbolic_alignment": "a moderate symbolic theme",
            "mixed_indications": "a mixed theme with both support and qualification",
        }.get(category, "an exploratory theme")
        support = next((item for item in field.get("supporting_factors") or [] if item.get("title")), None)
        limitation = next((item for item in field.get("conflicting_factors") or [] if item.get("title")), None)
        support_text = ""
        if support:
            labels = support.get("evidence_labels") or []
            support_text = " One selected support is " + str(support["title"])
            if labels:
                support_text += " (" + str(labels[0]) + ")"
            support_text += "."
        if limitation:
            labels = limitation.get("evidence_labels") or []
            limitation_text = "A qualifying factor is " + str(limitation["title"])
            if labels:
                limitation_text += " (" + str(labels[0]) + ")"
            limitation_text += "; it qualifies the theme rather than ruling it out."
            qualification_paragraphs.append(limitation_text)
        evidence_paragraphs.append(
            (
                f"A separate occupation-field comparison identifies {field.get('title') or 'a chart-derived work theme'} as {category_label}."
                if promotion_preference else
                f"The field comparison identifies {field.get('title') or 'a chart-derived work theme'} as {category_label}."
            )
            + support_text
            + (
                " This describes a broad work area; it does not assess whether a promotion will occur."
                if promotion_preference else
                " Treat this as a direction to investigate alongside your experience and qualifications, not as confirmation of occupational fit."
            )
        )
        references.extend(field.get("calculation_references") or [])
        source_sections.append("03")
    elif goal_supplied or target_ids:
        if promotion_preference and not named_target:
            field_note = (
                "The broad occupation-field comparison is separate from the promotion assessment; it does not count as evidence that a promotion will occur."
            )
        else:
            field_note = (
                "The broad field comparison did not establish a field-specific chart match for your stated direction. Any other field themes in that comparison are general possibilities, not evidence for this route; compare it with your experience and the selected path assessment."
                if field_cards else
                "No field-specific theme met the configured evidence threshold for comparison with your stated direction. This is inconclusive, not a finding that the route is unsuitable."
            )
        evidence_paragraphs.append(
            field_note
        )
        source_sections.append("03")
    else:
        evidence_paragraphs.append(
            "No specific professional field met the configured chart-evidence threshold. This leaves practical options open; it is not a finding that a field or career route is unsuitable."
        )
        source_sections.append("03")

    career_lord_name = str(tenth_ruler.get("name") or "")
    relationships = groups.get("combinations") or []
    career_relationship = next(
        (item for item in relationships if career_lord_name and career_lord_name in (item.get("subjects") or [])),
        None,
    )
    if career_relationship:
        subjects = [str(item) for item in career_relationship.get("subjects") or []]
        relationship_label = " and ".join(subjects) or career_lord_name
        relationship_reading = str(career_relationship.get("interpretation") or "").strip()
        relationship_reading = re.split(
            r"\s+(?:(?:This is a )?same-sign association;|the measured degree gap|"
            r"No separate degree-conjunction cutoff|Both themes concern|Read it together with the placement)",
            relationship_reading,
            maxsplit=1,
            flags=re.I,
        )[0].strip()
        practical_link = str(career_relationship.get("career_implication") or "").strip()
        relationship_detail = (relationship_reading or practical_link).split(". ", 1)[0].strip().rstrip(".")
        qualification_paragraphs.append(
            f"The calculated birth chart links {relationship_label}. "
            + (relationship_detail + ". " if relationship_detail else "")
            + "This is interpretive context, not a separate support rule or an automatic obstruction."
        )
        references.extend(career_relationship.get("calculation_references") or [])
        source_sections.append("05")
    career_condition = next(
        (item for item in groups.get("conditions") or []
         if career_lord_name and career_lord_name in (item.get("subjects") or [])
         and item.get("status") not in {"unavailable", "partial"}),
        None,
    )
    if career_condition:
        qualification_paragraphs.append(
            f"One calculated condition on {career_lord_name} is {career_condition.get('title') or 'a planetary condition'}: "
            + str(career_condition.get("interpretation") or "It qualifies how the career function is expressed.")
            + " Weigh it with the supportive factors; it is not a disqualification."
        )
        references.extend(career_condition.get("calculation_references") or [])
        source_sections.append("05")

    preferred_key = preferred.casefold()
    pathway_cards = groups.get("pathways") or []
    if preferred_key == "entrepreneurship":
        path_ids = {"business_entrepreneurship", "business_expansion"}
    elif promotion_preference:
        path_ids = {"professional_advancement"}
        if (
            "leadership_authority" in achievement_ids
            or "corporate_management_leadership" in current_archetype_ids
            or any(word in preferred_key for word in ("leadership", "management", "manager", "executive", "team lead"))
        ):
            path_ids.add("leadership_authority")
    elif preferred_key == "leadership":
        path_ids = {"leadership_authority", "professional_advancement"}
    elif preferred_key == "specialist":
        path_ids = {"organizational_employment"}
    elif preferred_key == "employment":
        path_ids = {"organizational_employment"}
    else:
        path_ids = set(target_ids)
    selected_paths = [
        card for card in pathway_cards
        if any(str(card.get("id") or "").endswith(":" + target) for target in path_ids)
    ]
    if promotion_preference:
        selected_paths.sort(key=lambda card: (
            0 if str(card.get("id") or "").endswith(":professional_advancement") else 1
        ))
    assessment_ids = (
        ("professional_advancement", "leadership_authority")
        if promotion_preference else
        ("leadership_authority", "professional_advancement")
        if preferred_key == "leadership" else
        ()
    )
    selected_achievement = next((
        item for assessment_id in assessment_ids
        for item in achievement_assessments
        if isinstance(item, dict) and str(item.get("archetype_id") or "") == assessment_id
    ), None)
    achievement_category_labels = {
        "strong_symbolic_alignment": "strong symbolic support under the selected D1 rules",
        "moderate_symbolic_alignment": "moderate symbolic support under the selected D1 rules",
        "mixed_indications": "mixed D1 evidence, with support and qualification both present",
        "limited_conventional_support": "an inconclusive result under the selected D1 rules",
        "insufficient_data": "a result that cannot be assessed reliably from the available chart data",
    }
    if selected_achievement:
        achievement_qualifiers = [
            item for item in selected_achievement.get("contrasting_indicators") or []
            if isinstance(item, dict) and item.get("title")
        ]
        if achievement_qualifiers:
            indicator = achievement_qualifiers[0]
            labels = _unique(
                str(item.get("label") or "").strip()
                for item in indicator.get("evidence") or indicator.get("observed_evidence") or []
                if isinstance(item, dict) and str(item.get("label") or "").strip()
            )
            qualification_text = "The main selected D1 qualification is " + str(indicator["title"])
            if labels:
                qualification_text += ": " + "; ".join(labels[:2])
            qualification_paragraphs.append(
                qualification_text + ". It qualifies the comparison; it does not rule out the stated direction."
            )
            references.extend(indicator.get("calculation_references") or [])
            source_sections.append("05")
    if preferred or promotion_preference:
        if preferred:
            path_text = f"Your stated preference for {preferred_display} remains the practical starting point."
        else:
            path_text = "Your stated direction is promotion and professional growth."
        if preferred_key == "specialist" and selected_paths:
            path_text += " The available chart comparison is broad organizational-work context, not a test of specialist readiness: " + str(selected_paths[0].get("interpretation") or "the selected rules are inconclusive for this route")
        elif promotion_preference and selected_achievement:
            category = str(selected_achievement.get("alignment_category") or "")
            category_text = achievement_category_labels.get(
                category, "an unclassified symbolic result under the selected D1 rules"
            )
            path_text += (
                " The selected D1 professional-advancement comparison is "
                + category_text + "."
            )
            supporting_indicators = [
                item for item in (
                    (selected_achievement.get("matched_indicators") or [])
                    + (selected_achievement.get("partial_indicators") or [])
                )
                if isinstance(item, dict) and item.get("title")
                and item.get("polarity", "support") == "support"
            ]
            supporting_indicators.sort(key=lambda item: (
                {"primary": 0, "secondary": 1, "contextual": 2}.get(str(item.get("priority") or ""), 3),
                -int(item.get("weight") or 0),
            ))
            if supporting_indicators:
                indicator = supporting_indicators[0]
                indicator_evidence = [
                    item for item in indicator.get("evidence") or indicator.get("observed_evidence") or []
                    if isinstance(item, dict) and str(item.get("label") or "").strip()
                ]
                ruler_fact = next((
                    item for item in indicator_evidence if str(item.get("id") or "") == "ruler:10"
                ), None)
                if ruler_fact:
                    ruler_position = re.sub(
                        r"^Calculated house 10 ruler:\s*",
                        "",
                        str(ruler_fact.get("label") or ""),
                        flags=re.I,
                    )
                    path_text += (
                        " Its clearest selected support is the planet ruling the career house, "
                        + ruler_position.rstrip(" .") + "."
                    )
                else:
                    path_text += " Its clearest selected support is " + str(indicator["title"])
                    labels = _unique(str(item.get("label") or "").strip() for item in indicator_evidence)
                    if labels:
                        path_text += ": " + "; ".join(labels[:2])
                    path_text += "."
                references.extend(indicator.get("calculation_references") or [])
                references.extend(str(item.get("id") or "") for item in indicator.get("evidence") or [] if isinstance(item, dict))
            else:
                path_text += " No prominent D1 support was selected; this is inconclusive, not a negative judgment."
            path_text += " This symbolic result does not predict whether a promotion will occur."
        elif promotion_preference and selected_paths:
            # Older stored reports may have pathway interpretations but lack
            # the structured achievement assessment. Use one concise fallback;
            # never repeat identical Advancement and Leadership blocks.
            card = next((item for item in selected_paths if str(item.get("id") or "").endswith(":professional_advancement")), selected_paths[0])
            interpretation = str(card.get("interpretation") or "The selected rules are inconclusive for this direction.")
            path_text += " The available advancement comparison says: " + interpretation
            path_text += " This symbolic reading does not predict whether a promotion will occur."
        elif selected_paths:
            path_text += " The corresponding chart comparison says: " + str(selected_paths[0].get("interpretation") or "The selected rules are inconclusive for this route")
        else:
            path_text += " The report compares specialist, management, executive and independent work as different role structures; the chart does not rank their real-world suitability."
        evidence_paragraphs.append(path_text)
        if not selected_achievement:
            references.extend(ref for card in selected_paths[:1] for ref in card.get("calculation_references") or [])
        source_sections.append("06")
    else:
        route_paragraphs.append(
            "The professional-path comparison describes specialist, management, executive and independent work as different role structures, not as an astrological ranking. Compare each with your experience, qualifications and actual decision authority."
        )
        source_sections.append("06")
    if promotion_preference:
        route_paragraphs = [
            "Your stated aim is promotion and professional growth. Evaluate possible next steps by actual scope, decision authority and the employer's advancement criteria; chart themes do not guarantee promotion."
        ]
    elif goal_supplied or context_supplied:
        route_paragraphs = [
            "Use your stated direction, experience and practical requirements to choose which opportunities you pursue. "
            "Compare actual responsibilities, qualifications, authority and working conditions; chart indications do not establish occupational fit."
        ]
    else:
        route_paragraphs = [
            "Use the chart themes as prompts for researching real work. Compare actual duties, qualifications and working conditions; the chart does not rank occupations."
        ]

    # Add one D9/D10 result and one practical work-condition link, where those
    # calculations exist. Boundary-sensitive divisional factors are excluded.
    divisional_context = report.get("divisional_career_context") or {}
    all_divisional_factors = [item for item in divisional_context.get("factors") or [] if isinstance(item, dict)]
    divisional_factors = [
        item for item in all_divisional_factors
        if isinstance(item, dict) and item.get("status") not in {"unavailable", "division_boundary_sensitive"}
        and not item.get("division_boundary_sensitive")
    ]
    supportive_vargas = [item for item in divisional_factors if item.get("group") == "support"][:1]
    qualifying_vargas = [item for item in divisional_factors if item.get("group") == "tension"][:1]
    if supportive_vargas or qualifying_vargas:
        support_crosscheck_parts = []
        qualification_crosscheck_parts = []
        selected_varga_factors = supportive_vargas + qualifying_vargas
        for item, relation in [
            *((item, "supportive") for item in supportive_vargas),
            *((item, "qualifying") for item in qualifying_vargas),
        ]:
            interpretation = str(item.get("interpretation") or "").strip()
            if interpretation:
                destination = support_crosscheck_parts if relation == "supportive" else qualification_crosscheck_parts
                destination.append(interpretation)
            else:
                destination = support_crosscheck_parts if relation == "supportive" else qualification_crosscheck_parts
                destination.append(
                    f"{item.get('title') or 'A selected D9/D10 factor'} is a {relation} traditional cross-check for the D1 reading."
                )
            references.extend(
                str(evidence.get("id") or evidence.get("calculation_reference") or "")
                for evidence in item.get("evidence") or [] if isinstance(evidence, dict)
            )
        chart_names = _unique(
            "D9" if str(item.get("chart") or "").startswith("D9") else
            "D10" if str(item.get("chart") or "").startswith("D10") else ""
            for item in selected_varga_factors
        )
        if support_crosscheck_parts:
            evidence_paragraphs.append("D9/D10 supportive cross-check: " + " ".join(support_crosscheck_parts))
        if qualification_crosscheck_parts:
            qualification_paragraphs.append("D9/D10 qualification: " + " ".join(qualification_crosscheck_parts))
        birth = report.get("birth_details") or {}
        sensitivity = report.get("birth_time_sensitivity") or {}
        d10_reliability = ""
        if "D10" in chart_names:
            if birth.get("time_known") is False:
                d10_reliability = " Birth time is unknown, so any D10 house-based link remains conditional."
            elif sensitivity.get("status") == "evaluated":
                if sensitivity.get("result") == "birth_time_sensitive":
                    d10_reliability = " Birth-time sensitivity was evaluated; affected D10 house-based conclusions are withheld."
                else:
                    d10_reliability = " D10 house placements were stable in the tested birth-time interval; this is a finite sensitivity check."
            else:
                d10_reliability = " D10 house-based links are conditional because birth-time accuracy was not verified."
        if d10_reliability:
            qualification_paragraphs.append(d10_reliability.strip())
        source_sections.extend(["05", "05D", "05F"])
    else:
        boundary_sensitive = any(
            item.get("status") == "division_boundary_sensitive" or item.get("division_boundary_sensitive")
            for item in all_divisional_factors
        )
        evaluated_factors = [item for item in all_divisional_factors if item.get("status") != "unavailable"]
        if divisional_context.get("status") == "unavailable" or not all_divisional_factors or not evaluated_factors:
            note = "A reliable D9/D10 cross-check was unavailable, so no secondary-chart conclusion is drawn; D1 remains the basis of the reading."
        elif boundary_sensitive and not divisional_factors:
            note = "Boundary-sensitive D9/D10 placements were withheld, so no dependable secondary-chart conclusion is included."
        else:
            note = "The available D9/D10 factors are descriptive only; no selected rule classified them as support or qualification. D1 remains the basis of the reading."
        qualification_paragraphs.append(note)
        source_sections.append("05")

    topic_cards = groups.get("topics") or []
    topic_order = (
        ("topic:employment", "topic:earnings", "topic:relationships") if any(word in preferred_key for word in ("job", "employ", "staff", "organization", "organisation")) else
        ("topic:earnings", "topic:relationships", "topic:employment") if any(word in preferred_key for word in ("business", "independent", "entrepreneur", "freelance")) else
        ("topic:relationships", "topic:employment", "topic:earnings")
    )
    work_topic = next((card for identity in topic_order for card in topic_cards if card.get("id") == identity), None)
    if work_topic:
        practical = str(work_topic.get("career_implication") or "").strip()
        if practical:
            practical_paragraphs.append(
                f"The work-condition evidence centers on {work_topic.get('title') or 'day-to-day responsibilities'}: {practical}"
            )
            references.extend(work_topic.get("calculation_references") or [])
            source_sections.append("07")

    aspiration_text = str(normalization.get("primary_aspiration") or "")
    action_context = (aspiration_text + " " + preferred).casefold()
    if re.search(r"\b(?:promot\w*|advanc\w*|greater responsibility|senior role)\b", action_context):
        practical_paragraphs.append(
            "Practical next step: document measurable results and agree the proposed remit, decision authority, resources and success measures before accepting expanded responsibility."
        )
    elif re.search(r"\b(?:job|employment|employ|career change|career move|new role|overseas|abroad|international)\b", action_context):
        practical_paragraphs.append(
            "Practical next step: prioritize roles that use demonstrated experience, prepare application and interview examples, and confirm written responsibilities, compensation and transition terms before resigning."
        )
    elif re.search(r"\b(?:business|entrepreneur|self.employ|freelance|independent practice)\b", action_context):
        practical_paragraphs.append(
            "Practical next step: test demand with prospective clients, estimate start-up costs and cash flow, and stage commitments until the commercial assumptions are checked."
        )
    else:
        practical_paragraphs.append(
            "Practical next step: compare current opportunities with your experience, required qualifications, working conditions and the evidence employers use to make decisions."
        )

    # Select exact dates already calculated by the event-timing layer. Keep
    # the distinction between the requested decision horizon and forecast span.
    timing = report.get("executive_summary_timing_windows") or {}
    windows = [item for item in timing.get("windows") or [] if isinstance(item, dict) and item.get("date_range")][:2]
    selected_horizon = planning.get("selected_horizon_months") or planning.get("horizon_months")
    forecast_horizon = planning.get("forecast_horizon_months")
    timing_method = (
        "Vimshottari period and transit calculations"
        if (report.get("event_forecast") or {}).get("include_dasha")
        else "calculated transit timing"
    )
    if windows:
        window_text = "; ".join(
            f"{item.get('topic') or 'Career timing'} ({item['date_range']})"
            for item in windows
        )
        horizon_label = f"selected {selected_horizon}-month planning horizon" if selected_horizon else "selected planning horizon"
        timing_sentence = f"For your {horizon_label}, the report identifies {window_text} from {timing_method}."
        timing_sentence += " Use them to plan applications, assess role terms or discuss compensation as appropriate; they do not predict an offer, promotion or pay change. The monthly forecast shows the broader sequence; its labels and these topic-specific windows are different assessments."
    else:
        timing_sentence = "No topic-specific event window was selected for the forecast horizon; the dated monthly contacts remain broader planning context, not event predictions."
    if selected_horizon and forecast_horizon and str(forecast_horizon) != str(selected_horizon):
        timing_sentence += f" Your selected planning horizon is {selected_horizon} months, while the monthly forecast covers {forecast_horizon} months."
    practical_paragraphs.append(timing_sentence)
    raw_context = normalization.get("raw_context") or {}
    ambition_context = " ".join(str(raw_context.get(key) or normalization.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "target_industry", "location_preference",
    )).casefold()
    if re.search(r"\b(?:promot\w*|advanc\w*|greater responsibility|senior role)\b", ambition_context):
        qualification_paragraphs.append(
            "Before accepting advancement, confirm the employer's criteria, decision authority, resources and review measures for the expanded role."
        )
    elif re.search(r"\b(?:overseas|abroad|international|foreign|global|relocat\w*)\b", ambition_context):
        qualification_paragraphs.append(
            "For an overseas move, verify work authorization, sponsorship, relocation costs, written compensation and the long-term progression route."
        )
    elif re.search(r"\b(?:job|employment|employ|career change|career move|new role)\b", ambition_context):
        qualification_paragraphs.append(
            "Before changing roles, verify responsibilities, compensation, working conditions, notice and handover terms, and the route for development."
        )
    else:
        qualification_paragraphs.append(
            "For each opportunity, verify responsibilities, qualifications, compensation, working conditions and the route for development."
        )
    qualification_paragraphs.append(
        "The absence of a selected obstruction is neutral; it is not a blanket positive verdict or a guarantee of career progress."
    )
    source_sections.extend(["08", "10"])
    event_forecast = report.get("event_forecast") or {}
    selected_topics = {str(item.get("topic") or "") for item in windows}
    for event in event_forecast.get("reading") or []:
        if not isinstance(event, dict) or str(event.get("title") or "") not in selected_topics:
            continue
        for highlight in event.get("highlights") or []:
            if not isinstance(highlight, dict):
                continue
            references.extend([highlight.get("window_id")])
            references.extend(highlight.get("source_evidence_ids") or [])
            references.extend((highlight.get("card") or {}).get("source_evidence_ids") or [])
    generic_topics = [topic for topic in selected_topics if topic.startswith("Career contact: Transiting ")]
    for contact in event_forecast.get("contacts") or []:
        if not isinstance(contact, dict):
            continue
        description = " ".join(str(value) for value in (
            "Career contact: Transiting", contact.get("transit_body"), contact.get("relation"),
            "natal", contact.get("target"),
        ) if value)
        if description in generic_topics:
            references.extend([contact.get("id"), *(contact.get("calculation_references") or [])])

    contextual_synthesis_index = None
    if context_supplied:
        if goal_supplied:
            summary_direction = preferred_display or (
                "promotion and professional growth" if promotion_preference else "your stated career direction"
            )
            integration_parts = [
                f"Your stated direction is {summary_direction}. The D1 anchors above provide symbolic context, not a guaranteed outcome."
            ]
            if selected_achievement:
                category = str(selected_achievement.get("alignment_category") or "")
                category_text = achievement_category_labels.get(category, "an unclassified result under the selected D1 rules")
                integration_parts.append("The selected achievement comparison is " + category_text + ".")
                selected_support = next((
                    item for item in selected_achievement.get("matched_indicators") or []
                    if isinstance(item, dict) and item.get("title") and item.get("polarity", "support") == "support"
                ), None)
                if selected_support:
                    integration_parts.append("Its clearest selected support is " + str(selected_support["title"]) + ".")
                elif category in {"limited_conventional_support", "insufficient_data"}:
                    integration_parts.append("This is inconclusive evidence, not a finding that the direction is unsuitable.")
            else:
                integration_parts.append(
                    "The selected route comparison is not conclusive from the available chart evidence."
                )
            goal_windows = _goal_relevant_timing_windows(
                [item for item in (timing.get("windows") or []) if isinstance(item, dict)],
                normalization,
            )
            if goal_windows:
                window = goal_windows[0]
                integration_parts.append(
                    f"The calculated {window.get('topic') or 'career'} period is for planning and review, not a predicted event."
                )
            else:
                integration_parts.append(
                    "No goal-specific timing window was selected; the monthly contacts remain broad planning context, not event promises."
                )
        else:
            integration_parts = [
                "The D1 anchors above offer broad symbolic context for the work context you supplied. No target direction was provided, so this conclusion does not make a goal-specific career comparison."
            ]
        contextual_synthesis_index = len(paragraphs)
        paragraphs.append(collapse_adjacent_duplicate_phrases(" ".join(integration_parts)))

    sections = [
        {
            "title": "A. Your career conclusion", "paragraphs": paragraphs,
            **({"contextual_synthesis_index": contextual_synthesis_index}
               if contextual_synthesis_index is not None else {}),
        },
        {"title": "B. What supports your ambition?", "paragraphs": evidence_paragraphs},
        {"title": "C. What requires attention?", "paragraphs": qualification_paragraphs},
        {"title": "D. Professional directions worth investigating", "paragraphs": route_paragraphs},
        {"title": "E. Your next steps", "paragraphs": practical_paragraphs},
    ]
    for section in sections:
        section["paragraphs"] = [
            collapse_adjacent_duplicate_phrases(str(text))
            for text in section["paragraphs"] if str(text).strip()
        ]
    narrative = [text for section in sections for text in section["paragraphs"]]
    return _record(
        "reader:summary:vedic_integrated_synthesis",
        "Integrated career conclusion",
        narrative,
        _unique(references),
        status="available" if references else "unavailable",
    ) | {"source_sections": _unique(source_sections), "sections": sections}


def _record(identity, title, paragraphs, refs=(), rules=(), status="available"):
    cleaned_paragraphs = [collapse_adjacent_duplicate_phrases(text) for text in paragraphs]
    return {"id": identity, "title": title, "paragraphs": cleaned_paragraphs,
            "calculation_references": _unique(refs), "rule_ids": _unique(rules), "status": status}


def _field_factor(rule: Dict[str, Any]) -> Dict[str, Any]:
    evidence = [item for item in rule.get("evidence") or [] if isinstance(item, dict) and item.get("label")]
    return {
        "rule_id": str(rule.get("rule_id") or ""),
        "title": str(rule.get("title") or "Selected vocational factor"),
        "status": str(rule.get("status") or "unavailable"),
        "evidence": [{"id": item.get("id"), "label": str(item["label"])} for item in evidence],
        "evidence_labels": _unique(item["label"] for item in evidence),
        "traditional_rationale": str(rule.get("traditional_rationale") or ""),
    }


def _western_vocational_context(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    """Build general Western vocation evidence without making it a field verdict."""
    profile = forecast.get("career_profile") or {}
    chart = forecast.get("career_chart") or {}
    birth = report.get("birth_details") or {}
    house_data = bool(profile.get("house_data_available")) and bool(birth.get("time_known", True))
    intro = (
        "This Western vocational reading considers the Midheaven and 10th house for public direction, "
        "the 2nd house for livelihood and resources, and the 6th house for daily work and service. "
        "It also considers calculated aspects involving the Midheaven and relevant house rulers. "
        "These are general chart foundations; the field-specific matches and tensions below explain "
        "why each field appears. Symbolic chart links do not establish ability or real-world suitability."
    )
    if not house_data:
        return {
            "id": "reader:field:vocational_context",
            "title": "Western vocational context",
            "intro": intro,
            "interpretation": (
                "Birth-time-dependent houses and angles are unavailable, so the Midheaven and the "
                "2nd, 6th and 10th houses cannot be used in this reading. The field cards rely only "
                "on the chart factors that can be assessed reliably."
            ),
            "factors": [],
            "calculation_references": [],
            "status": "unavailable",
        }

    factors: List[Dict[str, Any]] = []
    refs: List[str] = []

    def add(identity: str, label: str, context: str, references: List[str]) -> None:
        factors.append({"id": identity, "label": label, "context": context,
                        "calculation_references": _unique(references)})
        refs.extend(references)

    house_specs = (
        (2, "second_house", "livelihood, resources and the value of work"),
        (6, "sixth_house", "daily work, service and working conditions"),
        (10, "tenth_house", "profession, responsibility and public reputation"),
    )
    ruler_names = set()
    for number, key, context in house_specs:
        section = profile.get(key) or {}
        sign = section.get("sign")
        if sign:
            add(f"house:{number}", f"{_ordinal(number)} house in {sign}", context, [f"house:{number}"])
        ruler = section.get("ruler") or {}
        if ruler.get("name"):
            name = str(ruler["name"])
            ruler_names.add(name.casefold())
            label = f"{_ordinal(number)}-house ruler: " + _position(ruler, True)
            add(f"ruler:{number}", label, context + " through its ruler", [f"ruler:{number}", f"planet:{name.casefold()}"])

    mc_sign = profile.get("midheaven_sign")
    if mc_sign:
        add("angle:mc", f"Midheaven in {mc_sign}", "public direction and visibility", ["angle:mc"])
    mc_ruler = profile.get("midheaven_ruler") or {}
    if mc_ruler.get("name"):
        name = str(mc_ruler["name"])
        ruler_names.add(name.casefold())
        add("ruler:mc", "Midheaven ruler: " + _position(mc_ruler, True),
            "the ruler of the public-direction point", ["angle:mc", f"planet:{name.casefold()}"])

    from .career_story import _angle_contacts, _aspect_id

    all_aspects = [item for item in chart.get("aspects") or [] if isinstance(item, dict)]
    all_aspects.extend(_angle_contacts(forecast, report))
    relevant = []
    seen_aspects = set()
    for aspect in all_aspects:
        p1, p2 = str(aspect.get("p1") or ""), str(aspect.get("p2") or "")
        identity = _aspect_id(aspect)
        if identity in seen_aspects:
            continue
        is_midheaven_contact = "midheaven" in {p1.casefold(), p2.casefold()}
        has_career_ruler = bool({p1.casefold(), p2.casefold()} & ruler_names)
        if not (is_midheaven_contact or has_career_ruler):
            continue
        seen_aspects.add(identity)
        relevant.append(aspect)
    relevant.sort(key=lambda item: (float(item.get("orb", 99)), _aspect_id(item)))
    for aspect in relevant[:10]:
        orb = float(aspect.get("orb", 0))
        label = f"{aspect.get('p1')} {aspect.get('type')} {aspect.get('p2')}, orb {orb:.2f} degrees"
        add(_aspect_id(aspect), label,
            "a calculated contact involving the Midheaven or a ruler of the 2nd, 6th or 10th house",
            [_aspect_id(aspect)])

    return {
        "id": "reader:field:vocational_context",
        "title": "Western vocational context",
        "intro": intro,
        "interpretation": (
            "The Midheaven and 10th-house ruler describe the chart's vocational direction in this "
            "symbolic method. The 2nd- and 6th-house rulers add livelihood and daily-work context. "
            "Read these foundations alongside each field's own matched and qualifying factors; they "
            "do not independently identify the best profession."
        ),
        "factors": factors,
        "calculation_references": _unique(refs),
        "status": "available",
    }


_ROLE_FAMILIES_BY_HOUSE = {
    2: "payroll, budgeting, purchasing or resource administration",
    3: "teaching or training, writing, communications or coordination",
    4: "education, public-service or institutional administration",
    5: "learning design, creative content or arts and youth programmes",
    6: "service operations, customer support or daily-work coordination",
    7: "client service, account coordination, consulting or partnerships",
    8: "research, audit, risk review or change support",
    9: "teaching, curriculum support, publishing or specialist learning",
    10: "project or programme coordination, operations or supervised team leadership",
    11: "community and network coordination, partnerships or business development",
    12: "research, editing, remote operations or institutional support",
}


def _western_exploration_guidance(
    profile: Dict[str, Any], report: Dict[str, Any], chart: Dict[str, Any]
) -> Dict[str, Any]:
    """Offer chart-linked work themes to investigate when no field clears threshold."""
    birth = report.get("birth_details") or {}
    if not profile.get("house_data_available") or not birth.get("time_known", True):
        return {
            "title": "Transferable themes to investigate",
            "note": (
                "No field-specific profession met the selected evidence threshold. This does not measure ability; it does not rule out a field. "
                "Reliable house data is unavailable, so the chart cannot support a house-based ranking of work themes. Compare your "
                "actual skills and work samples with roles' qualifications, working conditions and current vacancies."
            ),
            "themes": [],
            "evidence_theme_rows": [],
            "role_families": [],
            "calculation_references": [],
            "status": "unavailable",
        }

    themes = []
    evidence_theme_rows = []
    role_families = []
    references = []
    seen_houses = set()

    # The rows connect existing natal placements to broad work themes. They
    # are not field matches and never contribute to the profession score.
    bodies = {
        str(item.get("name") or "").casefold(): item
        for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
    }
    tenth_ruler = ((profile.get("tenth_house") or {}).get("ruler") or {})
    candidates: List[Dict[str, Any]] = []

    def add_candidate(body: Dict[str, Any], source: str, reference_ids: List[str]) -> None:
        name = str(body.get("name") or "").strip()
        if not name or any(str(item.get("name") or "").casefold() == name.casefold() for item in candidates):
            return
        candidate = dict(body)
        candidate["name"] = name
        candidate["source"] = source
        candidate["reference_ids"] = reference_ids
        candidates.append(candidate)

    if tenth_ruler.get("name"):
        ruler_name = str(tenth_ruler.get("name"))
        add_candidate(
            bodies.get(ruler_name.casefold()) or tenth_ruler,
            "ruler of the 10th house",
            ["ruler:10", "planet:" + ruler_name.casefold()],
        )
    if bodies.get("mercury"):
        add_candidate(bodies["mercury"], "Mercury placement", ["planet:mercury"])
    sixth_house_planets = [
        body for body in (chart.get("bodies") or [])
        if isinstance(body, dict)
        and str(body.get("house") or "").strip().removesuffix(".0") == "6"
    ]
    sixth_house_planets.sort(key=lambda item: (str(item.get("name") or "").casefold() != "moon", str(item.get("name") or "")))
    if sixth_house_planets:
        occupant = sixth_house_planets[0]
        add_candidate(
            occupant,
            "occupies the 6th house",
            ["house:6", "planet:" + str(occupant.get("name") or "").casefold()],
        )
    chart_ruler = profile.get("chart_ruler") or {}
    if chart_ruler.get("name"):
        ruler_name = str(chart_ruler.get("name"))
        add_candidate(
            bodies.get(ruler_name.casefold()) or chart_ruler,
            "chart ruler",
            ["angle:asc", "planet:" + ruler_name.casefold()],
        )

    normalization = report.get("career_normalization") or (report.get("visuals") or {}).get("career_normalization") or {}
    raw_context = normalization.get("raw_context") or {}
    stated_work = " ".join(str(value or "") for value in (
        normalization.get("target_profession"), normalization.get("primary_aspiration"),
        normalization.get("preferred_path"), normalization.get("target_industry"),
        raw_context.get("target_profession"), raw_context.get("desired_profession"),
        raw_context.get("desired_role"), raw_context.get("primary_aspiration"),
    )).casefold()
    translation_goal = any(term in stated_work for term in ("translat", "interpret"))
    language_goal = translation_goal or any(
        term in stated_work
        for term in ("language", "japanese", "english", "french", "spanish", "german", "chinese", "hindi", "arabic")
    )
    teaching_goal = any(term in stated_work for term in ("teach", "instruct", "trainer", "education", "learning department"))

    planet_functions = {
        "sun": "ownership and responsibility",
        "moon": "responsiveness to people and changing needs",
        "mercury": "information handling, explanation and communication",
        "venus": "cooperation and agreements",
        "mars": "initiative and decisive action",
        "jupiter": "learning and wider judgment",
        "saturn": "structure and sustained responsibility",
        "uranus": "experimentation and change",
        "neptune": "imagination and ambiguity",
        "pluto": "depth and significant change",
    }

    def limitation_for(body: Dict[str, Any]) -> str:
        name = str(body.get("name") or "").casefold()
        if translation_goal and body.get("source") == "ruler of the 10th house":
            return "Does not establish suitability for translation or interpreting work."
        if language_goal and name == "mercury":
            return "Does not establish language proficiency or translation accuracy."
        if teaching_goal and (name == "moon" or str(body.get("house") or "") == "6"):
            return "Does not establish teaching qualifications or classroom experience."
        if teaching_goal and name == "mercury":
            return "Does not establish subject expertise or teaching skill."
        return "Does not establish occupational suitability, required skills or qualifications."

    for index, body in enumerate(candidates[:3]):
        name = str(body.get("name") or "")
        sign = str(body.get("sign") or "")
        try:
            placement_house = int(body.get("house"))
        except (TypeError, ValueError):
            placement_house = None
        position = name + (" in " + sign if sign else "")
        if isinstance(placement_house, int):
            position += f", house {placement_house}"
        if body.get("source") == "ruler of the 10th house":
            position += "; ruler of the 10th house"
        elif body.get("source") == "occupies the 6th house":
            position += "; occupies the 6th house"
        function = planet_functions.get(name.casefold(), "the work function associated with this planet")
        sign_theme = _SIGN_WORK_THEMES.get(sign[:1].upper() + sign[1:].lower() if sign else "")
        house_theme = _HOUSE_MEANINGS.get(placement_house)
        if name.casefold() == "mars" and sign_theme and house_theme:
            theme = f"Initiative expressed through {sign_theme}, with links to {house_theme}."
        elif name.casefold() == "mercury" and house_theme:
            theme = f"{function.capitalize()}, expressed through {house_theme}" + (f" and shaped by {sign_theme}." if sign_theme else ".")
        elif name.casefold() == "moon" and placement_house == 6:
            theme = "Responding to changing needs in service and daily work"
            if sign_theme:
                theme += ", alongside " + sign_theme
            theme += "."
        elif name.casefold() == "moon" and house_theme:
            theme = f"Responsiveness to changing needs, connected with {house_theme}" + (f" and {sign_theme}." if sign_theme else ".")
        else:
            theme_parts = [part for part in (function, sign_theme, house_theme) if part]
            theme = "A work theme involving " + ", ".join(theme_parts) + "." if theme_parts else "A broad planetary work theme to explore."
        evidence_theme_rows.append({
            "chart_evidence": position,
            "career_theme": theme,
            "limitation": limitation_for(body),
            "calculation_references": list(body.get("reference_ids") or []),
        })
        references.extend(body.get("reference_ids") or [])

    for title, key, number, context_label in (
        ("Public direction", "tenth_house", 10, "career and public responsibility"),
        ("Daily work", "sixth_house", 6, "service and working routines"),
        ("Livelihood", "second_house", 2, "income and resources"),
    ):
        section = profile.get(key) or {}
        ruler = section.get("ruler") or {}
        if not ruler.get("name"):
            continue
        references.extend([f"ruler:{number}", "planet:" + str(ruler["name"]).casefold()])
        sign_theme = _SIGN_WORK_THEMES.get(str(ruler.get("sign") or ""))
        try:
            placement_house = int(ruler.get("house"))
        except (TypeError, ValueError):
            placement_house = None
        placement_theme = _HOUSE_MEANINGS.get(placement_house) if isinstance(placement_house, int) else None
        components = []
        if sign_theme:
            components.append(sign_theme)
        if placement_theme:
            components.append(placement_theme)
        if not components:
            continue
        theme_text = (
            f"{title}: {ruler['name']} links {context_label} with "
            + " and ".join(components)
            + ". This describes a transferable work theme, not a profession match."
        )
        themes.append(theme_text)
        if isinstance(placement_house, int) and placement_house in _ROLE_FAMILIES_BY_HOUSE and placement_house not in seen_houses:
            seen_houses.add(placement_house)
            role_families.append({
                "title": f"House {placement_house} themes: {placement_theme or context_label}",
                "text": _ROLE_FAMILIES_BY_HOUSE[placement_house],
            })

    note = "No field-specific profession met the selected evidence threshold. This does not measure ability; it does not rule out a field. "
    if evidence_theme_rows:
        note += "The table connects selected calculated placements to transferable work themes; these themes do not raise any field's chart-match result. "
    elif themes:
        note += "The themes below are the strongest available transferable links in the career, daily-work and livelihood houses. "
    else:
        note += "The career-house rulers could not be summarized reliably, so the chart does not support a more specific vocational theme. "
    if role_families:
        note += "Possible role families are prompts to investigate, not confirmed chart matches or recommendations. "
    note += "Compare these chart-derived work themes with actual duties, required qualifications, working conditions and current openings."
    return {
        "title": "Transferable themes and role families to investigate",
        "note": note,
        "themes": themes,
        "evidence_theme_rows": evidence_theme_rows,
        "role_families": role_families,
        "calculation_references": _unique(references),
        "status": "available" if themes or evidence_theme_rows else "unavailable",
    }


def _western_ambition_guidance(report: Dict[str, Any]) -> Dict[str, Any] | None:
    """Build a practical possibilities panel from supplied goals and work evidence."""
    context = report.get("career_normalization") or {}
    if not context.get("professional_context_supplied"):
        return None
    raw = context.get("raw_context") or {}
    current = "" if context.get("context_warnings") else str(raw.get("current_profession") or raw.get("current_job_title") or "").strip()
    if not current and not context.get("context_warnings"):
        history = raw.get("career_history")
        if isinstance(history, list):
            current = next((
                str(item.get("profession") or item.get("job_title") or item.get("title") or "").strip()
                for item in history if isinstance(item, dict) and (item.get("current") is True or item.get("is_current") is True)
                and str(item.get("profession") or item.get("job_title") or item.get("title") or "").strip()
            ), "")
    target_role = str(context.get("target_profession") or "").strip()
    current_industry = str(context.get("current_industry") or "").strip()
    current_responsibilities = str(raw.get("current_responsibilities") or "").strip()
    career_evidence = raw.get("career_evidence") or []
    if isinstance(career_evidence, str):
        career_evidence = [career_evidence]
    career_evidence = [re.sub(r"\s+", " ", str(item)).strip() for item in career_evidence if str(item).strip()]
    years_experience = raw.get("years_experience")
    history_for_matching = "" if context.get("context_warnings") else str(raw.get("career_history") or "")
    experience_text = " ".join([
        current, current_industry, current_responsibilities, *career_evidence,
        history_for_matching,
    ]).casefold()
    experience_basis: List[str] = []
    if current and current.casefold() not in {"unemployed", "between jobs", "job seeker", "not currently working"}:
        current_basis = "Current work: " + current + (f" in {current_industry}" if current_industry else "")
        experience_basis.append(current_basis.rstrip(" .;") + ".")
    elif current_industry:
        experience_basis.append("Stated industry: " + current_industry + ".")
    if years_experience is not None:
        experience_basis.append(f"Experience reported: {years_experience} years.")
    career_stage = str(raw.get("career_stage") or "").strip()
    if career_stage:
        experience_basis.append("Career stage reported: " + career_stage.rstrip(" .;") + ".")
    if current_responsibilities:
        experience_basis.append("Responsibilities reported: " + current_responsibilities[:260].rstrip(" .;") + ("..." if len(current_responsibilities) > 260 else "."))
    if career_evidence:
        experience_basis.extend(
            "Work evidence supplied: " + item[:220].rstrip(" .;") + ("..." if len(item) > 220 else ".")
            for item in career_evidence[:3]
        )
    history = raw.get("career_history")
    history_roles = []
    if isinstance(history, list):
        for item in history:
            if not isinstance(item, dict):
                continue
            if context.get("context_warnings") and (item.get("current") is True or item.get("is_current") is True):
                continue
            role = str(item.get("profession") or item.get("job_title") or item.get("title") or "").strip()
            if role and role.casefold() != current.casefold():
                history_roles.append(role)
    if history_roles:
        experience_basis.append("Earlier roles reported: " + "; ".join(_unique(history_roles)[:3]) + ".")
    elif isinstance(history, str) and history.strip() and not context.get("context_warnings"):
        experience_basis.append("Career history supplied: " + re.sub(r"\s+", " ", history.strip())[:260].rstrip(" .;") + ("..." if len(history) > 260 else "."))
    if not context.get("goal_supplied") and not experience_basis:
        return None
    goal = str(
        context.get("primary_aspiration") or target_role
        or context.get("preferred_path") or ""
    ).strip()
    goal = re.sub(r"\s+", " ", goal).strip(" .;,")
    goal = re.sub(r"\bemplyable\b", "employment", goal, flags=re.I)
    goal = re.sub(r"\ba\s+(?=overseas\b|international\b)", "an ", goal, flags=re.I)
    goal = re.sub(r"^(?:I\s+am\s+)?(?:searching|looking)\s+for\s+", "seeking ", goal, flags=re.I)
    goal = re.sub(
        r"^(?:I\s+)?(?:want|hope|aim|plan|intend)\s+to\s+(?:search|look)\s+for\s+",
        "seeking ", goal, flags=re.I,
    )
    goal = re.sub(r"^(?:I\s+)?want\s+(?:a\s+)?promotion\b", "seeking a promotion", goal, flags=re.I)
    goal = re.sub(r"^(?:I\s+)?want\s+to\s+", "aiming to ", goal, flags=re.I)
    goal = goal[:1].lower() + goal[1:] if goal else ""
    supplied_direction = str((report.get("executive_reading") or {}).get("reader_stated_direction") or "").strip()
    if supplied_direction:
        aim_text = supplied_direction
    elif target_role:
        role_target = target_role[:1].lower() + target_role[1:]
        if not re.match(r"^(?:a|an|the)\s+", role_target, re.I):
            role_target = ("an " if role_target[:1].casefold() in "aeiou" else "a ") + role_target
        aim_text = "You are exploring roles as " + role_target + "."
    elif re.match(r"^seeking\s+", goal, re.I):
        aim_text = "You are " + goal + "."
    elif re.match(r"^aiming to\s+", goal, re.I):
        aim_text = "You are " + goal + "."
    elif goal:
        aim_text = "Your stated direction is " + goal + "."
    elif experience_basis:
        aim_text = "No specific target role was supplied. The possibilities below use the work history and evidence you chose to share."
    else:
        aim_text = "The possibilities below are based on the career context you supplied."

    if not supplied_direction and current and current.casefold() not in {"unemployed", "between jobs", "job seeker", "not currently working"}:
        display_role = current[:1].upper() + current[1:]
        if not re.match(r"^(?:a|an|the)\s+", display_role, re.I):
            display_role = ("an " if display_role[:1].casefold() in "aeiou" else "a ") + display_role
        if target_role:
            aim_text = f"You currently work as {display_role} and are exploring roles as {role_target}."
        elif re.match(r"^seeking\s+", goal, re.I):
            aim_text = f"You are {display_role} {goal}."
        else:
            aim_text = f"You describe your current work as {display_role}. {aim_text}"
    elif not supplied_direction and current and current.casefold() in {"unemployed", "between jobs", "job seeker", "not currently working"} and target_role:
        aim_text = f"You are currently unemployed and exploring roles as {role_target}."
    elif not supplied_direction and current and current.casefold() in {"unemployed", "between jobs", "job seeker", "not currently working"} and re.match(r"^seeking\s+", goal, re.I):
        aim_text = "You are currently unemployed and " + goal + "."

    target_ids = list(context.get("target_career_archetypes") or [])
    current_ids = list(context.get("current_career_archetypes") or [])
    relevant_ids = target_ids or current_ids
    specific_ids = [item for item in relevant_ids if item != "organizational_employment"]
    if not specific_ids and "organizational_employment" in (context.get("career_archetype") or []):
        specific_ids = ["organizational_employment"]

    opportunities: List[str] = []
    raw_goal = " ".join(str(raw.get(key) or "") for key in (
        "primary_aspiration", "preferred_path", "target_profession", "target_industry", "industry", "current_industry",
    )).casefold()
    translation_goal = bool(re.search(r"\b(translat\w*|interpret\w*|locali[sz]\w*)\b", raw_goal))
    software_context = bool(re.search(r"\b(software|programming|developer|coding|technology|technical)\b", str(context.get("current_industry") or raw.get("current_profession") or ""), re.I))
    preferred_learning_org = bool(
        re.search(r"\b(learning|training|education)\b", str(context.get("preferred_path") or ""), re.I)
        and re.search(r"\b(organization|organisation|corporate|employ|department)\b", str(context.get("preferred_path") or ""), re.I)
    )
    experience_opportunities: List[str] = []
    if not translation_goal and re.search(r"\b(software|programming|developer|coding|technology)\b", experience_text):
        experience_opportunities.append(
            "Software development, testing, technical support or documentation roles that match the work samples and responsibilities you reported"
        )
    if re.search(r"\b(teaching|teacher|instruct\w*|train\w*|tutor\w*|classroom|lesson)\b", experience_text):
        experience_opportunities.append(
            "Instruction, tutoring or workplace training in subjects you have actually taught or supported"
        )
    if re.search(r"\b(curriculum|course design|learning content|lesson material|training material)\b", experience_text):
        experience_opportunities.append(
            "Curriculum, course or learning-content development grounded in materials you have created or maintained"
        )
    if re.search(r"\b(project coordinat\w*|program coordinat\w*|programme coordinat\w*|project lead|stakeholder coordinat\w*)\b", experience_text):
        experience_opportunities.append(
            "Project or programme coordination where your supplied experience includes tracking work, deadlines or stakeholders"
        )
    if re.search(r"\b(supervis\w*|manage a team|managed a team|team lead|people manager|staff management)\b", experience_text):
        experience_opportunities.append(
            "Team-lead or supervisory roles with scope comparable to the responsibilities you reported"
        )
    if re.search(r"\b(writ\w*|edit\w*|documentation|content author\w*)\b", experience_text):
        experience_opportunities.append(
            "Writing, editing or technical-documentation work when your supplied examples demonstrate those tasks"
        )
    if re.search(r"\b(client|customer|account management|customer support|client support)\b", experience_text):
        experience_opportunities.append(
            "Client or customer-facing work involving the support or account responsibilities you have already handled"
        )
    if translation_goal:
        opportunities.append(
            "Translation or localization roles serving overseas or international employers; check language proficiency, specialization and work-authorization requirements"
        )
        if software_context:
            opportunities.append(
                "Technical translation or software localization where your software background is relevant; verify both language and technical requirements"
            )
    if preferred_learning_org:
        opportunities.append(
            "Language-learning or training work within an organization's learning department; compare teaching, content and programme-coordination duties"
        )
    opportunities.extend(experience_opportunities)
    if "education_academia" in specific_ids:
        opportunities.extend([
            "Teaching or training in your subject area",
            "Curriculum, lesson-material or learning-content support",
            "Learning-programme or department coordination",
        ])
    for archetype_id in specific_ids:
        if archetype_id == "education_academia":
            continue
        guidance = CAREER_EXPRESSION_GUIDANCE.get(archetype_id) or {}
        opportunities.extend(str(item) for item in guidance.get("role_contexts") or [])
    if "organizational_employment" in (context.get("career_archetype") or []) and specific_ids and not preferred_learning_org:
        opportunities.append("The same work within an established organization or team")
    if (not translation_goal and "education_academia" in specific_ids
            and re.search(r"\b(overseas|abroad|international|foreign|global)\b", raw_goal)):
        opportunities.append(
            "Overseas schools, universities or language programmes; check credential, language and work-authorization requirements"
        )
    opportunities = _unique(opportunities)[:5]
    target_scope = ""
    aspiration_text = str(context.get("primary_aspiration") or "")
    if target_role and aspiration_text:
        stop_words = {"about", "after", "around", "as", "career", "for", "from", "growth", "in", "job", "leadership", "looking", "managerial", "move", "overseas", "promotion", "promoted", "role", "search", "searching", "seeking", "the", "to", "want", "wants", "work", "with"}
        target_terms = {
            token[:5] for token in re.findall(r"[a-z]+", target_role.casefold())
            if token not in stop_words and len(token) > 3
        }
        aspiration_terms = {
            token[:5] for token in re.findall(r"[a-z]+", aspiration_text.casefold())
            if token not in stop_words and len(token) > 3
        }
        if target_terms and aspiration_terms and not target_terms.intersection(aspiration_terms):
            target_role_display = target_role[:1].upper() + target_role[1:]
            target_scope = (
                f"The profession-specific chart comparison follows your named target role, {target_role_display}; "
                "your separate career aspiration shapes the practical options here but is not scored as a second occupation by those rules. "
            )
    if opportunities:
        basis = "your stated goal and experience" if goal and experience_basis else "your stated experience" if experience_basis else "your stated direction"
        note = (
            target_scope + f"These possibilities are drawn from {basis}, not confirmed or ranked by the chart. "
            "Check actual duties, qualifications, work conditions, eligibility and current openings before choosing a path."
        )
    else:
        note = (
            "The context supplied is not specific enough to name adjacent occupations responsibly. Use the work details below to compare real role descriptions, requirements and openings; the chart-derived fields remain a separate symbolic reading."
        )
    if experience_basis and goal:
        title = "Practical possibilities based on your stated goals and experience"
    elif experience_basis:
        title = "Practical possibilities based on your stated experience"
    else:
        title = "Practical possibilities related to your stated direction"
    return {
        "title": title,
        "aim": aim_text,
        "experience_basis": experience_basis,
        "note": note,
        "opportunities": opportunities,
        "status": "available" if opportunities else "context_only",
    }


def _fields(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    assessment = report.get("career_signature_assessment") or {}
    system = str((forecast.get("header") or {}).get("system") or "").lower()
    modern = (report.get("calculation") or {}).get("career_interpretive_tradition") == "modern"
    method = "jyotisha_sidereal_traditional" if system == "vedic" else "western_tropical_modern" if modern else "western_tropical_traditional"
    library = CAREER_SIGNATURE_LIBRARY["methods"][method]["rule_library"]
    tradition = assessment.get("tradition") or (
        "Jyotisha / Vedic sidereal" if system == "vedic" else
        "Western tropical, modern symbolic layer explicitly selected" if modern else
        "Western tropical, traditional rulership"
    )
    ranking = assessment.get("chart_archetype_ranking") or []
    if (not ranking and system in {"vedic", "western"}
            and (assessment.get("chart_archetype_ranking_status") in {None, "calculated"})
            and (forecast.get("career_chart") or {}).get("bodies")):
        # Older stored reports can have the calculated chart but no broad-field
        # ranking. Reuse the same system-specific matcher used by the main
        # assessment instead of leaving Western readers with an empty section.
        ranking = _chart_archetype_ranking(
            library, forecast.get("career_profile") or {}, forecast.get("career_chart") or {},
            report.get("aspects") or [], system, tradition,
        )
    eligible = [item for item in ranking if item.get("archetype_id") != "organizational_employment"
                and item.get("alignment_category") in {"strong_symbolic_alignment", "moderate_symbolic_alignment"}]
    strongest = [item for item in eligible if item["alignment_category"] == "strong_symbolic_alignment"]
    selected = (strongest or eligible)[:5]
    assessed_by_id = {}
    exploratory_ids = set()
    if not selected and system == "western":
        # Western charts can have meaningful, independent field links without
        # meeting the higher strong/moderate career-alignment threshold. Do not
        # turn those links into a positive verdict, but don't hide them either:
        # show only fields with at least two matched rules and two distinct
        # planetary factors, and label them explicitly as exploratory.
        exploratory = []
        for item in ranking:
            key = str(item.get("archetype_id") or "")
            if key == "organizational_employment" or item.get("alignment_category") not in {
                "limited_conventional_support", "mixed_indications",
            }:
                continue
            matched = _assess(
                key, library.get(key) or [], forecast.get("career_profile") or {},
                forecast.get("career_chart") or {}, report.get("aspects") or [],
                system, tradition,
            )
            supporting = [rule for rule in matched.get("evaluated_indicators") or []
                          if rule.get("status") == "matched" and rule.get("polarity") == "support"]
            support_rule_ids = {str(rule.get("rule_id")) for rule in supporting if rule.get("rule_id")}
            support_planets = {
                str(evidence.get("id"))
                for rule in supporting for evidence in rule.get("evidence") or []
                if str(evidence.get("id") or "").startswith("planet:")
            }
            if len(support_rule_ids) >= 2 and len(support_planets) >= 2:
                exploratory.append(item)
                assessed_by_id[key] = matched
                exploratory_ids.add(key)
        selected = exploratory[:5]
    cards = []
    for item in selected:
        key = item["archetype_id"]
        # Reuse the same matcher to retrieve the evidence behind the existing
        # context-free result. This does not calculate positions or rescore it.
        matched = assessed_by_id.get(key) or _assess(
            key, library[key], forecast.get("career_profile") or {}, forecast.get("career_chart") or {},
            report.get("aspects") or [], system, tradition,
        )
        supporting = [rule for rule in matched.get("evaluated_indicators") or []
                      if rule.get("status") in {"matched", "partial"} and rule.get("polarity") == "support"]
        conflicting = [rule for rule in matched.get("evaluated_indicators") or []
                       if rule.get("status") in {"matched", "partial"} and rule.get("polarity") == "tension"]
        non_prominent = [rule for rule in matched.get("evaluated_indicators") or []
                         if rule.get("status") == "non_prominent" and rule.get("polarity") == "support"]
        evidence = [e for rule in supporting for e in rule.get("evidence") or []]
        labels = []
        for e in evidence:
            label, ref = e.get("label"), e.get("id") or ""
            if not label or label in labels:
                continue
            # Ruler evidence already names its placement. Do not immediately
            # repeat the identical planet placement as a second reason.
            planet = ref.split(":")[1] if ref.startswith("planet:") else None
            if planet and any(re.search(r"\b" + re.escape(planet) + r"\b", previous, re.IGNORECASE) for previous in labels):
                continue
            labels.append(label)
        support_factors = [_field_factor(rule) for rule in supporting]
        conflict_factors = [_field_factor(rule) for rule in conflicting]
        non_prominent_factors = [_field_factor(rule) for rule in non_prominent]
        refs = _unique(
            evidence_item.get("id")
            for rule in supporting + conflicting
            for evidence_item in rule.get("evidence") or []
        )
        category = item["alignment_category"]
        if key in exploratory_ids and category == "mixed_indications":
            theme_sentence = (
                "The chart shows both support and tension around " + _FIELD_MEANINGS[key] + ". "
                "This is an exploratory theme because overall support does not reach the stronger field-support threshold."
            )
        elif category == "strong_symbolic_alignment":
            theme_sentence = "A strong chart theme is " + _FIELD_MEANINGS[key] + "."
        elif category == "moderate_symbolic_alignment":
            theme_sentence = "A further chart theme is " + _FIELD_MEANINGS[key] + "."
        elif category == "mixed_indications":
            theme_sentence = "The chart shows both support and tension around " + _FIELD_MEANINGS[key] + "."
        elif key in exploratory_ids:
            theme_sentence = (
                "The clearest available chart links point to " + _FIELD_MEANINGS[key] + ". "
                "This is an exploratory theme because overall support does not reach the stronger field-support threshold."
            )
        else:
            theme_sentence = "A further chart theme is " + _FIELD_MEANINGS[key] + "."
        paragraphs = [
            theme_sentence,
            "Supporting chart links: " + ("; ".join(labels) + "." if labels else "no field-specific support factor matched."),
            "Examples include " + "; ".join(CAREER_EXPRESSION_GUIDANCE[key]["role_contexts"]) + ".",
        ]
        conflict_labels = _unique(
            evidence_item.get("label")
            for rule in conflicting for evidence_item in rule.get("evidence") or []
        )
        paragraphs.append(
            "Qualifying chart links: " + ("; ".join(conflict_labels) + "." if conflict_labels
                                            else "no specific tension matched within the selected field rules.")
        )
        card = _record(
            "reader:field:" + key,
            item["title"],
            paragraphs,
            refs,
            [rule["rule_id"] for rule in supporting + conflicting],
        )
        card.update(archetype_id=key, alignment_category=category)
        card["supporting_factors"] = support_factors
        card["conflicting_factors"] = conflict_factors
        card["non_prominent_factors"] = non_prominent_factors
        card["support_interpretation"] = (
            "These are the field-specific support indicators selected by the Western vocational rules. "
            "They are symbolic chart links, not proof of skill or suitability."
        )
        card["conflict_interpretation"] = (
            "The selected tension indicators qualify this field theme; they do not by themselves rule it out."
            if conflicting else
            "The selected field rules did not identify a specific tension. This does not rule out practical challenges."
        )
        if key in exploratory_ids:
            card["exploratory"] = True
        cards.append(card)
    secondary = [item["title"] for item in eligible if item not in selected]
    western = system == "western"
    vocational_context = _western_vocational_context(forecast, report) if western else None
    ambition_guidance = _western_ambition_guidance(report) if (report.get("career_normalization") or {}).get("professional_context_supplied") else None
    exploration_guidance = (
        _western_exploration_guidance(
            forecast.get("career_profile") or {}, report, forecast.get("career_chart") or {}
        )
        if western and not eligible else None
    )
    intro = (
        "These broad fields come from the birth chart, independently of the profession supplied. "
        "Each field shows the specific traditional factors that support it and any selected rule "
        "that qualifies it. Read the general vocational context separately; no chart match proves "
        "aptitude, qualification, hiring prospects or prosperity. Chart fields are ordered by chart evidence alone. "
        + (
            "The separate practical panel connects supplied goals and work experience with options to investigate; it does not change a chart match."
            if ambition_guidance else ""
        )
        if western else
        "These broad fields come from your birth chart, independently of the profession you supplied. They describe ways the chart's work themes may find expression; they do not promise prosperity or replace the qualifications a field requires."
        + (" The separate practical panel connects supplied goals and work experience with options to investigate; it does not change a chart match." if ambition_guidance else "")
    )
    empty_note = None
    if not cards and exploration_guidance:
        # Keep the legacy note available to downstream consumers; the PDF
        # renders the richer exploration panel instead of duplicating it.
        empty_note = exploration_guidance["note"]
    elif not cards:
        empty_note = (
            "No field-specific theme met the report's evidence threshold. This describes the selected chart rules; "
            "it does not measure ability and does not rule out a field. Use your goals and experience to choose role families "
            "to investigate, then compare their daily tasks, required qualifications, working conditions and current openings."
        )
    return {
        "title": "Career Aptitude and Promising Professional Fields" if western else "Fields where your chart shows promise",
        "intro": intro,
        "vocational_context": vocational_context,
        "ambition_guidance": ambition_guidance,
        "exploration_guidance": exploration_guidance,
        "cards": cards, "secondary_fields": secondary,
        "empty_note": empty_note,
    }


def _goal_practical_considerations(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """Return practical decision checks only when the reader supplied career context."""
    visuals = report.get("visuals") or {}
    executive = report.get("executive_reading") or {}
    context = (
        report.get("career_normalization")
        or visuals.get("career_normalization")
        or executive.get("career_normalization")
        or {}
    )
    if not isinstance(context, dict) or not context.get("professional_context_supplied"):
        return []

    raw = context.get("raw_context") or {}
    if not isinstance(raw, dict):
        raw = {}
    aspiration = str(raw.get("primary_aspiration") or context.get("primary_aspiration") or "").strip()
    preferred = str(raw.get("preferred_path") or context.get("preferred_path") or "").strip()
    target = str(
        raw.get("target_profession") or raw.get("desired_profession") or raw.get("desired_role")
        or raw.get("target_role") or context.get("target_profession") or ""
    ).strip()
    location_preference = str(raw.get("location_preference") or context.get("location_preference") or "").strip()
    direction = " ".join((aspiration, preferred, target, location_preference)).casefold()
    preferred_category = str(context.get("preferred_path_category") or "").casefold()
    achievement_values = context.get("achievement_archetype") or []
    transition_values = context.get("transition_type") or []
    achievement_ids = {str(achievement_values)} if isinstance(achievement_values, str) else {str(value) for value in achievement_values}
    transition_types = {str(transition_values)} if isinstance(transition_values, str) else {str(value) for value in transition_values}

    promotion = (
        "professional_advancement" in achievement_ids
        or "leadership_authority" in achievement_ids
        or preferred_category == "leadership"
        or bool(re.search(r"\b(?:promot\w*|advanc\w*|career\s+(?:grow\w*|progress\w*)|move\s+up|next\s+level)\b", direction))
    )
    job_search = (
        preferred_category == "employment"
        or "job_search" in transition_types
        or bool(re.search(r"\b(?:search\w*|look\w*\s+for|apply\w*|job|employment|career\s+change|translator|interpreter|locali[sz]\w*)\b", direction))
    )
    independent = (
        preferred_category == "entrepreneurship"
        or bool(re.search(r"\b(?:entrepreneur\w*|self[- ]employ\w*|freelanc\w*|independent|own\s+(?:a\s+)?business|start\s+(?:a\s+)?business)\b", direction))
    )
    international = bool(re.search(r"\b(?:overseas|abroad|international|foreign|relocat\w*)\b", direction))
    target_label = target[:100].rstrip(" .;,:")
    target_phrase = f" for {target_label}" if target_label else " for the role or direction you named"

    if promotion:
        return [
            {
                "title": "Promotion criteria and evidence",
                "text": "Ask for the next-level expectations and review date, then compare them with documented results, scope and feedback you can demonstrate.",
            },
            {
                "title": "Authority and support",
                "text": "Before accepting broader responsibility, clarify decision rights, resources, reporting lines and manager or sponsor support, alongside the additional workload.",
            },
            {
                "title": "Recognition and terms",
                "text": "Confirm the title, compensation review, effective date and success measures in writing; treat a timing window as a review point, not evidence that promotion will occur.",
            },
        ]
    if job_search:
        transition_check = (
            " For an overseas or cross-border move, also verify work authorization, sponsorship, relocation costs and any recognition required for your qualifications."
            if international else ""
        )
        return [
            {
                "title": "Role requirements and fit",
                "text": f"Compare current job descriptions{target_phrase} with your experience. Identify required skills, language levels, credentials and work samples, and separate demonstrated strengths from gaps to address.",
            },
            {
                "title": "Applications and interviews",
                "text": "Tailor each application to the stated requirements, prepare concise examples of relevant work, and track responses and interview feedback so the search can adjust to real evidence.",
            },
            {
                "title": "Transition conditions",
                "text": "Before resigning or committing, confirm written duties, compensation, benefits, manager, start date, notice period and handover arrangements." + transition_check,
            },
        ]
    if independent:
        return [
            {
                "title": "Demand and offer",
                "text": "Test the stated service or product with likely customers and look for evidence of willingness to pay and repeat demand before expanding the commitment.",
            },
            {
                "title": "Costs and financial runway",
                "text": "Estimate pricing, delivery time, operating costs and income variability; compare the result with your financial obligations and available runway.",
            },
            {
                "title": "A contained next step",
                "text": "Use a small, reversible trial to assess workload, customer response and delivery quality before leaving other work or making a larger investment.",
            },
        ]

    current = str(raw.get("current_profession") or context.get("current_profession") or "").strip()
    current_phrase = f" from your current work as {current[:80]}" if current else " from your current work"
    return [
        {
            "title": "Requirements and transferable evidence",
            "text": f"Compare actual opportunities{target_phrase} with the experience and results you can show{current_phrase}. Note any credential, skill or portfolio gap that needs evidence.",
        },
        {
            "title": "Working conditions and resources",
            "text": "Check the day-to-day duties, workload, manager support, decision authority, compensation and location against your stated priorities before treating an option as suitable.",
        },
        {
            "title": "Test before committing",
            "text": "Where possible, use a work sample, informational conversation or limited project to check the fit. Base a change on confirmed requirements and terms, not on a symbolic timing window.",
        },
    ]


def _planning(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    monthly = report.get("monthly_forecast") or {}
    months = monthly.get("months") or []
    horizon = (report.get("career_normalization") or {}).get("planning_horizon")
    horizon_months = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}
    requested = horizon_months.get(horizon)
    if requested is None:
        try:
            requested = int(monthly.get("horizon_months") or len(months) or 24)
        except (TypeError, ValueError):
            requested = len(months) or 24
    requested = max(1, int(requested))
    forecast_months = len(months)
    chosen = months[:min(requested, forecast_months)]
    visuals = report.get("visuals") or {}
    roadmap = visuals.get("roadmap") or []
    goal_practical_considerations = _goal_practical_considerations(report)

    def month_bounds(stage: Dict[str, Any], index: int, count: int):
        range_text = str(stage.get("range") or "")
        match = re.search(r"months?\s+(\d+)\D+(\d+)", range_text, re.I)
        if match:
            return int(match.group(1)), int(match.group(2))
        year_match = re.search(r"year\s+(\d+)", range_text, re.I)
        if year_match:
            year = int(year_match.group(1))
            return (year - 1) * 12 + 1, year * 12
        # Older roadmap data can omit numeric ranges. Distribute stages evenly
        # across the selected horizon so the calendar remains usable.
        return (index * requested // max(count, 1) + 1,
                (index + 1) * requested // max(count, 1))

    def month_end(month: Dict[str, Any]) -> str:
        value = month.get("end_date")
        if value:
            return str(value)[:10]
        exclusive = month.get("end_date_exclusive")
        if exclusive:
            try:
                return (date.fromisoformat(str(exclusive)[:10]) - timedelta(days=1)).isoformat()
            except ValueError:
                return str(exclusive)[:10]
        return str(month.get("start_date") or "")[:10]

    phases = []
    if not months:
        decision_calendar = [{
            "period": str(stage.get("quarter") or f"Stage {index + 1}"),
            "range": str(stage.get("range") or ""),
            "date_range": str(stage.get("range") or "No dates assigned"),
            "title": str(stage.get("title") or "Review the next step"),
            "action": str(stage.get("action") or "Review work evidence, opportunities and practical constraints."),
            "evidence": str(stage.get("evidence") or "Work evidence, feedback and a written decision."),
            "timing_highlights": [],
            "additional_timing_count": 0,
            "coverage_note": "No dated monthly astrological forecast is available for this checkpoint.",
        } for index, stage in enumerate(roadmap)]
        return {
            "title": "Career Planning Horizon and Practical Implications",
            "intro": "Use the selected planning horizon as a sequence of practical decision checkpoints.",
            "horizon_months": requested,
            "selected_horizon_months": requested,
            "forecast_horizon_months": 0,
            "horizon_summary": f"Your selected planning horizon is {requested} months. No dated monthly forecast is available to align with it.",
            "calendar_intro": "Use the practical checkpoints below to review evidence and decide what to do next.",
            "goal_practical_considerations": goal_practical_considerations,
            "decision_calendar": decision_calendar,
            "note": "Astrological timing is not available for these planning checkpoints.",
            "phases": [],
        }
    start, end = chosen[0]["start_date"], chosen[-1]["end_date_exclusive"]
    evidence = monthly.get("evidence") or []
    vedic = monthly.get("system") == "vedic"
    periods = [item for item in evidence if item.get("theme") == "period_context" and item.get("level") in {1, 2}]
    transits = [item for item in evidence if item.get("theme") != "period_context"]
    # Boundaries are real Dasha changes and transit sign/contact changes, not
    # invented quarters. Short third-level changes remain in the monthly rows.
    boundaries = {start, end}
    for item in periods:
        for exact in (item["start_utc"], item["end_utc_exclusive"]):
            stamp = exact[:10]
            if start < stamp < end:
                boundaries.add(stamp)
                if exact[11:19] != "00:00:00":
                    following = (date.fromisoformat(stamp) + timedelta(days=1)).isoformat()
                    if following < end:
                        boundaries.add(following)
    for item in transits:
        if not vedic:
            continue
        for stamp in (item["start_date"], (date.fromisoformat(item["end_date"]) + timedelta(days=1)).isoformat()):
            if start < stamp < end:
                boundaries.add(stamp)
    if not vedic:
        boundaries.update(m["start_date"] for m in chosen)
    points = sorted(boundaries)
    bodies = {b["name"]: b for b in (forecast.get("career_chart") or {}).get("bodies") or []}
    contexts = {p["planet"]: p for p in (report.get("career_signature_assessment") or {}).get("career_planet_context") or []}
    houses = bool((forecast.get("career_profile") or {}).get("house_data_available"))
    for i, (left, right) in enumerate(zip(points, points[1:]), 1):
        active_periods = [p for p in periods if p["start_utc"][:10] < right and p["end_utc_exclusive"][:10] >= left]
        # A period ending exactly at midnight on the boundary belongs only to
        # the preceding phase. An intraday change is shown as a transition day.
        active_periods = [p for p in active_periods if p["end_utc_exclusive"] > left + "T00:00:00+00:00"]
        active_transits = [t for t in transits if t["start_date"] < right and t["end_date"] >= left]
        main = _unique(p["lord"] for p in active_periods if p["level"] == 1)
        sub = _unique(p["lord"] for p in active_periods if p["level"] == 2)
        title = (" / ".join(main) + (" - " + " / ".join(sub) if sub else "") + " period") if main else "Changing transit emphasis"
        paragraphs = []
        if main or sub:
            for level, label in ((1, "Main period"), (2, "Subperiod")):
                for p in active_periods:
                    if p["level"] != level:
                        continue
                    name = p["lord"]
                    text = label + ": " + name + ", highlighting " + _ROLES.get(name, "the planet's natal themes") + "."
                    if name in bodies:
                        text += " In your birth chart, " + _position(bodies[name], houses) + "."
                        if houses and bodies[name].get("house") in _HOUSE_MEANINGS:
                            text += " This places the period's emphasis on " + _HOUSE_MEANINGS[bodies[name]["house"]] + "."
                    context = contexts.get(name) or {}
                    if level == 2:
                        condition = (context.get("dignity_assessment") or {}).get("sign_status")
                        if condition in {"own_sign", "exaltation_sign", "moolatrikona"}:
                            text += " Its supportive natal sign condition adds steadiness to this theme."
                        elif condition == "debilitation_sign":
                            text += " Its natal sign condition is demanding, which qualifies the ease of this period. Read any offsetting combinations described earlier alongside it."
                        if (context.get("advanced_assessments") or {}).get("combustion", {}).get("classification") == "combust":
                            text += " Its natal closeness to the Sun ties this theme to questions of authority and independence."
                    text += " This period has a calculated link with career-related houses." if p.get("career_linked") else " No direct career-house link is confirmed for this period."
                    paragraphs.append(text)
            changes = sorted({p["start_utc"] for p in active_periods if p["start_utc"][:10] == left
                              and p["start_utc"][11:19] != "00:00:00"})
            if changes:
                paragraphs.append("A period changes during " + _date(left) + "; the monthly section shows the periods on both sides of the change.")
        seen = set()
        for item in active_transits:
            key = (item["transit_body"], item.get("moon_relative_house"), item.get("transit_sign"), item.get("theme")) if vedic else (item["transit_body"], item.get("target"), item.get("relation"))
            if key in seen:
                continue
            seen.add(key)
            if vedic and item.get("moon_relative_house"):
                paragraphs.append(item["transit_body"] + " is in the " + _ordinal(item["moon_relative_house"]) + " sign from your birth Moon. " +
                                  ("This adds a supportive transit theme." if item["theme"] == "growth" else "This adds pressure and calls for patience." if item["theme"] == "review" else "Its tone is not rated."))
            else:
                relation = str(item.get("relation") or "contact")
                paragraphs.append(item["transit_body"] + " forms " + ("an " if relation == "opposition" else "a ") + relation + " with " + ("natal " if not vedic else "") + str(item.get("target")) + ". " +
                                  ("This is a demanding contact." if item["theme"] == "review" else "Read this alongside the natal career themes."))
        helpful = any(t["theme"] in {"growth", "development"} for t in active_transits)
        pressure = any(t["theme"] == "review" for t in active_transits)
        paragraphs.append(
            "The phase combines an opening for development with continuing pressure. It is a mixed interval rather than a clear period of ease." if helpful and pressure else
            "The transit emphasis is consolidation and adjustment. The Dasha describes the theme in focus; it does not turn this into a prediction of loss." if pressure and vedic and active_periods else
            "The transit emphasis is consolidation and adjustment." if pressure else
            "The transit emphasis supports development in the areas described above." if helpful else
            "No clear supportive or demanding transit theme is confirmed in this phase."
        )
        refs = [p["id"] for p in active_periods] + [t["id"] for t in active_transits]
        if not refs:
            paragraphs = ["Reliable astrological timing is unavailable for this interval. No dated career conclusion is assigned."]
        phase = _record("reader:phase:" + str(i), title, paragraphs, refs, status="available" if refs else "unavailable")
        phase.update(start_date=left, end_date=(date.fromisoformat(right) - timedelta(days=1)).isoformat())
        phases.append(phase)
    timing_method_note = (
        "This view combines Vimshottari period changes with Jupiter and Saturn transits."
        if vedic and periods else
        "This view uses calculated Jupiter and Saturn transits. Dasha periods are not included in this planning view."
        if vedic and transits else
        "This view uses calculated career transit contacts."
        if transits else
        "Reliable dated contacts are unavailable for this horizon."
    )
    forecast_start = str(months[0].get("start_date") or start)[:10]
    forecast_end = month_end(months[-1])
    forecast_label = f"{forecast_months} months ({_date(forecast_start)} to {_date(forecast_end)})"
    if requested == forecast_months:
        horizon_summary = f"Your selected planning horizon and dated monthly forecast both cover {requested} months ({_date(forecast_start)} to {_date(forecast_end)})."
    elif requested < forecast_months:
        horizon_summary = (
            f"Your selected planning horizon is {requested} months; the dated monthly forecast covers {forecast_label}. "
            f"This decision calendar focuses on the first {requested} months. The remaining forecast months are extra timing context, not additional planning commitments."
        )
    else:
        horizon_summary = (
            f"Your selected planning horizon is {requested} months; dated monthly forecast coverage is {forecast_label}. "
            f"Use the remaining part of the planning horizon for practical reviews; it has no month-by-month astrological timing in this report."
        )

    decision_calendar = []
    shown_phase_titles = set()
    for index, stage in enumerate(roadmap):
        first_month, last_month = month_bounds(stage, index, len(roadmap))
        first_month = max(1, first_month)
        last_month = min(requested, max(first_month, last_month))
        covered_start = months[first_month - 1] if first_month <= forecast_months else None
        covered_end = months[last_month - 1] if last_month <= forecast_months else None
        fully_covered = bool(covered_start and covered_end and last_month <= forecast_months)
        date_label = (
            f"{_date(str(covered_start.get('start_date'))[:10])} to {_date(month_end(covered_end))}"
            if fully_covered else str(stage.get("range") or f"Months {first_month}-{last_month}")
        )
        matching = []
        if covered_start and covered_end:
            stage_start = str(covered_start.get("start_date") or "")[:10]
            stage_end = month_end(covered_end)
            for phase in phases:
                if phase.get("status") != "available":
                    continue
                if phase.get("start_date", "") <= stage_end and phase.get("end_date", "") >= stage_start:
                    paragraphs = phase.get("paragraphs") or []
                    explanation = " ".join(str(paragraphs[0] if paragraphs else "").split())
                    if len(explanation) > 220:
                        explanation = explanation[:219].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
                    matching.append({
                        "date_range": f"{_date(phase['start_date'])} to {_date(phase['end_date'])}",
                        "title": phase.get("title") or "Calculated timing phase",
                        "summary": explanation,
                        "_start_date": phase.get("start_date") or "",
                        "_paragraphs": paragraphs,
                    })
            if matching:
                stage_starting = [item for item in matching if stage_start <= item.get("_start_date", "") <= stage_end]
                highlight = (stage_starting or matching)[0]
                title = str(highlight.get("title") or "Calculated timing phase")
                paragraphs = highlight.pop("_paragraphs", [])
                highlight.pop("_start_date", None)
                period_block = next((
                    str(value) for value in paragraphs
                    if str(value).startswith(("Main period:", "Subperiod:"))
                ), "")
                period_sentences = [
                    sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", period_block)
                    if sentence.strip()
                ][:2]
                transit_sentence = next((str(value) for value in paragraphs if " is in the " in str(value) and " from your birth Moon" in str(value)), "")
                if title in shown_phase_titles:
                    explanation = transit_sentence or "This period continues through this checkpoint; the monthly forecast tracks shorter changes."
                else:
                    explanation = period_sentences[0] if period_sentences else transit_sentence
                    if not explanation:
                        explanation = highlight.get("summary") or "Calculated timing context is available for this checkpoint."
                if len(explanation) > 220:
                    sentence_end = max(explanation.rfind(". ", 0, 220), explanation.rfind("! ", 0, 220), explanation.rfind("? ", 0, 220))
                    if sentence_end >= 100:
                        explanation = explanation[:sentence_end + 1]
                    else:
                        explanation = explanation[:216].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
                highlight["summary"] = explanation
                matching = [highlight, *matching[1:]]
                shown_phase_titles.add(title)
        decision_calendar.append({
            "period": str(stage.get("quarter") or f"Stage {index + 1}"),
            "range": str(stage.get("range") or f"Months {first_month}-{last_month}"),
            "date_range": date_label,
            "title": str(stage.get("title") or "Review the next step"),
            "action": str(stage.get("action") or "Review current evidence, available opportunities and practical constraints."),
            "evidence": str(stage.get("evidence") or "Work evidence, feedback and a written decision."),
            "timing_highlights": matching[:1],
            "additional_timing_count": max(0, len(matching) - 1),
            "coverage_note": (
                "Calculated timing context is available for this checkpoint."
                if fully_covered and matching else
                "The monthly forecast covers these dates, but no phase-specific timing evidence is available for this checkpoint."
                if fully_covered else
                "This practical checkpoint extends beyond the dated monthly forecast; no astrological timing is assigned to the uncovered part."
            ),
        })
    return {
        "title": "Career Planning Horizon and Practical Implications",
        "horizon_months": requested,
        "selected_horizon_months": requested,
        "forecast_horizon_months": forecast_months,
        "intro": "Use your selected planning horizon as a practical decision calendar. " + timing_method_note + " Dated astrology is context for review, not a reason to wait for or expect an event.",
        "horizon_summary": horizon_summary,
        "calendar_intro": "At each checkpoint, compare real work evidence, opportunity requirements and personal constraints, then choose whether to continue, adjust or pause.",
        "goal_practical_considerations": goal_practical_considerations,
        "forecast_coverage": f"Dated monthly forecast: {_date(forecast_start)} to {_date(forecast_end)} ({forecast_months} months).",
        "note": "Timing highlights below summarize selected calculated phases. The monthly forecast retains the detailed month-by-month contacts and interpretation; no date promises a job, promotion or pay change.",
        "decision_calendar": decision_calendar,
        "phases": phases,
    }


def build_career_reader_content(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    fields = _fields(forecast, report)
    planning = _planning(forecast, report)
    profile = forecast.get("career_profile") or {}
    houses = bool(profile.get("house_data_available"))
    is_western = str((forecast.get("header") or {}).get("system") or "").casefold() == "western"
    ruler = (profile.get("tenth_house") or {}).get("ruler") or {}
    groups = (report.get("career_inferences") or {}).get("groups") or {}
    summary = []
    if is_western:
        paragraphs, refs = _western_direction_summary(forecast, report)
        summary.append(_record("reader:summary:direction", "The natal pattern behind your career direction", paragraphs, refs))
    elif houses and ruler.get("name"):
        name = ruler["name"]
        text = "Your career house is ruled by " + name + ", placed in " + str(ruler.get("sign"))
        if ruler.get("house"):
            text += ", house " + str(ruler["house"])
        text += ". The central work theme is " + _ROLES.get(name, "the work themes described earlier") + "."
        if ruler.get("house") in _HOUSE_MEANINGS:
            text += " Its placement directs that theme towards " + _HOUSE_MEANINGS[ruler["house"]] + "."
        summary.append(_record("reader:summary:direction", "Your central career direction", [text], ["ruler:10", "planet:" + name.lower()]))
    else:
        summary.append(_record("reader:summary:direction", "Your central career direction", ["The available planetary positions describe broad work themes. Reliable career-house information is unavailable, so a precise house-based direction is left open."], status="unavailable"))
    if fields["cards"]:
        if is_western:
            paragraphs, refs = _western_field_summary(fields)
            summary.append(_record("reader:summary:fields", "Career fields and their chart evidence", paragraphs, refs))
        else:
            text = "Across the strongest field themes, the common thread is " + "; ".join(
                _FIELD_MEANINGS[c["archetype_id"]] for c in fields["cards"][:2]
            ) + ". "
            text += "These themes can appear within your existing industry as well as in another field. A field label describes a kind of work or sector, not necessarily a specific job title."
            summary.append(_record("reader:summary:fields", "Where these themes may prosper", [text], [ref for c in fields["cards"] for ref in c["calculation_references"]]))
    for identity, title in (
        ("conditions", "What supports progress and what complicates it"),
        ("crosschecks", "How D9, D10 and yogas qualify the picture"),
    ):
        chosen = []
        if identity == "conditions":
            chosen = [c for c in groups.get("conditions") or [] if c["id"].startswith(("retrograde:", "combustion:"))]
            chosen += list(groups.get("nodes") or [])[:2]
        else:
            chosen = list(groups.get("divisional") or [])
            chosen += [c for c in groups.get("yogas") or [] if c.get("status") != "partial"][:2]
        if chosen:
            # These are existing, verified inferences, not new interpretations
            # of a partial yoga or a boundary-sensitive divisional placement.
            paragraphs = [
                (str(c.get("title")) + ": " if str(c.get("id") or "").startswith(("retrograde:", "combustion:")) and c.get("title") else "")
                + c["interpretation"]
                for c in chosen
            ]
            summary.append(_record("reader:summary:" + identity, title, paragraphs,
                                   [ref for c in chosen for ref in c.get("calculation_references") or []]))
    if is_western:
        paragraphs, refs = _western_livelihood_summary(forecast, report)
        summary.append(_record("reader:summary:livelihood", "Financial houses and work responsibilities", paragraphs, refs,
                               status="available" if houses else "unavailable"))
    elif houses:
        parts, refs = [], []
        for key, label, house in (("second_house", "Income and accumulated resources", 2), ("eleventh_house", "Gains and professional networks", 11)):
            p = (profile.get(key) or {}).get("ruler") or {}
            if p.get("name"):
                parts.append(label + " are linked with " + _position(p, houses) + ". This brings in " + _ROLES.get(p["name"], "its planetary theme") + ".")
                refs.extend(["ruler:" + str(house), "planet:" + p["name"].lower()])
        if parts:
            parts.append("These links describe how livelihood is framed in the chart. They do not estimate a salary or date an increase in earnings.")
            summary.append(_record("reader:summary:livelihood", "Income and professional gains", parts, refs))
    if is_western:
        paragraphs, refs, status = _western_timing_summary(planning, report)
        summary.append(_record("reader:summary:timing", "Timing across the selected horizon", paragraphs, refs, status=status))
    elif planning["phases"]:
        first = planning["phases"][0]
        next_period = next((p for p in planning["phases"][1:] if p["title"] != first["title"]), None)
        text = "The opening phase is the " + first["title"] + ". " if first["calculation_references"] else "No reliable career timing contact is available at the start of this window. "
        if next_period:
            text += "From " + _date(next_period["start_date"]) + ", the sequence reaches the " + next_period["title"] + ". "
        text += "The dated planning section explains how the emphasis changes. The monthly transit labels rate only that part of the timing picture; they are not an overall verdict on your career."
        refs = first["calculation_references"] + (next_period["calculation_references"] if next_period else [])
        summary.append(_record("reader:summary:timing", "The coming period", [text], refs, status="available" if refs else "unavailable"))
    reading_paragraphs = [
        "This report interprets the birth details you supplied through " + ("Vedic astrology. The birth chart gives the main career themes; D9 and D10 add detail where the birth time supports their use." if report.get("is_vedic") else "Western astrology. The birth chart gives the main career themes; the dated contacts show how those themes come into focus."),
        "Read the strengths and pressures together. The dates describe changing themes, and career outcomes remain open.",
    ]
    if not (report.get("birth_details") or {}).get("time_known", True):
        reading_paragraphs.insert(1, "Birth time is unknown, so house-based career conclusions and precise personal timing are left out.")
    elif not houses:
        reading_paragraphs.insert(1, "Your birth-time information does not support a dependable house-based reading. The report therefore keeps the career direction broad.")
    reading_note = {"title": "About your reading", "paragraphs": reading_paragraphs}
    if is_western:
        reading_note = {
            "title": "Methodology, Calculation Notes and Optional Practices",
            "paragraphs": reading_paragraphs,
            "subsections": [
                *_western_methodology_subsections(report),
                _optional_practices_subsection(report),
            ],
        }
    elif str((forecast.get("header") or report.get("header") or {}).get("system") or "").casefold() == "vedic":
        reading_note = {
            "title": "Methodology, Calculation Notes and Optional Practices",
            "paragraphs": reading_paragraphs,
            "subsections": [
                *_vedic_methodology_subsections(report),
                _vedic_optional_practices_subsection(report),
            ],
        }
    closing_conclusion = _western_closing_conclusion(forecast, report, fields) if is_western else None
    vedic_synthesis = _vedic_closing_synthesis(forecast, report, fields, planning) if not is_western else None
    rendered_summary = closing_conclusion if closing_conclusion else summary
    summary_intro = (
        "A focused conclusion on your D1 career direction, selected professional paths, supporting and qualifying factors, D9/D10 context, and calculated timing. It is symbolic guidance, not a prediction or measure of ability."
        if not is_western else
        "The conclusion below prioritizes the chart factors for your stated direction, names any selected qualification, and turns the reading into practical checks. It is symbolic context, not a measure of ability or a prediction."
    )
    if vedic_synthesis:
        rendered_summary = [vedic_synthesis]
    return {
        "version": CAREER_READER_VERSION, "fields": fields, "planning": planning,
        "summary": {"title": "Detailed Career Synthesis",
                    "intro": summary_intro,
                    "cards": rendered_summary,
                    "synthesis": vedic_synthesis},
        "reading_note": reading_note,
    }


def reader_records(reader: Dict[str, Any]) -> List[Dict[str, Any]]:
    field_cards = []
    vocational_context = (reader.get("fields") or {}).get("vocational_context")
    if isinstance(vocational_context, dict):
        context_record = dict(vocational_context)
        context_record["paragraphs"] = [
            str(vocational_context.get("intro") or ""),
            str(vocational_context.get("llm_interpretation") or vocational_context.get("interpretation") or ""),
            *[str(item.get("label") or "") for item in vocational_context.get("factors") or []],
        ]
        context_record["rule_ids"] = []
        field_cards.append(context_record)
    exploration = (reader.get("fields") or {}).get("exploration_guidance")
    if isinstance(exploration, dict):
        field_cards.append({
            "id": "reader:field:exploration-guidance",
            "title": str(exploration.get("title") or "Transferable themes to investigate"),
            "paragraphs": [
                str(exploration.get("note") or ""),
                *[str(text) for text in exploration.get("themes") or []],
                *[
                    "Chart evidence: " + str(item.get("chart_evidence") or "")
                    + "; career theme: " + str(item.get("career_theme") or "")
                    + "; limitation: " + str(item.get("limitation") or "")
                    for item in exploration.get("evidence_theme_rows") or []
                    if isinstance(item, dict)
                ],
                *[str(item.get("title") or "") + ": " + str(item.get("text") or "")
                  for item in exploration.get("role_families") or []],
            ],
            "calculation_references": _unique([
                *(exploration.get("calculation_references") or []),
                *[
                    reference
                    for item in exploration.get("evidence_theme_rows") or []
                    if isinstance(item, dict)
                    for reference in item.get("calculation_references") or []
                ],
            ]),
            "status": str(exploration.get("status") or "available"),
            "rule_ids": [],
        })
    for card in reader["fields"]["cards"]:
        record = dict(card)
        paragraphs = list(card.get("paragraphs") or [])
        if paragraphs and card.get("llm_interpretation"):
            paragraphs[0] = card["llm_interpretation"]
        if len(paragraphs) > 1 and (card.get("llm_support_interpretation") or card.get("support_interpretation")):
            paragraphs.insert(2, str(card.get("llm_support_interpretation") or card.get("support_interpretation") or ""))
        if len(paragraphs) > 4 and (card.get("llm_conflict_interpretation") or card.get("conflict_interpretation")):
            paragraphs.insert(5, str(card.get("llm_conflict_interpretation") or card.get("conflict_interpretation") or ""))
        record["paragraphs"] = paragraphs
        field_cards.append(record)
    summary_cards = []
    for card in reader["summary"]["cards"]:
        # Context-only recommendations (for example, roles derived from the
        # reader's supplied experience) belong in the PDF, but are not claims
        # about calculated chart facts. Keep them out of the chart evidence
        # contract so integrity validation does not require astrology refs.
        if card.get("status") == "context_only":
            continue
        record = dict(card)
        record["paragraphs"] = [
            *[str(text) for text in card.get("paragraphs") or []],
            *([str(card["llm_interpretation"])] if card.get("llm_interpretation") else []),
        ]
        summary_cards.append(record)
    synthesis = (reader.get("summary") or {}).get("synthesis")
    if isinstance(synthesis, dict) and not any(
        str(card.get("id") or "") == str(synthesis.get("id") or "") for card in summary_cards
    ):
        record = dict(synthesis)
        record["paragraphs"] = [str(text) for text in synthesis.get("paragraphs") or []]
        summary_cards.append(record)
    return [*field_cards, *reader["planning"]["phases"], *summary_cards]


def validate_career_reader_content(reader: Dict[str, Any], forecast: Dict[str, Any], report: Dict[str, Any]) -> None:
    from copy import deepcopy

    def differing_paths(left: Any, right: Any, path: str = "reader", limit: int = 20) -> List[str]:
        """Return structural paths only; never include customer prose in logs."""
        differences: List[str] = []

        def visit(a: Any, b: Any, current: str) -> None:
            if len(differences) >= limit:
                return
            if isinstance(a, dict) and isinstance(b, dict):
                for key in sorted(set(a) | set(b), key=str):
                    child = f"{current}.{key}"
                    if key not in a or key not in b:
                        differences.append(child)
                    else:
                        visit(a[key], b[key], child)
                    if len(differences) >= limit:
                        break
            elif isinstance(a, list) and isinstance(b, list):
                if len(a) != len(b):
                    differences.append(f"{current}.length")
                for index, (item_a, item_b) in enumerate(zip(a, b)):
                    visit(item_a, item_b, f"{current}[{index}]")
                    if len(differences) >= limit:
                        break
            elif a != b:
                differences.append(current)

        visit(left, right, path)
        return differences

    deterministic = deepcopy(reader)
    fields = deterministic.get("fields") or {}
    fields.pop("llm_model", None)
    vocational_context = fields.get("vocational_context") or {}
    vocational_context.pop("llm_interpretation", None)
    for card in fields.get("cards") or []:
        for key in ("llm_interpretation", "llm_support_interpretation", "llm_conflict_interpretation"):
            card.pop(key, None)
    summary_cards = ((deterministic.get("summary") or {}).get("cards") or [])
    section_11_llm_ids = {
        "reader:summary:section11:career_conclusion",
        "reader:summary:section11:requires_attention",
    }
    for card in summary_cards:
        llm_interpretation = card.pop("llm_interpretation", None)
        llm_contextual_synthesis = card.pop("llm_contextual_synthesis", None)
        if llm_contextual_synthesis:
            from .career_report_llm import (
                _checked_section_11_contextual_synthesis,
                _section_11_contextual_synthesis_source,
            )

            source = _section_11_contextual_synthesis_source(report)
            if _checked_section_11_contextual_synthesis(llm_contextual_synthesis, source) != llm_contextual_synthesis:
                # This paragraph is optional LLM wording. Drop it and keep the
                # deterministic conclusion so a rejected rewrite cannot make a
                # chart-consistent report fail to render.
                llm_contextual_synthesis = None
        if llm_interpretation:
            section_11_card = str(card.get("id") or "") in section_11_llm_ids
            if not section_11_card and (card.get("status") != "available" or not card.get("calculation_references")):
                raise ValueError("Career reader summary interpretation has no available chart evidence.")
            from .career_report_llm import _has_section_09_calculation_label, _verified_symbolic_phrase

            source = " ".join(str(text) for text in card.get("paragraphs") or [])
            checked = _verified_symbolic_phrase(
                llm_interpretation,
                [{"evidence": [{"label": source}]}],
                "",
                1100,
            )
            if (
                checked != llm_interpretation
                or not 35 <= len(llm_interpretation.split()) <= 45
                or _has_section_09_calculation_label(llm_interpretation)
                or (not section_11_card and re.search(r"\bsupport(?:ing|ive)?\b", source, re.I)
                    and not re.search(r"\bsupport(?:ing|ive)?\b", llm_interpretation, re.I))
                or (not section_11_card and re.search(r"\bqualifying\b", source, re.I)
                    and not re.search(r"\b(?:qualif\w*|condition|tension)\b", llm_interpretation, re.I))
                or (not section_11_card and re.search(r"\breview-oriented theme\b", source, re.I)
                    and not re.search(r"\breview\b", llm_interpretation, re.I))
                or (not section_11_card and "exploratory theme" in source.casefold()
                    and "exploratory" not in llm_interpretation.casefold())
            ):
                raise ValueError("Career reader summary interpretation adds unsupported chart claims.")
    synthesis_sections = (((deterministic.get("summary") or {}).get("synthesis") or {}).get("sections") or [])
    for section in synthesis_sections:
        llm_contextual_synthesis = section.pop("llm_contextual_synthesis", None)
        if not llm_contextual_synthesis:
            continue
        from .career_report_llm import (
            _checked_section_11_contextual_synthesis,
            _section_11_contextual_synthesis_source,
        )

        source = _section_11_contextual_synthesis_source(report)
        if _checked_section_11_contextual_synthesis(llm_contextual_synthesis, source) != llm_contextual_synthesis:
            # Fall back to the deterministic synthesis if stored LLM wording
            # no longer passes the current evidence and context checks.
            llm_contextual_synthesis = None
    rebuilt = build_career_reader_content(forecast, report)
    if deterministic != rebuilt:
        logger.warning(
            "CAREER_READER_SOURCE_MISMATCH system=%s differing_paths=%s",
            str((forecast.get("header") or {}).get("system") or "unknown"),
            differing_paths(deterministic, rebuilt),
        )
        raise ValueError("Career reader sections disagree with the calculated chart and timing evidence.")
