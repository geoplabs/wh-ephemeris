"""Career-forecast product orchestrator.

Builds a natal career profile from vocation, work-style, discipline, income,
and routine indicators, plus a shared 24-month transit and period timeline.
Vedic dasha periods add timing context when the birth time is known.
"""

from datetime import date, datetime, timezone
from math import isfinite
from typing import Any, Dict, List, Optional, Tuple

from .natal_full import build_viewmodel
from .products_common import body, dasha_timing, house_sign, nodes, occupants, ref
from ..constants import sign_name_from_lon
from ..dignities import RULERS
from ..career_timing import _select_vedic_period_chain
from ..divisional_charts import (
    assess_birth_time_sensitivity,
    build_vedic_divisional_charts,
)


SIGN_WORK_THEMES = {
    "Aries": "initiative, autonomy, and decisive action",
    "Taurus": "steady progress, practical results, and resource-building",
    "Gemini": "communication, information, and varied responsibilities",
    "Cancer": "care, stewardship, and responsiveness to people",
    "Leo": "creative leadership, visibility, and recognition for contribution",
    "Virgo": "analysis, service, and improving processes",
    "Libra": "negotiation, collaboration, and balancing different needs",
    "Scorpio": "research, confidentiality, and work involving depth or change",
    "Sagittarius": "learning, teaching, publishing, and broader perspectives",
    "Capricorn": "structure, accountability, and long-range progress",
    "Aquarius": "systems, networks, and unconventional problem-solving",
    "Pisces": "imagination, compassion, and adaptable or creative work",
}

PLACEMENT_WORK_THEMES = {
    "Sun": "ownership, leadership, and visible contribution",
    "Moon": "public needs, care, and responsiveness",
    "Mercury": "communication, analysis, and coordination",
    "Venus": "diplomacy, design, and collaboration",
    "Mars": "initiative, execution, and competition",
    "Jupiter": "learning, teaching, mentoring, and growth",
    "Saturn": "organization, accountability, and sustained effort",
    "Uranus": "innovation, independence, and systems change",
    "Neptune": "imagination, compassion, and work with ambiguity",
    "Pluto": "research, influence, and transformation",
    "TrueNode": "ambition and unfamiliar work",
    "Rahu": "ambition and unfamiliar work",
    "Chiron": (
        "healing-oriented support, mentoring, and learning through challenging "
        "experiences"
    ),
}

HOUSE_WORK_CONTEXT = {
    1: "self-direction and personal visibility",
    2: "income, resources, and personal values",
    3: "communication, coordination, and practical learning",
    4: "foundations, property, and work close to home",
    5: "creative output, teaching, and performance",
    6: "service, operations, and repeatable routines",
    7: "clients, partnerships, and negotiation",
    8: "research, risk, and shared resources",
    9: "education, publishing, and wider markets",
    10: "public responsibility, leadership, and career direction",
    11: "teams, networks, and larger organizations",
    12: "behind-the-scenes work, institutions, and confidential matters",
}


LONG_REFLECTIONS = {
    "vocation": (
        "For a fuller reflection, identify two roles that fit these themes and "
        "compare their day-to-day responsibilities with your experience and goals."
    ),
    "work_style": (
        "You can test this in practice by noting which tasks hold your attention "
        "and which working conditions help you do them well."
    ),
    "discipline": (
        "Review the plan periodically and adjust the pace to your real workload "
        "and available support."
    ),
    "timing": (
        "Vimshottari periods, when listed, are a traditional timing framework "
        "for reflection and do not guarantee a career outcome."
    ),
    "income_and_routine": (
        "Revisit both choices as responsibilities or financial needs change, "
        "using practical information alongside these chart themes."
    ),
}


SHORTENING_MARKERS = (
    " Use these as role-fit themes:",
    " Choose projects that let you apply these preferences",
    " Build progress through clear milestones",
    " As a practical check,",
    " Use that as a reflection prompt",
    " Compare this theme with the tasks and responsibilities",
    " Ground compensation choices in your actual needs",
)


TONE_REPLACEMENTS = {
    "warm": (
        (" emphasizes ", " highlights "),
        (" points to motivation around ", " can reflect motivation around "),
        (" offers a broad direction cue around ", " can offer a broad direction cue around "),
        ("Build progress through ", "You can build progress through "),
        (" is omitted because ", " is not included because "),
        ("Use these as role-fit themes:", "You can use these as role-fit themes:"),
    ),
    "direct": (
        (" emphasizes ", " supports "),
        (" points to motivation around ", " shows motivation around "),
        (" offers a broad direction cue around ", " suggests "),
        (" adds a public-direction theme of ", " supports "),
        (
            "Use these as role-fit themes: compare them with the work you enjoy, "
            "the skills you have built, and the responsibilities you want next.",
            "Compare these role-fit themes with your skills and preferred responsibilities.",
        ),
        (
            "Choose projects that let you apply these preferences while building "
            "skills valued in your field.",
            "Choose projects that use these preferences and build valued skills.",
        ),
        (
            "Build progress through clear milestones, steady practice, and regular "
            "feedback; this is a planning cue, not a promise of delay or success.",
            "Use clear milestones, steady practice, and feedback. This is a planning cue, not a promise.",
        ),
    ),
}


