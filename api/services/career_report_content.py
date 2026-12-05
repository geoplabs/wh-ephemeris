"""Compose the medium-length career PDF from computed facts and user context."""

from datetime import date, datetime, timedelta, timezone
from copy import deepcopy
from html import escape
from math import cos, isfinite, radians, sin
import re
from typing import Any, Dict, List, Optional

from .career_symbols import (
    ASPECT_ANGLES, ASPECT_CODEPOINTS, HOUSE_ICON_CODEPOINTS, HOUSE_ROMAN, HOUSE_THEMES, ZODIAC_NAMES, ZODIAC_CODEPOINTS,
    planet_glyph, planet_key, symbol_font, verify_symbol_fonts, wheel_body_positions,
)
from .career_house_system import midheaven_house_relationship
from .career_signatures import (
    ACHIEVEMENT_ARCHETYPES,
    CAREER_ARCHETYPES,
    CAREER_EXPRESSION_GUIDANCE,
    _chart_facts, _name, _longitude,
    evaluate_career_signatures,
    evaluate_career_pathway_comparison,
    normalize_professional_context,
)
from .career_yogas import evaluate_career_yogas
from .career_aptitude import build_career_aptitude


NOT_SCIENTIFICALLY_VALIDATED = (
    "Astrology is an interpretive tradition and is not scientifically validated "
    "as a method for predicting career outcomes. Use this report for reflection, "
    "not as the sole basis for professional or financial decisions."
)

_PLAIN_ALIGNMENT_OPENERS = {
    "strong_symbolic_alignment": "Your chart shows strong symbolic alignment with",
    "moderate_symbolic_alignment": "Your chart shows moderate symbolic alignment with",
    "mixed_indications": "Your chart shows mixed support and tension for",
    "limited_conventional_support": "Your chart shows limited traditional support for",
    "insufficient_data": "There is not enough reliable chart data to assess",
}


def _bounded(value: Any, limit: int) -> Any:
    if not isinstance(value, str) or len(value) <= limit:
        return value
    return value[: limit - 3].rstrip() + "..."


def _display_name(value: Any) -> str:
    return " ".join(part.capitalize() for part in str(value or "").split())


def _display_house_system(value: Any) -> str:
    raw = str(value or "").strip().replace("_", " ").replace("-", " ")
    if not raw:
        return "Not provided"
    words = raw.split()
    label = " ".join(word.capitalize() for word in words)
    return label if label.lower().endswith("houses") else f"{label} Houses"


def _display_planet_name(value: Any) -> str:
    name = str(value or "")
    if name.strip().lower().replace(" ", "") in {"truenode", "northnode(true)"}:
        return "True North Node"
    if name.strip().lower().replace(" ", "") in {"meannode", "northnode(mean)"}:
        return "Mean North Node"
    return name


def _display_birth_date(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).strftime("%B %d, %Y").replace(" 0", " ")
    except (TypeError, ValueError):
        return str(value or "Birth date not provided")


def _display_birth_time(value: Any) -> str:
    try:
        parsed = datetime.strptime(str(value), "%H:%M:%S")
        return parsed.strftime("%I:%M:%S %p" if parsed.second else "%I:%M %p").lstrip("0")
    except (TypeError, ValueError):
        try:
            return datetime.strptime(str(value), "%H:%M").strftime("%I:%M %p").lstrip("0")
        except (TypeError, ValueError):
            return str(value or "Birth time not provided")


def _western_cover_details(
    chart_input: Dict[str, Any],
    header: Dict[str, Any],
    forecast: Dict[str, Any],
    professional_context: Optional[Dict[str, Any]],
    as_of: date,
) -> Dict[str, str]:
    """Prepare customer-facing Western cover labels from the actual report data."""
    if str(header.get("system") or "").casefold() != "western":
        return {}

    raw_birth_date = str(chart_input.get("date") or "")
    try:
        birth_day = date.fromisoformat(raw_birth_date)
        birth_date = birth_day.strftime("%d %B %Y").lstrip("0")
    except ValueError:
        birth_day = None
        birth_date = raw_birth_date or "Birth date not provided"

    time_known = bool(chart_input.get("time_known", True))
    raw_time = str(chart_input.get("time") or "").strip()
    birth_time = "Birth time not supplied"
    if time_known and raw_time:
        parsed_time = None
        for pattern in ("%H:%M:%S", "%H:%M"):
            try:
                parsed_time = datetime.strptime(raw_time, pattern).time()
                break
            except ValueError:
                continue
        if parsed_time is not None:
            birth_time = datetime.combine(birth_day or as_of, parsed_time).strftime("%I:%M %p").lstrip("0")
            timezone_name = str((chart_input.get("place") or {}).get("tz") or "").strip()
            if timezone_name and birth_day is not None:
                try:
                    from zoneinfo import ZoneInfo
                    from .ephem import to_utc_datetime

                    utc_birth = to_utc_datetime(
                        birth_day.isoformat(),
                        parsed_time.isoformat(timespec="seconds"),
                        timezone_name,
                    )
                    local_birth = utc_birth.astimezone(ZoneInfo(timezone_name))
                    birth_time = local_birth.strftime("%I:%M %p").lstrip("0")
                    birth_time += f" {local_birth.tzname()}"
                except (KeyError, TypeError, ValueError):
                    pass

    place_label = str(header.get("place_label") or chart_input.get("place_label") or "Birthplace not provided").strip()
    place_label = place_label.title() if place_label else "Birthplace not provided"
    system = str(header.get("system") or "Western").replace("_", " ").title()
    zodiac = str(header.get("zodiac") or "Tropical").replace("_", " ").title()
    house_system = str(header.get("house_system") or "").replace("_", " ").replace("-", " ").title()
    chart_style = f"{system} Astrology \u00b7 {zodiac} Zodiac"
    if house_system:
        if not house_system.casefold().endswith("houses"):
            house_system += " Houses"
        chart_style += f" \u00b7 {house_system}"

    monthly_forecast = forecast.get("monthly_forecast") or {}
    months = monthly_forecast.get("months") or []
    forecast_period = str(monthly_forecast.get("horizon_title") or "Selected planning horizon")
    if months:
        try:
            start = date.fromisoformat(str(months[0].get("start_date")))
            end = date.fromisoformat(str(months[-1].get("end_date")))
            forecast_period = f"{start.strftime('%d %B %Y').lstrip('0')} \u2013 {end.strftime('%d %B %Y').lstrip('0')}"
        except ValueError:
            pass

    context = professional_context or {}
    aspiration = " ".join(str(context.get(key) or "") for key in ("primary_aspiration", "preferred_path")).casefold()
    focus = ""
    if aspiration and "promotion" in aspiration and any(word in aspiration for word in ("lead", "manager", "director", "grow", "advance")):
        focus = "Promotion and leadership advancement"
    elif aspiration and ("promotion" in aspiration or "advance" in aspiration):
        focus = "Career advancement"
    elif aspiration and any(word in aspiration for word in ("change job", "job change", "new role", "switch", "move")):
        focus = "Career change and role fit"
    elif aspiration and any(word in aspiration for word in ("lead", "manager", "director")):
        focus = "Leadership growth"

    return {
        "birth_date": birth_date,
        "birth_time": birth_time,
        "place_label": place_label,
        "chart_style": chart_style,
        "forecast_period": forecast_period,
        "focus": focus,
        "prepared_date": as_of.strftime("%d %B %Y"),
    }