def _apply_narrative_options(
    narrative: Dict[str, str], options: Optional[Dict[str, Any]]
) -> Dict[str, str]:
    """Apply advertised style options without changing chart-derived facts."""
    options = options or {}
    tone = options.get("tone", "professional")
    length = options.get("length", "medium")
    formatted = {}

    for section, original in narrative.items():
        text = original
        if length == "short":
            for marker in SHORTENING_MARKERS:
                marker_at = text.find(marker)
                if marker_at >= 0:
                    text = text[:marker_at].rstrip()
                    break
        elif length == "long":
            reflection = LONG_REFLECTIONS.get(section)
            if reflection:
                text = f"{text} {reflection}"

        for old, new in TONE_REPLACEMENTS.get(tone, ()):
            text = text.replace(old, new)
        formatted[section] = text

    return formatted


def _join(items: List[str]) -> str:
    values = [item for item in items if item]
    if len(values) < 2:
        return values[0] if values else ""
    if len(values) == 2:
        return f"{values[0]} and {values[1]}"
    return f"{', '.join(values[:-1])}, and {values[-1]}"


def _sign_theme(sign: Optional[str]) -> Optional[str]:
    return SIGN_WORK_THEMES.get(sign) if sign else None


def _placement_themes(names: List[str]) -> str:
    themes = list(
        dict.fromkeys(
            PLACEMENT_WORK_THEMES[name]
            for name in names
            if name in PLACEMENT_WORK_THEMES
        )
    )
    unthemed = list(
        dict.fromkeys(
            name for name in names if name not in PLACEMENT_WORK_THEMES
        )
    )
    if unthemed:
        themes.append(f"no separate career theme is assigned to {_join(unthemed)}")
    return "; ".join(themes)


def _house_ruler(
    vm: Dict[str, Any], house_num: int, house_data_available: bool
) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    sign = house_sign(vm, house_num) if house_data_available else None
    ruler_name = RULERS.get(sign) if sign else None
    return sign, ruler_name, body(vm, ruler_name) if ruler_name else None


def _ruler_context(
    ruler_name: Optional[str],
    ruler: Optional[Dict[str, Any]],
    house_data_available: bool,
) -> str:
    if not ruler_name or not ruler:
        return ""

    ruler_sign = ruler.get("sign")
    planet_theme = PLACEMENT_WORK_THEMES.get(
        ruler_name, f"{ruler_name.lower()}-related work"
    )
    sign_theme = _sign_theme(ruler_sign)
    placement = f"{ruler_name} in {ruler_sign}" if ruler_sign else ruler_name
    ruler_house = ruler.get("house") if house_data_available else None
    if ruler_house:
        context = HOUSE_WORK_CONTEXT.get(ruler_house)
        if context:
            placement += f" (house {ruler_house}, {context})"

    if sign_theme:
        return (
            f"Its ruler, {placement}, links this area with {planet_theme}; "
            f"its sign adds {sign_theme}."
        )
    return f"Its ruler, {placement}, links this area with {planet_theme}."


def _occupant_context(
    house_label: str,
    names: List[str],
) -> str:
    if not names:
        return (
            f"No planets occupy the {house_label} house; this is common and does "
            "not mean that the related area is absent. Read its sign and ruler instead."
        )
    occupant_label = "Chart placements" if "Chiron" in names else "Planets"
    return (
        f"{occupant_label} in the {house_label} house add these career themes: "
        f"{_placement_themes(names)}."
    )


def _profile_house_section(
    sign: Optional[str],
    ruler: Optional[Dict[str, Any]],
    house_occupants: List[str],
    house_data_available: bool,
) -> Dict[str, Any]:
    return {
        "sign": sign,
        "ruler": ref(ruler, include_house=house_data_available),
        "occupants": house_occupants,
    }


def _factor_label(name: str, placement: Optional[Dict[str, Any]]) -> Optional[str]:
    if not placement:
        return None
    result = name
    if placement.get("sign"):
        result += f" in {placement['sign']}"
    if placement.get("house"):
        result += f" (house {placement['house']})"
    return result


def _career_insights(
    profile: Dict[str, Any],
    narrative: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Return concise, evidence-linked interpretations for report composition."""
    tenth = profile.get("tenth_house") or {}
    ruler = tenth.get("ruler") or {}
    midheaven = profile.get("midheaven_sign")
    vocation_factors = []
    if tenth.get("sign"):
        vocation_factors.append(f"10th house in {tenth['sign']}")
    if ruler:
        vocation_factors.append(_factor_label("10th-house ruler", ruler))
    if midheaven:
        vocation_factors.append(f"Midheaven in {midheaven}")

    second = profile.get("second_house") or {}
    eleventh = profile.get("eleventh_house") or {}
    sixth = profile.get("sixth_house") or {}
    sun = profile.get("sun") or {}
    saturn = profile.get("saturn") or {}
    mercury = profile.get("mercury") or {}
    work_factors = [
        item
        for item in (
            _factor_label("Sun", sun),
            _factor_label("6th-house ruler", sixth.get("ruler")),
            _factor_label("Mercury", mercury),
        )
        if item
    ]
    resource_factors = [
        item
        for item in (
            f"2nd house in {second['sign']}" if second.get("sign") else None,
            _factor_label("2nd-house ruler", second.get("ruler")),
            f"11th house in {eleventh['sign']}" if eleventh.get("sign") else None,
            _factor_label("Saturn", saturn),
        )
        if item
    ]

    insights = []
    if vocation_factors:
        ruler_theme = PLACEMENT_WORK_THEMES.get(ruler.get("name"), "")
        sign_theme = _sign_theme(tenth.get("sign"))
        strength_parts = [value for value in (sign_theme, ruler_theme) if value]
        insights.append(
            {
                "theme": "Career direction and public contribution",
                "supporting_chart_factors": vocation_factors,
                "interpretation": narrative.get("vocation", ""),
                "potential_strength": (
                    "May support work that combines "
                    + " with ".join(strength_parts)
                    + "."
                    if strength_parts
                    else "May offer a useful theme to compare with work experience."
                ),
                "potential_challenge": (
                    "When collaboration and complex work meet, clarify ownership, "
                    "confidentiality, and how decisions will be made."
                ),
                "practical_implication": (
                    "Compare two target roles by their day-to-day tasks, decision "
                    "rights, and the skills you can demonstrate."
                ),
            }
        )
    if work_factors:
        work_sign_theme = _sign_theme(sun.get("sign"))
        sixth_sign_theme = _sign_theme(sixth.get("sign"))
        work_themes = [value for value in (work_sign_theme, sixth_sign_theme) if value]
        insights.append(
            {
                "theme": "Work style and daily execution",
                "supporting_chart_factors": work_factors,
                "interpretation": narrative.get("work_style", ""),
                "potential_strength": (
                    "May favor daily work that combines "
                    + " with ".join(dict.fromkeys(work_themes))
                    + "."
                    if work_themes
                    else "May help identify preferred tasks and working conditions."
                ),
                "potential_challenge": (
                    "If the role carries varied information or repeated coordination, "
                    "protect time for focused follow-through."
                ),
                "practical_implication": (
                    "Track which recurring tasks energize you and which conditions "
                    "help you finish them reliably."
                ),
            }
        )
    if resource_factors:
        saturn_theme = _sign_theme(saturn.get("sign"))
        income_theme = _sign_theme(second.get("sign"))
        resource_themes = [value for value in (income_theme, saturn_theme) if value]
        insights.append(
            {
                "theme": "Resources and longer-term development",
                "supporting_chart_factors": resource_factors,
                "interpretation": narrative.get("income_and_routine", "")
                + " "
                + narrative.get("discipline", ""),
                "potential_strength": (
                    "May support steady progress through "
                    + " and ".join(dict.fromkeys(resource_themes))
                    + "."
                    if resource_themes
                    else "May provide a prompt for reviewing sustainable work goals."
                ),
                "potential_challenge": (
                    "Long-range goals can become difficult to assess when success "
                    "measures or financial boundaries are unclear."
                ),
                "practical_implication": (
                    "Set one measurable development goal and one compensation "
                    "checkpoint using real market and personal information."
                ),
            }
        )
    return insights


def build_career_forecast(
    chart_input: Dict[str, Any],
    name: Optional[str] = None,
    place_label: Optional[str] = None,
    include_dasha: bool = True,
    include_remedies: bool = True,
    options: Optional[Dict[str, Any]] = None,
    professional_context: Optional[Dict[str, Any]] = None,
    *, as_of_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Build a career profile, suppressing time-dependent claims when needed."""
    as_of = as_of_date or datetime.now(timezone.utc).date()
    time_known = bool(chart_input.get("time_known", True))
    vm = build_viewmodel(
        chart_input,
        name=name,
        place_label=place_label,
        include_interpretation=True,
        include_remedies=include_remedies,
        # Compute dasha once below so timing failures can return a clear
        # unavailable status instead of failing the complete career report.
        include_dasha=False,
    )
    core = {**vm["core_chart"], "bodies": [dict(item) for item in vm["core_chart"].get("bodies") or []]}
    vm = {**vm, "core_chart": core}
    is_vedic = str(chart_input.get("system") or "").casefold() == "vedic"
    if is_vedic:
        # Reuse the calculated node's opposite point in all report views,
        # including house occupants and birth-time sensitivity sampling.
        rahu, ketu = nodes(vm)
        if ketu and not body(vm, "Ketu"):
            node_body = body(vm, "TrueNode") or body(vm, "MeanNode") or body(vm, "Rahu") or {}
            core["bodies"].append({
                "name": "Ketu", "lon": ketu["longitude"], "sign": ketu["sign"],
                "house": ketu.get("house"), "retro": ketu.get("retro"),
                "lat": -float(node_body.get("lat", 0.0) or 0.0),
                "speed": node_body.get("speed", node_body.get("speed_lon")),
            })
    time_sensitivity = (
        assess_birth_time_sensitivity(chart_input, core)
        if is_vedic and time_known
        else {
            "status": "unavailable" if not time_known else "not_evaluated",
            "reason": (
                "Birth time is marked unknown; angle and house sensitivity cannot be assessed."
                if not time_known else
                "A clock time was supplied and is used for point-time angles and houses, but its accuracy was not specified. Sensitivity was not checked because no uncertainty interval was supplied."
            ),
            "uncertainty_minutes": None,
            "sample_count": 0,
            "charts": {},
        }
        if is_vedic else {
            "status": "not_applicable",
            "reason": "D1/D9/D10 birth-time sensitivity checks apply to Jyotisha charts only.",
            "charts": {},
        }
    )
    d1_sensitivity = (time_sensitivity.get("charts") or {}).get("d1") or {}
    d1_house_stable = (
        d1_sensitivity.get("house_placements_stable") is not False
        and d1_sensitivity.get("ascendant_stable") is not False
    )
    house_rows = core.get("houses") or []
    house_data_available = bool(
        time_known and d1_house_stable and len(house_rows) == 12
        and {item.get("num") for item in house_rows if isinstance(item, dict)} == set(range(1, 13))
        and all(isinstance(item, dict) and isinstance(item.get("cusp_lon"), (int, float))
                and isfinite(item["cusp_lon"]) for item in house_rows)
    )

    sun = body(vm, "Sun")
    saturn = body(vm, "Saturn")
    angles = core.get("angles") or {}
    mc = angles.get("mc") if house_data_available else None
    mc = mc if isinstance(mc, (int, float)) and isfinite(mc) else None
    mc_sign = sign_name_from_lon(mc) if mc is not None else None
    mc_ruler_name = RULERS.get(mc_sign) if mc_sign else None
    mc_ruler = body(vm, mc_ruler_name) if mc_ruler_name else None
    asc = angles.get("ascendant") if house_data_available else None
    asc = asc if isinstance(asc, (int, float)) and isfinite(asc) else None
    ascendant_sign = sign_name_from_lon(asc) if asc is not None else None
    chart_ruler_name = RULERS.get(ascendant_sign) if ascendant_sign else None
    chart_ruler = body(vm, chart_ruler_name) if chart_ruler_name else None

    first_sign, first_ruler_name, first_ruler = _house_ruler(
        vm, 1, house_data_available
    )
    second_sign, second_ruler_name, second_ruler = _house_ruler(
        vm, 2, house_data_available
    )
    fifth_sign, fifth_ruler_name, fifth_ruler = _house_ruler(
        vm, 5, house_data_available
    )
    tenth_sign, tenth_ruler_name, tenth_ruler = _house_ruler(
        vm, 10, house_data_available
    )
    sixth_sign, sixth_ruler_name, sixth_ruler = _house_ruler(
        vm, 6, house_data_available
    )
    seventh_sign, seventh_ruler_name, seventh_ruler = _house_ruler(
        vm, 7, house_data_available
    )
    ninth_sign, ninth_ruler_name, ninth_ruler = _house_ruler(
        vm, 9, house_data_available
    )
    eleventh_sign, eleventh_ruler_name, eleventh_ruler = _house_ruler(
        vm, 11, house_data_available
    )
    twelfth_sign, twelfth_ruler_name, twelfth_ruler = _house_ruler(
        vm, 12, house_data_available
    )

    first_occupants = occupants(vm, 1) if house_data_available else []
    fifth_occupants = occupants(vm, 5) if house_data_available else []
    tenth_occupants = occupants(vm, 10) if house_data_available else []
    second_occupants = occupants(vm, 2) if house_data_available else []
    sixth_occupants = occupants(vm, 6) if house_data_available else []
    seventh_occupants = occupants(vm, 7) if house_data_available else []
    ninth_occupants = occupants(vm, 9) if house_data_available else []
    eleventh_occupants = occupants(vm, 11) if house_data_available else []
    twelfth_occupants = occupants(vm, 12) if house_data_available else []
    # Preserve the calculated ruler, sign and occupants for every house so the
    # career matcher can assess documented multi-house relationships (including
    # houses 3, 4 and 8) without recalculating the chart.
    career_houses = {}
    for house_number in range(1, 13):
        house_sign_name, _house_ruler_name, house_ruler = _house_ruler(
            vm, house_number, house_data_available
        )
        career_houses[str(house_number)] = _profile_house_section(
            house_sign_name,
            house_ruler,
            occupants(vm, house_number) if house_data_available else [],
            house_data_available,
        )

    career_planet_positions = {}
    for item in vm["core_chart"].get("bodies") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        career_planet_positions[str(item["name"])] = {
            "name": str(item["name"]),
            "sign": item.get("sign"),
            "house": item.get("house") if house_data_available else None,
            "retro": item.get("retro"),
            "longitude": item.get("lon"),
            "ecliptic_latitude": item.get("lat", item.get("ecliptic_latitude")),
            "speed_longitude": item.get("speed", item.get("speed_lon")),
        }
    if chart_input.get("system") == "vedic":
        rahu_position, ketu_position = nodes(vm)
        if rahu_position:
            rahu_body = body(vm, "TrueNode") or body(vm, "MeanNode") or body(vm, "Rahu") or {}
            career_planet_positions["Rahu"] = {
                **rahu_position,
                "house": rahu_position.get("house") if house_data_available else None,
                "source_body": rahu_body.get("name", "TrueNode"),
                "longitude": rahu_position.get("longitude", rahu_body.get("lon")),
                "ecliptic_latitude": rahu_body.get("lat", rahu_body.get("ecliptic_latitude")),
                "speed_longitude": rahu_position.get("speed_longitude") if rahu_position.get("speed_longitude") is not None else rahu_body.get("speed", rahu_body.get("speed_lon")),
            }
        if ketu_position:
            career_planet_positions["Ketu"] = {
                **ketu_position,
                "house": ketu_position.get("house") if house_data_available else None,
                "source_body": f"Opposite of calculated {rahu_body.get('name', 'lunar node')}",
                "longitude": ketu_position.get("longitude"),
                "ecliptic_latitude": -float(rahu_body.get("lat", 0.0) or 0.0),
                "speed_longitude": ketu_position.get("speed_longitude") if ketu_position.get("speed_longitude") is not None else rahu_body.get("speed", rahu_body.get("speed_lon")),
            }

    dasha_requested = bool(include_dasha)
    dasha_eligible = (
        dasha_requested
        and chart_input.get("system") == "vedic"
        and time_known
    )
    # Calculate the widest horizon supported by the report once. The content
    # builder filters these existing Vimshottari periods to the user's horizon.
    timing = dasha_timing(chart_input, window_days=365 * 3 + 1, max_periods=512, as_of_date=as_of) if dasha_eligible else []
    current_chain = _select_vedic_period_chain(timing, as_of)
    current = current_chain[0] if current_chain else None

    limitations: List[str] = []
    if not time_known:
        limitations.append(
            "Birth time is unknown: house and angle career indicators, house "
            "occupants, D9/D10 Ascendants and houses, and Vimshottari dates are omitted."
        )
    elif is_vedic and not d1_house_stable:
        limitations.append(
            "The supplied birth-time uncertainty changes the D1 Ascendant sign or a D1 house placement. "
            "Affected house-based career conclusions are omitted; D9/D10 chart details are separately marked by their sensitivity results."
        )
    elif is_vedic and time_sensitivity.get("status") != "evaluated":
        limitations.append(
            str(time_sensitivity.get("reason") or "Birth-time sensitivity for D1/D9/D10 Ascendants and houses was not evaluated.")
        )
    elif not house_data_available:
        limitations.append(
            "House and angle data is unavailable, so house-based career "
            "interpretations are omitted."
        )
    requested_ayanamsha = (chart_input.get("options") or {}).get("ayanamsha")
    if chart_input.get("system") == "western" and requested_ayanamsha:
        limitations.append(
            f"The requested ayanamsha '{requested_ayanamsha}' is not used: "
            "Western charts are calculated with the tropical zodiac."
        )
    if dasha_requested and chart_input.get("system") != "vedic":
        limitations.append(
            "Vimshottari timing is available only for Vedic chart inputs."
        )
    elif dasha_eligible and not timing:
        limitations.append(
            "No Vimshottari periods are available for the supplied chart and "
            "three-year timing window."
        )

    sun_sign = sun.get("sign") if sun else None
    sun_theme = _sign_theme(sun_sign)
    saturn_sign = saturn.get("sign") if saturn else None
    saturn_theme = _sign_theme(saturn_sign)

    if not house_data_available:
        sun_summary = (
            f"The Sun in {sun_sign} offers a broad direction cue around "
            f"{sun_theme}. Use that as a reflection prompt alongside your "
            "skills and work experience."
            if sun_sign and sun_theme
            else "Sign-based career cues are limited for the supplied chart."
        )
        vocation = (
            "House-based vocation analysis is omitted because reliable house "
            "and angle data is unavailable. " + sun_summary
        )
        work_style = (
            f"The Sun in {sun_sign} points to motivation around {sun_theme}. "
            "Compare this theme with the tasks and responsibilities where you "
            "do your best work."
            if sun_sign and sun_theme
            else "Use your observed strengths and work preferences to guide role choices."
        )
    else:
        vocation_parts: List[str] = []
        if tenth_sign:
            vocation_parts.append(
                f"The 10th house in {tenth_sign} emphasizes "
                f"{_sign_theme(tenth_sign)}."
            )
        ruler_sentence = _ruler_context(
            tenth_ruler_name, tenth_ruler, house_data_available
        )
        if ruler_sentence:
            vocation_parts.append(ruler_sentence)
        if mc_sign:
            vocation_parts.append(
                f"The Midheaven in {mc_sign} adds a public-direction theme of "
                f"{_sign_theme(mc_sign)}."
            )
        if tenth_occupants:
            vocation_parts.append(_occupant_context("10th", tenth_occupants))
        else:
            vocation_parts.append(_occupant_context("10th", []))
        vocation_parts.append(
            "Use these as role-fit themes: compare them with the work you enjoy, "
            "the skills you have built, and the responsibilities you want next."
        )
        vocation = " ".join(vocation_parts)

        work_style_parts: List[str] = []
        if sun_sign and sun_theme:
            work_style_parts.append(
                f"The Sun in {sun_sign} points to motivation around {sun_theme}."
            )
        else:
            work_style_parts.append(
                "Use your observed strengths and preferred responsibilities as "
                "work-style cues."
            )
        work_style_parts.append(
            "Choose projects that let you apply these preferences while building "
            "skills valued in your field."
        )
        work_style = " ".join(work_style_parts)

    if saturn and saturn_sign and saturn_theme:
        saturn_house = saturn.get("house") if house_data_available else None
        house_clause = ""
        if saturn_house:
            house_context = HOUSE_WORK_CONTEXT.get(saturn_house)
            if house_context:
                house_clause = f" In house {saturn_house}, this connects with {house_context}."
        discipline = (
            f"Saturn in {saturn_sign} frames development through {saturn_theme}."
            f"{house_clause} Build progress through clear milestones, steady "
            "practice, and regular feedback; this is a planning cue, not a promise "
            "of delay or success."
        )
    else:
        discipline = (
            "Saturn placement is unavailable, so no chart-specific discipline "
            "theme can be offered. Set a manageable learning goal and review it "
            "regularly."
        )

    if not house_data_available:
        income_and_routine = (
            "Birth time or house data is unavailable, so the 2nd-house income "
            "and 6th-house routine readings are omitted. Ground compensation "
            "choices in your actual needs and build a repeatable routine around "
            "your current responsibilities."
        )
    else:
        second_context = (
            f"The 2nd house in {second_sign} brings a resource-building lens of "
            f"{_sign_theme(second_sign)}. "
            if second_sign and _sign_theme(second_sign)
            else "The 2nd-house sign is unavailable. "
        )
        second_context += _ruler_context(
            second_ruler_name, second_ruler, house_data_available
        )
        second_context += " " + _occupant_context("2nd", second_occupants)

        sixth_context = (
            f"The 6th house in {sixth_sign} brings a work-routine lens of "
            f"{_sign_theme(sixth_sign)}. "
            if sixth_sign and _sign_theme(sixth_sign)
            else "The 6th-house sign is unavailable. "
        )
        sixth_context += _ruler_context(
            sixth_ruler_name, sixth_ruler, house_data_available
        )
        sixth_context += " " + _occupant_context("6th", sixth_occupants)
        income_and_routine = (
            f"{second_context.strip()} {sixth_context.strip()} "
            "An empty house does not mean there is no income or work. As a "
            "practical check, set one compensation goal and one sustainable "
            "weekly routine, then compare both with your real constraints."
        )

    if not dasha_requested:
        timing_note = "Dasha timing was not requested for this report."
    elif chart_input.get("system") != "vedic":
        timing_note = (
            "Vimshottari timing is available only for Vedic charts; no dasha "
            "periods are returned for this chart system."
        )
    elif not time_known:
        timing_note = (
            "Dasha timing is omitted because the exact birth time is unknown; "
            "period dates depend on the Moon's position at birth."
        )
    elif current:
        timing_note = (
            f"The current {current.get('lord')} mahadasha runs from "
            f"{current.get('start')} to {current.get('end')}. The overlapping "
            "mahadasha and sub-periods are listed in dasha_timing as timing "
            "context, not as predictions of specific career events."
        )
    elif timing:
        timing_note = (
            "Vimshottari periods are listed in dasha_timing as timing context; "
            "no current mahadasha period was returned."
        )
    else:
        timing_note = (
            "No Vimshottari periods are available for the supplied chart and "
            "three-year timing window."
        )

    highlights: List[str] = []
    if house_data_available and tenth_sign:
        highlights.append(f"10th house in {tenth_sign}: {_sign_theme(tenth_sign)}")
    if house_data_available and tenth_ruler:
        ruler_house = tenth_ruler.get("house")
        placement = f"{tenth_ruler_name} in {tenth_ruler.get('sign')}"
        if ruler_house:
            placement += f" (house {ruler_house})"
        highlights.append(f"10th-house ruler: {placement}")
    if mc_sign:
        highlights.append(f"Midheaven in {mc_sign}: {_sign_theme(mc_sign)}")
    if sun_sign and sun_theme:
        highlights.append(f"Sun in {sun_sign}: motivation around {sun_theme}")

    vedic_extras = vm.get("vedic_extras")
    if vedic_extras:
        vedic_extras = dict(vedic_extras)
        if dasha_eligible and current:
            antar = next((period for period in current_chain if period.get("level") == 2), None)
            vedic_extras["current_dasha"] = {
                "maha": current.get("lord"),
                "antar": antar.get("lord") if antar else None,
                "start": current.get("start"),
                "end": current.get("end"),
            }
        else:
            vedic_extras["current_dasha"] = None
        if not time_known:
            vedic_extras["moon_nakshatra"] = None

    narrative = _apply_narrative_options(
        {
            "vocation": vocation,
            "work_style": work_style,
            "discipline": discipline,
            "timing": timing_note,
            "income_and_routine": income_and_routine,
        },
        options,
    )

    supplied_context = {
        key: value
        for key, value in (professional_context or {}).items()
        if value not in (None, "", [])
    }
    if supplied_context:
        context_labels = {
            "current_profession": "current profession",
            "industry": "industry",
            "current_job_title": "current role",
            "career_stage": "career stage",
            "years_experience": "years of experience",
            "primary_aspiration": "stated aspiration",
            "preferred_path": "preferred path",
            "location_preference": "location preference",
            "planning_horizon": "planning horizon",
        }
        supplied_facts = [
            f"{context_labels.get(key, key.replace('_', ' '))}: {value}"
            for key, value in supplied_context.items()
            if key != "career_questions"
        ]
        if supplied_context.get("career_questions"):
            supplied_facts.append(
                "career questions: " + "; ".join(supplied_context["career_questions"])
            )
        narrative["context_alignment"] = (
            "You provided "
            + "; ".join(supplied_facts)
            + ". These details describe your own circumstances. Use the chart themes "
            "as reflection prompts and assess choices against your actual skills, "
            "experience, and market conditions."
        )

    career_profile = {
        "house_data_available": house_data_available,
        "birth_time_sensitivity": time_sensitivity,
        "calculation_method": {
            "zodiac": (core.get("meta") or {}).get("zodiac"),
            "house_system": (core.get("meta") or {}).get("house_system"),
            "ayanamsha": (core.get("meta") or {}).get("ayanamsha"),
            "position_longitude_decimal_places": 4,
        },
        "career_houses": career_houses,
        "career_planet_positions": career_planet_positions,
        "ascendant_sign": ascendant_sign,
        "chart_ruler": ref(chart_ruler, include_house=house_data_available),
        "midheaven_sign": mc_sign,
        "midheaven_ruler": ref(mc_ruler, include_house=house_data_available),
        "first_house": _profile_house_section(
            first_sign, first_ruler, first_occupants, house_data_available
        ),
        "fifth_house": _profile_house_section(
            fifth_sign, fifth_ruler, fifth_occupants, house_data_available
        ),
        "tenth_house": _profile_house_section(
            tenth_sign, tenth_ruler, tenth_occupants, house_data_available
        ),
        "seventh_house": _profile_house_section(
            seventh_sign, seventh_ruler, seventh_occupants, house_data_available
        ),
        "sun": ref(sun, include_house=house_data_available),
        "saturn": ref(saturn, include_house=house_data_available),
        "mercury": ref(body(vm, "Mercury"), include_house=house_data_available),
        "venus": ref(body(vm, "Venus"), include_house=house_data_available),
        "second_house": _profile_house_section(
            second_sign, second_ruler, second_occupants, house_data_available
        ),
        "sixth_house": _profile_house_section(
            sixth_sign, sixth_ruler, sixth_occupants, house_data_available
        ),
        "ninth_house": _profile_house_section(
            ninth_sign, ninth_ruler, ninth_occupants, house_data_available
        ),
        "eleventh_house": _profile_house_section(
            eleventh_sign, eleventh_ruler, eleventh_occupants, house_data_available
        ),
        "twelfth_house": _profile_house_section(
            twelfth_sign, twelfth_ruler, twelfth_occupants, house_data_available
        ),
        "second_house_occupants": second_occupants,
        "sixth_house_occupants": sixth_occupants,
    }
    career_profile["divisional_charts"] = build_vedic_divisional_charts(
        chart_input,
        core,
        career_profile,
        time_sensitivity,
    )
    focus_planets = {
        name
        for name in (
            "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
            first_ruler_name, second_ruler_name, fifth_ruler_name,
            sixth_ruler_name, ninth_ruler_name, tenth_ruler_name,
            seventh_ruler_name, eleventh_ruler_name, twelfth_ruler_name,
            *[
                (section.get("ruler") or {}).get("name")
                for section in career_houses.values()
            ],
        )
        if name
    }
    relevant_aspects = [
        aspect
        for aspect in (vm["core_chart"].get("aspects") or [])
        if (aspect.get("p1") in focus_planets or aspect.get("p2") in focus_planets)
        and str(aspect.get("type") or "").casefold()
        in {"conjunction", "sextile", "square", "trine", "opposition"}
        and isinstance(aspect.get("orb"), (int, float))
        and isfinite(float(aspect["orb"]))
        and float(aspect["orb"]) >= 0
    ]
    relevant_aspects = sorted(relevant_aspects, key=lambda item: float(item["orb"]))[:8]
    career_profile["relevant_aspects"] = relevant_aspects
    career_insights = _career_insights(career_profile, narrative)
    chart_bodies = [dict(item) for item in (vm["core_chart"].get("bodies") or [])]
    if not house_data_available:
        # build_viewmodel can assign fallback solar houses; never let the report
        # renderer present those as reliable natal house placements.
        for item in chart_bodies:
            item["house"] = None

    result = {
        "header": vm["header"],
        "career_profile": career_profile,
        "career_insights": career_insights,
        "calculation_metadata": {**(core.get("meta") or {}), "career_timing_as_of_date": as_of.isoformat()},
        "career_chart": {
            "angles": vm["core_chart"].get("angles") if house_data_available else {},
            "houses": vm["core_chart"].get("houses") if house_data_available else [],
            "bodies": chart_bodies,
            "aspects": vm["core_chart"].get("aspects") or [],
            "warnings": vm["core_chart"].get("warnings") or [],
        },
        "chart_svg": (vm.get("assets") or {}).get("wheel_svg"),
        "dasha_timing": timing,
        "narrative": narrative,
        "highlights": highlights,
        "limitations": limitations,
        "vedic_extras": vedic_extras,
        "remedies": vm.get("remedies", []),
    }
    from ..career_event_forecast import build_career_event_forecast
    result["event_forecast"] = build_career_event_forecast(
        chart_input, career_profile, result["career_chart"], timing, include_dasha,
        as_of_date=as_of, options=options,
        planning_horizon=(professional_context or {}).get("planning_horizon"),
    )
    from ..career_monthly_forecast import build_monthly_career_forecast

    result["monthly_forecast"] = build_monthly_career_forecast(
        chart_input, career_profile, result["career_chart"], timing,
        include_dasha=include_dasha, professional_context=professional_context,
        options=options, as_of_date=as_of, include_remedies=include_remedies,
        event_forecast=result["event_forecast"],
    )
    return result