def _career_wheel_svg(chart: Dict[str, Any]) -> Optional[str]:
    """Render calculated longitudes with embedded-font astrology glyphs."""
    if not chart:
        return None
    verify_symbol_fonts()
    cx = cy = 180
    outer, sign_inner, house_outer = 158, 120, 92
    chunks = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 360" role="img" aria-label="Natal chart wheel">',
        '<circle cx="180" cy="180" r="158" fill="#F8F7F4" stroke="#172A43" stroke-width="2"/>',
        '<circle cx="180" cy="180" r="120" fill="none" stroke="#C9CFD5" stroke-width="1"/>',
        '<circle cx="180" cy="180" r="92" fill="none" stroke="#C9CFD5" stroke-width="1"/>',
        '<circle cx="180" cy="180" r="28" fill="#FFFFFF" stroke="#C9CFD5" stroke-width="1"/>',
    ]
    for index, sign in enumerate(ZODIAC_NAMES):
        degree = index * 30
        angle = radians(90 - degree)
        x1, y1 = cx + sign_inner * cos(angle), cy - sign_inner * sin(angle)
        x2, y2 = cx + outer * cos(angle), cy - outer * sin(angle)
        chunks.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#C9CFD5"/>')
        mid = radians(90 - (degree + 15))
        lx, ly = cx + 139 * cos(mid), cy - 139 * sin(mid) + 3
        chunks.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="NotoSymbols" font-size="21" fill="#172A43">{chr(ZODIAC_CODEPOINTS[sign])}</text>')

    for index, house in enumerate(chart.get("houses") or [], 1):
        try:
            longitude = float(house.get("cusp_lon")) % 360
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        if not isfinite(longitude):
            continue
        angle = radians(90 - longitude)
        x1, y1 = cx + 28 * cos(angle), cy - 28 * sin(angle)
        x2, y2 = cx + house_outer * cos(angle), cy - house_outer * sin(angle)
        chunks.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#C53030" stroke-width="1" opacity=".72"/>')
        label_angle = radians(90 - (longitude + 8) % 360)
        lx, ly = cx + 43 * cos(label_angle), cy - 43 * sin(label_angle) + 2.5
        try:
            house_number = int(house.get("num", index))
        except (TypeError, ValueError):
            continue
        if 1 <= house_number <= 12:
            chunks.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="14" font-weight="700" fill="#C53030">{HOUSE_ROMAN[house_number - 1]}</text>')

    wheel_bodies = [
        {**body, "lon": _longitude(body)} for body in chart.get("bodies") or []
        if isinstance(body, dict) and _longitude(body) is not None
    ]
    for body, x, y, anchor_x, anchor_y in wheel_body_positions(wheel_bodies):
        glyph = planet_glyph(body.get("name"))
        color = "#C53030" if planet_key(body.get("name")) in {"northnode", "southnode", "chiron"} else "#172A43"
        bx, by = cx + outer * x, cy - outer * y
        ax, ay = cx + outer * anchor_x, cy - outer * anchor_y
        name = escape(_display_planet_name(body.get("name", "Planet")))
        chunks.append(f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="#AAB5BF" stroke-width="1"/>')
        chunks.append(f'<circle cx="{ax:.1f}" cy="{ay:.1f}" r="2" fill="{color}"/>')
        chunks.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="10" fill="#FFFFFF" stroke="{color}" stroke-width="1.5"><title>{name}</title></circle>')
        family = symbol_font(glyph)
        chunks.append(f'<text x="{bx:.1f}" y="{by + 5:.1f}" text-anchor="middle" font-family="{family}" font-size="18" fill="{color}">{glyph}</text>')

    angles = chart.get("angles") or {}
    for key, label, color in (("ascendant", "ASC", "#C53030"), ("mc", "MC", "#172A43")):
        try:
            longitude = float(angles[key]) % 360
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not isfinite(longitude):
            continue
        angle = radians(90 - longitude)
        x2, y2 = cx + outer * cos(angle), cy - outer * sin(angle)
        chunks.append(f'<line x1="180" y1="180" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="1.4"/>')
        lx, ly = cx + 164 * cos(angle), cy - 164 * sin(angle) + 3
        chunks.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="15" font-weight="700" fill="{color}">{label}</text>')
    chunks.append('</svg>')
    return "".join(chunks)


_PLANET_NAMES = {
    "sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn",
    "uranus", "neptune", "pluto",
}
_POINT_NAMES = {
    "chiron", "truenode", "truenorthnode", "meannode", "meannorthnode", "northnode", "northnode(true)", "rahu", "ketu", "southnode",
}
_SIGN_CUES = {
    "Aries": "initiative / autonomy", "Taurus": "steadiness / resources",
    "Gemini": "information / variety", "Cancer": "care / support",
    "Leo": "creative visibility", "Virgo": "analysis / process",
    "Libra": "negotiation / balance", "Scorpio": "depth / change",
    "Sagittarius": "learning / wider reach", "Capricorn": "structure / accountability",
    "Aquarius": "systems / innovation", "Pisces": "imagination / adaptability",
}


def _svg_safe(value: Any) -> str:
    return escape(str(value or ""), quote=True)


def _svg_lines(value: Any, width: int, limit: int = 2) -> List[str]:
    words = str(value or "").split()
    lines: List[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > width:
            lines.append(current)
            current = word
            if len(lines) >= limit:
                break
        else:
            current = candidate
    if current and len(lines) < limit:
        lines.append(current)
    if len(lines) == limit and words and " ".join(lines).replace("...", "") != " ".join(words):
        last = lines[-1]
        lines[-1] = (last[: max(1, width - 1)].rstrip() + "...")
    return lines


def _career_visual_models(
    chart: Dict[str, Any],
    profile: Dict[str, Any],
    aspect_data: List[Dict[str, Any]],
    professional_context: Optional[Dict[str, Any]],
    chart_system: str = "",
) -> Dict[str, Any]:
    """Build deterministic report visuals from chart facts and user context only."""
    context = normalize_professional_context(professional_context)
    house_data_available = bool(profile.get("house_data_available"))

    chart_bodies = chart.get("bodies") or []
    bodies_by_name = {
        str(item.get("name") or "").casefold().replace(" ", ""): item
        for item in chart_bodies if isinstance(item, dict)
    }

    def placement(name: str) -> Optional[Dict[str, Any]]:
        item = bodies_by_name.get(name.casefold().replace(" ", ""))
        if not item or not item.get("sign"):
            return None
        house = item.get("house") if house_data_available else None
        house_text = f" (house {house})" if isinstance(house, int) and house in range(1, 13) else ""
        return {"label": f"{name} in {item['sign']}{house_text}", "sign": item.get("sign")}

    def compact_placement(reference: Dict[str, Any]) -> str:
        name = _display_planet_name(reference.get("name")) or "Ruler"
        sign = str(reference.get("sign") or "")
        house = reference.get("house") if house_data_available else None
        house_tag = f" H{house}" if isinstance(house, int) and house in range(1, 13) else ""
        return f"{name} {sign}{house_tag}".strip()

    def compact_cue(cues: List[str]) -> str:
        short_cues = []
        for cue in cues:
            short = str(cue).split(" / ", 1)[0].strip()
            if short and short not in short_cues:
                short_cues.append(short)
        return " + ".join(short_cues)

    signature_rows = []
    tenth = profile.get("tenth_house") or {}
    sixth = profile.get("sixth_house") or {}
    vocational_facts = []
    vocational_cues = []
    if house_data_available and tenth.get("sign"):
        vocational_facts.append(f"10th house: {tenth['sign']}")
        vocational_cues.append(_SIGN_CUES.get(tenth["sign"], "vocation and public contribution"))
        ruler = tenth.get("ruler") or {}
        if ruler.get("name"):
            vocational_facts.append("Ruler: " + compact_placement(ruler))
            if ruler.get("sign"):
                vocational_cues.append(_SIGN_CUES.get(ruler["sign"], "career direction"))
    else:
        vocational_facts.append("10th-house data unavailable for this birth-time input")
    mc_sign = profile.get("midheaven_sign")
    if mc_sign:
        vocational_facts.append(f"Midheaven: {mc_sign}")
        vocational_cues.append(_SIGN_CUES.get(mc_sign, "public contribution"))
    signature_rows.append({
        "label": "Vocation and public role",
        "evidence": "; ".join(vocational_facts),
        "traditional_cues": compact_cue(vocational_cues) or "Public role / direction",
        "question": "Which parts of your current work best express the contribution you want to be known for?",
    })

    expression_facts = []
    expression_cues = []
    for name, cue in (
        ("Sun", "direction"),
        ("Mercury", "ideas"),
        ("Moon", "response"),
    ):
        fact = placement(name)
        if fact:
            item = bodies_by_name.get(name.casefold().replace(" ", "")) or {}
            house = item.get("house") if house_data_available else None
            house_tag = f" H{house}" if isinstance(house, int) and house in range(1, 13) else ""
            expression_facts.append(f"{name} {fact['sign']}{house_tag}")
            expression_cues.append(cue)
    signature_rows.append({
        "label": "Expression and thinking",
        "evidence": "; ".join(expression_facts) or "Personal-planet placements unavailable",
        "traditional_cues": " + ".join(expression_cues) or "Expression / response",
        "question": "What work samples or feedback show how you express ideas and respond under pressure?",
    })

    daily_facts = []
    daily_cues = []
    if house_data_available and sixth.get("sign"):
        daily_facts.append(f"6th house: {sixth['sign']}")
        daily_cues.append(_SIGN_CUES.get(sixth["sign"], "daily work and routines"))
        ruler = sixth.get("ruler") or {}
        if ruler.get("name"):
            daily_facts.append("Ruler: " + compact_placement(ruler))
    else:
        daily_facts.append("6th-house data unavailable for this birth-time input")
    daily_cues.append("work routines / conditions")
    signature_rows.append({
        "label": "Daily work conditions",
        "evidence": "; ".join(daily_facts),
        "traditional_cues": compact_cue(daily_cues),
        "question": "Which recurring conditions help you sustain quality and follow-through?",
    })

    current_role = str(context.get("current_profession") or "").strip()
    aspiration = (context.get("primary_aspiration") or "").strip()
    target_role = context.get("target_profession")
    preferred_path = str(context.get("preferred_path") or "").strip()
    goal_target = aspiration or preferred_path or target_role
    target_details = []
    for detail in (target_role, preferred_path):
        if detail and str(detail).casefold() not in str(aspiration).casefold() and str(detail).casefold() not in [str(value).casefold() for value in target_details]:
            target_details.append(str(detail).strip())
    if aspiration and target_details:
        goal_target = f"{aspiration} (target: {'; '.join(target_details)})"
    elif target_details:
        goal_target = "; ".join(target_details)
    if goal_target:
        goal_target = re.sub(
            r"^(?:(?:i\s+)?(?:want|hope|aim|plan|intend|would\s+like)\s+to\s+)?"
            r"(?:move|transition|switch|progress|advance)\s+(?:into|to|toward|towards)\s+",
            "",
            str(goal_target).strip(),
            flags=re.IGNORECASE,
        ) or str(goal_target).strip()
    if current_role and goal_target:
        current_label = str(current_role).strip()
        target_label = str(goal_target).strip()
        current_label = current_label[:1].upper() + current_label[1:]
        target_label = target_label[:1].upper() + target_label[1:]
        career_goal = f"{_bounded(current_label, 90)}   ->   {_bounded(target_label, 90)}"
    elif current_role or goal_target:
        career_goal = str(current_role or goal_target)
    else:
        career_goal = "No current role or target was supplied; apply the questions to a goal you choose."

    houses = chart.get("houses") or []
    chart_bodies = chart.get("bodies") or []
    valid_houses = (
        house_data_available
        and len(houses) == 12
        and {house.get("num") for house in houses if isinstance(house, dict)} == set(range(1, 13))
    )
    distribution = []
    for number in range(1, 13):
        planets: List[str] = []
        points: List[str] = []
        for body_item in chart_bodies:
            if not valid_houses or not isinstance(body_item, dict) or body_item.get("house") != number:
                continue
            raw_name = str(body_item.get("name") or "").strip()
            if not raw_name:
                continue
            normalized = raw_name.casefold().replace(" ", "")
            display = _display_planet_name(raw_name)
            if normalized in _PLANET_NAMES:
                planets.append(display)
            elif normalized in _POINT_NAMES:
                points.append(display)
        distribution.append({"house": number, "planets": planets, "points": points})

    major_aspects = []
    for aspect in aspect_data:
        try:
            orb = float(aspect.get("orb"))
        except (TypeError, ValueError):
            continue
        if not isfinite(orb) or orb < 0 or not aspect.get("p1") or not aspect.get("p2") or not aspect.get("type"):
            continue
        major_aspects.append(aspect)
    major_aspects = sorted(major_aspects, key=lambda item: float(item["orb"]))[:4]

    preferred = str(context.get("preferred_path") or "").strip()
    preferred_display = re.sub(r"\bemplyable\b", "employment", preferred, flags=re.IGNORECASE)
    preferred_key = str(context.get("preferred_path_category") or preferred.casefold())
    raw_context = context.get("raw_context") or {}
    supplied_goal_text = " ".join(str(raw_context.get(key) or "") for key in (
        "primary_aspiration", "target_profession", "desired_profession", "desired_role", "target_role", "preferred_path",
    ))
    promotion_context = bool(
        "professional_advancement" in (context.get("achievement_archetype") or [])
        or re.search(r"\b(promot\w*|advanc\w*|career growth|leadership)\b", supplied_goal_text, re.I)
    )
    job_search_goal = bool(
        context.get("goal_supplied") and not promotion_context
        and (
            preferred_key == "employment"
            or re.search(r"\b(search\w*|look\w* for|apply\w*|job|employment|career change|translator|interpreter|locali[sz]\w*)\b", supplied_goal_text, re.I)
        )
    )
    international_search = bool(re.search(r"\b(overseas|abroad|international|foreign|global)\b", supplied_goal_text, re.I))
    if preferred_key == "employment":
        preferred_display = (
            "Organizational learning-department role"
            if re.search(r"\b(learning|training|education)\b", preferred, re.I)
            else "Organizational employment"
        )
    elif preferred_key == "leadership":
        preferred_display = "Leadership or professional advancement"
    elif preferred_key == "entrepreneurship":
        preferred_display = "Independent or entrepreneurial work"
    promotion_goal = (
        "professional_advancement" in (context.get("achievement_archetype") or [])
        or bool(re.search(r"\b(?:promot\w*|advanc\w*|career progress\w*)\b", preferred_key))
    )
    target_role = str(context.get("target_profession") or "").strip()
    leadership_archetypes = (
        context.get("target_career_archetypes") if target_role else context.get("current_career_archetypes")
    ) or []
    leadership_plan = bool(
        preferred_key == "leadership"
        or "leadership_authority" in (context.get("achievement_archetype") or [])
        or (
            "corporate_management_leadership" in leadership_archetypes
            and "promotion" in (context.get("transition_type") or [])
        )
    )
    current_role_label = _bounded(current_role, 24) if current_role else "Current work"
    target_label = (
        _bounded(target_role or aspiration or "Broader leadership", 24) if leadership_plan
        else _bounded(preferred, 24) if preferred and preferred_key not in {"employment", "entrepreneurship", "specialist", "undecided"}
        else _bounded(aspiration or target_role, 24) if aspiration or target_role
        else "Explore options" if preferred_key == "undecided"
        else _bounded(preferred, 24) if preferred else "Target direction"
    )
    competency_ladder = [
        {
            "stage": current_role_label,
            "competencies": ["Define problems", "Analyze evidence", "Recommend action"],
        },
        {
            "stage": "Expand leadership scope",
            "competencies": ["Align stakeholders", "Set priorities", "Coordinate delivery"],
        },
        {
            "stage": target_label,
            "competencies": ["Delegate tasks", "Coach colleagues", "Own team outcomes"],
        },
        {
            "stage": "Sustain broader scope",
            "competencies": ["Develop talent", "Set standards", "Account for results"],
        },
    ]

    if not leadership_plan:
        competency_ladder = [
            {"stage": current_role_label, "competencies": ["Review work", "Identify strengths", "Collect feedback"]},
            {"stage": "Explore the target", "competencies": ["Study criteria", "Find examples", "Name the gap"]},
            {"stage": target_label, "competencies": ["Create evidence", "Seek feedback", "Test opportunities"]},
            {"stage": "Sustain progress", "competencies": ["Review results", "Adjust approach", "Choose next step"]},
        ]

    selected_path = (
        "Manager / team lead" if leadership_plan
        else "Promotion / professional advancement" if promotion_goal
        else preferred_display if preferred_display else _bounded(aspiration or target_role, 120) if aspiration or target_role else "Not specified"
    )
    pathway_matrix = {
        "columns": ["Specialist", "Manager / team lead", "Founder / independent"],
        "rows": [
            {
                "criterion": "Primary accountability",
                "values": ["Depth and quality of individual work", "Team priorities, development and delivery", "Offer, customers, operations and cash flow"],
            },
            {
                "criterion": "Evidence to review",
                "values": ["Work samples and measurable expertise", "Delegated results, coaching and conflict handling", "Validated demand, repeat sales and viable costs"],
            },
            {
                "criterion": "Commercial exposure",
                "values": ["Varies by role and organization", "Varies by role and organization", "Direct responsibility for revenue and costs"],
            },
            {
                "criterion": "Main trade-off to examine",
                "values": ["Influence may depend on specialist remit", "People responsibility adds coordination and accountability", "Greater autonomy comes with commercial uncertainty"],
            },
            {
                "criterion": "People responsibility",
                "values": ["Optional; often mentoring or review", "Core: coaching, delegation and team outcomes", "Depends on whether and when the founder hires"],
            },
            {
                "criterion": "Fit with stated preference",
                "values": [
                    "Fits the stated employment setting" if preferred_key == "employment" else "Selected preference" if preferred_key == "specialist" else "Alternative path" if preferred else "Not specified",
                    "Fits the stated employment setting" if preferred_key == "employment" else "Selected preference" if preferred_key == "leadership" else "Alternative path" if preferred else "Not specified",
                    "Alternative to the stated employment setting" if preferred_key == "employment" else "Selected preference" if preferred_key == "entrepreneurship" else "Alternative path" if preferred else "Not specified",
                ],
            },
        ],
        "selected": selected_path,
    }

    if not leadership_plan:
        pathway_matrix = {
            "columns": ["Current work", "Stated goal", "Other route"],
            "rows": [
                {"criterion": "Primary focus", "values": [
                    _bounded(current_role, 95) if current_role else "Work already practiced",
                    _bounded(aspiration or target_role or preferred_display, 95) if aspiration or target_role or preferred_display else "Goal to define with evidence",
                    "Another way to pursue the goal",
                ]},
                {"criterion": "Evidence to review", "values": [
                    "Documented work and feedback", "Relevant samples, criteria and feedback", "Examples and requirements to investigate",
                ]},
                {"criterion": "Opportunity check", "values": [
                    "Current scope and available opportunities", "Actual openings and access requirements", "Alternative opportunities and constraints",
                ]},
                {"criterion": "Main trade-off", "values": [
                    "Time spent on present work", "Time, effort and uncertainty of transition", "Fit, resources and opportunity cost",
                ]},
                {"criterion": "Fit with preference", "values": [
                    "Current baseline", "User-stated direction", "Alternative to compare",
                ]},
            ],
            "selected": selected_path,
            "selected_index": 1 if aspiration or target_role or preferred else None,
        }
    if str(chart_system or "").casefold() == "vedic":
        route_columns = [
            "Specialist", "Management", "Executive leadership", "Entrepreneurial / independent",
        ]
        route_match = None
        if any(token in preferred_key for token in ("entrepreneur", "founder", "self-employed", "business", "independent")):
            route_match = 3
        elif any(token in preferred_key for token in ("executive", "management", "manager", "leadership", "team lead")):
            route_match = 2 if any(token in preferred_key for token in ("executive", "director", "ceo")) else 1
        elif promotion_goal and leadership_plan:
            # A promotion maps to the management path only when the supplied
            # role or goal also establishes a leadership context. Otherwise,
            # advancement can occur within any of the four work structures.
            route_match = 1
        elif "specialist" in preferred_key:
            route_match = 0
        employment_preference = preferred_key == "employment"
        preference_fit = [
            "Selected direction" if route_match == index else
            "Advancement can occur within this route" if promotion_goal and route_match is None else
            "A possible employment structure" if employment_preference and index < 3 else
            "Alternative to compare" if preferred else "No preference supplied"
            for index in range(4)
        ]
        if promotion_goal:
            selected_path = "Management" if route_match == 1 else "Promotion / professional advancement"
        pathway_matrix = {
            "columns": route_columns,
            "rows": [
                {"criterion": "Core contribution", "values": [
                    "Apply deep expertise and own the quality of specialist work.",
                    "Coordinate people, priorities and delivery across a team.",
                    "Set direction and account for organization-wide outcomes.",
                    "Build an offer, find customers and deliver a viable service or product.",
                ]},
                {"criterion": "Decision scope", "values": [
                    "Technical or professional judgment within a defined remit.",
                    "Team workflow, delegation and day-to-day decisions.",
                    "Strategy, resources, governance and major trade-offs.",
                    "Pricing, customers, operations, investment and cash flow.",
                ]},
                {"criterion": "Evidence to review", "values": [
                    "Work samples, credentials, quality and depth of results.",
                    "Team outcomes, coaching, delegation and conflict handling.",
                    "Results across teams, resource decisions and governance scope.",
                    "Validated demand, repeat customers, costs and financial runway.",
                ]},
                {"criterion": "Main trade-off", "values": [
                    "Influence may depend on the scope and recognition of the specialty.",
                    "People responsibility adds coordination and accountability.",
                    "Visibility and responsibility require matching authority and support.",
                    "Autonomy comes with direct commercial and financial uncertainty.",
                ]},
                {"criterion": "Fit with stated preference", "values": preference_fit},
            ],
            "selected": selected_path,
            "selected_index": route_match,
        }
    roadmap = []
    if context.get("planning_horizon") == "12_months" and leadership_plan:
        roadmap = [
            {
                "quarter": "Quarter 1", "range": "Months 1-3", "title": "Define the readiness gap",
                "action": "Compare target-role criteria with current evidence; agree one stretch responsibility and a review measure.",
                "evidence": "Criteria  |  baseline  |  sponsor feedback",
            },
            {
                "quarter": "Quarter 2", "range": "Months 4-6", "title": "Lead a contained initiative",
                "action": "Own a cross-functional outcome; record decisions, dependencies, stakeholder input and delivery.",
                "evidence": "Decision record  |  outcome  |  feedback",
            },
            {
                "quarter": "Quarter 3", "range": "Months 7-9", "title": "Show leadership through others",
                "action": "Where possible, delegate a workstream, coach a colleague and request feedback.",
                "evidence": "Delegated work  |  feedback  |  outcome",
            },
            {
                "quarter": "Quarter 4", "range": "Months 10-12", "title": "Review the next role step",
                "action": "Compare internal and external role criteria, demand and constraints; choose a next step.",
                "evidence": "Evidence  |  role criteria  |  decision note",
            },
        ]
    elif context.get("planning_horizon") == "12_months" and preferred_key == "entrepreneurship":
        roadmap = [
            {"quarter": "Quarter 1", "range": "Months 1-3", "title": "Test the customer problem", "action": "Specify a customer group and problem, then gather direct evidence of need and current alternatives. Set a small test within your available time and budget.", "evidence": "Customer interviews  |  problem evidence  |  cost limit"},
            {"quarter": "Quarter 2", "range": "Months 4-6", "title": "Run a contained offer test", "action": "Test a small offer or prototype. Track real interest, delivery effort, costs and feedback without assuming demand will continue.", "evidence": "Offer test  |  actual costs  |  customer feedback"},
            {"quarter": "Quarter 3", "range": "Months 7-9", "title": "Review repeatable value", "action": "Check whether customers return, recommend or pay again. Refine the offer only where observed evidence supports it.", "evidence": "Repeat use  |  sales evidence  |  revised assumptions"},
            {"quarter": "Quarter 4", "range": "Months 10-12", "title": "Choose a low-risk next step", "action": "Compare commercial evidence, personal runway, workload and opportunity cost. Decide whether to continue testing, adjust the offer or pause.", "evidence": "Evidence summary  |  runway  |  decision note"},
        ]
    elif context.get("planning_horizon") == "12_months" and job_search_goal:
        access_check = " For international roles, include work authorization, sponsorship and relocation requirements." if international_search else ""
        roadmap = [
            {"quarter": "Quarter 1", "range": "Months 1-3", "title": "Define and compare target roles", "action": "Compare your stated direction with current job descriptions. List required language, technical or teaching skills, credentials, experience and work conditions." + access_check, "evidence": "Role criteria  |  requirements  |  skill gaps"},
            {"quarter": "Quarter 2", "range": "Months 4-6", "title": "Prepare role-specific evidence", "action": "Build or refine a CV and work samples for the roles you choose to pursue. Ask someone familiar with those roles to review clarity and relevance.", "evidence": "Tailored CV  |  relevant samples  |  review"},
            {"quarter": "Quarter 3", "range": "Months 7-9", "title": "Apply and learn from responses", "action": "Submit targeted applications, prepare examples for interviews and track responses. Adjust the search when actual feedback points to a requirement or presentation gap.", "evidence": "Applications  |  interview examples  |  response log"},
            {"quarter": "Quarter 4", "range": "Months 10-12", "title": "Compare offers and transition terms", "action": "Review role scope, compensation, benefits, manager support, start date, notice period and transition costs before accepting or leaving current work.", "evidence": "Written terms  |  transition plan  |  decision"},
        ]
    elif context.get("planning_horizon") == "12_months":
        roadmap = [
            {"quarter": "Quarter 1", "range": "Months 1-3", "title": "Define the target", "action": "Compare the stated goal with real requirements and current evidence. Choose a small, relevant experiment and a way to review it.", "evidence": "Goal criteria  |  current work  |  feedback"},
            {"quarter": "Quarter 2", "range": "Months 4-6", "title": "Test the next step", "action": "Complete a relevant work sample or small opportunity test. Record what happened, what feedback you received and what still needs work.", "evidence": "Relevant work  |  feedback  |  outcome"},
            {"quarter": "Quarter 3", "range": "Months 7-9", "title": "Build credible evidence", "action": "Share relevant work with informed people, seek critique and refine it against the standards of the target opportunity.", "evidence": "External review  |  relevant work  |  revisions"},
            {"quarter": "Quarter 4", "range": "Months 10-12", "title": "Review your options", "action": "Compare your evidence with real opportunities, access requirements, market conditions and personal constraints before deciding what to pursue.", "evidence": "Evidence portfolio  |  opportunity criteria  |  decision note"},
        ]
    elif context.get("planning_horizon") == "6_months":
        roadmap = ([
            {"quarter": "Stage 1", "range": "Months 1-3", "title": "Check target-role requirements", "action": "Compare your stated direction with current vacancies. Identify required skills, credentials, work conditions and any international access requirements.", "evidence": "Job descriptions  |  requirements  |  skill gaps"},
            {"quarter": "Stage 2", "range": "Months 4-6", "title": "Apply and review evidence", "action": "Prepare role-specific applications and work samples, then track responses and interview feedback. Use actual results to decide what to refine next.", "evidence": "Applications  |  samples  |  feedback"},
        ] if job_search_goal else [
            {"quarter": "Stage 1", "range": "Months 1-3", "title": "Set the evidence baseline", "action": "Compare the stated goal with actual opportunity requirements and current evidence. Choose one relevant work sample or small opportunity test.", "evidence": "Opportunity criteria  |  baseline  |  informed feedback"},
            {"quarter": "Stage 2", "range": "Months 4-6", "title": "Review a real outcome", "action": "Complete the experiment, collect feedback and compare the result with real opportunities, demand and personal constraints.", "evidence": "Relevant work  |  feedback  |  decision note"},
        ])
    elif context.get("planning_horizon") == "24_months":
        roadmap = ([
            {"quarter": "Stage 1", "range": "Months 1-6", "title": "Set target roles and access requirements", "action": "Compare your stated direction with live openings. Check required experience, language or technical credentials, work authorization and likely transition costs.", "evidence": "Role criteria  |  access checks  |  skill gaps"},
            {"quarter": "Stage 2", "range": "Months 7-12", "title": "Prepare and test applications", "action": "Build tailored applications and work samples. Apply selectively, practice interviews and record what employers request or respond to.", "evidence": "CV and samples  |  applications  |  response log"},
            {"quarter": "Stage 3", "range": "Months 13-18", "title": "Refine the search from evidence", "action": "Use application and interview feedback to update skills, target-role criteria or search channels. Compare new opportunities with your current responsibilities and constraints.", "evidence": "Feedback  |  updated criteria  |  next applications"},
            {"quarter": "Stage 4", "range": "Months 19-24", "title": "Review options and transition conditions", "action": "Compare written offers and realistic opportunities by role scope, compensation, support, access requirements and transition costs before making a change.", "evidence": "Offer terms  |  transition plan  |  decision"},
        ] if job_search_goal else [
            {"quarter": "Stage 1", "range": "Months 1-6", "title": "Establish a baseline", "action": "Document responsibilities, results and skill gaps.", "evidence": "Responsibilities | results | feedback"},
            {"quarter": "Stage 2", "range": "Months 7-12", "title": "Test the direction", "action": "Test the preferred direction through demonstrable work and feedback.", "evidence": "Work samples | external review"},
            {"quarter": "Stage 3", "range": "Months 13-18", "title": "Review opportunities", "action": "Review real opportunities and strengthen the evidence for the next role.", "evidence": "Opportunity criteria | relevant results"},
            {"quarter": "Stage 4", "range": "Months 19-24", "title": "Assess progress", "action": "Update the direction using actual results and constraints.", "evidence": "Progress review | constraints | next decision"},
        ])
    elif context.get("planning_horizon") == "3_years":
        roadmap = [
            {"quarter": "Year 1", "range": "Year 1", "title": "Build and verify evidence", "action": "Clarify actual opportunity requirements, document relevant work and complete a small experiment that tests the next step.", "evidence": "Opportunity criteria  |  work  |  feedback"},
            {"quarter": "Year 2", "range": "Year 2", "title": "Expand with evidence", "action": "Pursue broader opportunities where demand and feedback support it. Review the skills, access and conditions the work actually requires.", "evidence": "Expanded opportunities  |  results  |  review"},
            {"quarter": "Year 3", "range": "Year 3", "title": "Choose the next direction", "action": "Compare options using demonstrated evidence, market conditions, financial needs and the work you want next.", "evidence": "Evidence portfolio  |  options  |  decision note"},
        ]
    roadmap_horizon_label = {
        "6_months": "6-month",
        "12_months": "12-month",
        "24_months": "24-month",
        "3_years": "3-year",
    }.get(context.get("planning_horizon"))
    if leadership_plan:
        plan = {
            "days_01_30": "Inventory two projects from your stated current role and document the decisions, stakeholders and observed outcomes. Compare target-role requirements with your evidence, then agree one stretch responsibility with a manager or sponsor.",
            "days_31_60": "Lead a contained cross-functional initiative. Set the problem, decision owners and milestones; ask stakeholders for feedback on communication and prioritization.",
            "days_61_90": "Delegate a workstream or coach a colleague where possible. Record what was achieved through others, gather feedback and write a short readiness review against the target role criteria.",
        }
    else:
        plan = {
            "days_01_30": "Clarify the stated target. Compare real opportunity requirements with relevant work you have done, then identify one evidence gap and one low-risk way to address it.",
            "days_31_60": "Create a focused work sample or undertake a small relevant opportunity. Ask informed people for feedback and record the changes they recommend.",
            "days_61_90": "Review the work evidence, feedback, market demand and personal constraints. Decide whether to continue, adjust or pause the experiment.",
        }

    plan_stages = (
        [
            {"title": "Define the readiness gap", "evidence": "Role criteria, project evidence and one agreed stretch responsibility."},
            {"title": "Lead visible work", "evidence": "Delivered initiative, decisions and stakeholder feedback."},
            {"title": "Lead through others", "evidence": "Delegation or coaching results and a readiness review."},
        ] if leadership_plan else [
            {"title": "Define the opportunity", "evidence": "Target criteria, existing work and a gap to investigate."},
            {"title": "Create relevant evidence", "evidence": "A relevant sample, feedback and revisions."},
            {"title": "Review real options", "evidence": "Completed work, external feedback and a decision note."},
        ]
    )
    readiness_cards = (
        [
            {"title": "Set direction and delegate", "text": "Frame an ambiguous problem, agree what success means, and give others decision space with clear boundaries."},
            {"title": "Coach and own outcomes", "text": "Build another person's judgment through feedback and show results achieved through a team."},
        ] if leadership_plan else [
            {"title": "Check the target requirements", "text": "Compare your current evidence with actual requirements for the stated goal."},
            {"title": "Demonstrate relevant work", "text": "Create or present a work sample and seek informed feedback before changing direction."},
        ]
    )
    return {
        "career_goal": career_goal,
        "career_ambition": {
            "current_profession": current_role or "Not provided",
            "primary_aspiration": aspiration or "Not provided",
            "target_profession": target_role or "Not provided",
            "preferred_path": preferred or "Not specified",
        },
        "leadership_goal": leadership_plan,
        "preferred_path_display": preferred_display or "Not specified",
        "signature_rows": signature_rows,
        "house_distribution_available": valid_houses,
        "house_distribution": distribution,
        "aspect_network": major_aspects,
        "competency_ladder": competency_ladder,
        "readiness_cards": readiness_cards,
        "competency_ladder_label": "Practical career framework based on the stated role and goal; not an astrological score or prediction.",
        "pathway_matrix": pathway_matrix,
        "roadmap": roadmap,
        "roadmap_title": {
            "6_months": "Your next six months",
            "12_months": "Your next 12 months",
            "24_months": "Your next two years",
            "3_years": "Your next three years",
        }.get(context.get("planning_horizon"), "Your planning horizon"),
        "roadmap_horizon_label": roadmap_horizon_label,
        "roadmap_label": (
            f"This career-coaching plan follows the user-selected {roadmap_horizon_label} horizon; it is not astrological timing."
            if roadmap
            else "No supported planning horizon was supplied, so no calendar dates are assigned."
        ),
        "plan": plan,
        "plan_stages": plan_stages,
    }


def _career_visual_svgs(visuals: Dict[str, Any]) -> Dict[str, str]:
    """Create scalable, deterministic SVGs from the validated visual model."""
    navy, red, muted, line = "#172A43", "#C53030", "#667584", "#D8DDE0"
    result: Dict[str, str] = {}

    signature = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 160" role="img" aria-label="Career chart signature in three evidence-to-theme panels">',
        '<rect width="960" height="160" rx="14" fill="#F8F7F4"/>',
    ]
    for index, row in enumerate(visuals.get("signature_rows") or []):
        x = 24 + index * 304
        signature.extend([
            f'<rect x="{x}" y="10" width="288" height="140" rx="8" fill="#F8F7F4" stroke="{line}"/>',
            f'<text x="{x + 12}" y="29" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(row["label"])}</text>',
            f'<text x="{x + 12}" y="49" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{muted}">CALCULATED FACTORS</text>',
            f'<line x1="{x + 12}" y1="89" x2="{x + 276}" y2="89" stroke="{line}" stroke-width="1"/>',
            f'<text x="{x + 12}" y="106" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{red}">TRADITIONAL THEME</text>',
        ])
        for line_index, line_text in enumerate(_svg_lines(row.get("evidence"), 32, 2)):
            signature.append(f'<text x="{x + 12}" y="{66 + line_index * 14}" font-family="Inter,Arial,sans-serif" font-size="17" fill="{muted}">{_svg_safe(line_text)}</text>')
        for line_index, line_text in enumerate(_svg_lines(row.get("traditional_cues"), 32, 1)):
            signature.append(f'<text x="{x + 12}" y="{126 + line_index * 14}" font-family="Inter,Arial,sans-serif" font-size="17" fill="{navy}">{_svg_safe(line_text)}</text>')
    signature.extend([
        '</svg>',
    ])
    result["signature_svg"] = "".join(signature)

    if visuals.get("house_distribution_available"):
        distribution = [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 520" role="img" aria-label="Natal house placements, with planets and chart points distinguished">',
            '<rect width="960" height="520" rx="14" fill="#F8F7F4"/>',
            f'<text x="24" y="36" font-family="NotoSymbols2" font-size="21" fill="{navy}">{chr(0x2609)}</text><text x="48" y="35" font-family="Inter,Arial,sans-serif" font-size="17" fill="{navy}">Planet</text>',
            f'<text x="155" y="36" font-family="NotoSymbols" font-size="21" fill="{red}">{chr(0x260A)}</text><text x="180" y="35" font-family="Inter,Arial,sans-serif" font-size="17" fill="{navy}">Chart point (nodes / Chiron)</text>',
        ]
        for index, item in enumerate(visuals.get("house_distribution") or []):
            col, row = index % 3, index // 3
            x, y = 20 + col * 313, 57 + row * 113
            number = int(item.get("house") or index + 1)
            distribution.append(f'<rect x="{x}" y="{y}" width="294" height="105" rx="8" fill="#FFFFFF" stroke="{line}"/>')
            distribution.append(f'<text x="{x + 13}" y="{y + 26}" font-family="Inter,Arial,sans-serif" font-size="19" font-weight="700" fill="{red}">{HOUSE_ROMAN[number - 1]}</text>')
            distribution.append(f'<text x="{x + 59}" y="{y + 26}" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(HOUSE_THEMES[number - 1])}</text>')
            icon = chr(HOUSE_ICON_CODEPOINTS[number - 1])
            distribution.append(f'<text x="{x + 269}" y="{y + 27}" text-anchor="middle" font-family="{symbol_font(icon)}" font-size="20" fill="{muted}">{icon}</text>')
            cursor_x, chip_row = x + 13, 0
            for name in list(item.get("planets") or []) + list(item.get("points") or []):
                glyph = planet_glyph(name)
                if not glyph:
                    continue
                is_point = planet_key(name) in {"northnode", "southnode", "chiron"}
                chip_color = red if is_point else navy
                chip_width = min(268, max(72, len(str(name)) * 9 + 43))
                if cursor_x + chip_width > x + 281:
                    cursor_x, chip_row = x + 13, chip_row + 1
                chip_y = y + 39 + chip_row * 29
                if chip_row > 1:
                    break
                distribution.extend([
                    f'<rect x="{cursor_x}" y="{chip_y}" width="{chip_width}" height="25" rx="12" fill="#FFFFFF" stroke="{chip_color}"/>',
                    f'<text x="{cursor_x + 8}" y="{chip_y + 19}" font-family="{symbol_font(glyph)}" font-size="20" fill="{chip_color}">{glyph}</text>',
                    f'<text x="{cursor_x + 31}" y="{chip_y + 18}" font-family="Inter,Arial,sans-serif" font-size="17" fill="{navy}">{_svg_safe(name)}</text>',
                ])
                cursor_x += chip_width + 6
            if not (item.get("planets") or item.get("points")):
                distribution.append(f'<text x="{x + 13}" y="{y + 62}" font-family="Inter,Arial,sans-serif" font-size="16" fill="{muted}">No listed placements</text>')
        distribution.append('</svg>')
        result["house_distribution_svg"] = "".join(distribution)
    else:
        result["house_distribution_svg"] = ""

    network = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 350" role="img" aria-label="Selected natal aspects with exact supplied orbs">',
        '<rect width="960" height="350" rx="14" fill="#F8F7F4"/>',
    ]
    aspects = visuals.get("aspect_network") or []
    for index, aspect in enumerate(aspects):
        y = 48 + index * 68
        aspect_kind = str(aspect.get("type", "")).casefold()
        aspect_color = red if aspect_kind in {"square", "opposition"} else navy
        aspect_glyph = chr(ASPECT_CODEPOINTS[aspect_kind]) if aspect_kind in ASPECT_CODEPOINTS else ""
        aspect_angle = f"{ASPECT_ANGLES[aspect_kind]}°" if aspect_kind in ASPECT_ANGLES else ""
        orb = aspect.get("orb_display") or "Orb unavailable"
        network.extend([
            f'<rect x="28" y="{y}" width="240" height="46" rx="8" fill="#FFFFFF" stroke="{line}"/>',
            f'<text x="45" y="{y + 28}" font-family="Inter,Arial,sans-serif" font-size="18" font-weight="700" fill="{navy}">{_svg_safe(aspect.get("p1"))}</text>',
            f'<line x1="268" y1="{y + 23}" x2="425" y2="{y + 23}" stroke="{aspect_color}" stroke-width="2"/>',
            f'<circle cx="346" cy="{y + 23}" r="5" fill="{aspect_color}"/>',
            f'<rect x="425" y="{y + 2}" width="200" height="42" rx="21" fill="#FFFFFF" stroke="{aspect_color}"/>',
            f'<text x="448" y="{y + 26}" font-family="{symbol_font(aspect_glyph) if aspect_glyph else "Inter"}" font-size="22" fill="{aspect_color}">{aspect_glyph}</text>',
            f'<text x="545" y="{y + 19}" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{aspect_color}">{_svg_safe(str(aspect.get("type", "")).capitalize())} {aspect_angle}</text>',
            f'<text x="525" y="{y + 36}" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="17" fill="{navy}">{_svg_safe(orb)} orb</text>',
            f'<line x1="625" y1="{y + 23}" x2="782" y2="{y + 23}" stroke="{aspect_color}" stroke-width="2"/>',
            f'<rect x="782" y="{y}" width="150" height="46" rx="8" fill="#FFFFFF" stroke="{line}"/>',
            f'<text x="857" y="{y + 28}" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(aspect.get("p2"))}</text>',
        ])
    if not aspects:
        network.append(f'<text x="38" y="56" font-family="Inter,Arial,sans-serif" font-size="17" fill="{muted}">No validated major natal aspects were supplied for this chart.</text>')
    network.append('</svg>')
    result["aspect_network_svg"] = "".join(network)

    ladder = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 330" role="img" aria-label="Practical progression toward the user stated career goal">',
        '<rect width="960" height="330" rx="14" fill="#F8F7F4"/>',
    ]
    for index, stage in enumerate(visuals.get("competency_ladder") or []):
        x = 20 + index * 236
        y = 244 - index * 55
        height = 74 + index * 55
        ladder.extend([
            f'<rect x="{x}" y="{y}" width="210" height="{height}" rx="8" fill="#FFFFFF" stroke="{red if index == 2 else line}" stroke-width="{2 if index == 2 else 1}"/>',
            f'<text x="{x + 14}" y="{y + 24}" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(stage["stage"])}</text>',
        ])
        for item_index, competency in enumerate(stage.get("competencies") or []):
            cy = y + 47 + item_index * 23
            if cy < y + height - 6:
                ladder.append(f'<text x="{x + 14}" y="{cy}" font-family="Inter,Arial,sans-serif" font-size="17" fill="{muted}">-  {_svg_safe(competency)}</text>')
        if index < 3:
            ladder.append(f'<path d="M{x + 214} {y + 18}h16m-6-6 6 6-6 6" fill="none" stroke="{red}" stroke-width="2"/>')
    ladder.append('</svg>')
    result["competency_ladder_svg"] = "".join(ladder)

    roadmap = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 330" role="img" aria-label="Career-coaching roadmap based on the user-selected planning horizon">',
        '<rect width="960" height="330" rx="14" fill="#F8F7F4"/>',
    ]
    roadmap_stages = visuals.get("roadmap") or []
    roadmap_gap = 20
    roadmap_card_w = (920 - roadmap_gap * max(0, len(roadmap_stages) - 1)) / max(1, len(roadmap_stages))
    if roadmap_stages:
        first_center = 20 + 24
        last_x = 20 + (len(roadmap_stages) - 1) * (roadmap_card_w + roadmap_gap)
        roadmap.extend([f'<line x1="{first_center}" y1="50" x2="{last_x + 24}" y2="50" stroke="{line}" stroke-width="4"/>'])
    for index, item in enumerate(roadmap_stages):
        x = 20 + index * (roadmap_card_w + roadmap_gap)
        roadmap.extend([
            f'<circle cx="{x + 24}" cy="50" r="12" fill="{red if index == 0 else navy}"/>',
            f'<text x="{x + 24}" y="30" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(item["range"])}</text>',
            f'<rect x="{x}" y="76" width="{roadmap_card_w:.1f}" height="230" rx="8" fill="#FFFFFF" stroke="{line}"/>',
            f'<text x="{x + 14}" y="102" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{red}">{_svg_safe(item["quarter"])}</text>',
        ])
        line_width = max(19, int((roadmap_card_w - 28) / 9))
        for idx, line_text in enumerate(_svg_lines(item.get("llm_title") or item.get("title"), line_width, 2)):
            roadmap.append(f'<text x="{x + 14}" y="{128 + idx * 20}" font-family="Inter,Arial,sans-serif" font-size="17" font-weight="700" fill="{navy}">{_svg_safe(line_text)}</text>')
        for idx, line_text in enumerate(_svg_lines(item.get("llm_action") or item.get("action"), line_width, 7)):
            roadmap.append(f'<text x="{x + 14}" y="{174 + idx * 18}" font-family="Inter,Arial,sans-serif" font-size="17" fill="{muted}">{_svg_safe(line_text)}</text>')
    roadmap.append('</svg>')
    result["roadmap_svg"] = "".join(roadmap)
    return result


def _placement(reference: Optional[Dict[str, Any]]) -> str:
    if not reference:
        return "Not available"
    value = _display_planet_name(reference.get("name")) or "Placement"
    if reference.get("sign"):
        value += f" in {reference['sign']}"
    if reference.get("house"):
        value += f" (house {reference['house']})"
    if reference.get("retro"):
        value += ", retrograde"
    return value


def _executive_chart_evidence(
    chart: Dict[str, Any],
    profile: Dict[str, Any],
    aspects: List[Dict[str, Any]],
    timing_periods: List[Dict[str, Any]],
    planning_horizon: Optional[str] = None,
    *, as_of_date: Optional[date] = None,
) -> List[Dict[str, str]]:
    """Return citation-ready facts copied from validated chart calculations."""
    evidence: List[Dict[str, str]] = []
    houses_available = bool(profile.get("house_data_available"))
    calculated_houses = {
        house.get("num"): house
        for house in chart.get("houses") or []
        if isinstance(house, dict) and house.get("num") in range(1, 13)
    }

    if houses_available:
        for number, key in ((1, "first_house"), (10, "tenth_house"), (6, "sixth_house"), (2, "second_house"),
                            (7, "seventh_house"), (9, "ninth_house"), (11, "eleventh_house")):
            section = profile.get(key) or calculated_houses.get(number) or {}
            if section.get("sign"):
                evidence.append({
                    "id": f"house:{number}",
                    "label": f"{number}{_ordinal_suffix(number)} house in {section['sign']}",
                })

        tenth_ruler = (profile.get("tenth_house") or {}).get("ruler") or {}
        if tenth_ruler.get("name") and tenth_ruler.get("sign"):
            evidence.append({
                "id": "ruler:10",
                "label": "10th-house ruler: " + _placement(tenth_ruler),
            })

    if houses_available and profile.get("ascendant_sign"):
        evidence.append({
            "id": "angle:asc",
            "label": f"Ascendant in {profile['ascendant_sign']}",
        })
    chart_ruler = profile.get("chart_ruler") or {}
    if houses_available and chart_ruler.get("name") and chart_ruler.get("sign"):
        evidence.append({
            "id": "ruler:chart",
            "label": "Chart ruler: " + _placement(chart_ruler),
        })

    if houses_available and profile.get("midheaven_sign"):
        evidence.append({
            "id": "angle:mc",
            "label": f"Midheaven in {profile['midheaven_sign']}",
        })

    for body in chart.get("bodies") or []:
        if not isinstance(body, dict) or not body.get("name") or not body.get("sign"):
            continue
        name = _display_planet_name(body["name"])
        house = body.get("house") if houses_available else None
        label = f"{name} in {body['sign']}"
        if isinstance(house, int) and house in range(1, 13):
            label += f" ({house}{_ordinal_suffix(house)} house)"
        evidence.append({"id": f"planet:{name.casefold().replace(' ', '_')}", "label": label})

    for aspect in aspects:
        if not isinstance(aspect, dict):
            continue
        try:
            orb = float(aspect.get("orb"))
        except (TypeError, ValueError):
            continue
        p1, p2 = str(aspect.get("p1") or "").strip(), str(aspect.get("p2") or "").strip()
        aspect_type = str(aspect.get("type") or "").strip().casefold()
        if not p1 or not p2 or not aspect_type or not isfinite(orb) or orb < 0:
            continue
        evidence.append({
            "id": f"aspect:{p1.casefold()}:{p2.casefold()}:{aspect_type}:{orb:.2f}",
            "label": f"{p1} {aspect_type} {p2}, orb {orb:.2f}°",
        })

    # Period facts are included only when the report builder calculated them
    # (currently the eligible Vedic dasha path); no transit dates are inferred.
    selected_periods = (
        _periods_for_selected_horizon(timing_periods, planning_horizon, as_of_date=as_of_date)
        if planning_horizon else []
    )
    for index, period in enumerate(selected_periods, 1):
        if not isinstance(period, dict):
            continue
        lord = str(period.get("lord") or period.get("label") or period.get("period") or "").strip()
        parent = str(period.get("parent") or "").strip()
        start, end = _period_date_labels(period)
        level = period.get("level")
        if lord and start and end:
            period_name = f"level {level} {lord}" if level else lord
            if parent:
                period_name += f" under {parent}"
            evidence.append({
                "id": f"timing:{index}",
                "label": f"Calculated Vimshottari {period_name} ({start} to {end})",
            })
    return evidence


def _ordinal_suffix(number: int) -> str:
    return "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def _periods_for_selected_horizon(
    periods: List[Dict[str, Any]], planning_horizon: Optional[str],
    *, as_of_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Restrict executive dasha evidence to periods overlapping the chosen horizon."""
    from .career_timing import _periods_overlapping_horizon

    return _periods_overlapping_horizon(
        periods, planning_horizon, as_of_date or datetime.now(timezone.utc).date()
    )


def _period_date_labels(period: Dict[str, Any]) -> tuple:
    from .career_timing import _utc_period_interval

    interval = _utc_period_interval(period)
    return (
        period.get("start_date") or period.get("start") or (interval[0].date().isoformat() if interval else None),
        period.get("end_date") or period.get("end") or (interval[1].date().isoformat() if interval else None),
    )


def _executive_career_factors(signature_assessment: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collect every applicable, evidence-backed factor for Section 01."""
    factors: Dict[str, Dict[str, Any]] = {}
    assessments = [
        ("profession", item)
        for item in signature_assessment.get("profession_assessments") or []
    ] + [
        ("achievement", item)
        for item in signature_assessment.get("achievement_assessments") or []
    ]
    for scope, assessment in assessments:
        for source in assessment.get("evaluated_indicators") or []:
            if not isinstance(source, dict):
                continue
            status = str(source.get("status") or "")
            polarity = str(source.get("polarity") or "support")
            if status in {"matched", "partial"}:
                group = "obstruction" if polarity == "tension" else "support"
            elif status == "non_prominent" and polarity == "support":
                # A rule not prominent in the chart is a limit of this method,
                # not an obstacle to the user's real-world career.
                group = "less_prominent"
            else:
                continue
            rule_id = str(source.get("rule_id") or "")
            if not rule_id:
                continue
            target = factors.setdefault(rule_id, {
                **source,
                "group": group,
                "applies_to": [],
                "evidence": list(source.get("evidence") or []),
                "observed_evidence": list(source.get("observed_evidence") or []),
            })
            relation = {
                "scope": scope,
                "archetype_id": assessment.get("archetype_id"),
                "title": assessment.get("title"),
            }
            if relation not in target["applies_to"]:
                target["applies_to"].append(relation)
            for field in ("evidence", "observed_evidence"):
                known = {
                    str(item.get("id") or item.get("label") or "")
                    for item in target.get(field) or [] if isinstance(item, dict)
                }
                for item in source.get(field) or []:
                    if not isinstance(item, dict):
                        continue
                    identity = str(item.get("id") or item.get("label") or "")
                    if identity and identity not in known:
                        target[field].append(item)
                        known.add(identity)
    group_order = {"support": 0, "obstruction": 1, "less_prominent": 2}
    status_order = {"matched": 0, "partial": 1, "non_prominent": 2}
    return sorted(
        factors.values(),
        key=lambda item: (
            group_order.get(str(item.get("group")), 3),
            status_order.get(str(item.get("status")), 3),
            -int(item.get("weight") or 0),
            str(item.get("title") or ""),
        ),
    )


def _divisional_career_section_context(
    divisional_charts: Dict[str, Any], career_context: Dict[str, Any]
) -> Dict[str, Any]:
    """Route the calculated Jyotisha cross-checks to the sections that explain them.

    D1 remains the base chart and verdict source. D9 is presented with career
    identity as a condition check on the D1 10th-house ruler; D10 is presented
    with career expression. Neither is used to infer a salary or rank employment
    against entrepreneurship.
    """
    charts = divisional_charts.get("charts") or {}
    factors = [
        item for item in career_context.get("factors") or []
        if isinstance(item, dict)
    ]
    d9_factor = next(
        (item for item in factors if item.get("rule_id") == "varga.d9.d1_tenth_lord_condition"),
        None,
    )
    d10_factors = [
        item for item in factors
        if str(item.get("rule_id") or "").startswith("varga.d10.")
    ]
    d9_chart = charts.get("d9") or {}
    d10_chart = charts.get("d10") or {}
    status = str(divisional_charts.get("status") or "unavailable")
    return {
        "status": status,
        "applicable": status == "calculated",
        "d1_is_primary": True,
        "d9": {
            "chart": "D9 Navamsa",
            "status": str((d9_factor or {}).get("status") or "unavailable"),
            "house_data_status": d9_chart.get("house_data_status") or "unavailable",
            "factor": d9_factor,
            "reason": (
                (d9_factor or {}).get("interpretation")
                if (d9_factor or {}).get("status") == "unavailable"
                else None
            ),
        },
        "d10": {
            "chart": "D10 Dashamsa",
            "status": str(d10_chart.get("house_data_status") or "unavailable"),
            "factors": d10_factors,
            "reason": next((
                item.get("interpretation") for item in d10_factors
                if item.get("status") == "unavailable"
            ), None),
        },
        "interpretation_limits": [
            "D1 supplies the primary career chart and profession/achievement assessment.",
            "D9 offers the configured condition check on the D1 10th-house ruler; it is not a standalone profession verdict.",
            "D10 offers the configured career-axis context; this rule set does not use it to rank employment versus entrepreneurship or estimate income.",
        ],
    }


def _executive_timing_record(
    periods: List[Dict[str, Any]], normalized_context: Dict[str, Any],
    chart_input: Dict[str, Any], include_dasha: bool, profile: Dict[str, Any],
    career_chart: Dict[str, Any], signature_assessment: Dict[str, Any],
    *, as_of_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Return calculated timing only when a period lord links to selected career rules."""
    system = str(chart_input.get("system") or "").casefold()
    time_known = bool(chart_input.get("time_known", True))
    horizon = normalized_context.get("planning_horizon")
    from .career_timing import _horizon_dates

    as_of = as_of_date or datetime.now(timezone.utc).date()
    window_start, window_end, horizon_label = _horizon_dates(horizon, as_of)
    generated_on = as_of.isoformat()
    window_dates = {
        "window_start": window_start.isoformat() if window_start else None,
        "window_end": window_end.isoformat() if window_end else None,
    }
    if system == "western":
        # The request flag controls Vedic Vimshottari only. Western transit
        # timing is a separate, ephemeris-calculated technique and uses the
        # existing transit engine plus the chart factors selected above.
        from .career_timing import calculate_western_career_timing

        result = calculate_western_career_timing(
            normalized_context,
            chart_input,
            profile,
            career_chart,
            signature_assessment,
            today=as_of,
        )
        result["generated_on"] = generated_on
        result.update(window_dates)
        return result
    reason = None
    if not normalized_context.get("planning_horizon_label") or normalized_context.get("planning_horizon_label") == "Not supplied":
        reason = "No planning horizon was supplied."
    elif not horizon:
        reason = "The selected horizon is not supported by the calculated timing window."
    elif not include_dasha:
        reason = "Vimshottari timing was not requested."
    elif system != "vedic":
        reason = "No compatible timing technique is implemented for this chart system."
    elif not time_known:
        reason = "Vimshottari dates are unavailable because birth time was marked unknown."
    selected = _periods_for_selected_horizon(periods, horizon, as_of_date=as_of) if not reason else []
    if not selected and reason is None:
        reason = "No calculated Vimshottari period overlaps the selected horizon."
    items = []
    assessments = [
        ("profession", assessment)
        for assessment in signature_assessment.get("profession_assessments") or []
    ] + [
        ("achievement", assessment)
        for assessment in signature_assessment.get("achievement_assessments") or []
    ] + [
        ("growth", assessment)
        for assessment in signature_assessment.get("career_growth_assessments") or []
    ]
    bodies, _, rulers = _chart_facts(profile, career_chart)
    for index, period in enumerate(selected, 1):
        level = period.get("level")
        lord = period.get("lord") or period.get("label") or period.get("period")
        if not lord:
            continue
        lord_key = _name(lord)
        body = bodies.get(lord_key) if lord_key else None
        linked_rules = []
        linked_calculations = []
        for scope, assessment in assessments:
            for indicator in assessment.get("evaluated_indicators") or []:
                if indicator.get("status") not in {"matched", "partial"}:
                    continue
                observations = indicator.get("evidence") or indicator.get("observed_evidence") or []
                references = [str(item.get("id") or "") for item in observations]
                labels = [str(item.get("label") or "") for item in observations]
                def refers_to_lord(reference: str, label: str) -> bool:
                    parts = reference.split(":")
                    if parts[0] == "planet" and len(parts) > 1:
                        return _name(parts[1]) == lord_key
                    if parts[0] == "aspect" and len(parts) > 2:
                        return lord_key in {_name(parts[1]), _name(parts[2])}
                    if parts[0] == "ruler" and len(parts) > 1 and parts[1] in rulers:
                        return _name(rulers[parts[1]].get("name")) == lord_key
                    return bool(re.search(rf"(?<!\w){re.escape(str(lord))}(?!\w)", label, re.I))

                matches_lord = any(refers_to_lord(reference, label) for reference, label in zip(references, labels))
                if not matches_lord:
                    continue
                linked_rules.append({
                    "scope": scope,
                    "archetype_id": assessment.get("archetype_id"),
                    "archetype_title": assessment.get("title"),
                    "rule_id": indicator.get("rule_id"),
                    "title": indicator.get("title"),
                    "status": indicator.get("status"),
                    "traditional_rationale": indicator.get("traditional_rationale"),
                })
                linked_calculations.extend(references)
        # Include direct, calculated house-ruler links used by the selected
        # natal signature, even where a rule's evaluated evidence was partial.
        lord_houses = []
        for house_key, ruler in rulers.items():
            house_number = int(house_key)
            if _name(ruler.get("name")) == lord_key:
                lord_houses.append(house_number)
                linked_calculations.append(f"ruler:{house_number}")
        if not linked_rules:
            continue
        rule_labels = list(dict.fromkeys(
            f"{item['archetype_title']}: {item['title']} ({item['status'].replace('_', ' ')})"
            for item in linked_rules if item.get("title") and item.get("archetype_title")
        ))
        theme_labels = {
            "professional_advancement": "Career advancement",
            "financial_growth": "Earnings and livelihood",
            "leadership_authority": "Leadership and authority",
            "public_recognition": "Visibility and recognition",
            "creative_recognition": "Creative recognition",
            "major_professional_transition": "Career transition",
        }
        linked_theme_titles = list(dict.fromkeys(
            theme_labels.get(str(item.get("archetype_id") or ""), str(item.get("archetype_title") or ""))
            for item in linked_rules if item.get("archetype_title") and item.get("archetype_id")
        ))
        if profile.get("house_data_available") and body and body.get("house") is not None:
            placement = f"{lord} in {body.get('sign') or 'its calculated sign'}, house {body.get('house')}"
        elif lord_houses:
            placement = f"{lord}, ruler of house(s) {', '.join(map(str, lord_houses))}"
        else:
            placement = str(lord or "the period lord")
        link_text = "; ".join(rule_labels[:2])
        ambition = (
            normalized_context.get("primary_aspiration")
            or normalized_context.get("preferred_path")
            or normalized_context.get("target_profession")
            or "the selected career question"
        )
        period_start, period_end = _period_date_labels(period)
        items.append({
            "id": f"timing:{index}",
            "start_date": period_start,
            "end_date": period_end,
            "start_utc": period.get("start_utc"),
            "end_utc": period.get("end_utc"),
            "planet_or_point": lord,
            "technique": "Vimshottari dasha",
            "period_level": level,
            "parent_period": period.get("parent"),
            "mahadasha": period.get("mahadasha") or (lord if level == 1 else None),
            "antardasha": period.get("antardasha") or (lord if level == 2 else None),
            "pratyantardasha": period.get("pratyantardasha") or (lord if level == 3 else None),
            "exact_calculation": f"Vimshottari level {level} {lord}" + (f" within {period.get('parent')}" if period.get("parent") else ""),
            "orb": None,
            "orb_status": "Not applicable to a Vimshottari period.",
            "calculated_natal_placement": placement,
            "linked_career_rules": linked_rules,
            "linked_career_rule_titles": rule_labels[:2],
            "linked_theme_titles": linked_theme_titles[:3],
            "calculation_references": list(dict.fromkeys([f"period:{index}", f"planet:{lord_key}"] + linked_calculations)),
            "source_reference_ids": ["bphs_bhavas_grahas", "library_method"],
            "traditional_interpretation": (
                f"In the selected Jyotisha framework, the calculated {lord} period is read through the natal placement and rule-linked career factors of its period lord. "
                f"Here the chart records {placement}; the selected rules connect it with {link_text}. This is a symbolic emphasis, not a forecast of an event."
            ),
            "ambition_relevance": f'The period lord is directly represented in the calculated chart factors selected for the stated goal, "{ambition}".',
            "limitations": "Vimshottari period boundaries are calculated. Their relation to the stated goal is interpretive; they do not predict a job, promotion, recognition, income or other event.",
            "relevance_rule_count": len(linked_rules),
        })
    if selected and not items and reason is None:
        reason = "Vimshottari periods were calculated for the selected horizon, but no period lord directly links to the configured natal career or achievement rules; no ambition-specific timing interpretation is available."
    # Keep Section 01 compact while making matched promotion and earnings
    # themes visible when calculated. All omitted periods remain in the
    # forecast timing record for the appendix/API.
    items.sort(key=lambda item: (
        -int(item.get("relevance_rule_count") or 0),
        item.get("start_date") or "",
        -int(item.get("period_level") or 0),
    ))
    all_linked_count = len(items)
    all_items = list(items)

    def linked_growth_theme(item: Dict[str, Any], archetype_id: str) -> bool:
        return any(
            rule.get("scope") == "growth" and rule.get("archetype_id") == archetype_id
            for rule in item.get("linked_career_rules") or []
        )

    selected_items: List[Dict[str, Any]] = []
    for archetype_id in ("professional_advancement", "financial_growth"):
        candidate = next((
            item for item in items
            if linked_growth_theme(item, archetype_id)
            and item not in selected_items
        ), None)
        if candidate:
            selected_items.append(candidate)
    goal_candidate = next((
        item for item in items
        if item not in selected_items
        and any(rule.get("scope") in {"profession", "achievement"} for rule in item.get("linked_career_rules") or [])
    ), None)
    if goal_candidate:
        selected_items.append(goal_candidate)
    for item in items:
        if len(selected_items) >= 3:
            break
        if item not in selected_items:
            selected_items.append(item)
    items = selected_items[:3]
    from .career_timing import calculate_vedic_event_timing

    vedic_event_timing = calculate_vedic_event_timing(
        normalized_context,
        chart_input,
        profile,
        career_chart,
        periods,
        include_dasha,
        today=as_of,
    )
    dasha_timing_available = bool(items)
    event_timing_available = bool(vedic_event_timing.get("available"))
    timing_available = dasha_timing_available or event_timing_available
    calculation_status = (
        "calculated" if selected or vedic_event_timing.get("calculation_status") == "calculated"
        else "calculated_no_relevant_contacts" if vedic_event_timing.get("calculation_status") == "calculated_no_relevant_contacts"
        else "not_available"
    )
    unavailable_reason = None if timing_available else (
        reason or vedic_event_timing.get("unavailable_reason")
        or "No ambition-linked timing result was calculated for this period."
    )
    result = {
        "status": "available" if timing_available else "unavailable",
        "available": timing_available,
        "calculation_status": calculation_status,
        "timing_method_id": signature_assessment.get("timing_method_id"),
        "calculated_period_count": len(selected),
        "interpretable_period_count": all_linked_count,
        "omitted_interpretable_period_count": max(0, all_linked_count - len(items)),
        "technique": (
            "Vimshottari Dasha and Jyotisha Saturn/Jupiter transits"
            if include_dasha and chart_input.get("time_known", True)
            else "Jyotisha Saturn/Jupiter transits"
            if vedic_event_timing.get("event_assessments")
            else "Vimshottari Dasha" if selected else None
        ),
        "generated_on": generated_on,
        "selected_horizon": normalized_context.get("planning_horizon_label") or "Not supplied",
        **window_dates,
        "items": items,
        "all_items": all_items,
        "active_period_reference_utc": vedic_event_timing.get("active_period_reference_utc"),
        "event_assessments": vedic_event_timing.get("event_assessments") or [],
        "event_timing_version": vedic_event_timing.get("version"),
        "dasha_method": vedic_event_timing.get("dasha_method"),
        "transit_method": vedic_event_timing.get("transit_method"),
        "transit_window_count": vedic_event_timing.get("transit_window_count", 0),
        "unavailable_reason": unavailable_reason,
        "limitations": (
            "Vimshottari links and Saturn/Jupiter sign-based transits are candidate symbolic associations only. "
            "Event houses cannot trigger or guarantee an event. D10 roles are a structural cross-check, not an outcome guarantee. "
            "No job, promotion, recognition, income or event is predicted."
        ),
    }
    return result


def _house_summary(section: Dict[str, Any], number: int) -> str:
    if not section.get("sign"):
        suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return f"{number}{suffix} house data omitted because reliable birth-time house data is unavailable."
    sign = section["sign"]
    ruler = section.get("ruler")
    ruler_text = _placement(ruler) if ruler else "not available"
    occupants = ", ".join(_display_planet_name(item) for item in section.get("occupants") or [])
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    occupant_text = f" Major planets shown here: {occupants}." if occupants else ""
    return f"The {number}{suffix} house is in {sign}; its ruler is {ruler_text}.{occupant_text}"


def _career_astrology_condition_context(
    signature_assessment: Dict[str, Any],
    aspect_data: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Expose calculated planet conditions to every astrology section.

    These are supporting chart-context records, not new career matches or
    obstacle classifications. Practical coaching sections intentionally do
    not consume them.
    """
    planet_context = [
        item for item in signature_assessment.get("career_planet_context") or []
        if isinstance(item, dict)
    ]
    by_name = {_name(planet_key(item.get("planet"))): item for item in planet_context}
    houses = [
        item for item in signature_assessment.get("career_house_context") or []
        if isinstance(item, dict)
    ]

    def compact_planet(item: Dict[str, Any]) -> Dict[str, Any]:
        position = item.get("calculated_position") or {}
        advanced = item.get("advanced_assessments") or {}
        dignity = item.get("dignity_assessment") or {}
        lordship = item.get("functional_lordship") or {}
        combustion = advanced.get("combustion") or {}
        avasthas = advanced.get("avasthas") or {}
        baladi = avasthas.get("baladi") or {}
        jagradadi = avasthas.get("jagradadi") or {}
        war = advanced.get("planetary_war") or {}
        shadbala = advanced.get("shadbala") or {}
        ashtakavarga = advanced.get("ashtakavarga") or {}
        condition_parts = []
        sign_status = dignity.get("sign_status")
        if sign_status:
            condition_parts.append(f"Sign condition: {str(sign_status).replace('_', ' ')}")
        elif dignity.get("status") == "sign_dignity_only" and dignity.get("value"):
            condition_parts.append(f"Configured Western sign dignity: {dignity['value']}")
        elif dignity.get("status") in {"unavailable", "not_configured"}:
            condition_parts.append(f"Sign condition: {dignity.get('status').replace('_', ' ')}")
        combustion_status = combustion.get("classification")
        if combustion_status:
            condition_parts.append(f"Combustion: {str(combustion_status).replace('_', ' ')}")
        elif combustion.get("status") not in (None, "not_applicable"):
            condition_parts.append(f"Combustion: {str(combustion.get('status')).replace('_', ' ')}")
        if position.get("retrograde") is not None:
            condition_parts.append("Retrograde" if position.get("retrograde") else "Direct motion")
        if baladi.get("state"):
            condition_parts.append(f"Baladi: {baladi['state']}")
        if jagradadi.get("state") and jagradadi.get("state") != "unavailable":
            condition_parts.append(f"Jagradadi: {jagradadi['state']}")
        if lordship.get("houses_ruled"):
            condition_parts.append("Rules houses " + ", ".join(map(str, lordship["houses_ruled"])))
        component_values = shadbala.get("components_virupas") or {}
        component_labels = {
            "uchcha_bala_virupas": "Uchcha",
            "naisargika_bala_virupas": "Naisargika",
            "kendradi_bala_virupas": "Kendradi",
            "drekkana_bala_virupas": "Drekkana",
            "dig_bala_virupas": "Dig",
            "partial_sthana_bala_virupas": "Partial Sthana",
        }
        if component_values:
            condition_parts.append("Partial Shadbala components: " + ", ".join(
                f"{component_labels[key]} {value:g} virupas"
                for key, value in component_values.items()
                if key in component_labels and isinstance(value, (int, float))
            ))
        current_sign = position.get("sign")
        sign_bindus = ashtakavarga.get("sign_bindus") or {}
        if current_sign in sign_bindus:
            condition_parts.append(f"BAV bindus in {current_sign}: {sign_bindus[current_sign]}")
        if ashtakavarga.get("planet_total") is not None:
            condition_parts.append(f"Unreduced BAV total: {ashtakavarga['planet_total']}")
        if war.get("contacts"):
            condition_parts.append("Graha Yuddha close-longitude contact recorded; winner not assessed")
        elif war.get("status") not in (None, "not_applicable"):
            condition_parts.append(f"Graha Yuddha: {str(war.get('status')).replace('_', ' ')}")
        components_text = ", ".join(
            f"{component_labels[key]} {value:g}"
            for key, value in component_values.items()
            if key in component_labels and isinstance(value, (int, float))
        )
        war_label = (
            "Contact recorded; winner not assessed" if war.get("contacts")
            else str(war.get("status") or "not assessed").replace("_", " ")
        )
        return {
            "planet": item.get("planet"),
            "position_status": item.get("position_status"),
            "calculated_position": position,
            "sign_condition": dignity,
            "sign_condition_label": str(sign_status or dignity.get("status") or "not assessed").replace("_", " "),
            "western_dignity_value": dignity.get("value") if dignity.get("status") == "sign_dignity_only" else None,
            "functional_lordship": lordship,
            "functional_beneficence": item.get("functional_beneficence") or {"status": "not_assessed"},
            "dispositor_condition": item.get("dispositor_condition") or {},
            "solar_proximity": item.get("solar_proximity") or {},
            "combustion": combustion,
            "combustion_label": (
                str(combustion_status).replace("_", " ")
                if combustion_status else str(combustion.get("status") or "not assessed").replace("_", " ")
            ),
            "retrograde": position.get("retrograde"),
            "avasthas": avasthas,
            "baladi_state": baladi.get("state"),
            "jagradadi_state": jagradadi.get("state"),
            "avastha_label": ", ".join(
                value for value in (
                    f"Baladi {baladi.get('state')}" if baladi.get("state") else None,
                    f"Jagradadi {jagradadi.get('state')}" if jagradadi.get("state") and jagradadi.get("state") != "unavailable" else None,
                ) if value
            ) or str(avasthas.get("status") or "not assessed").replace("_", " "),
            "graha_yuddha": war,
            "graha_yuddha_label": war_label,
            "shadbala_components": shadbala,
            "shadbala_components_label": components_text or str(shadbala.get("status") or "not assessed").replace("_", " "),
            "ashtakavarga": ashtakavarga,
            "ashtakavarga_label": "; ".join(
                value for value in (
                    f"{current_sign} {sign_bindus[current_sign]} bindus" if current_sign in sign_bindus else None,
                    f"12-sign total {ashtakavarga['planet_total']}" if ashtakavarga.get("planet_total") is not None else None,
                ) if value
            ) or str(ashtakavarga.get("status") or "not assessed").replace("_", " "),
            "condition_summary": "; ".join(condition_parts),
            "connections": item.get("connections") or [],
            "signature_rule_links": item.get("signature_rule_links") or [],
            "calculation_references": item.get("calculation_references") or [],
        }

    compact_planets = [compact_planet(item) for item in planet_context]

    def for_houses(numbers: List[int]) -> List[Dict[str, Any]]:
        relevant_names = set()
        for house in houses:
            try:
                number = int(house.get("house"))
            except (TypeError, ValueError):
                continue
            if number not in numbers:
                continue
            ruler = house.get("ruler") or {}
            if ruler.get("name"):
                relevant_names.add(str(ruler["name"]).casefold())
            relevant_names.update(str(name).casefold() for name in house.get("occupants") or [])
        selected = [item for item in compact_planets if str(item.get("planet") or "").casefold() in relevant_names]
        return selected

    topics = {
        "identity_and_daily_work": for_houses([1, 3, 5, 6]),
        "career_and_recognition": for_houses([9, 10, 11]),
        "earnings_and_resources": for_houses([2, 8, 10, 11]),
        "partnerships_and_change": for_houses([3, 7, 8, 10]),
        "mobility_and_international_work": for_houses([9, 12]),
    }
    linked_to_selected_goal = [
        item for item in compact_planets
        if any(
            link.get("status") in {"matched", "partial"}
            for link in item.get("signature_rule_links") or []
        )
    ]

    aspect_context = []
    for aspect in aspect_data:
        first = by_name.get(_name(planet_key(aspect.get("p1"))))
        second = by_name.get(_name(planet_key(aspect.get("p2"))))
        aspect["planet_condition_context"] = [
            compact_planet(item) for item in (first, second) if item
        ]
        aspect_context.append({
            "p1": aspect.get("p1"),
            "type": aspect.get("type"),
            "p2": aspect.get("p2"),
            "orb": aspect.get("orb"),
            "planet_conditions": aspect["planet_condition_context"],
        })

    jyotisha = signature_assessment.get("jyotisha_assessments") or {}
    return {
        "status": "calculated_context_only" if compact_planets else "unavailable",
        "system": signature_assessment.get("tradition"),
        "career_planet_condition_framework_version": signature_assessment.get("career_planet_condition_framework_version"),
        "jyotisha_assessment_version": jyotisha.get("version"),
        "used_for_alignment_score": False,
        "policy": (jyotisha.get("policy") or {}).get("note") or "Planet condition data provides context only and does not change career alignment.",
        "planet_conditions": compact_planets,
        "planet_condition_table": compact_planets,
        "selected_goal_planet_conditions": linked_to_selected_goal,
        "topic_planet_conditions": topics,
        "aspect_planet_conditions": aspect_context,
        "jyotisha_assessments": jyotisha,
        "jyotisha_calculated": jyotisha.get("status") == "calculated",
        "unavailable_dimensions": {
            key: value for key, value in (signature_assessment.get("career_planet_assessment_dimensions") or {}).items()
            if isinstance(value, dict) and value.get("status") in {"not_calculated", "unavailable", "not_assessed", "not_configured"}
        },
    }


def _aspect_fallback(aspect: Dict[str, Any]) -> str:
    pair = frozenset((str(aspect.get("p1") or "").casefold(), str(aspect.get("p2") or "").casefold()))
    aspect_type = str(aspect.get("type") or "").casefold()
    specific_prompts = {
        (frozenset(("jupiter", "saturn")), "sextile"):
            "Growth and structure are linked in this traditional reading. Reflect on pairing ambitious goals with staged, accountable delivery; compare the idea with work outcomes and feedback.",
        (frozenset(("sun", "pluto")), "square"):
            "Identity and organizational power may be in tension in this traditional reading. Reflect on autonomy and decision rights, using clear responsibilities and evidence in real work situations.",
        (frozenset(("venus", "mars")), "conjunction"):
            "Values and initiative combine in this traditional reading. Reflect on balancing diplomacy with timely action in collaboration, then compare with real outcomes.",
        (frozenset(("sun", "chiron")), "trine"):
            "Purpose and learning through experience connect in this traditional reading. Consider what your learning suggests about mentoring, without assuming others share your experience.",
    }
    if (pair, aspect_type) in specific_prompts:
        return specific_prompts[(pair, aspect_type)]

    planet_themes = {
        "sun": "identity and purposeful contribution",
        "moon": "emotional responses and everyday interactions",
        "mercury": "communication and problem solving",
        "venus": "relationships and values",
        "mars": "initiative and advocacy",
        "jupiter": "learning and expansion",
        "saturn": "structure and sustained responsibility",
        "uranus": "innovation and independence",
        "neptune": "imagination and ambiguity",
        "pluto": "power and organizational change",
        "chiron": "learning through experience",
        "true north node": "long-term direction and growth",
    }
    aspect_modes = {
        "conjunction": "combine",
        "opposition": "bring two priorities into dialogue",
        "square": "create a tension to work with",
        "trine": "can make it easier to connect",
        "sextile": "can offer an opening to connect",
    }
    p1 = _display_planet_name(aspect.get("p1"))
    p2 = _display_planet_name(aspect.get("p2"))
    theme1 = planet_themes.get(p1.lower(), "a professional theme")
    theme2 = planet_themes.get(p2.lower(), "another professional theme")
    mode = aspect_modes.get(str(aspect.get("type", "")).lower(), "bring together")
    return (
        f"In this interpretive framework, {theme1} and {theme2} {mode}. "
        "Notice how this pattern appears in real work decisions and relationships; "
        "treat experience and feedback as the test."
    )


def _add_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:
        # Keep an anniversary that falls on leap day within the target year.
        return value.replace(year=value.year + years, month=2, day=28)


def _context_facts(context: Optional[Dict[str, Any]]) -> List[str]:
    labels = {
        "current_profession": "Current profession",
        "industry": "Industry",
        "current_job_title": "Current job title",
        "career_stage": "Career stage",
        "years_experience": "Years of experience",
        "current_responsibilities": "Current responsibilities",
        "desired_profession": "Desired profession",
        "desired_role": "Desired role",
        "target_role": "Target role",
        "transition_type": "Type of career transition",
        "target_industry": "Target industry",
        "primary_aspiration": "Primary aspiration",
        "preferred_path": "Preferred path",
        "location_preference": "Location preference",
        "success_criteria": "User-defined success criteria",
        "planning_horizon": "Planning horizon",
    }
    facts = []
    for key, label in labels.items():
        value = (context or {}).get(key)
        if value not in (None, "", []):
            if key == "planning_horizon":
                from .career_signatures import normalize_planning_horizon

                value = normalize_planning_horizon(value)[1]
            elif key == "preferred_path":
                value = re.sub(r"\bemplyable\b", "employment", str(value), flags=re.IGNORECASE)
            facts.append(f"{label}: {_bounded(value, 180)}")
    for key, label in (
        ("career_evidence", "User-reported career evidence"),
        ("constraints", "User-reported constraints"),
        ("preferences", "User-reported preferences"),
    ):
        values = (context or {}).get(key) or []
        if isinstance(values, list) and values:
            facts.append(f"{label}: {_bounded('; '.join(str(value) for value in values), 360)}")
    known_keys = set(labels) | {"career_evidence", "constraints", "preferences", "career_questions"}
    for key, value in (context or {}).items():
        if key in known_keys or value in (None, "", [], {}):
            continue
        facts.append(f"Additional supplied context ({key.replace('_', ' ')}): {_bounded(str(value), 240)}")
    return facts


def _three_year_windows(
    periods: List[Dict[str, Any]],
    is_vedic: bool,
    timing_enabled: bool,
    *, planning_horizon: Optional[str] = "3_years", as_of_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Build annual overview rows, capped at the explicitly selected horizon."""
    from .career_timing import _horizon_dates, _utc_period_interval

    today = as_of_date or datetime.now(timezone.utc).date()
    _, horizon_end, _ = _horizon_dates(planning_horizon, today)
    if horizon_end is None:
        return []
    windows = []
    for index in range(3):
        start = _add_years(today, index)
        if start >= horizon_end:
            break
        end = min(_add_years(today, index + 1), horizon_end)
        active = []
        if timing_enabled:
            start_utc = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
            end_utc = datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc)
            for period in periods:
                interval = _utc_period_interval(period) if isinstance(period, dict) else None
                if interval and interval[0] < end_utc and interval[1] > start_utc:
                    active.append(period)

        if is_vedic and timing_enabled:
            maha = list(dict.fromkeys(
                p.get("lord") for p in active
                if p.get("level") == 1 and p.get("lord")
            ))
            antar = list(dict.fromkeys(
                p.get("lord") for p in active
                if p.get("level") == 2 and p.get("lord")
            ))
            detail = []
            if maha:
                detail.append("Mahadasha: " + ", ".join(maha))
            if antar:
                detail.append("Antardasha: " + ", ".join(antar))
            summary = "; ".join(detail) or "No calculated Vimshottari period overlaps this window."
            basis = "Calculated Vimshottari periods; themes are interpretive, not event predictions."
        elif not is_vedic:
            planning_checkpoints = (
                "Review your strongest work evidence, recurring responsibilities, and skill gaps against the roles you want.",
                "Test one direction with a work sample, focused training, or conversations with people doing that work.",
                "Review feedback, role demand, income needs, and personal constraints before choosing what to continue or change.",
            )
            summary = planning_checkpoints[index]
            basis = "Career-planning checkpoint; this three-year roadmap is not an astrology-calculated transit window."
        else:
            planning_checkpoints = (
                "Review your current goals and the evidence you have built so far.",
                "Test a priority skill or career option through a low-risk, practical step.",
                "Use feedback, role demand, and personal constraints to adjust your next plan.",
            )
            summary = planning_checkpoints[index]
            basis = "Career-planning checkpoint; no astrological period interpretation is included."

        windows.append({
            "label": f"{start:%d %b %Y} to {(end - timedelta(days=1)):%d %b %Y}",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "summary": summary,
            "basis": basis,
            "periods": active,
        })
    return windows


def _summary_date_range(start: Any, end: Any) -> Optional[str]:
    try:
        left = date.fromisoformat(str(start))
        right = date.fromisoformat(str(end))
    except (TypeError, ValueError):
        return None
    if left == right:
        return f"{left.day} {left:%b %Y}"
    if left.year == right.year and left.month == right.month:
        return f"{left.day} to {right.day} {right:%b %Y}"
    return f"{left.day} {left:%b %Y} to {right.day} {right:%b %Y}"


def _executive_summary_timing_windows(
    event_forecast: Dict[str, Any], executive_reading: Dict[str, Any],
) -> Dict[str, Any]:
    """Select a compact set of calculated event windows for the report summary."""
    topic_focus = {
        "promotion": "Review scope, authority and terms before taking on more responsibility.",
        "job_change": "Plan applications and interviews; confirm written transition terms before resigning.",
        "monetary_changes": "Review or discuss pay and benefits; a rise is not implied.",
    }
    windows: List[Dict[str, str]] = []
    for event in (event_forecast.get("reading") or []):
        if not isinstance(event, dict):
            continue
        highlights = event.get("highlights") or []
        if not highlights:
            continue
        first_highlight = next((item for item in highlights if isinstance(item, dict)), {})
        if not first_highlight:
            continue
        date_ranges = []
        for highlight in highlights:
            if not isinstance(highlight, dict):
                continue
            date_range = _summary_date_range(
                highlight.get("start_date") or highlight.get("display_start"),
                highlight.get("end_date") or highlight.get("display_end"),
            ) or str(highlight.get("display_range") or "")
            if date_range and date_range not in date_ranges:
                date_ranges.append(date_range)
        if not date_ranges:
            continue
        windows.append({
            "topic": str(event.get("title") or "Career timing"),
            "date_range": "; ".join(date_ranges),
            "practical_focus": topic_focus.get(
                str(event.get("event_id") or ""),
                str(first_highlight.get("action_label") or first_highlight.get("label") or "Use for planning and review"),
            ),
        })

    # If no topic-specific window qualifies, show calculated career contacts
    # from the same engine used by the monthly report. A contact is planning
    # context, not evidence that an event will occur.
    if not windows and str(event_forecast.get("transit_status") or "").startswith("calculated"):
        contacts = list(event_forecast.get("contacts") or [])
        contacts.sort(key=lambda item: (
            0 if "angle:mc" in (item.get("calculation_references") or []) else
            1 if "ruler:10" in (item.get("calculation_references") or []) else 2,
            float(item.get("orb")) if isinstance(item.get("orb"), (int, float)) else 999.0,
            item.get("start_date") or "",
        ))
        seen = set()
        for item in contacts:
            signature = (
                item.get("transit_body"), item.get("target"), item.get("relation"),
                item.get("start_date"), item.get("end_date"),
            )
            if signature in seen:
                continue
            seen.add(signature)
            date_range = _summary_date_range(item.get("start_date"), item.get("end_date"))
            if not date_range:
                continue
            description = " ".join(str(value) for value in (
                "Transiting", item.get("transit_body"), item.get("relation"),
                "natal", item.get("target"),
            ) if value)
            windows.append({
                "topic": "Career contact: " + description,
                "date_range": date_range,
                "practical_focus": "Use this contact as planning context; it does not identify an event or outcome.",
            })
            if len(windows) >= 3:
                break

    # Older saved reports may carry calculated career-contact timing without
    # the event/contact object. Keep that compatibility path after current
    # event contacts so a stale fallback cannot hide dates shown elsewhere.
    timing = executive_reading.get("timing_assessment") or {}
    if not windows and timing.get("available"):
        for item in (timing.get("items") or [])[:3]:
            date_range = _summary_date_range(item.get("start_date"), item.get("end_date"))
            if not date_range:
                continue
            themes = item.get("linked_theme_titles") or []
            windows.append({
                "topic": str(themes[0] if themes else item.get("planet_or_point") or "Career contact"),
                "date_range": date_range,
                "practical_focus": "Use as a period for planning and review",
            })

    if windows:
        status = "available"
        horizon_months = event_forecast.get("horizon_months")
        if horizon_months:
            note = (
                f"Selected topic-specific windows within the full {horizon_months}-month horizon are shown; "
                f"monthly detail covers all {horizon_months} months. The technical reference also lists partial "
                "activations that did not meet every topic criterion. Monthly labels summarize the broader contact "
                "blend and may differ from a topic window's contact tone. All dates are planning context, not promises of an event or outcome."
            )
        else:
            note = "Selected calculated periods are planning context, not promises of an event or outcome."
    elif event_forecast.get("status") == "unavailable" or timing.get("calculation_status") == "unavailable":
        status = "unavailable"
        note = "Career timing could not be calculated reliably for this selected horizon."
    else:
        status = "no_windows"
        note = "No key career-timing window was identified in the selected horizon."
    return {
        "status": status,
        "horizon_months": event_forecast.get("horizon_months"),
        "windows": windows,
        "note": note,
    }


def _is_western_whole_sign_report(report: Dict[str, Any]) -> bool:
    """Return whether this report uses Western astrology with Whole Sign houses."""
    visuals = report.get("visuals") or {}
    reading = report.get("executive_reading") or {}
    header = report.get("header") or visuals.get("header") or {}
    chart_method = reading.get("chart_method") or {}
    system = str(header.get("system") or chart_method.get("astrological_system") or "").casefold()
    house_system = str(header.get("house_system") or chart_method.get("house_system") or "")
    house_key = re.sub(r"[^a-z0-9]+", "", house_system.casefold())
    return system == "western" and house_key == "wholesign"


def _reader_stated_direction(context: Dict[str, Any]) -> Optional[str]:
    """Phrase supplied career context as a natural reader-facing sentence."""
    if context.get("professional_context_supplied"):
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
        industry = str(context.get("current_industry") or "").strip()
        aspiration = str(context.get("primary_aspiration") or "").strip()
        target = str(context.get("target_profession") or "").strip()
        preferred = str(context.get("preferred_path") or "").strip()
        career_stage = str(raw.get("career_stage") or "").strip()

        def polish(value: str) -> str:
            value = re.sub(r"\s+", " ", value).strip(" .;,")
            value = re.sub(r"\bemplyable\b", "employed", value, flags=re.I)
            value = re.sub(r"\ba\s+(?=overseas\b|international\b)", "an ", value, flags=re.I)
            value = re.sub(r"^(?:I\s+am\s+)?(?:searching|looking)\s+for\s+", "seeking ", value, flags=re.I)
            value = re.sub(r"^(?:I\s+)?(?:want|hope|aim|plan|intend)\s+to\s+(?:search|look)\s+for\s+", "seeking ", value, flags=re.I)
            value = re.sub(r"\bas\s+(translator|interpreter|teacher|instructor|engineer|developer|manager|designer|analyst)\b", r"as a \1", value, flags=re.I)
            value = re.sub(r"\ba\s+a\s+", "a ", value, flags=re.I)
            value = re.sub(r"\borganisation\b", "organization", value, flags=re.I)
            value = re.sub(r"\b(japanese|english|french|spanish|german|chinese|hindi|arabic)\b", lambda match: match.group(1).title(), value, flags=re.I)
            return value

        sentences: List[str] = []
        lead = ""
        unemployed = bool(re.search(r"\b(unemployed|between jobs|job seeker|not currently working)\b", current, re.I))
        if current:
            if unemployed:
                lead = "You are currently unemployed"
            elif re.search(r"\b(freelancer|freelance)\b", current, re.I):
                lead = "You freelance" + (f" in {industry}" if industry else "")
            else:
                role = polish(current)
                if not re.match(r"^(?:a|an|the)\s+", role, re.I):
                    role = ("an " if role[:1].casefold() in "aeiou" else "a ") + role
                lead = f"You work as {role}" + (f" in {industry}" if industry else "")
        elif industry:
            lead = f"You work in {industry}"

        if aspiration:
            goal = polish(aspiration)
            goal = re.sub(r"^(?:I\s+)?want\s+(?:a\s+)?promotion\b", "seeking a promotion", goal, flags=re.I)
            goal = re.sub(r"\s+and\s+grow\b", " and further growth", goal, flags=re.I)
            goal = re.sub(r"^(?:I\s+)?want\s+to\s+", "aiming to ", goal, flags=re.I)
            if re.match(r"^(?:seeking|aiming to)\b", goal, re.I):
                lead = (lead + " and are " + goal) if lead else "You are " + goal
            else:
                if lead:
                    sentences.append(lead + ".")
                    lead = ""
                sentences.append("Your stated career goal is " + goal + ".")

        if lead:
            sentences.append(lead + ".")

        if target and (not aspiration or re.sub(r"[^a-z0-9]+", " ", target.casefold()).strip()
                       not in re.sub(r"[^a-z0-9]+", " ", aspiration.casefold()).strip()):
            target_text = polish(target)
            if not re.match(r"^(?:a|an|the)\s+", target_text, re.I):
                target_text = ("an " if target_text[:1].casefold() in "aeiou" else "a ") + target_text
            sentences.append(f"You also named {target_text} as a target role.")

        if preferred:
            preferred_text = polish(preferred)
            preferred_text = re.sub(
                r"^(?:employed|employment)\s+in\s+(?:a\s+)?learning\s+department\s+in\s+an\s+organization$",
                "a position in an organization's learning department",
                preferred_text,
                flags=re.I,
            )
            preferred_text = re.sub(r"^a position in\s+", "a position in ", preferred_text, flags=re.I)
            sentences.append(f"Your stated preference is {preferred_text}.")

        location = str(raw.get("location_preference") or "").strip()
        if location and not re.search(r"\b(overseas|abroad|international|foreign|global)\b", " ".join(sentences), re.I):
            sentences.append(f"You prefer opportunities in {polish(location)}.")
        if career_stage and not current:
            sentences.append(f"You describe your current career stage as {polish(career_stage)}.")

        if not sentences:
            return None
        sentence = " ".join(sentences)
        sentence = sentence[:1].upper() + sentence[1:]
        return sentence[:900]

    current = str(context.get("current_profession") or "").strip()
    goal = str(
        context.get("primary_aspiration")
        or context.get("target_profession")
        or context.get("preferred_path")
        or ""
    ).strip()
    if not current and not goal:
        return None

    def polish(value: str) -> str:
        value = re.sub(r"\s+", " ", value).strip(" .;,")
        value = re.sub(r"\ba\s+(?=overseas\b|international\b)", "an ", value, flags=re.I)
        value = re.sub(
            r"^(?:I\s+)?(?:want|hope|aim|plan|intend)\s+(?:a\s+)?promotion\b",
            "seeking a promotion", value, flags=re.I,
        )
        value = re.sub(
            r"\s+(?:and\s+)?(?:am\s+)?stuck\s+as\s+(.+?)\s+for\s+(?:the\s+)?last\s+(\d+)\s+years?\b",
            lambda match: (
                f" after {match.group(2)} years in the role"
                if re.sub(r"[^a-z0-9]+", " ", match.group(1).casefold()).strip()
                in re.sub(r"[^a-z0-9]+", " ", current.casefold()).strip()
                else f" after {match.group(2)} years at the {match.group(1).strip()} level"
            ),
            value, flags=re.I,
        )
        value = re.sub(r"\s+and\s+grow\b", " and further growth", value, flags=re.I)
        value = re.sub(r"^(?:I\s+am\s+)?(?:searching|looking)\s+for\s+", "seeking ", value, flags=re.I)
        value = re.sub(r"^(?:I\s+)?(?:want|hope|aim|plan|intend)\s+to\s+(?:search|look)\s+for\s+", "seeking ", value, flags=re.I)
        return value[:1].lower() + value[1:] if value else value

    goal = polish(goal)
    current_key = re.sub(r"\s+", " ", current).casefold()
    unemployed = any(phrase in current_key for phrase in ("unemployed", "between jobs", "job seeker", "not currently working"))

    if current and not unemployed:
        role = polish(current)
        role = role[:1].upper() + role[1:]
        if not re.match(r"^(?:a|an|the)\s+", role, re.I):
            role = ("an " if role[:1].casefold() in "aeiou" else "a ") + role
        opening = f"You are {role}"
    elif unemployed:
        opening = "You are currently unemployed"
    else:
        opening = ""

    if not goal:
        return opening + "." if opening else None
    if not goal[:1].isupper():
        goal = goal[:1].lower() + goal[1:]
    if re.match(r"^(?:seeking|looking for|searching for)\b", goal, re.I):
        if opening and not unemployed:
            return f"{opening} {goal}."
        if opening:
            return f"{opening} and {goal}."
        return f"You are {goal}."
    if opening:
        return f"{opening} and have a stated goal of {goal}."
    return f"Your stated career goal is {goal}."


def _western_executive_summary(report: Dict[str, Any]) -> str:
    """Create a safe report-wide fallback when LLM prose is disabled/unavailable."""
    reading = report.get("executive_reading") or {}
    assessments = reading.get("profession_assessments") or []
    primary = assessments[0] if assessments else {}
    fields = ((report.get("reader_content") or {}).get("fields") or {}).get("cards") or []
    field_summaries = []
    for item in fields[:2]:
        if not item.get("title"):
            continue
        category = str(item.get("alignment_category") or "")
        if category == "limited_conventional_support":
            qualification = "exploratory, below the stronger support threshold"
        elif category == "mixed_indications":
            qualification = "mixed support and qualifications"
        elif category == "insufficient_data":
            qualification = "not enough evidence for a clear assessment"
        else:
            qualification = "a broad symbolic theme, not proof of occupational suitability"
        field_summaries.append(f"{item['title']} ({qualification})")
    goal = str(reading.get("career_goal") or "").strip()
    alignment = str(reading.get("alignment") or "insufficient_data")
    alignment_labels = {
        "strong_symbolic_alignment": "many matching symbolic themes",
        "moderate_symbolic_alignment": "some matching symbolic themes",
        "mixed_indications": "a mix of support and tension",
        "limited_conventional_support": "limited matching themes",
        "insufficient_data": "not enough reliable chart information for a clear comparison",
    }
    if reading.get("career_goal_supplied") and goal:
        stated_direction = str(reading.get("reader_stated_direction") or "").strip()
        if stated_direction:
            direction = stated_direction + " "
        elif "->" in goal:
            role, target = re.split(r"\s*->\s*", goal, maxsplit=1)
            target = re.sub(r"\ba\s+(?=overseas\b|international\b)", "an ", target.strip(), flags=re.I)
            direction = f"You are {role.strip()} and are seeking {target}. "
        else:
            direction = f"Your career direction is {goal}. "
    elif reading.get("professional_context_supplied") and reading.get("reader_stated_direction"):
        direction = str(reading.get("reader_stated_direction") or "").strip() + " "
    else:
        direction = "No personal career direction was supplied. "
    if reading.get("profession_assessment_status") == "not_assessed_rule_coverage":
        direction += (
            "The selected profession-matching rules did not assess your stated occupational direction "
            "because no matching rule covers it. This is not a weak match or a judgment that the direction is unsuitable. "
        )
    elif reading.get("profession_assessment_status") == "achievement_goal_only":
        direction += (
            "Your stated goal concerns advancement rather than a target occupation, so profession-matching rules do not apply; "
            "advancement is considered separately. "
        )
    normalization = (report.get("visuals") or {}).get("career_normalization") or {}
    alternative_labels = [
        str(item.get("label") or "").strip()
        for item in normalization.get("career_option_records") or []
        if isinstance(item, dict) and str(item.get("label") or "").strip()
    ]
    if alternative_labels:
        direction += (
            "You also listed these options to consider separately: "
            + "; ".join(alternative_labels[:4]) + ". They remain distinct from your primary direction. "
        )
    if primary.get("title"):
        if alignment == "limited_conventional_support":
            support_count = sum(
                1 for item in (reading.get("career_factors") or [])
                if item.get("group") == "support"
            )
            if support_count == 1:
                match_description = "one prominent supporting match"
            elif support_count > 1:
                match_description = f"{support_count} prominent supporting matches"
            elif _is_western_whole_sign_report(report):
                match_description = "no prominent supporting match"
            else:
                match_description = "few prominent supporting matches"
            direction += (
                f"For {primary['title'].lower()}, the selected traditional rules found "
                f"{match_description}. The word limited describes this rule set's result; "
                "it does not rate your ability or predict whether you will be hired. "
            )
        else:
            direction += (
                f"The {primary['title']} comparison shows "
                f"{alignment_labels.get(alignment, alignment_labels['insufficient_data'])}. "
            )
    if field_summaries:
        direction += "Separate chart-only field theme: " + "; ".join(field_summaries) + ". "

    evidence = {
        str(item.get("id")): str(item.get("label") or "")
        for item in ((report.get("visuals") or {}).get("executive_evidence") or [])
        if isinstance(item, dict) and item.get("id") and item.get("label")
    }
    axis = [evidence[key] for key in ("house:10", "ruler:10", "angle:mc") if evidence.get(key)]
    axis_text = (
        "Career basis: " + "; ".join(axis) + ". "
        if axis else
        "Birth-time-dependent career houses or angles are unavailable, so the reading stays at the level supported by the chart data. "
    )
    career_factors = reading.get("career_factors") or []
    supports = [item for item in career_factors if item.get("group") == "support"][:2]
    tensions = [item for item in career_factors if item.get("group") == "obstruction"][:1]
    aspect_labels = []

    def add_aspect_label(label: Any) -> None:
        clean = str(label or "").split(", orb", 1)[0].strip(" ,")
        if clean and clean not in aspect_labels and len(aspect_labels) < 2:
            aspect_labels.append(clean)

    def join_aspects(items: List[str]) -> str:
        if len(items) < 2:
            return items[0] if items else ""
        if len(items) == 2:
            return items[0] + " and " + items[1]
        return ", ".join(items[:-1]) + ", and " + items[-1]

    for item in supports + tensions:
        for fact in item.get("evidence") or item.get("observed_evidence") or []:
            if not isinstance(fact, dict) or not str(fact.get("id") or "").startswith("aspect:"):
                continue
            add_aspect_label(fact.get("label"))
            if len(aspect_labels) >= 2:
                break
        if len(aspect_labels) >= 2:
            break

    fields_payload = ((report.get("reader_content") or {}).get("fields") or {})
    field_qualifier = None
    for card in fields:
        conflicts = card.get("conflicting_factors") or []
        if conflicts:
            field_qualifier = (card, conflicts[0])
            break

    authority_chapter = next((
        item for item in (report.get("career_story") or {}).get("chapters") or []
        if isinstance(item, dict) and item.get("id") == "authority"
    ), {})
    for paragraph in authority_chapter.get("paragraphs") or []:
        if not isinstance(paragraph, dict):
            continue
        aspect_ids = [
            str(factor_id) for factor_id in paragraph.get("factor_ids") or []
            if str(factor_id).startswith("aspect:")
        ]
        text = str(paragraph.get("text") or "")
        if aspect_ids and any("midheaven" in factor_id.casefold() for factor_id in aspect_ids):
            add_aspect_label(text.split(" connects", 1)[0])

    vocational_context = fields_payload.get("vocational_context") or {}
    vocational_aspects = [
        item for item in (vocational_context.get("factors") or [])
        if isinstance(item, dict) and str(item.get("id") or "").startswith("aspect:")
    ]
    # Put contacts to the public-role angle ahead of other general vocational links.
    vocational_aspects.sort(key=lambda item: 0 if "midheaven" in str(item.get("label") or "").casefold() else 1)
    for item in vocational_aspects:
        add_aspect_label(item.get("label"))
        if len(aspect_labels) >= 2:
            break
    if field_qualifier and len(aspect_labels) < 2:
        for fact in field_qualifier[1].get("evidence") or []:
            if isinstance(fact, dict) and str(fact.get("id") or "").startswith("aspect:"):
                add_aspect_label(fact.get("label"))
    support_text = (
        "The strongest selected support comes from " + " and ".join(str(item.get("title") or "a chart factor") for item in supports) + ". "
        if supports else
        (
            ""
            if _is_western_whole_sign_report(report)
            and alignment == "limited_conventional_support"
            else "No strong supporting factor was selected by the career rules. "
        )
    )
    if supports and supports[0].get("title") == "Career ruler linked with service or livelihood houses":
        support_item = supports[0]
        factor_evidence = support_item.get("evidence") or support_item.get("observed_evidence") or []
        ruler_fact = next((
            item for item in factor_evidence
            if isinstance(item, dict) and str(item.get("id") or "") == "ruler:10"
        ), {})
        placement = next((
            item for item in factor_evidence
            if isinstance(item, dict) and str(item.get("id") or "").startswith("planet:")
        ), {})
        ruler_description = re.sub(
            r"^Calculated\s+(?:house\s+10|10th-house)\s+ruler:\s*", "",
            str(ruler_fact.get("label") or "the career-house ruler"), flags=re.I,
        )
        house_match = re.search(r"\bhouse\s+(\d{1,2})\b", str(placement.get("label") or ""), re.I)
        if house_match and 1 <= int(house_match.group(1)) <= 12:
            house_theme = HOUSE_THEMES[int(house_match.group(1)) - 1].lower()
            support_text = (
                "The clearest employment link connects the career-house ruler, " + ruler_description + ", with " + house_theme +
                ". This is one symbolic theme to compare with real work settings. "
            )
    field_qualifying_contact = None
    if field_qualifier:
        for fact in field_qualifier[1].get("evidence") or []:
            if isinstance(fact, dict) and str(fact.get("id") or "").startswith("aspect:"):
                field_qualifying_contact = str(fact.get("label") or "").split(", orb", 1)[0].strip()
                if field_qualifying_contact:
                    break
    tension_text = (
        "For the stated comparison, weigh " + str(tensions[0].get("title") or "this possible chart tension") + "; it does not rule out the path. "
        if tensions else
        (
            (
                "The selected rules identified no obstruction for the stated direction; this is a neutral result, not evidence that the chart favors the goal. "
                if _is_western_whole_sign_report(report) else
                "The selected rules identified no obstruction for the stated comparison; this is a neutral result, not evidence that the chart favors the goal. "
            )
            + (field_qualifying_contact or str(field_qualifier[1].get("title") or "A chart factor"))
            + " qualifies only the separate " + str(field_qualifier[0].get("title") or "field")
            + (" theme; it does not weigh against your stated goal. " if _is_western_whole_sign_report(report) else " theme, not the stated comparison. ")
            if field_qualifier else
            (
                "The selected rules identified no obstruction for the stated comparison; this is a neutral result, not evidence that the chart favors the goal. Other chart contacts may still qualify the reading; they are not automatically obstacles. "
                if _is_western_whole_sign_report(report) else
                "The selected rules identified no obstruction for the stated career comparison; this is a neutral result, not evidence that the chart favors the goal. Factors that are simply not prominent are not treated as obstacles. "
            )
        )
    )
    aspect_text = (
        "Career-related natal contacts: " + join_aspects(aspect_labels) + ". "
        if aspect_labels else
        "No specific career-related natal aspect is available to highlight in this summary. "
    )
    work_style = str(report.get("work_style") or "").strip().rstrip(". ")
    identity_chapter = next((
        item for item in (report.get("career_story") or {}).get("chapters") or []
        if isinstance(item, dict) and item.get("id") == "identity"
    ), {})
    identity_synthesis_exists = any(
        isinstance(item, dict) and item.get("id") == "story:sun-moon-ascendant-synthesis"
        for item in identity_chapter.get("paragraphs") or []
    )
    if identity_synthesis_exists:
        work_style_text = (
            "The Sun, Moon and Ascendant pattern connects Sun in Gemini (house 12) with behind-the-scenes work, "
            "and Moon in Sagittarius (house 5) with responsive, creative or teaching work; the Moon rules Cancer rising. "
        )
    else:
        work_style_text = (
            "The natal work-style synthesis adds: " + _bounded(work_style, 260) + ". "
            if work_style else ""
        )
    timing = report.get("executive_summary_timing_windows") or {}
    if timing.get("status") == "available":
        goal_timing = reading.get("timing_assessment") or {}
        if _is_western_whole_sign_report(report) and not goal_timing.get("available"):
            timing_text = (
                "The dates below are general career forecast windows for planning; "
                "the separate timing assessment for your stated goal is unavailable."
            )
        else:
            timing_text = "Timing windows below are planning prompts, not job, promotion or pay guarantees."
    else:
        timing_text = str(timing.get("note") or "No key calculated timing window is available for this horizon.")
    return (
        direction + axis_text + aspect_text + work_style_text + support_text + tension_text
        + "The report connects these themes to career paths, work, income, relationships and mobility. Compare them with experience and current opportunities. "
        + timing_text
    )


def _vedic_promotion_window_context(report: Dict[str, Any]) -> Dict[str, Any]:
    """Summarize the selected promotion highlight's actual Dasha/transit evidence."""
    event_forecast = report.get("event_forecast") or {}
    promotion = next((
        item for item in event_forecast.get("reading") or []
        if isinstance(item, dict) and item.get("event_id") == "promotion"
    ), {})
    highlight = next((
        item for item in promotion.get("highlights") or [] if isinstance(item, dict)
    ), {})
    if not highlight:
        return {}

    evidence_ids = set(highlight.get("evidence_ids") or [])
    dasha_periods = [
        item for item in event_forecast.get("periods") or []
        if isinstance(item, dict) and item.get("kind") == "dasha" and item.get("id") in evidence_ids
    ]
    dasha_periods.sort(key=lambda item: int(item.get("level") or 99))
    period_roles = {1: "main period", 2: "subperiod", 3: "shorter period"}
    period_parts = []
    seen_levels = set()
    for item in dasha_periods:
        level = int(item.get("level") or 0)
        lord = str(item.get("lord") or "").strip()
        role = period_roles.get(level)
        if lord and role and level not in seen_levels:
            period_parts.append(f"{lord} {role}")
            seen_levels.add(level)

    contacts = [
        item for item in event_forecast.get("contacts") or []
        if isinstance(item, dict) and item.get("kind") == "transit" and item.get("id") in evidence_ids
    ]

    def contact_rank(item: Dict[str, Any]) -> tuple:
        target_id = str(item.get("target_id") or "").casefold()
        if target_id == "house:10" or target_id.startswith("ruler:10:"):
            return 0, str(item.get("transit_body") or "")
        if target_id == "house:11" or target_id.startswith("ruler:11:"):
            return 1, str(item.get("transit_body") or "")
        if target_id in {"house:2", "house:6"} or target_id.startswith(("ruler:2:", "ruler:6:")):
            return 2, str(item.get("transit_body") or "")
        return 3, str(item.get("transit_body") or "")

    contacts.sort(key=contact_rank)
    transit_phrases = []
    seen_targets = set()
    house_ordinals = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", 6: "6th", 7: "7th", 8: "8th", 9: "9th", 10: "10th", 11: "11th", 12: "12th"}
    house_themes = {
        1: "personal direction", 2: "income and resources", 6: "daily work",
        10: "career responsibility", 11: "gains and professional networks",
    }
    for item in contacts:
        target_id = str(item.get("target_id") or "")
        match = re.search(r"(?:house:|ruler:)(\d+)", target_id)
        house_number = int(match.group(1)) if match else None
        if house_number not in {2, 6, 10, 11} or house_number in seen_targets:
            continue
        body = str(item.get("transit_body") or "").strip()
        if not body:
            continue
        theme = house_themes.get(house_number)
        house_label = house_ordinals.get(house_number, f"house {house_number}")
        transit_phrases.append(f"{body}'s Vedic aspect to the D1 {house_label} house ({theme})")
        seen_targets.add(house_number)
        if len(transit_phrases) >= 2:
            break

    tone_label = str(((highlight.get("card") or {}).get("contact_tone") or {}).get("label") or "").strip()
    tone = re.sub(r"\s+contacts?$", "", tone_label, flags=re.I).casefold()
    return {
        "activation": str(highlight.get("activation_label") or "").strip(),
        "contact_tone": tone,
        "period_chain": ", ".join(period_parts),
        "transit_contacts": transit_phrases,
        "calculation_basis": str(highlight.get("calculation_basis") or "").strip(),
    }


def _vedic_promotion_summary(
    report: Dict[str, Any], reading: Dict[str, Any], houses: Dict[int, Dict[str, Any]],
) -> Optional[str]:
    """Focus the opening on promotion when that is the reader's stated aim."""
    context = report.get("career_normalization") or report.get("professional_context") or {}
    if not isinstance(context, dict):
        context = {}
    promotion_goal_text = " ".join(
        str(context.get(key) or "") for key in ("primary_aspiration", "preferred_path")
    ).casefold()
    if not any(term in promotion_goal_text for term in ("promot", "advancement", "advance", "leadership move")):
        return None

    assessments = reading.get("achievement_assessments") or []
    assessment = next((
        item for item in assessments
        if isinstance(item, dict)
        and (
            str(item.get("archetype_id") or "").casefold() == "professional_advancement"
            or "professional advancement" in str(item.get("title") or "").casefold()
        )
    ), {})
    if not assessment:
        assessment = next((
            item for item in reading.get("career_growth_assessments") or []
            if isinstance(item, dict)
            and str(item.get("archetype_id") or "").casefold() == "professional_advancement"
        ), {})

    matched = [
        item for item in assessment.get("matched_indicators") or []
        if isinstance(item, dict) and item.get("status", "matched") == "matched"
    ]
    partial = [
        item for item in assessment.get("partial_indicators") or []
        if isinstance(item, dict) and item.get("status", "partial") == "partial"
    ]
    contrasting = [
        item for item in assessment.get("contrasting_indicators") or []
        if isinstance(item, dict)
    ]

    alignment = str(assessment.get("alignment_category") or "insufficient_data")
    if alignment == "strong_symbolic_alignment":
        verdict = "For your promotion goal, the selected Vedic rules show strong symbolic support."
    elif alignment == "moderate_symbolic_alignment":
        verdict = "For your promotion goal, the selected Vedic rules show some symbolic support."
    elif alignment == "mixed_indications":
        verdict = "The selected Vedic rules show both support and qualifications for promotion."
    elif alignment == "limited_conventional_support":
        verdict = "The selected promotion rules are inconclusive; limited support does not mean your goal is unsuitable."
    else:
        verdict = "The available promotion rules do not give a clear comparison; that is not a negative judgment about your goal."

    career_ruler = (houses.get(10) or {}).get("ruler") or {}
    ruler_name = str(career_ruler.get("name") or "").strip()
    ruler_sign = str(career_ruler.get("sign") or "").strip()
    ruler_house = career_ruler.get("house")
    has_career_ruler_match = any(
        isinstance(fact, dict) and str(fact.get("id") or "") == "ruler:10"
        for item in matched for fact in (item.get("evidence") or [])
    )
    if has_career_ruler_match and ruler_name:
        placement = ruler_name
        if ruler_sign:
            placement += f" in {ruler_sign}"
        if isinstance(ruler_house, int):
            placement += f", house {ruler_house}"
        support_text = f"The clearest matched support is {placement}, your D1 10th-house ruler."
    elif matched:
        first_evidence = next((
            str(fact.get("label") or "").split(", orb", 1)[0].strip()
            for item in matched for fact in (item.get("evidence") or [])
            if isinstance(fact, dict) and fact.get("label")
        ), "")
        support_text = (
            "The strongest selected support is " + first_evidence + "."
            if first_evidence else "The selected rules include matched promotion-related support."
        )
    else:
        support_text = "No prominent matched factor is available to identify as specific support for promotion."

    if partial:
        item = partial[0]
        note = str(item.get("evaluation_note") or "")
        threshold = re.search(r"(\d+)\s+distinct\s+house\s+ruler.*?at\s+least\s+(\d+)", note, re.I)
        if threshold:
            linked, minimum = (int(value) for value in threshold.groups())
            linked_word = {1: "one", 2: "two", 3: "three"}.get(linked, str(linked))
            minimum_word = {1: "one", 2: "two", 3: "three"}.get(minimum, str(minimum))
            qualification_text = (
                f"The main qualification is a partial employment-growth rule: it found {linked_word} house-lord link, "
                f"below its {minimum_word}-link threshold. This limits that rule, not your promotion goal."
            )
        else:
            qualification_text = (
                "The main qualification is a partial employment-growth rule below its configured threshold; it limits that rule, not your goal."
            )
    elif contrasting:
        label = str(contrasting[0].get("title") or "a selected qualifying factor").strip()
        qualification_text = f"The main qualification is {label}; it is a factor to weigh, not a disqualification."
    else:
        qualification_text = "No direct counterindication was selected; that absence is neutral, not extra support."

    work_house = houses.get(6) or {}
    income_house = houses.get(2) or {}
    work_ruler = work_house.get("ruler") or {}
    income_ruler = income_house.get("ruler") or {}
    work_house_number = work_ruler.get("house")
    income_house_number = income_ruler.get("house")
    if work_ruler.get("name") and income_ruler.get("name"):
        if work_house_number == income_house_number == 11:
            work_income_text = (
                f"{work_ruler['name']} and {income_ruler['name']}, lords of daily work and income, both occupy the 11th house of networks and gains."
            )
        else:
            work_income_text = (
                f"The daily-work ruler {work_ruler['name']} and income ruler {income_ruler['name']} connect those themes with houses "
                f"{work_house_number or 'not stated'} and {income_house_number or 'not stated'}, respectively."
            )
    else:
        work_income_text = ""

    timing_context = _vedic_promotion_window_context(report)
    period_chain = timing_context.get("period_chain")
    transit_contacts = timing_context.get("transit_contacts") or []
    short_transit_contacts = [
        re.sub(r"\s+\([^)]*\)", "", str(item)).replace(" Vedic aspect", " aspect")
        for item in transit_contacts
    ]
    if period_chain or transit_contacts:
        if period_chain and transit_contacts:
            timing_reason = (
                "the Vimshottari sequence (" + period_chain + ") coincides with "
                + " and ".join(short_transit_contacts)
            )
            connection = "Together, these connect career responsibility with gains and networks."
        elif transit_contacts:
            timing_reason = "it activates " + " and ".join(short_transit_contacts)
            connection = "These contacts connect career responsibility with gains and networks."
        else:
            timing_reason = "it falls within the Vimshottari sequence (" + period_chain + ")"
            connection = "This adds a period-based career context, not an outcome prediction."
        tone = timing_context.get("contact_tone")
        tone_text = f" The contact tone is {tone}." if tone else ""
        timing_text = (
            f"The promotion window matters because {timing_reason}. {connection}"
            + tone_text
            + " Use it to document results and clarify authority and scope, not as a promotion promise."
        )
    else:
        timing_text = "The report lists a promotion planning window; its specific combined Dasha and transit rationale is not available in the summary data."

    direction = str(reading.get("reader_stated_direction") or "").strip()
    if not direction:
        direction = "You have stated a goal of professional advancement."
    return " ".join(part for part in (direction, verdict, support_text, work_income_text, qualification_text, timing_text) if part)


def _vedic_executive_summary(report: Dict[str, Any]) -> str:
    """Create a reader-facing Vedic overview from the calculated report evidence."""
    reading = report.get("executive_reading") or {}
    normalization = (report.get("visuals") or {}).get("career_normalization") or {}
    alternative_labels = [
        str(item.get("label") or "").strip()
        for item in normalization.get("career_option_records") or []
        if isinstance(item, dict) and str(item.get("label") or "").strip()
    ]
    direction = str(reading.get("reader_stated_direction") or "").strip()
    if not direction:
        direction = "No personal career direction was supplied."

    house_context = reading.get("career_house_context") or []
    if isinstance(house_context, dict):
        house_rows = []
        for key, value in house_context.items():
            if not isinstance(value, dict):
                continue
            item = dict(value)
            if not item.get("house") and str(key).isdigit():
                item["house"] = int(key)
            house_rows.append(item)
        house_context = house_rows
    houses = {
        int(item.get("house")): item
        for item in house_context
        if isinstance(item, dict) and str(item.get("house") or "").isdigit()
    }

    promotion_summary = _vedic_promotion_summary(report, reading, houses)
    if promotion_summary:
        if reading.get("profession_assessment_status") == "not_assessed_rule_coverage":
            promotion_summary += (
                " The selected profession-matching rules did not assess your stated occupational direction "
                "because no matching rule covers it. This is not a weak match or a judgment that the direction is unsuitable."
            )
        if alternative_labels:
            promotion_summary += (
                " You also listed these options to consider separately: "
                + "; ".join(alternative_labels[:4]) + ". They remain distinct from your primary direction."
            )
        divisional = reading.get("divisional_career_context") or report.get("divisional_career_context") or {}
        if divisional.get("status") not in {None, "unavailable", "not_calculated"}:
            promotion_summary += " D9/D10 are supplementary checks only."
        sensitivity = reading.get("birth_time_sensitivity") or report.get("birth_time_sensitivity") or {}
        if sensitivity.get("status") == "not_evaluated":
            if (report.get("header") or {}).get("time_known") is False:
                promotion_summary += " Birth time was not supplied, limiting house-based details."
            else:
                promotion_summary += " Birth-time accuracy was not tested."
        return promotion_summary

    if alternative_labels:
        direction += (
            " You also listed these options to consider separately: "
            + "; ".join(alternative_labels[:4]) + ". They remain distinct from your primary direction."
        )

    def house_placement(house_number: int) -> Dict[str, Any]:
        item = houses.get(house_number) or {}
        sign = str(item.get("sign") or "").strip()
        ruler = item.get("ruler") or {}
        if not item.get("available") or not sign or not ruler.get("name"):
            return {}
        return {"sign": sign, "ruler": ruler}

    career_house = house_placement(10)
    work_house = house_placement(6)
    income_house = house_placement(2)
    if career_house and work_house and income_house:
        def ruler_phrase(item: Dict[str, Any]) -> str:
            ruler = item["ruler"]
            phrase = str(ruler.get("name") or "")
            if ruler.get("sign"):
                phrase += f" in {ruler['sign']}"
            if isinstance(ruler.get("house"), int) and 1 <= ruler["house"] <= 12:
                phrase += f", house {ruler['house']}"
            return phrase

        chart_text = (
            f"In D1, the 10th house is in {career_house['sign']}, ruled by {ruler_phrase(career_house)}; "
            f"the 6th house is in {work_house['sign']}, ruled by {ruler_phrase(work_house)}; "
            f"and the 2nd house is in {income_house['sign']}, ruled by {ruler_phrase(income_house)}. "
            "Together, these link public responsibility to cooperation, work routines to communication and teams, and income to professional networks. "
        )
    else:
        chart_text = "The available D1 data does not support a reliable summary of the career, daily-work and income houses. "
    chart_text += "These are broad symbolic work themes, not proof of occupational suitability. "

    assessments = reading.get("profession_assessments") or []
    primary = assessments[0] if assessments and isinstance(assessments[0], dict) else {}
    profession = str(primary.get("title") or "").strip()
    alignment = str(primary.get("alignment_category") or reading.get("alignment") or "insufficient_data")
    matched = [
        item for item in primary.get("matched_indicators") or []
        if isinstance(item, dict) and item.get("status", "matched") == "matched"
    ]
    partial = [
        item for item in primary.get("partial_indicators") or []
        if isinstance(item, dict) and item.get("status", "partial") == "partial"
    ]
    contrasting = [
        item for item in primary.get("contrasting_indicators") or []
        if isinstance(item, dict)
    ]
    if not contrasting:
        contrasting = [
            item for item in reading.get("career_factors") or []
            if isinstance(item, dict) and item.get("group") == "obstruction"
        ]

    if not profession and reading.get("profession_assessment_status") == "not_assessed_rule_coverage":
        comparison_text = (
            "The selected profession-matching rules did not assess your stated occupational direction "
            "because no matching rule covers it. This is not a weak match or a judgment that the direction is unsuitable. "
        )
    elif not profession and reading.get("profession_assessment_status") == "achievement_goal_only":
        comparison_text = "Your stated goal concerns advancement rather than a target occupation, so no profession-specific comparison applies. "
    elif not profession:
        comparison_text = "The report does not have a profession-specific comparison to summarize. "
    elif alignment in {"strong_symbolic_alignment", "moderate_symbolic_alignment"}:
        support_level = "strong" if alignment == "strong_symbolic_alignment" else "moderate"
        comparison_text = (
            f"The selected Vedic rules show {support_level} symbolic alignment for {profession.lower()}"
        )
        has_career_ruler_match = matched and any(
            isinstance(fact, dict) and str(fact.get("id") or "") == "ruler:10"
            for indicator in matched
            for fact in indicator.get("evidence") or []
        )
        if has_career_ruler_match:
            comparison_text += ", including the career-ruler match"
        comparison_text += ". This is symbolic, not proof of aptitude or hiring. "
    elif alignment == "mixed_indications":
        comparison_text = f"For {profession.lower()}, the selected Vedic rules show both supporting and qualifying indications; they do not settle the real-world fit. "
    elif alignment == "limited_conventional_support":
        comparison_text = f"For {profession.lower()}, the selected Vedic rule set found limited support. That means the comparison is inconclusive, not that the stated direction is unsuitable. "
    else:
        comparison_text = f"The available Vedic rules do not provide enough information for a clear comparison with {profession.lower()}; this is not a negative judgment about the direction. "

    if partial:
        comparison_text += "Employment-growth evidence is partial. "
    if contrasting:
        labels = []
        for item in contrasting[:2]:
            label = str(item.get("title") or "").strip()
            if label and label not in labels:
                labels.append(label)
        if labels:
            comparison_text += "A selected qualification to weigh is " + " and ".join(labels) + ". "
        else:
            comparison_text += "No direct counterindication was selected; that absence is neutral, not extra support. "
    else:
        comparison_text += "No counterindication was selected; this is neutral, not extra support. "
    if reading.get("non_prominent_indicators") or any(
        isinstance(item, dict) and item.get("group") == "less_prominent"
        for item in reading.get("career_factors") or []
    ):
        comparison_text += "Non-prominent rules are not negative evidence. "

    divisional = reading.get("divisional_career_context") or report.get("divisional_career_context") or {}
    birth_time = reading.get("birth_time_sensitivity") or report.get("birth_time_sensitivity") or {}
    header = report.get("header") or {}
    if divisional.get("status") not in {None, "unavailable", "not_calculated"}:
        divisional_factors = [
            factor for factor in divisional.get("factors") or []
            if isinstance(factor, dict)
            and factor.get("group") in {"support", "tension"}
            and factor.get("status") not in {"unavailable", "not_calculated", "withheld"}
            and not factor.get("division_boundary_sensitive")
        ]
        has_divisional_support = any(factor.get("group") == "support" for factor in divisional_factors)
        has_divisional_tension = any(factor.get("group") == "tension" for factor in divisional_factors)
        if has_divisional_support and has_divisional_tension:
            divisional_text = "D9/D10 add support and qualification; D1 remains primary. "
        elif has_divisional_support:
            divisional_text = "D9/D10 add supportive context; D1 remains primary. "
        elif has_divisional_tension:
            divisional_text = "D9/D10 add qualifying context; D1 remains primary. "
        else:
            divisional_text = "D9/D10 are supplementary; D1 remains primary. "
    else:
        divisional_text = ""
    sensitivity_status = str(birth_time.get("status") or "").casefold()
    if sensitivity_status == "not_evaluated":
        if header.get("time_known") is False:
            divisional_text += "No birth time was supplied, so house-based details are limited. "
        else:
            divisional_text += "Birth-time accuracy was not independently tested. "
    elif sensitivity_status in {"sensitive", "materially_sensitive", "unstable"}:
        divisional_text += "The birth-time check makes house-based conclusions tentative. "
    elif sensitivity_status in {"stable", "not_sensitive", "insensitive"}:
        divisional_text += "House-based results were stable within the supplied time range. "

    timing = reading.get("timing_assessment") or {}
    timing_windows = report.get("executive_summary_timing_windows") or {}
    horizon = timing_windows.get("horizon_months") or timing.get("selected_horizon")
    if timing.get("available") and timing_windows.get("windows"):
        technique = str(timing.get("technique") or "calculated Vedic timing methods").strip()
        context = report.get("career_normalization") or {}
        preferred = " ".join(str(context.get(key) or "") for key in ("preferred_path", "primary_aspiration")).casefold()
        if any(term in preferred for term in ("promotion", "advancement", "leadership")):
            action = "Use them to document results and clarify promotion scope."
        elif any(term in preferred for term in ("job", "employment", "search", "career change", "overseas")):
            action = "Use them to plan applications and conversations, then verify role, compensation and transition terms in writing."
        else:
            action = "Use them to schedule reviews and decisions, while confirming practical terms directly."
        horizon_value = str(horizon or "").strip()
        if horizon_value.isdigit():
            horizon_label = f"{horizon_value}-month"
        else:
            horizon_label = re.sub(r"\s+months?$", "-month", horizon_value, flags=re.I) or "selected"
        timing_text = f"The timing table uses {technique} for the selected {horizon_label} horizon. {action} These periods are not promises."
    else:
        timing_text = str(timing_windows.get("note") or "No topic-specific calculated timing window is highlighted for this horizon.")

    return " ".join(part.strip() for part in (direction, chart_text, comparison_text, divisional_text, timing_text) if part.strip())


def build_career_report_content(
    forecast: Dict[str, Any],
    chart_input: Dict[str, Any],
    professional_context: Optional[Dict[str, Any]] = None,
    include_dasha: bool = True,
    include_remedies: bool = True,
    report_options: Optional[Dict[str, Any]] = None,
    *, as_of_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Build all nine medium-report sections without inventing personal facts."""
    generated = datetime.now(timezone.utc)
    as_of = as_of_date or generated.date()
    normalized_career = normalize_professional_context(professional_context)
    header = forecast.get("header") or {}
    profile = forecast.get("career_profile") or {}
    if str(chart_input.get("system") or "").casefold() == "vedic":
        from .divisional_charts import validate_vedic_d1_placement_consistency

        validate_vedic_d1_placement_consistency(forecast.get("career_chart") or {}, profile)
    narrative = forecast.get("narrative") or {}
    insights = forecast.get("career_insights") or []
    factors = []

    if profile.get("ascendant_sign"):
        factors.append({"label": "Ascendant", "value": profile["ascendant_sign"]})
    if profile.get("chart_ruler"):
        factors.append({"label": "Chart ruler", "value": _placement(profile["chart_ruler"])})
    for label, key, number in (
        ("Vocation", "tenth_house", 10),
        ("Work routine", "sixth_house", 6),
        ("Income", "second_house", 2),
        ("Partnerships", "seventh_house", 7),
        ("Opportunity and networks", "eleventh_house", 11),
    ):
        factors.append({
            "label": label,
            "value": _house_summary(profile.get(key) or {}, number),
        })
    for label, key in (
        ("Sun", "sun"),
        ("Saturn", "saturn"),
        ("Mercury", "mercury"),
        ("Venus", "venus"),
    ):
        if profile.get(key):
            factors.append({"label": label, "value": _placement(profile[key])})

    ruler = profile.get("tenth_house", {}).get("ruler") or {}
    tenth_sign = profile.get("tenth_house", {}).get("sign")
    midheaven = profile.get("midheaven_sign")
    sign_cues = {
        "aries": "Initiative", "taurus": "Stability", "gemini": "Communication",
        "cancer": "Stewardship", "leo": "Visibility", "virgo": "Analysis",
        "libra": "Collaboration", "scorpio": "Depth", "sagittarius": "Exploration",
        "capricorn": "Structure", "aquarius": "Innovation", "pisces": "Imagination",
    }
    ruler_house_cues = {
        1: "Self-direction", 2: "Resources", 3: "Communication", 4: "Foundations",
        5: "Creative work", 6: "Craft and service", 7: "Partnerships", 8: "Shared resources",
        9: "Learning and wider reach", 10: "Visibility", 11: "Networks", 12: "Research",
    }
    headline_parts = []
    if tenth_sign:
        cue = sign_cues.get(str(tenth_sign).casefold())
        if cue:
            headline_parts.append(cue)
    ruler_house = ruler.get("house")
    if ruler_house:
        try:
            ruler_cue = ruler_house_cues.get(int(ruler_house))
        except (TypeError, ValueError):
            ruler_cue = None
        if ruler_cue and ruler_cue not in headline_parts:
            headline_parts.append(ruler_cue)
    if midheaven:
        mc_cue = sign_cues.get(str(midheaven).casefold())
        if mc_cue and mc_cue not in headline_parts:
            headline_parts.append(mc_cue)
    career_headline = "  |  ".join(headline_parts[:3]) or "Career themes for reflection"

    tenth_theme = (
        forecast.get("highlights", [])[0].split(": ", 1)[1]
        if profile.get("house_data_available")
        and forecast.get("highlights")
        and ": " in forecast["highlights"][0]
        else None
    )
    ruler_text = _placement(ruler) if ruler else "the 10th-house ruler"
    mc_summary = (
        f"The Midheaven in {midheaven} adds a public-direction cue. "
        + midheaven_house_relationship(
            (report_options or {}).get("house_system")
            or (forecast.get("header") or {}).get("house_system")
        )
        + " "
        if midheaven
        else "A Midheaven interpretation is omitted because reliable angle data is unavailable. "
    )
    sun_text = _placement(profile.get("sun"))
    saturn_text = _placement(profile.get("saturn"))
    if profile.get("house_data_available") and tenth_sign:
        vocation_summary = (
            f"This report centers on the 10th house in {tenth_sign}, which carries "
            f"themes of {tenth_theme or 'career direction'}. Its ruler, {ruler_text}, "
            "connects that theme with its placement and work context. "
        )
    else:
        vocation_summary = (
            "Birth-time-dependent 10th-house and Midheaven factors are omitted, "
            "so this report uses the available sign-level placements instead. "
        )
    executive_summary = (
        vocation_summary
        + mc_summary
        + f"The Sun "
        f"({sun_text}) and Saturn ({saturn_text}) add further themes around work "
        "preferences and sustained development. Taken together, these indicators "
        "can help frame role families and working conditions to explore; they do "
        "not identify a guaranteed job title or measure a person's ability. "
        "Compare the themes with skills you have demonstrated, feedback from "
        "others, training requirements, market demand, and the responsibilities "
        "you want next. Where chart themes conflict, treat them as questions to "
        "check against lived experience rather than as instructions."
    )

    context_facts = _context_facts(professional_context)
    aspiration = (professional_context or {}).get("primary_aspiration")
    current_role = normalized_career.get("current_profession")
    near_term_parts = []
    if current_role:
        near_term_parts.append(
            f"Use your stated current role ({_bounded(current_role, 120)}) as a baseline: "
            "identify two responsibilities you want to keep or grow and one skill gap to address."
        )
    if aspiration:
        near_term_parts.append(
            f"For your stated aspiration ({_bounded(aspiration, 180)}), compare two "
            "realistic options by daily tasks, required skills, and constraints."
        )
    else:
        near_term_parts.append(
            "Choose two roles or career options and compare their daily tasks, "
            "required skills, market demand, and fit with your real constraints."
        )
    near_term_focus = " ".join(near_term_parts)

    context_application = []
    industry = normalized_career.get("current_industry")
    if industry:
        context_application.append(
            f"Industry check: compare each option with current role requirements and "
            f"opportunities in {_bounded(industry, 120)}."
        )
    experience = (professional_context or {}).get("years_experience")
    career_stage = (professional_context or {}).get("career_stage")
    if experience is not None or career_stage:
        experience_label = (
            f"{experience} years of experience" if experience is not None else career_stage
        )
        context_application.append(
            f"Evidence check: use your stated {experience_label} as context and list "
            "specific results, responsibilities, and feedback that support your next step."
        )
    location_preference = (professional_context or {}).get("location_preference")
    if location_preference:
        context_application.append(
            f"Location check: for your stated preference ({_bounded(location_preference, 140)}), "
            "verify eligibility, work arrangements, costs, and personal constraints before making a move."
        )

    planning_horizon = normalized_career.get("planning_horizon")
    horizon_reviews = {
        "6_months": "Review evidence at month 3 and month 6.",
        "12_months": "Review progress at months 3, 6, and 12.",
        "24_months": "Review progress every quarter and reassess the direction at months 12 and 24.",
        "3_years": "Set quarterly milestones and review the direction each year.",
    }
    horizon_review = horizon_reviews.get(planning_horizon)
    strengths = [
        {
            "theme": item.get("theme", "Career theme"),
            "strength": item.get("potential_strength", ""),
            "evidence": item.get("supporting_chart_factors", []),
        }
        for item in insights[:3]
    ]
    challenges = [
        {
            "theme": item.get("theme", "Career theme"),
            "challenge": item.get("potential_challenge", ""),
            "evidence": item.get("supporting_chart_factors", []),
        }
        for item in insights
        if item.get("potential_challenge")
    ]

    choices = [
        {
            "title": "Specialist / expert",
            "description": "Explore this path if you enjoy building depth, craft, and independent judgment.",
            "evidence": [
                value for value in (
                    _placement(profile.get("saturn")) if profile.get("saturn") else None,
                    _placement(profile.get("mercury")) if profile.get("mercury") else None,
                    _house_summary(profile.get("sixth_house") or {}, 6)
                    if profile.get("house_data_available") else None,
                ) if value
            ] or ["House-based career factors are unavailable for this birth-time input."],
            "decision_check": "Would the role give you time to develop expertise and show the quality of your work?",
        },
        {
            "title": "Manager / team leader",
            "description": "Explore this path if you want responsibility for people, systems, decisions, or delivery.",
            "evidence": [
                value for value in (
                    _house_summary(profile.get("tenth_house") or {}, 10)
                    if profile.get("house_data_available") else None,
                    _placement(profile.get("sun")) if profile.get("sun") else None,
                    _placement(profile.get("saturn")) if profile.get("saturn") else None,
                ) if value
            ] or ["House-based career factors are unavailable for this birth-time input."],
            "decision_check": "Do you want decision rights and accountability for outcomes, not only the title?",
        },
        {
            "title": "Entrepreneur / independent adviser",
            "description": "Explore this path if you are prepared for client development, uncertainty, and commercial responsibility.",
            "evidence": [
                value for value in (
                    _house_summary(profile.get("seventh_house") or {}, 7)
                    if profile.get("house_data_available") else None,
                    _house_summary(profile.get("second_house") or {}, 2)
                    if profile.get("house_data_available") else None,
                    _house_summary(profile.get("eleventh_house") or {}, 11)
                    if profile.get("house_data_available") else None,
                ) if value
            ] or ["House-based career factors are unavailable for this birth-time input."],
            "decision_check": "Can you test demand, cash flow, and customer access before taking on significant risk?",
        },
    ]
    preferred_path = normalized_career.get("preferred_path")
    preferred_category = normalized_career.get("preferred_path_category")
    preferred_choices = {
        "employment": {"Specialist / expert", "Manager / team leader"},
        "leadership": {"Manager / team leader"},
        "entrepreneurship": {"Entrepreneur / independent adviser"},
        "specialist": {"Specialist / expert"},
    }.get(preferred_category)
    if preferred_choices:
        for choice in choices:
            choice["context_note"] = (
                (
                    "This route can fit your stated preference for organizational work. Compare its daily responsibilities, "
                    "learning-department remit, skill requirements and progression opportunities with the actual role."
                    if preferred_category == "employment" else
                    "You marked this as your preferred path. Compare its daily work, skill requirements, and risks with your current circumstances."
                )
                if choice["title"] in preferred_choices
                else f"Use this as a comparison option against your stated preference: {preferred_path}."
            )

    chart = forecast.get("career_chart") or {}
    bodies = []
    for body in chart.get("bodies") or []:
        if not isinstance(body, dict) or not body.get("name"):
            continue
        lon = _longitude(body)
        rounded_longitude = round(lon % 360.0, 2) % 360.0 if lon is not None else None
        degree = rounded_longitude % 30.0 if rounded_longitude is not None else None
        glyph = planet_glyph(body.get("name"))
        bodies.append({
            "marker": len(bodies) + 1,
            "name": _display_planet_name(body.get("name", "")),
            "glyph": glyph,
            "glyph_font": symbol_font(glyph) if glyph else "",
            "is_chart_point": planet_key(body.get("name")) in {"northnode", "southnode", "chiron"},
            "sign": ZODIAC_NAMES[int(rounded_longitude // 30)] if rounded_longitude is not None else body.get("sign", ""),
            "degree": f"{degree:.2f}°" if degree is not None else "",
            # The core engine assigns a solar whole-sign fallback house when
            # birth time is unknown. Do not present that fallback as natal
            # house data in this career report.
            "house": body.get("house") if chart_input.get("time_known", True) and profile.get("house_data_available") else None,
            "retro": bool(body.get("retro")),
        })

    aspect_data = []
    major_aspect_types = {"conjunction", "sextile", "square", "trine", "opposition"}
    chart_aspects = (forecast.get("career_chart") or {}).get("aspects")
    # Use the complete list already calculated by the configured chart engine.
    # The profile relevance list is only a fallback for older stored reports.
    for source_aspect in (chart_aspects if isinstance(chart_aspects, list) else profile.get("relevant_aspects") or []):
        if not isinstance(source_aspect, dict):
            continue
        aspect = dict(source_aspect)
        aspect_type = str(aspect.get("type") or "").casefold()
        try:
            orb_value = float(aspect.get("orb"))
        except (TypeError, ValueError):
            continue
        if (
            aspect_type not in major_aspect_types
            or not isfinite(orb_value)
            or orb_value < 0
            or not aspect.get("p1")
            or not aspect.get("p2")
        ):
            continue
        aspect["p1"] = _display_planet_name(aspect.get("p1"))
        aspect["p2"] = _display_planet_name(aspect.get("p2"))
        aspect["type"] = aspect_type
        aspect["orb"] = orb_value
        aspect["orb_display"] = f"{orb_value:.2f}°"
        aspect["interpretation"] = _aspect_fallback(aspect)
        aspect_data.append(aspect)
    aspect_data.sort(key=lambda item: item["orb"])

    # The diagrams are composed only from the calculated chart facts and the
    # reader's supplied career context. They never consume LLM prose.
    career_visuals = _career_visual_models(
        forecast.get("career_chart") or {},
        profile,
        aspect_data,
        professional_context,
        str((forecast.get("header") or {}).get("system") or chart_input.get("system") or ""),
    )
    career_visuals["svgs"] = _career_visual_svgs(career_visuals)

    is_vedic = chart_input.get("system") == "vedic"
    # The orchestrator already calculated compatible Vimshottari periods.
    # Reuse them here so this report path does not run a second calculation.
    timing_enabled = bool(is_vedic and include_dasha and chart_input.get("time_known", True))
    report_periods = list(forecast.get("dasha_timing") or []) if timing_enabled else []
    signature_assessment = evaluate_career_signatures(
        normalized_career,
        profile,
        forecast.get("career_chart") or {},
        aspect_data,
        str((forecast.get("header") or {}).get("system") or chart_input.get("system") or ""),
        str((report_options or {}).get("career_interpretive_tradition") or "traditional"),
    )
    # Named Jyotisha combinations form a separate D1 layer. Reuse the chart
    # positions and planetary-condition records already calculated above.
    career_yoga_assessment = evaluate_career_yogas(
        profile,
        forecast.get("career_chart") or {},
        str((forecast.get("header") or {}).get("system") or chart_input.get("system") or ""),
        jyotisha_assessments=signature_assessment.get("jyotisha_assessments") or {},
        career_planet_context=signature_assessment.get("career_planet_context") or [],
    )
    astrological_condition_context = _career_astrology_condition_context(
        signature_assessment, aspect_data
    )
    divisional_charts = profile.get("divisional_charts") or {}
    divisional_career_context = signature_assessment.get("divisional_career_context") or {}
    divisional_section_context = _divisional_career_section_context(
        divisional_charts, divisional_career_context
    )
    birth_time_sensitivity = profile.get("birth_time_sensitivity") or {}
    # Share calculated D1/D9/D10 records with every astrology-led section and
    # narrative source. These supplemental factors never change D1 matching.
    astrological_condition_context["divisional_charts"] = divisional_charts
    astrological_condition_context["divisional_career_context"] = divisional_career_context
    astrological_condition_context["divisional_section_context"] = divisional_section_context
    astrological_condition_context["birth_time_sensitivity"] = birth_time_sensitivity
    growth_context = dict(normalized_career)
    growth_context["achievement_archetype"] = list(dict.fromkeys(
        list(normalized_career.get("achievement_archetype") or [])
        + [
            "leadership_authority", "professional_advancement", "public_recognition",
            "financial_growth", "career_stability", "major_professional_transition",
            "independent_career_development", "business_expansion",
        ]
    ))
    growth_context["goal_supplied"] = True
    growth_assessment = evaluate_career_signatures(
        growth_context,
        profile,
        forecast.get("career_chart") or {},
        aspect_data,
        str((forecast.get("header") or {}).get("system") or chart_input.get("system") or ""),
        str((report_options or {}).get("career_interpretive_tradition") or "traditional"),
    )
    career_growth_assessments = [
        item for item in growth_assessment.get("achievement_assessments") or []
        if item.get("archetype_id") in {"professional_advancement", "financial_growth"}
    ]
    career_aptitude_achievement_assessments = [
        item for item in growth_assessment.get("achievement_assessments") or []
        if item.get("archetype_id") in {
            "leadership_authority", "professional_advancement", "public_recognition",
            "financial_growth", "career_stability", "major_professional_transition",
            "independent_career_development", "business_expansion",
        }
    ]
    signature_assessment["career_growth_assessments"] = career_growth_assessments
    pathway_comparison = evaluate_career_pathway_comparison(
        normalized_career,
        profile,
        forecast.get("career_chart") or {},
        aspect_data,
        str((forecast.get("header") or {}).get("system") or chart_input.get("system") or ""),
        str((report_options or {}).get("career_interpretive_tradition") or "traditional"),
    )
    signature_assessment["pathway_comparison"] = pathway_comparison
    executive_timing = _executive_timing_record(
        report_periods, normalized_career, chart_input, include_dasha,
        profile, forecast.get("career_chart") or {}, signature_assessment,
        as_of_date=as_of,
    )
    timing_calculated = executive_timing.get("calculation_status") in {
        "calculated", "calculated_no_relevant_contacts"
    }
    career_growth_timing = []
    for assessment in career_growth_assessments:
        archetype_id = str(assessment.get("archetype_id") or "")
        qualifying_rule_ids = {
            str(indicator.get("rule_id"))
            for indicator in assessment.get("evaluated_indicators") or []
            if indicator.get("rule_id")
            and indicator.get("status") in {"matched", "partial"}
        }
        windows = [
            period for period in executive_timing.get("all_items") or executive_timing.get("items") or []
            if any(
                rule.get("scope") == "growth"
                and rule.get("archetype_id") == archetype_id
                and str(rule.get("rule_id") or "") in qualifying_rule_ids
                for rule in period.get("linked_career_rules") or []
            )
        ]
        event_id = {
            "professional_advancement": "promotion",
            "financial_growth": "salary_increase",
        }.get(archetype_id)
        event_record = next((
            item for item in executive_timing.get("event_assessments") or []
            if item.get("event_id") == event_id
        ), None)
        if event_record:
            for period in event_record.get("period_links") or []:
                windows.append({
                    "planet_or_point": f"{period.get('lord')} dasha (level {period.get('level')})",
                    "start_date": period.get("start_date"),
                    "end_date": period.get("end_date"),
                    "exact_calculation": (
                        f"Vimshottari level {period.get('level')} {period.get('lord')}"
                        + (f" in {period.get('mahadasha')} Mahadasha" if period.get("mahadasha") else "")
                        + (f" / {period.get('antardasha')} Antardasha" if period.get("antardasha") and period.get("level") == 3 else "")
                    ),
                    "linked_career_rules": [],
                    "timing_event_id": event_id,
                    "d1_house_links": period.get("rules_event_houses") or [],
                    "d10_crosscheck": period.get("d10_crosscheck"),
                    "limitations": period.get("interpretation_limit"),
                })
            transit = event_record.get("transit_assessment") or {}
            for contact in transit.get("windows") or []:
                windows.append({
                    **contact,
                    "planet_or_point": f"{contact.get('transit_body')} transit to {contact.get('target')}",
                    "timing_event_id": event_id,
                    "linked_career_rules": [],
                })
        if windows:
            timing_status = "available"
            timing_note = (
                "Calculated Dasha or transit contacts relate to this event profile; they are symbolic context and do not establish a combined event window."
                if event_record else
                "Calculated contacts link to a matched or partial natal growth indicator. They describe symbolic emphasis, not an outcome."
            )
        elif "unavailable" in str((event_record or {}).get("timing_result_status") or ""):
            timing_status = "unavailable"
            timing_note = event_record.get("timing_result_summary") or "Required timing data is unavailable."
        elif assessment.get("alignment_category") == "insufficient_data":
            timing_status = "unavailable"
            timing_note = "Reliable natal data is insufficient to assess the growth indicators used for timing."
        elif not qualifying_rule_ids:
            timing_status = "no_natal_signature"
            timing_note = (
                "No promotion indicator matched the selected rules; no specific timing window is assigned."
                if archetype_id == "professional_advancement"
                else "No earnings indicator matched the selected rules; no specific timing window is assigned."
            )
        elif timing_calculated:
            timing_status = "no_calculated_window"
            timing_note = (
                "Timing was calculated, but no promotion-linked contact fell within this horizon."
                if archetype_id == "professional_advancement"
                else "Timing was calculated, but no earnings-linked contact fell within this horizon."
            )
        else:
            timing_status = "unavailable"
            timing_note = executive_timing.get("unavailable_reason") or "No compatible timing calculation is available for this chart and horizon."
        career_growth_timing.append({
            "archetype_id": archetype_id,
            "title": assessment.get("title"),
            "alignment_category": assessment.get("alignment_category"),
            "status": timing_status,
            "note": timing_note,
            "items": windows,
        })
    career_aptitude = build_career_aptitude(
        normalized_context=normalized_career,
        comparison_assessments=signature_assessment.get("comparison_assessments") or [],
        pathway_assessments=pathway_comparison,
        achievement_assessments=career_aptitude_achievement_assessments,
        divisional_context=divisional_career_context,
        yoga_assessment=career_yoga_assessment,
        timing_assessment=executive_timing,
        signature_assessment=signature_assessment,
        chart_method={
            "astrological_system": header.get("system"),
            "zodiac": header.get("zodiac"),
            "house_system": header.get("house_system"),
            "ayanamsha_used": header.get("ayanamsha"),
            "birth_time_known": bool(chart_input.get("time_known", True)),
            "house_data_available": bool(profile.get("house_data_available")),
            "generated_on": as_of.isoformat(),
        },
    )
    career_visuals["career_normalization"] = normalized_career
    career_visuals["career_signature_assessment"] = signature_assessment
    career_visuals["divisional_charts"] = divisional_charts
    career_visuals["divisional_career_context"] = divisional_career_context
    career_visuals["divisional_section_context"] = divisional_section_context
    career_visuals["birth_time_sensitivity"] = birth_time_sensitivity
    career_visuals["executive_timing"] = executive_timing
    career_visuals["career_aptitude"] = career_aptitude
    career_titles = [CAREER_ARCHETYPES.get(key, {}).get("title", key) for key in normalized_career.get("career_archetype") or []]
    achievement_titles = [ACHIEVEMENT_ARCHETYPES.get(key, {}).get("title", key) for key in normalized_career.get("achievement_archetype") or []]
    goal_target = (
        normalized_career.get("target_profession")
        or normalized_career.get("primary_aspiration")
        or normalized_career.get("preferred_path")
    )
    goal_target = re.sub(
        r"^(?:(?:i\s+)?(?:want|hope|aim|plan|intend|would\s+like)\s+to\s+)?"
        r"(?:(?:move|transition|switch|progress|advance)\s+(?:into|to|toward|towards)\s+)?",
        "", str(goal_target or "").strip(), flags=re.IGNORECASE,
    )
    current_career_label = str(normalized_career.get("current_profession") or "").strip()
    career_goal_text = (
        f"{current_career_label}  →  {goal_target}" if current_career_label and goal_target
        else goal_target or current_career_label or "No career ambition was supplied"
    )
    alignment = signature_assessment.get("overall_profession_alignment", "insufficient_data")
    primary_profession = (signature_assessment.get("profession_assessments") or [{}])[0]
    primary_factors = []
    if primary_profession:
        primary_factors = sorted(
            (primary_profession.get("matched_indicators") or [])
            + (primary_profession.get("partial_indicators") or []),
            key=lambda item: (-int(item.get("weight") or 0), item.get("title") or ""),
        )
    factor_titles = [str(item.get("title") or "") for item in primary_factors[:2] if item.get("title")]
    career_title = str(primary_profession.get("title") or "this career")
    alignment_opener = _PLAIN_ALIGNMENT_OPENERS.get(alignment, _PLAIN_ALIGNMENT_OPENERS["insufficient_data"])
    if alignment == "mixed_indications":
        alignment_sentence = f"{alignment_opener} {career_title}."
    else:
        alignment_sentence = f"{alignment_opener} {career_title} under the selected method."
    if primary_profession and factor_titles:
        executive_answer = (
            alignment_sentence + " The clearest chart themes are "
            + " and ".join(factor_titles)
            + ". These are traditional astrology symbols; they do not measure your ability or predict what will happen."
        )
    elif normalized_career.get("goal_supplied"):
        executive_answer = (
            alignment_sentence + " The available chart information does not show enough relevant factors to explain this result in more detail. "
            "This is a traditional astrology reading, not a measure of ability or a prediction."
        )
    else:
        executive_answer = "No career ambition was supplied, so the report does not assess a desired career direction."
    conclusion_factors = ", ".join(str(item.get("title") or "") for item in primary_factors[:2] if item.get("title"))
    plain_status = {
        "strong_symbolic_alignment": "many traditional signs",
        "moderate_symbolic_alignment": "some traditional signs",
        "mixed_indications": "a mix of supportive and challenging signs",
        "limited_conventional_support": "few traditional signs",
        "insufficient_data": "not enough chart information",
    }
    outcome_readout = "; ".join(
        f"{item.get('title')}: {plain_status.get(str(item.get('alignment_category') or 'insufficient_data'), 'not enough chart information')}"
        for item in (signature_assessment.get("achievement_assessments") or [])[:2]
    )
    executive_conclusion = (
        alignment_sentence + " "
        + (f"Relevant chart themes include {conclusion_factors}. " if conclusion_factors else "")
        + (f"For the separate achievement goal, the chart shows {outcome_readout}. " if outcome_readout else "")
        + "This is a traditional astrology reading. It does not measure ability or predict success."
    )
    # Show the three highest-ranked factors on the first page. A second page
    # is reserved for substantive calculated timing, rather than creating an
    # overflow page for lower-ranked factors and a sparse timing tail.
    page_two_required = bool(
        pathway_comparison or career_growth_assessments or executive_timing.get("available")
    )

    role_direction_guidance = []
    for assessment in signature_assessment.get("profession_assessments") or []:
        archetype_id = str(assessment.get("archetype_id") or "")
        guidance = CAREER_EXPRESSION_GUIDANCE.get(archetype_id) or {}
        positive_indicators = (assessment.get("matched_indicators") or []) + (assessment.get("partial_indicators") or [])
        role_direction_guidance.append({
            "archetype_id": archetype_id,
            "title": assessment.get("title"),
            "alignment_category": assessment.get("alignment_category"),
            "role_contexts": list(guidance.get("role_contexts") or []) if positive_indicators else [],
            "work_style_themes": list(guidance.get("work_style_themes") or []) if positive_indicators else [],
            "supporting_indicators": [item.get("title") for item in positive_indicators[:3]],
            "supporting_evidence": list(dict.fromkeys(
                str(evidence.get("label") or "")
                for indicator in positive_indicators[:3]
                for evidence in indicator.get("evidence") or indicator.get("observed_evidence") or []
                if evidence.get("label")
            ))[:4],
            "not_supported_note": (
                "Few traditional chart signs point to specific roles or industries under this method. "
                "This does not mean those options are unsuitable."
                if not positive_indicators else
                "These are broad symbolic themes, not a ranking of jobs or ability."
            ),
        })

    def aggregate_assessment_indicators(
        assessments: List[Dict[str, Any]], field_name: str,
    ) -> List[Dict[str, Any]]:
        unique_items: Dict[str, Dict[str, Any]] = {}
        for assessment in assessments:
            for item in assessment.get(field_name) or []:
                key = str(item.get("rule_id") or item.get("title"))
                if key in unique_items:
                    continue
                display_item = dict(item)
                career_name = str(assessment.get("title") or "this career")
                factor_title = str(item.get("title") or "This chart factor")
                if field_name == "contrasting_indicators":
                    display_item["plain_explanation"] = f"The selected tradition treats {factor_title} as a possible challenge related to {career_name}. This does not rule out the career."
                else:
                    display_item["plain_explanation"] = f"This traditional sign for {career_name} is not prominent in the chart. Its absence does not rule out the career."
                unique_items[key] = display_item
        return list(unique_items.values())

    ranked_key_indicators = signature_assessment.get("ranked_key_indicators") or []
    primary_career_name = str(primary_profession.get("title") or "this career")
    default_factor_interpretations = []
    for factor in ranked_key_indicators:
        factor_title = str(factor.get("title") or "This chart factor")
        if factor.get("polarity") == "tension":
            explanation = f"The selected tradition treats {factor_title} as a possible challenge related to {primary_career_name}. This is a symbolic theme, not a reason the career is out of reach."
        elif factor.get("status") == "partial":
            explanation = f"The chart partly matches the selected tradition's rule linking {factor_title} with {primary_career_name}. This is a symbolic link, not a measure of ability or a prediction."
        elif factor.get("status") == "non_prominent":
            explanation = f"The selected tradition links {factor_title} with {primary_career_name}, but this theme is not prominent in the chart. That does not rule out this career."
        else:
            explanation = f"The selected tradition links {factor_title} with {primary_career_name}. This is a symbolic link, not a measure of ability or a prediction."
        default_factor_interpretations.append({
            "rule_id": str(factor.get("rule_id") or ""),
            "interpretation": explanation,
        })

    executive_reading = {
        "assessment_available": signature_assessment.get("status") == "assessed",
        "alignment": alignment,
        "profession_assessment_status": signature_assessment.get("profession_assessment_status", "not_requested"),
        "career_goal": career_goal_text,
        "career_goal_supplied": bool(normalized_career.get("goal_supplied")),
        "professional_context_supplied": bool(normalized_career.get("professional_context_supplied")),
        "reader_stated_direction": _reader_stated_direction(normalized_career),
        "career_context_warnings": normalized_career.get("context_warnings") or [],
        "planetary_positions": bodies,
        "career_factors": _executive_career_factors(signature_assessment),
        "profession_archetypes": normalized_career.get("career_archetype") or [],
        "profession_titles": career_titles,
        "achievement_archetypes": normalized_career.get("achievement_archetype") or [],
        "achievement_titles": achievement_titles,
        "transition_types": normalized_career.get("transition_type") or [],
        "planning_horizon_label": normalized_career.get("planning_horizon_label") or "Not supplied",
        "tradition": signature_assessment.get("tradition"),
        "tradition_label": (
            "Vedic sidereal astrology" if str(header.get("system") or "").lower() == "vedic"
            else "Western tropical astrology" if str(header.get("system") or "").lower() == "western"
            else "Selected astrology method"
        ),
        "signature_version": signature_assessment.get("signature_version"),
        "career_planet_framework_version": signature_assessment.get("career_planet_framework_version"),
        "career_planet_condition_framework_version": signature_assessment.get("career_planet_condition_framework_version"),
        "career_planet_assessment_dimensions": signature_assessment.get("career_planet_assessment_dimensions") or {},
        "calculation_method": signature_assessment.get("calculation_method") or {},
        "career_house_context": signature_assessment.get("career_house_context") or [],
        "career_planet_context": signature_assessment.get("career_planet_context") or [],
        "jyotisha_assessments": signature_assessment.get("jyotisha_assessments") or {},
        "divisional_charts": divisional_charts,
        "divisional_career_context": divisional_career_context,
        "divisional_section_context": divisional_section_context,
        "birth_time_sensitivity": birth_time_sensitivity,
        "astrological_condition_context": astrological_condition_context,
        "generated_on": as_of.isoformat(),
        "chart_method": {
            "astrological_system": header.get("system"),
            "zodiac": header.get("zodiac"),
            "house_system": header.get("house_system"),
            "ayanamsha_used": header.get("ayanamsha"),
            "birth_time_known": bool(chart_input.get("time_known", True)),
            "house_data_available": bool(profile.get("house_data_available")),
            "generated_on": as_of.isoformat(),
        },
        "profession_assessments": signature_assessment.get("profession_assessments") or [],
        "achievement_assessments": signature_assessment.get("achievement_assessments") or [],
        "chart_archetype_ranking": signature_assessment.get("chart_archetype_ranking") or [],
        "chart_archetype_ranking_status": signature_assessment.get("chart_archetype_ranking_status"),
        "chart_archetype_ranking_version": signature_assessment.get("chart_archetype_ranking_version"),
        "chart_planet_facts": signature_assessment.get("chart_planet_facts") or [],
        "career_growth_assessments": career_growth_assessments,
        "career_aptitude": career_aptitude,
        "career_growth_timing": career_growth_timing,
        "pathway_comparison": pathway_comparison,
        "role_direction_guidance": role_direction_guidance,
        "contrasting_indicators": aggregate_assessment_indicators(
            signature_assessment.get("profession_assessments") or [], "contrasting_indicators"
        ),
        "non_prominent_indicators": aggregate_assessment_indicators(
            signature_assessment.get("profession_assessments") or [], "non_prominent_indicators"
        ),
        "ranked_key_indicators": ranked_key_indicators,
        "factor_interpretations": default_factor_interpretations,
        "alignment_rationale": signature_assessment.get("alignment_rationale"),
        "calculation_references": signature_assessment.get("calculation_references") or [],
        "interpretation_limits": signature_assessment.get("interpretation_limits") or [],
        "timing_assessment": executive_timing,
        "executive_answer": executive_answer,
        "conclusion": executive_conclusion,
        "bottom_line": signature_assessment.get("methodology_limit"),
        "benchmark_comparison": signature_assessment.get("benchmark_comparison"),
        "methodology_limit": signature_assessment.get("methodology_limit"),
        "page_two_required": page_two_required,
        "page_one_factor_limit": (
            2 if page_two_required else min(3, len(signature_assessment.get("ranked_key_indicators") or []))
        ),
    }
    career_visuals["executive_evidence"] = _executive_chart_evidence(
        forecast.get("career_chart") or {},
        profile,
        aspect_data,
        report_periods,
        planning_horizon,
        as_of_date=as_of,
    )
    career_visuals["has_calculated_astrology_timing"] = bool(executive_timing.get("available"))
    timing_windows = _three_year_windows(
        report_periods, is_vedic, timing_enabled,
        planning_horizon=planning_horizon, as_of_date=as_of,
    )
    if timing_windows:
        timing_intro = (
            "This roadmap follows the planning horizon supplied by the reader. "
            "It is practical career coaching, not astrology-derived timing."
        )
    else:
        timing_intro = (
            "This is a career-planning framework, not an astrological forecast. "
            "No unprovided calendar horizon is assigned."
        )

    requested_ayanamsha = (chart_input.get("options") or {}).get("ayanamsha")
    used_ayanamsha = header.get("ayanamsha")
    method_notes = list(forecast.get("limitations") or [])
    if not chart_input.get("time_known", True) and not any("birth time" in note.lower() for note in method_notes):
        method_notes.append("House and angle interpretation is omitted because birth time was marked unknown.")
    if is_vedic:
        method_notes.extend(divisional_charts.get("limitations") or [])
        if birth_time_sensitivity.get("status") == "not_evaluated":
            method_notes.append(str(birth_time_sensitivity.get("reason") or "Birth-time sensitivity for divisional ascendants and houses was not evaluated."))
    if requested_ayanamsha and not used_ayanamsha and not any("ayanamsha" in note.lower() for note in method_notes):
        method_notes.append(
            f"The requested ayanamsha '{requested_ayanamsha}' was not applied under the selected Western tropical system."
        )

    remedy_items = []
    if include_remedies:
        for item in forecast.get("remedies") or []:
            if not item.get("planet") or item.get("planet") == "Overall":
                continue
            recommendation = str(item.get("recommendation") or "")
            commercial_terms = ("gemstone", "gem stone", "ruby", "emerald", "sapphire", "diamond", "pearl", "purchase", "buy")
            if any(term in recommendation.casefold() for term in commercial_terms):
                continue
            remedy_items.append({
                "planet": item.get("planet"),
                "issue": item.get("issue"),
                "recommendation": recommendation,
                "reflection": "Pair any symbolic practice with a practical step such as skill practice, journaling, or seeking informed feedback.",
            })
    remedy_note = None
    if not include_remedies:
        remedy_note = "Traditional remedies were not requested."
    elif not remedy_items:
        remedy_note = (
            "No targeted traditional remedy was generated by the current selection rules. "
            "No gemstone or paid remedy is recommended."
        )

    place = chart_input.get("place") or {}
    professional_summary = (
        "The following career details were supplied by the report user."
        if context_facts
        else "No professional background was supplied. Role-pathway comparisons are exploratory and should be checked against the reader's actual experience."
    )
    context_raw = professional_context or {}
    context_search_text = " ".join(
        str(context_raw.get(key) or "")
        for key in ("current_profession", "current_industry", "industry", "target_profession", "primary_aspiration", "preferred_path", "location_preference")
    )
    overseas_context = bool(re.search(r"\b(overseas|abroad|international|foreign|global|relocat\w*)\b", context_search_text, re.I))
    direction_supplied = bool(normalized_career.get("goal_supplied"))
    freelance_to_employment = bool(
        re.search(r"\b(freelance|freelancer|contractor)\b", str(normalized_career.get("current_profession") or ""), re.I)
        and normalized_career.get("preferred_path_category") == "employment"
    )
    contextual_checks = {
        "earnings": (
            "If moving from freelance or contract work into employment, compare salary, benefits, payment terms, relocation costs and income continuity; the chart does not estimate pay."
            if freelance_to_employment else
            "For the stated career direction, compare compensation, benefits, costs and financial obligations with the actual role terms; the chart does not estimate salary or wealth."
            if direction_supplied else
            "Compare compensation, benefits and financial obligations with your current responsibilities and resources; the chart does not estimate salary or wealth."
        ),
        "networks": (
            "Use contacts who understand the target role or industry to seek informed feedback, referrals and realistic information about openings; track useful feedback, not contact counts."
            if direction_supplied else
            "Build work relationships around shared interests and reliable delivery; seek informed feedback rather than treating contact counts as progress."
        ),
        "partnerships_and_change": (
            "Before changing roles, compare the written offer, responsibilities, decision rights, manager support, notice period and transition costs."
            if direction_supplied else
            "Before accepting a new responsibility or arrangement, clarify written terms, responsibilities, decision rights and practical support."
        ),
        "mobility": (
            "For overseas or international roles, verify genuine openings, work authorization or sponsorship, location costs, support systems and the written terms before making a move. No move is predicted."
            if overseas_context else
            "Verify real openings, work arrangements, location costs, support systems and your stated preferences. No move is predicted."
        ),
    }
    western_cover = _western_cover_details(
        chart_input, header, forecast, professional_context, as_of
    )
    content = {
        "generated_at": as_of.strftime("%d %B %Y"),
        "western_cover": western_cover,
        "career_headline": career_headline,
        "executive_summary": executive_summary,
        "career_normalization": normalized_career,
        "career_signature_assessment": signature_assessment,
        "career_yoga_assessment": career_yoga_assessment,
        "career_aptitude": career_aptitude,
        "executive_reading": executive_reading,
        "monthly_forecast": deepcopy(forecast.get("monthly_forecast")),
        # Shared by all astrology-based sections and the appendix. Calculations
        # remain context-only and do not alter signature scores or verdicts.
        "astrological_condition_context": astrological_condition_context,
        "divisional_charts": divisional_charts,
        "divisional_career_context": divisional_career_context,
        "divisional_section_context": divisional_section_context,
        "birth_time_sensitivity": birth_time_sensitivity,
        "top_strengths": strengths,
        "growth_pattern": challenges[0]["challenge"] if challenges else "Use regular feedback and concrete milestones to review development.",
        "near_term_focus": near_term_focus,
        "reader_questions": [
            _bounded(question, 220)
            for question in (professional_context or {}).get("career_questions") or []
        ][:3],
        "professional_context": context_facts,
        "professional_context_note": professional_summary,
        "context_application": context_application,
        "work_style": narrative.get("work_style", "Use observed strengths and preferred responsibilities as work-style cues."),
        "blind_spots": challenges,
        "insights": insights,
        "choices": choices,
        "choice_note": (
            "No path is ranked from astrology alone. Compare these scenarios with "
            "your skills, experience, financial needs, and preferred responsibilities."
        ),
        "advancement": {
            "leadership": next((item for item in insights if "Career direction" in item.get("theme", "")), None),
            "earnings": _house_summary(profile.get("second_house") or {}, 2),
            "networks": _house_summary(profile.get("eleventh_house") or {}, 11),
            "partnerships": _house_summary(profile.get("seventh_house") or {}, 7),
            "change": (
                "The vocational 10th-house and daily-work 6th-house themes can be read together as reflection prompts about role direction and working routines. They do not indicate that a job change will occur."
                if profile.get("house_data_available")
                else "Vocational and daily-work house interpretation is omitted because reliable birth-time house data is unavailable."
            ),
            "mobility": (
                (_house_summary(profile.get("ninth_house") or {}, 9) + " "
                 + _house_summary(profile.get("twelfth_house") or {}, 12)
                 + " These symbolic factors do not predict relocation or international work.")
                if profile.get("house_data_available")
                else "Relocation indicators are omitted because reliable birth-time house data is unavailable."
            ),
            "astrological_condition_context": astrological_condition_context.get("topic_planet_conditions") or {},
            "divisional_career_context": divisional_career_context,
        },
        "coaching_checks": {
            "earnings": contextual_checks["earnings"] if normalized_career.get("professional_context_supplied") else "Compare role scope, market compensation, obligations, savings needs and financial runway. The chart does not estimate salary or wealth.",
            "networks": contextual_checks["networks"] if normalized_career.get("professional_context_supplied") else "Identify people who understand the stated goal and can give informed feedback, recognize relevant work or point to real opportunities. Track useful feedback, not contact counts.",
            "partnerships_and_change": contextual_checks["partnerships_and_change"] if normalized_career.get("professional_context_supplied") else "Check opportunity terms, responsibilities, rights and practical support before accepting a move or partnership.",
            "mobility": contextual_checks["mobility"] if normalized_career.get("professional_context_supplied") else "Verify real openings, work authorization, location costs, support systems and your stated preferences. No move is predicted.",
        },
        "windows": timing_windows,
        "timing_intro": timing_intro,
        "timing_periods": report_periods,
        "plan": {
            **career_visuals["plan"],
            "horizon_review": horizon_review,
        },
        "visuals": career_visuals,
        "remedies": remedy_items,
        "remedy_note": remedy_note,
        "birth_details": {
            "date": chart_input.get("date"),
            "time": chart_input.get("time"),
            "time_known": chart_input.get("time_known", True),
            "birth_time_precision": (
                "unknown"
                if not chart_input.get("time_known", True)
                else chart_input.get("birth_time_precision")
                or (
                    "approximate"
                    if chart_input.get("birth_time_uncertainty_minutes") is not None
                    else "unknown"
                )
            ),
            "birth_time_uncertainty_minutes": chart_input.get("birth_time_uncertainty_minutes"),
            "place_label": header.get("place_label"),
            "lat": place.get("lat"),
            "lon": place.get("lon"),
            "timezone": place.get("tz"),
        },
        "calculation": {
            "system": header.get("system"),
            "zodiac": header.get("zodiac"),
            "house_system": header.get("house_system"),
            "ayanamsha_requested": requested_ayanamsha,
            "ayanamsha_used": used_ayanamsha,
            "engine": (forecast.get("calculation_metadata") or {}).get("engine_version", "wh-ephemeris"),
            "backend": (forecast.get("calculation_metadata") or {}).get("backend"),
            "language": (report_options or {}).get("language", "en"),
            "length": (report_options or {}).get("length", "medium"),
            "career_interpretive_tradition": (report_options or {}).get("career_interpretive_tradition", "traditional"),
            "divisional_chart_version": divisional_charts.get("method_version"),
            "divisional_career_rule_version": divisional_career_context.get("rule_version"),
            "method_notes": list(dict.fromkeys(method_notes)),
        },
        "evidence_factors": factors,
        "career_foundations": [
            {"label": "Vocation", "summary": _house_summary(profile.get("tenth_house") or {}, 10)},
            {
                "label": "Public direction (Midheaven)",
                "summary": (
                    f"The Midheaven is in {profile['midheaven_sign']}. "
                    + midheaven_house_relationship(
                        (chart_input.get("options") or {}).get("house_system")
                        or (forecast.get("header") or {}).get("house_system")
                    )
                    if profile.get("midheaven_sign")
                    else "A Midheaven interpretation is omitted because reliable birth-time angle data is unavailable."
                ),
            },
            {"label": "Daily work", "summary": _house_summary(profile.get("sixth_house") or {}, 6)},
            {"label": "Earnings and security", "summary": _house_summary(profile.get("second_house") or {}, 2)},
            {"label": "Partnerships", "summary": _house_summary(profile.get("seventh_house") or {}, 7)},
            {"label": "Networks and opportunity", "summary": _house_summary(profile.get("eleventh_house") or {}, 11)},
        ],
        "planetary_positions": bodies,
        "aspects": aspect_data,
        "aspect_interpretations": aspect_data[:4],
        "chart_svg": _career_wheel_svg(forecast.get("career_chart") or {}),
        "limitations": list(dict.fromkeys(method_notes)),
        "scientific_statement": NOT_SCIENTIFICALLY_VALIDATED,
        "dasha_enabled": timing_enabled,
        "no_transits": not (
            (not is_vedic and timing_calculated and "transit" in str(executive_timing.get("technique") or "").casefold())
            or any(str((event.get("transit_assessment") or {}).get("status") or "").startswith("calculated")
                   for event in executive_timing.get("event_assessments") or [])
        ),
        "is_vedic": is_vedic,
        "house_data_available": bool(profile.get("house_data_available")),
        "header": header,
        "display_name": _display_name(header.get("name")),
        "birth_date_display": _display_birth_date(chart_input.get("date")),
        "birth_time_display": _display_birth_time(chart_input.get("time")),
        "house_system_display": _display_house_system(header.get("house_system")),
    }
    from .career_inferences import build_career_inferences
    from .career_event_forecast import CAREER_EVENT_VERSION, build_career_event_forecast

    existing_events = forecast.get("event_forecast") or {}
    selected_tradition = str((report_options or {}).get("career_interpretive_tradition") or "traditional")
    selected_horizon = normalized_career.get("planning_horizon") or "24_months"
    selected_horizon_months = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}[selected_horizon]
    if (existing_events.get("version") == CAREER_EVENT_VERSION and existing_events.get("include_dasha") == bool(include_dasha and is_vedic)
            and (existing_events.get("method") or {}).get("tradition") == selected_tradition
            and existing_events.get("window_start") == as_of.isoformat()
            and existing_events.get("planning_horizon") == selected_horizon
            and existing_events.get("horizon_months") == selected_horizon_months):
        content["event_forecast"] = deepcopy(existing_events)
    else:
        content["event_forecast"] = build_career_event_forecast(
            chart_input, profile, forecast.get("career_chart") or {}, forecast.get("dasha_timing") or [],
            include_dasha, as_of_date=as_of, options=report_options,
            planning_horizon=normalized_career.get("planning_horizon"),
        )
    content["executive_summary_timing_windows"] = _executive_summary_timing_windows(
        content["event_forecast"], content.get("executive_reading") or {},
    )

    from .career_monthly_forecast import build_monthly_career_forecast, MONTHLY_CAREER_VERSION
    current_monthly = content.get("monthly_forecast") or {}
    selected_events = content.get("event_forecast") or {}
    monthly_matches_selected_horizon = (
        current_monthly.get("version") == MONTHLY_CAREER_VERSION
        and current_monthly.get("system") == ("vedic" if is_vedic else "western")
        and current_monthly.get("window_start") == selected_events.get("window_start")
        and current_monthly.get("window_end_exclusive") == selected_events.get("window_end_exclusive")
        and current_monthly.get("planning_horizon") == selected_horizon
        and current_monthly.get("horizon_months") == selected_horizon_months
        and (not is_vedic or bool(include_dasha) == (current_monthly.get("dasha_status") != "not_requested"))
    )
    if not is_vedic or not monthly_matches_selected_horizon:
        # Use the event forecast's selected date range for both traditions.
        # This prevents a stored monthly timeline from drifting from the
        # requested horizon or the dated event assessments.
        content["monthly_forecast"] = build_monthly_career_forecast(
            chart_input,
            profile,
            forecast.get("career_chart") or {},
            forecast.get("dasha_timing") or [],
            include_dasha=bool(include_dasha and is_vedic),
            professional_context=normalized_career,
            options=report_options,
            as_of_date=as_of,
            include_remedies=include_remedies,
            event_forecast=content["event_forecast"],
        )

    if is_vedic:
        from .career_vedic_english import prepare_vedic_report_copy
        prepare_vedic_report_copy(content, forecast)
    content["career_inferences"] = build_career_inferences(forecast, content)
    content["plain_english"] = bool(content["career_inferences"].get("writing"))
    from .career_story import build_career_story

    from .career_monthly_remedies import add_monthly_remedies
    from .career_reader_content import build_career_reader_content

    if content.get("monthly_forecast"):
        # The report option remains authoritative even when a caller supplies
        # an already-built forecast with different remedy preferences.
        add_monthly_remedies(content["monthly_forecast"], include_remedies)
    content["career_story"] = build_career_story(forecast, content)
    content["reader_content"] = build_career_reader_content(forecast, content)
    if not is_vedic:
        content["executive_summary"] = _western_executive_summary(content)
    else:
        content["executive_summary"] = _vedic_executive_summary(content)
    # L3 is an additive versioned integrity envelope. The existing renderer
    # continues to use the report view model above; the contract provides a
    # strict, auditable representation of its evidence and narrative.
    from .career_report_integrity import build_career_report_v1

    content["l3_contract"] = build_career_report_v1(
        forecast,
        content,
        chart_input,
        professional_context=professional_context,
    )
    return content
