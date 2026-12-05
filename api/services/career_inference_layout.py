"""Reader-facing report sections shared by the HTML and ReportLab editions."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Any, Callable, Dict, List, Tuple

from .aspects import DEFAULT_ORB, MAJOR
from .career_symbols import ASPECT_CODEPOINTS, HOUSE_ICON_CODEPOINTS, ZODIAC_NAMES, planet_glyph, symbol_font


_POINT_THEMES = {
    "sun": "personal authority and recognition",
    "moon": "emotional needs, security and daily work",
    "mercury": "thinking, communication and decisions",
    "venus": "cooperation, values and agreements",
    "mars": "initiative and decisive action",
    "jupiter": "growth, opportunity and perspective",
    "saturn": "duty, structure and accountability",
    "uranus": "innovation, independence and change",
    "neptune": "ideals, imagination and uncertainty",
    "pluto": "influence, intensity and deep change",
    "chiron": "learning through difficulty and mentoring",
    "northnode": "development toward unfamiliar skills",
    "truenode": "development toward unfamiliar skills",
    "meannode": "development toward unfamiliar skills",
    "southnode": "established strengths and familiar habits",
    "ascendant": "personal approach and initiative",
    "asc": "personal approach and initiative",
    "midheaven": "career direction and public reputation",
    "mc": "career direction and public reputation",
    "rahu": "ambition and unfamiliar territory",
    "ketu": "release, detachment and completion",
}


def _point_theme(name: Any) -> str:
    key = "".join(char for char in str(name or "").casefold() if char.isalnum())
    return _POINT_THEMES.get(key, "the chart themes represented by " + str(name or "this point"))


def _point_display_name(name: Any) -> str:
    key = "".join(char for char in str(name or "").casefold() if char.isalnum())
    aliases = {
        "truenode": "North Node", "meannode": "North Node", "northnode": "North Node",
        "southnode": "South Node", "asc": "Ascendant", "mc": "Midheaven",
    }
    return aliases.get(key, str(name or "This point"))


_VEDIC_CAREER_PATHS = (
    {
        "id": "specialist",
        "title": "Specialist",
        "focus": "Apply deep expertise and take responsibility for the quality of defined work.",
        "tradeoff": "Influence can depend on the remit, recognition and progression available to the specialty.",
        "check": "Compare actual requirements with your credentials, work samples, results and learning needs.",
    },
    {
        "id": "management",
        "title": "Management",
        "focus": "Coordinate people, priorities and delivery, including feedback and delegation.",
        "tradeoff": "People responsibility adds coordination and accountability; authority and resources must match.",
        "check": "Ask what decisions you can make, what support is available and which team outcomes you own.",
    },
    {
        "id": "executive_leadership",
        "title": "Executive leadership",
        "focus": "Set direction, allocate resources and account for results across an organization.",
        "tradeoff": "Visibility and broad responsibility require a clear mandate, decision rights and organizational support.",
        "check": "Review budget authority, governance, reporting lines, scope and evidence of readiness for that scale.",
    },
    {
        "id": "entrepreneurial",
        "title": "Entrepreneurial / independent",
        "focus": "Develop an offer, find customers, set terms, deliver consistently and manage cash flow.",
        "tradeoff": "Autonomy comes with direct commercial, operational and financial uncertainty.",
        "check": "Validate customer demand, costs, repeat business and financial runway before committing resources.",
    },
)


def _promotion_objective_evidence(report: Dict[str, Any]) -> Dict[str, Any] | None:
    """Return existing career assessments only when supplied context names promotion."""
    visuals = report.get("visuals") or {}
    normalization = (
        report.get("career_normalization")
        or visuals.get("career_normalization")
        or (report.get("executive_reading") or {}).get("career_normalization")
        or {}
    )
    if not isinstance(normalization, dict):
        normalization = {}
    raw = normalization.get("raw_context") or {}
    if not isinstance(raw, dict):
        raw = {}
    career_questions = raw.get("career_questions") or []
    if isinstance(career_questions, str):
        career_questions = [career_questions]
    ambition = visuals.get("career_ambition") or {}
    executive = report.get("executive_reading") or {}
    context_supplied = bool(
        normalization.get("professional_context_supplied")
        or raw
    )
    goal_supplied = bool(
        normalization.get("goal_supplied")
        or executive.get("career_goal_supplied")
        or any(str(raw.get(key) or "").strip() for key in (
            "primary_aspiration", "target_profession", "desired_profession",
            "desired_role", "target_role", "preferred_path",
        ))
        or any(str(value).strip() for value in career_questions)
    )
    goal_parts = [
        str(raw.get(key) or "")
        for key in (
            "primary_aspiration", "target_profession", "desired_profession",
            "desired_role", "target_role", "preferred_path",
        )
    ]
    goal_parts.extend([
        str(normalization.get("primary_aspiration") or ""),
        str(normalization.get("preferred_path") or ""),
        str(normalization.get("target_profession") or ""),
        str(ambition.get("primary_aspiration") or ""),
        str(ambition.get("preferred_path") or ""),
        str(ambition.get("target_profession") or ""),
    ])
    goal_parts.extend(str(value) for value in career_questions)
    achievement_ids = set(normalization.get("achievement_archetype") or [])
    goal_text = " ".join(part for part in goal_parts if part.strip())
    promotion_goal = (
        "professional_advancement" in achievement_ids
        or bool(re.search(
            r"\b(?:promot\w*|advanc\w*|career\s+grow\w*|career\s+progress\w*|move\s+up|next\s+level)\b",
            goal_text,
            re.I,
        ))
    )
    if not (context_supplied and goal_supplied and promotion_goal):
        return None

    aptitude = report.get("career_aptitude") or {}
    authority_dimension = (aptitude.get("dimensions") or {}).get("authority_and_advancement") or {}
    candidates: Dict[str, Dict[str, Any]] = {}
    for item in authority_dimension.get("assessments") or []:
        if isinstance(item, dict) and item.get("archetype_id"):
            candidates[str(item["archetype_id"])] = item

    # Older/staged report payloads may not include the synthesized aptitude
    # views. Fall back to the same calculated signature assessments.
    for source in (
        (report.get("career_signature_assessment") or {}).get("achievement_assessments") or [],
        (report.get("career_signature_assessment") or {}).get("career_growth_assessments") or [],
        (report.get("executive_reading") or {}).get("achievement_assessments") or [],
        (report.get("executive_reading") or {}).get("career_growth_assessments") or [],
    ):
        for item in source:
            if not isinstance(item, dict) or not item.get("archetype_id"):
                continue
            key = str(item["archetype_id"])
            current = candidates.get(key)
            if current is None or (
                not current.get("supporting_indicators")
                and (item.get("matched_indicators") or item.get("partial_indicators"))
            ):
                candidates[key] = item

    relevance = {
        "professional_advancement": (
            "Directly addresses the chart rules selected for professional growth. It is a symbolic comparison, not a promotion forecast."
        ),
        "leadership_authority": (
            "Relevant if the promotion expands decision rights, accountability or people leadership. A promotion can also be a specialist step."
        ),
        "public_recognition": (
            "Adds context about visibility and credit for work. Recognition is distinct from promotion and does not establish either an award or a title change."
        ),
    }
    titles = {
        "professional_advancement": "Professional growth",
        "leadership_authority": "Leadership, responsibility and authority",
        "public_recognition": "Visibility and recognition",
    }
    status_text = {
        "strong_symbolic_alignment": "Several selected symbolic factors match",
        "moderate_symbolic_alignment": "Some selected symbolic factors match",
        "mixed_indications": "Both supporting and qualifying factors appear",
        "limited_conventional_support": "Few selected factors match; this does not rule out the goal",
        "insufficient_data": "Not enough reliable chart data to assess",
    }

    def factor_summaries(values: Any) -> List[str]:
        result = []
        for item in values or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("rule_id") or "Selected chart factor").strip()
            evidence = item.get("evidence") or item.get("observed_evidence") or []
            label = next((
                str(record.get("label") or record.get("description") or "").strip()
                for record in evidence if isinstance(record, dict)
                and (record.get("label") or record.get("description"))
            ), "")
            result.append(title + (": " + label if label else ""))
            if len(result) == 2:
                break
        return result

    items = []
    for key in ("professional_advancement", "leadership_authority", "public_recognition"):
        assessment = candidates.get(key) or {}
        category = str(assessment.get("alignment_category") or "insufficient_data")
        support_items = assessment.get("supporting_indicators")
        if support_items is None:
            support_items = [
                item for item in assessment.get("matched_indicators") or []
                if isinstance(item, dict) and item.get("polarity") == "support"
            ] + [
                item for item in assessment.get("partial_indicators") or []
                if isinstance(item, dict) and item.get("polarity") == "support"
            ]
        qualifying_items = assessment.get("limiting_indicators")
        if qualifying_items is None:
            qualifying_items = [
                item for item in assessment.get("matched_indicators") or []
                if isinstance(item, dict) and item.get("polarity") == "tension"
            ] + [
                item for item in assessment.get("partial_indicators") or []
                if isinstance(item, dict) and item.get("polarity") == "tension"
            ]
        items.append({
            "archetype_id": key,
            "title": titles[key],
            "category": category,
            "relevance": relevance[key],
            "verdict": (
                assessment.get("required_plain_verdict")
                or status_text.get(category, status_text["insufficient_data"])
                if assessment else "No assessment record is available under the selected rules"
            ),
            "interpretation": str(
                assessment.get("llm_interpretation")
                or assessment.get("summary")
                or assessment.get("alignment_rationale")
                or (status_text.get(category, status_text["insufficient_data"]) if assessment
                    else "This assessment was not calculated for the report.")
            ).strip(),
            "supporting": factor_summaries(support_items),
            "qualifying": factor_summaries(qualifying_items),
            "non_prominent": factor_summaries(assessment.get("non_prominent_indicators") or []),
        })

    goal = next((part.strip() for part in goal_parts if part.strip()), "promotion or professional growth")
    return {"goal": goal, "items": items}


def promotion_objective_timing_highlight(report: Dict[str, Any]) -> Dict[str, Any] | None:
    """Return only already-selected promotion windows for a supplied promotion goal."""
    if _promotion_objective_evidence(report) is None:
        return None
    event_forecast = report.get("event_forecast") or {}
    if not isinstance(event_forecast, dict):
        return None
    promotion = next((
        item for item in event_forecast.get("reading") or []
        if isinstance(item, dict) and item.get("event_id") == "promotion"
    ), None)
    if promotion is None:
        return None

    windows = []
    for item in promotion.get("highlights") or []:
        if not isinstance(item, dict) or not item.get("start_date") or not item.get("end_date"):
            continue
        card = item.get("card") or {}
        if not isinstance(card, dict):
            card = {}
        date_range = " ".join(
            str(part).strip()
            for part in (card.get("dates"), card.get("year"))
            if str(part or "").strip()
        ) or str(item.get("display_range") or "").strip()
        if not date_range:
            continue
        timing = card.get("timing_evidence") or {}
        tone = card.get("contact_tone") or {}
        windows.append({
            "date_range": date_range,
            "timing_label": timing.get("label") or item.get("activation_label") or "Calculated window",
            "contact_tone": tone.get("label") or "",
            "headline": str(card.get("headline") or item.get("action_label") or "").strip(),
        })

    return {
        "horizon_months": event_forecast.get("horizon_months"),
        "windows": windows,
        "summary": str(promotion.get("summary") or "").strip(),
        "highlight_note": str(promotion.get("highlight_note") or "").strip(),
    }


def _vedic_preferred_direction_evidence(report: Dict[str, Any]) -> Dict[str, Any]:
    """Summarize existing calculated Vedic assessments for the supplied path."""
    visuals = report.get("visuals") or {}
    ambition = visuals.get("career_ambition") or {}
    preferred = str(ambition.get("preferred_path") or "").strip()
    promotion_evidence = _promotion_objective_evidence(report)
    if not preferred and promotion_evidence:
        preferred = promotion_evidence.get("goal") or "Promotion / professional growth"
    preferred_key = re.sub(r"[^a-z0-9]+", " ", preferred.casefold()).strip()
    if not preferred or preferred.casefold() in {"not specified", "none", "unspecified"}:
        return {
            "preferred": "Not specified",
            "assessment_available": False,
            "scope_note": "No preferred route was supplied. The report compares general chart themes instead.",
            "summary": "No route-specific chart comparison was selected.",
            "supporting": [],
            "qualifying": [],
            "assessment_archetype_ids": [],
        }

    executive = report.get("executive_reading") or {}
    signature = report.get("career_signature_assessment") or {}
    normalization = (
        report.get("career_normalization")
        or (report.get("visuals") or {}).get("career_normalization")
        or executive.get("career_normalization")
        or {}
    )
    if not isinstance(normalization, dict):
        normalization = {}
    achievement_ids = set(normalization.get("achievement_archetype") or [])
    current_ids = set(normalization.get("current_career_archetypes") or [])
    promotion_preference = bool(promotion_evidence) or (
        "professional_advancement" in achievement_ids
        or bool(re.search(r"\b(?:promot\w*|advanc\w*|career progress\w*)\b", preferred_key))
    )
    leadership_context = (
        "leadership_authority" in achievement_ids
        or "corporate_management_leadership" in current_ids
        or any(token in preferred_key for token in ("leadership", "management", "manager", "executive", "team lead"))
    )
    preferred_display = (
        "Promotion and professional growth"
        if promotion_preference and re.search(r"\b(?:grow\w*|growth)\b", preferred_key)
        else "Career advancement" if promotion_preference else preferred
    )
    mapped_category = (
        "Management / leadership advancement"
        if promotion_preference and leadership_context
        else "Professional advancement" if promotion_preference else None
    )
    path_assessments = [
        item for item in (
            report.get("pathway_comparison")
            or executive.get("pathway_comparison")
            or signature.get("pathway_comparison")
            or []
        ) if isinstance(item, dict)
    ]
    aptitude_authority = (
        ((report.get("career_aptitude") or {}).get("dimensions") or {})
        .get("authority_and_advancement", {})
        .get("assessments")
        or []
    )
    achievement_sources = (
        report.get("achievement_assessments") or [],
        report.get("career_growth_assessments") or [],
        executive.get("achievement_assessments") or [],
        signature.get("achievement_assessments") or [],
        aptitude_authority,
    )
    achievement_assessments: Dict[str, Dict[str, Any]] = {}
    for source in achievement_sources:
        for item in source:
            if not isinstance(item, dict):
                continue
            archetype_id = str(item.get("archetype_id") or "")
            if archetype_id not in {"leadership_authority", "professional_advancement", "public_recognition"}:
                continue
            current = achievement_assessments.get(archetype_id)
            if current is None or (
                not current.get("evaluated_indicators")
                and item.get("evaluated_indicators")
            ):
                achievement_assessments[archetype_id] = item
    scope_note = ""
    selected: List[Dict[str, Any]] = []
    if any(token in preferred_key for token in ("entrepreneur", "founder", "self employed", "business", "independent")):
        selected = [item for item in path_assessments if item.get("archetype_id") == "business_entrepreneurship"]
        scope_note = "This compares traditional chart themes with independent work; it does not assess business readiness or predict business results."
    elif promotion_preference:
        selected = [
            achievement_assessments[key]
            for key in ("professional_advancement", "leadership_authority", "public_recognition")
            if key in achievement_assessments
        ]
        scope_note = (
            "The promotion preference is compared with professional-advancement, leadership/authority and recognition rules. "
            "Leadership matters only if the proposed role expands scope or decision rights, and recognition is distinct from promotion. "
            "These chart themes do not assess readiness or predict promotion."
        )
    elif any(token in preferred_key for token in ("executive", "management", "manager", "leadership", "team lead")):
        selected = [
            achievement_assessments[key]
            for key in ("leadership_authority", "professional_advancement")
            if key in achievement_assessments
        ]
        scope_note = "Traditional leadership and career-advancement themes provide related chart context; they do not assess management readiness or executive selection."
    elif "specialist" in preferred_key:
        selected = [item for item in path_assessments if item.get("archetype_id") == "organizational_employment"]
        scope_note = "This is broad context about organizational work; it does not assess specialist readiness specifically."
    elif any(token in preferred_key for token in (
        "job", "employment", "employ", "employee", "staff", "organization", "organisation",
        "corporate", "institution", "public sector", "career role",
    )):
        selected = [item for item in path_assessments if item.get("archetype_id") == "organizational_employment"]
        scope_note = "This compares traditional chart themes with employment and organizational work; it does not predict hiring."
    else:
        return {
            "preferred": preferred_display,
            "assessment_available": False,
            "scope_note": "This wording does not match a career route assessed here. General chart themes remain available.",
            "summary": "A chart comparison for this route is unavailable.",
            "supporting": [],
            "qualifying": [],
            "assessment_archetype_ids": [],
            "mapped_category": mapped_category,
        }

    supporting: List[str] = []
    qualifying: List[str] = []
    summaries: List[str] = []
    for assessment in selected:
        rationale = (
            assessment.get("llm_interpretation")
            or assessment.get("alignment_rationale")
            or assessment.get("summary")
        )
        if rationale and str(rationale).strip() not in summaries:
            summaries.append(str(rationale).strip())
        indicators = (
            assessment.get("evaluated_indicators")
            or assessment.get("calculation_rules")
            or assessment.get("supporting_indicators", []) + assessment.get("limiting_indicators", [])
        )
        for indicator in indicators:
            if not isinstance(indicator, dict) or indicator.get("status") not in {"matched", "partial"}:
                continue
            title = str(indicator.get("title") or indicator.get("rule_id") or "Calculated factor")
            evidence = indicator.get("evidence") or indicator.get("observed_evidence") or []
            evidence_label = next(
                (
                    str(item.get("label") or item.get("description"))
                    for item in evidence
                    if isinstance(item, dict) and (item.get("label") or item.get("description"))
                ),
                None,
            )
            rationale = str(
                indicator.get("traditional_rationale")
                or indicator.get("evaluation_note")
                or ""
            ).strip()
            detail = title
            if evidence_label:
                detail += " — " + evidence_label
            if rationale and rationale.casefold() not in detail.casefold():
                detail += ". " + rationale
            target = supporting if indicator.get("polarity") == "support" else qualifying if indicator.get("polarity") == "tension" else None
            if target is not None and detail not in target:
                target.append(detail[:320].rstrip())

    if not selected:
        return {
            "preferred": preferred_display,
            "assessment_available": False,
            "scope_note": scope_note + " The supplied chart data does not include a matching assessment.",
            "summary": "A chart comparison for this route is unavailable.",
            "supporting": [],
            "qualifying": [],
            "assessment_archetype_ids": [],
            "mapped_category": mapped_category,
        }
    if not supporting:
        supporting = ["No supporting factor met the traditional comparison criteria for this direction."]
    if not qualifying:
        qualifying = ["No qualifying factor met the traditional comparison criteria for this direction."]
    return {
        "preferred": preferred_display,
        "assessment_available": True,
        "scope_note": scope_note,
        "summary": " ".join(summaries),
        "supporting": supporting[:2],
        "qualifying": qualifying[:2],
        "assessment_archetype_ids": list(dict.fromkeys(
            str(item.get("archetype_id")) for item in selected if item.get("archetype_id")
        )),
        "mapped_category": mapped_category,
    }


def _vedic_house_data_available(report: Dict[str, Any]) -> bool:
    executive = report.get("executive_reading") or {}
    method = (
        executive.get("chart_method")
        or report.get("chart_method")
        or (report.get("career_aptitude") or {}).get("chart_method")
        or {}
    )
    return bool(method.get("house_data_available"))


def _vedic_work_environment_groups(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Organize existing Vedic work-topic interpretations by practical area."""
    groups = (report.get("career_inferences") or {}).get("groups") or {}
    topic_cards = {
        str(card.get("id") or ""): card
        for card in groups.get("topics") or []
        if isinstance(card, dict)
    }
    executive = report.get("executive_reading") or {}
    house_records = executive.get("career_house_context") or (
        report.get("career_signature_assessment") or {}
    ).get("career_house_context") or []
    houses = {
        int(item["house"]): item
        for item in house_records
        if isinstance(item, dict) and str(item.get("house", "")).isdigit()
    }
    house_data_available = _vedic_house_data_available(report)
    coaching = report.get("coaching_checks") or {}

    def house_lines(numbers: List[int]) -> List[str]:
        if not house_data_available:
            return []
        house_topics = {
            2: "income and resources", 3: "communication and initiative",
            6: "daily work and service", 7: "clients and agreements",
            8: "shared resources and change", 9: "learning and wider opportunities",
            10: "career and public role", 11: "networks and gains",
            12: "foreign links, costs and behind-the-scenes work",
        }
        lines = []
        for number in numbers:
            item = houses.get(number) or {}
            line = f"House {number} ({house_topics.get(number, 'work theme')})"
            details = []
            if item.get("sign"):
                details.append(str(item["sign"]))
            ruler = item.get("ruler") or {}
            if isinstance(ruler, dict) and ruler.get("name"):
                placement = str(ruler["name"])
                if ruler.get("sign"):
                    placement += " in " + str(ruler["sign"])
                if isinstance(ruler.get("house"), int):
                    placement += ", house " + str(ruler["house"])
                details.append("ruled by " + placement)
            if details:
                line += ": " + "; ".join(details)
            else:
                line += ": calculated sign and ruler details unavailable"
            lines.append(line)
        return lines

    definitions = [
        {
            "id": "work_conditions",
            "title": "Work conditions and daily responsibilities",
            "house_numbers": [6, 10, 3],
            "topic_ids": ["topic:employment", "topic:direction"],
            "practical_check": (
                "Compare everyday duties, workload, team support and decision authority with the actual role."
            ),
        },
        {
            "id": "compensation",
            "title": "Compensation and professional value",
            "house_numbers": [2, 10, 11],
            "topic_ids": ["topic:earnings"],
            "practical_check": coaching.get("earnings"),
        },
        {
            "id": "networks",
            "title": "Professional networks, colleagues and clients",
            "house_numbers": [6, 7, 10, 11],
            "topic_ids": ["topic:relationships"],
            "practical_check": coaching.get("networks"),
        },
        {
            "id": "mobility",
            "title": "International opportunities and mobility",
            "house_numbers": [3, 6, 8, 9, 10, 12],
            "topic_ids": ["topic:change"],
            "practical_check": coaching.get("mobility"),
        },
    ]
    result = []
    for definition in definitions:
        result.append({
            **definition,
            "house_context": house_lines(definition["house_numbers"]),
            "cards": [
                topic_cards[identity]
                for identity in definition["topic_ids"]
                if identity in topic_cards
            ],
        })
    return result


def _aspect_meaning(aspect: Dict[str, Any]) -> str:
    left_name = _point_display_name(aspect.get("p1"))
    right_name = _point_display_name(aspect.get("p2"))
    left = _point_theme(aspect.get("p1"))
    right = _point_theme(aspect.get("p2"))
    kind = str(aspect.get("type") or "").casefold()
    if kind == "conjunction":
        return f"Combines {left_name}'s {left} with {right_name}'s {right}."
    if kind == "opposition":
        return f"Puts {left_name}'s {left} in tension with {right_name}'s {right}; balance is the central task."
    if kind == "square":
        return f"Creates friction between {left_name}'s {left} and {right_name}'s {right}; progress takes adjustment."
    if kind == "trine":
        return f"Lets {left_name}'s {left} support {right_name}'s {right} more easily."
    if kind == "sextile":
        return f"Opens a cooperative link between {left_name}'s {left} and {right_name}'s {right}; effort activates it."
    if kind in {"quincunx", "inconjunct"}:
        return f"Links {left_name}'s {left} with {right_name}'s {right} in a way that requires adjustment."
    return f"Links {left_name}'s {left} with {right_name}'s {right} in the birth chart."


def _aspect_orb_limit(aspect: Dict[str, Any]) -> float:
    try:
        value = float(aspect.get("orb_limit_degrees"))
        if isfinite(value) and value >= 0:
            return value
    except (TypeError, ValueError, OverflowError):
        pass
    default = float(DEFAULT_ORB["default"])
    return max(
        float(DEFAULT_ORB.get(str(aspect.get("p1") or ""), default)),
        float(DEFAULT_ORB.get(str(aspect.get("p2") or ""), default)),
    )


def _orb_policy_summary() -> str:
    default = float(DEFAULT_ORB["default"])
    grouped: Dict[float, List[str]] = {}
    for endpoint, raw_limit in DEFAULT_ORB.items():
        if endpoint == "default":
            continue
        limit = float(raw_limit)
        if limit != default:
            grouped.setdefault(limit, []).append(str(endpoint))
    specific = [
        ", ".join(sorted(names)) + f": {limit:.2f} degrees"
        for limit, names in sorted(grouped.items())
    ]
    specific.append(f"all other endpoints: {default:.2f} degrees")
    return "Configured endpoint limits: " + "; ".join(specific) + "."


def _aspect_type_list() -> str:
    return ", ".join(name.title() for name in MAJOR)


def _aspect_career_relevance(aspect: Dict[str, Any], chart: Dict[str, Any], profile: Dict[str, Any]) -> str:
    """Assign a transparent editorial relevance label from chart links, not orb rank."""
    from .career_signatures import CAREER_HOUSE_FRAMEWORK

    names = {str(aspect.get("p1") or ""), str(aspect.get("p2") or "")}
    aspect_type = str(aspect.get("type") or "").casefold()
    major_types = {"conjunction", "opposition", "square", "trine", "sextile"}
    if names & {"Ascendant", "Midheaven"}:
        return "High" if aspect_type in major_types else "Moderate"

    if not profile.get("house_data_available"):
        return "Supplementary"

    def ruler_name(section: Any) -> str:
        if not isinstance(section, dict):
            return ""
        direct_name = section.get("name")
        nested_name = (section.get("ruler") or {}).get("name") if isinstance(section.get("ruler"), dict) else None
        return str(direct_name or nested_name or "")

    direct_anchors = {
        ruler_name(profile.get("chart_ruler")),
        ruler_name(profile.get("tenth_house")),
        ruler_name(profile.get("midheaven_ruler")),
    } - {""}
    house_data = profile.get("career_houses") or {}
    priority_houses = {
        int(number)
        for number, definition in CAREER_HOUSE_FRAMEWORK["houses"].items()
        if definition.get("priority") in {"critical", "high"}
    }
    direct_houses = {10}
    body_houses: Dict[str, set[int]] = {}
    for body in chart.get("bodies") or []:
        name = str(body.get("name") or "")
        try:
            house = int(body.get("house"))
        except (TypeError, ValueError, OverflowError):
            continue
        if name and 1 <= house <= 12:
            body_houses.setdefault(name, set()).add(house)

    ruler_houses: Dict[str, set[int]] = {}
    for raw_house, section in house_data.items():
        try:
            house = int(raw_house)
        except (TypeError, ValueError, OverflowError):
            continue
        ruler = (section or {}).get("ruler") if isinstance(section, dict) else None
        name = str((ruler or {}).get("name") or "") if isinstance(ruler, dict) else ""
        if name:
            ruler_houses.setdefault(name, set()).add(house)

    if names & direct_anchors or any(body_houses.get(name, set()) & direct_houses for name in names):
        return "High" if aspect_type in major_types else "Moderate"

    career_house_link = any(
        (body_houses.get(name, set()) | ruler_houses.get(name, set())) & priority_houses
        for name in names
    )
    return "Moderate" if career_house_link and aspect_type in major_types else "Supplementary"


def _western_section_06_category(chapter_id: str, entry: Dict[str, Any]) -> str:
    """Place existing 06/06B/06C paragraphs under the four requested themes."""
    factor_ids = {str(identity).casefold() for identity in entry.get("factor_ids") or []}
    text = str(entry.get("text") or "").casefold()
    house_numbers = set()
    for identity in factor_ids:
        parts = identity.split(":")
        if len(parts) > 1 and parts[0] == "house":
            try:
                house_numbers.add(int(parts[1]))
            except (TypeError, ValueError, OverflowError):
                continue

    scores = {"work_conditions": 0, "income": 0, "networks": 0, "mobility": 0}
    for house_number, category in {
        2: "income", 8: "income", 6: "work_conditions", 12: "work_conditions",
        7: "networks", 11: "networks", 9: "mobility", 10: "work_conditions",
    }.items():
        if house_number in house_numbers:
            scores[category] += 3

    terms = {
        "work_conditions": ("daily work", "working day", "routine", "service", "work behind the scenes", "work condition", "workload", "duty", "pressure"),
        "income": ("income", "resource", "compensation", "pay", "earnings", "financial", "livelihood", "shared money"),
        "networks": ("client", "colleague", "professional relationship", "network", "contact", "partner", "team", "audience"),
        "mobility": ("learning", "advanced learning", "wider reach", "overseas", "travel", "change", "specialist knowledge", "career move"),
    }
    for category, phrases in terms.items():
        scores[category] += sum(text.count(phrase) for phrase in phrases)

    # When a paragraph describes a planet or relationship without naming one
    # of the requested house themes, retain the original chapter's intent.
    chapter_default = {
        "livelihood": "work_conditions",
        "relationships": "networks",
        "knowledge": "mobility",
    }.get(chapter_id, "work_conditions")
    if not any(scores.values()):
        return chapter_default
    top_score = max(scores.values())
    if scores[chapter_default] == top_score:
        return chapter_default
    return next(category for category in ("work_conditions", "income", "networks", "mobility") if scores[category] == top_score)


def _western_section_06_copy(entry: Dict[str, Any], story_factors: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Add presentation labels and a readable lead without changing source text."""
    text = str(entry.get("text") or "").strip()
    match = re.match(r"^(.+?[.!?])\s+([A-Z].*)$", text, flags=re.DOTALL)
    lead, detail = (match.group(1), match.group(2)) if match else (text, "")
    raw_detail_sentences = [
        sentence.strip() for sentence in re.findall(r"[^.!?]+[.!?]+|[^.!?]+$", detail)
        if sentence.strip()
    ]
    repeated_copy = {
        "Its ruler still gives us a way to read it.",
        "Keep the needs of this area in view when judging a role or a working arrangement.",
        "Give each a clear place in the decision.",
        "The two sides can pull in different directions.",
        "Both need a place in the decision.",
        "This is a link that can be developed through practice or cooperation.",
        "This is a more cooperative link in astrology.",
        "It still needs a real task in which to be used.",
    }
    detail_sentences = []
    for sentence in raw_detail_sentences:
        if sentence == "There is no planet listed in this house.":
            detail_sentences.append("No planet occupies this house.")
        elif sentence == "They share an area of life.":
            detail_sentences.append("They share a house setting; that does not make them conjunct.")
        elif sentence == "The aspect table shows which ones also have a close link.":
            detail_sentences.append("Measured aspects show which planets connect closely.")
        elif sentence.startswith("In this chart, that links "):
            detail_sentences.append("This connects " + sentence[len("In this chart, that links "):])
        elif sentence not in repeated_copy:
            detail_sentences.append(sentence)
    kinds = {
        str(story_factors.get(str(identity), {}).get("kind") or "")
        for identity in entry.get("factor_ids") or []
    }
    if "angle_aspect" in kinds:
        label = "MIDHEAVEN CONTACT"
    elif "aspect" in kinds:
        label = "NATAL ASPECT"
    elif "house" in kinds:
        label = "HOUSE AND RULER"
    elif "body" in kinds:
        label = "PLANET PLACEMENT"
    else:
        label = "CHART LINK"
    return {
        **entry,
        "display_label": label,
        "display_lead": lead,
        "display_details": detail_sentences,
    }


def _western_section_06_relationship_note(
    entries: List[Dict[str, Any]], story_factors: Dict[str, Dict[str, Any]]
) -> str:
    aspect_types = set()
    for entry in entries:
        for identity in entry.get("factor_ids") or []:
            factor = story_factors.get(str(identity), {})
            parts = str(identity).split(":")
            if factor.get("kind") in {"aspect", "angle_aspect"} and len(parts) >= 4:
                aspect_types.add(parts[3].casefold())
    present = []
    if aspect_types & {"trine", "sextile"}:
        present.append("trines and sextiles can support cooperation when put to a real task")
    present.extend(
        description for aspect, description in (
            ("opposition", "oppositions ask for balance"),
            ("square", "squares call for a workable response to friction"),
            ("conjunction", "conjunctions combine themes"),
            ("quincunx", "quincunxes call for adjustment"),
        )
        if aspect in aspect_types
    )
    if not present:
        return ""
    return "; ".join(present).capitalize() + ". These describe chart dynamics, not guaranteed results."


def _western_section_06_axis_context(forecast: Dict[str, Any] | None) -> str:
    """Explain how the 10th-house career axis meets the 6th-house workday."""
    if not isinstance(forecast, dict):
        return ""
    profile = forecast.get("career_profile") or {}
    chart = forecast.get("career_chart") or {}
    if not profile.get("house_data_available"):
        return "Reliable house data is unavailable, so the daily-work and career-house links cannot be compared here."

    bodies = {
        str(item.get("name")): item for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name") and item.get("calculation_status") != "unavailable"
    }

    def placed(name: str) -> str:
        body = bodies.get(name) or {}
        if not body:
            return name + " (placement unavailable)"
        value = name
        if body.get("sign"):
            value += " in " + str(body["sign"])
        if body.get("house") is not None:
            value += ", house " + str(body["house"])
        return value

    tenth = profile.get("tenth_house") or {}
    mc_ruler = profile.get("midheaven_ruler") or {}
    tenth_ruler = tenth.get("ruler") or {} if isinstance(tenth, dict) else {}
    daily_house = profile.get("career_houses", {}).get("6") or profile.get("sixth_house") or {}
    daily_ruler = daily_house.get("ruler") or {} if isinstance(daily_house, dict) else {}
    mc_name = str(mc_ruler.get("name") or "") if isinstance(mc_ruler, dict) else str(mc_ruler or "")
    tenth_name = str(tenth_ruler.get("name") or "") if isinstance(tenth_ruler, dict) else str(tenth_ruler or "")
    daily_name = str(daily_ruler.get("name") or "") if isinstance(daily_ruler, dict) else str(daily_ruler or "")

    parts = []
    if profile.get("midheaven_sign"):
        parts.append(
            "The Midheaven, the public-role angle, is in " + str(profile["midheaven_sign"])
            + (", ruled by " + placed(mc_name) if mc_name else ". Its ruler is unavailable")
        )
    if isinstance(tenth, dict) and tenth.get("sign"):
        parts.append(
            "The separate 10th-house career cusp starts in " + str(tenth["sign"])
            + (", ruled by " + placed(tenth_name) if tenth_name else ". Its ruler is unavailable")
        )
    if mc_name and tenth_name and mc_name != tenth_name:
        parts.append("These are distinct chart links and should not be read as the same point")
    if daily_name:
        parts.append(
            "Daily work (the 6th house) is ruled by " + placed(daily_name)
            + "; this connects public responsibilities with the conditions of the working day"
        )
    if not parts:
        return ""
    return ". ".join(parts) + ". Use the link to compare a role's daily duties, authority and available support."


def _vedic_planet_condition_rows(
    report: Dict[str, Any], groups: Dict[str, Any]
) -> List[Dict[str, str]]:
    """Prepare calculated Vedic condition context for the new Section 05B."""
    context = report.get("astrological_condition_context") or {}
    records = context.get("planet_conditions") or context.get("planet_condition_table") or []
    by_name = {
        str(item.get("planet") or "").casefold(): item
        for item in records if isinstance(item, dict) and item.get("planet")
    }
    theme_cards = list(groups.get("planets") or []) + [
        card for card in groups.get("nodes") or []
        if str(card.get("id") or "").startswith("planet:")
    ]
    themes = {
        str((card.get("subjects") or [""])[0]).casefold(): card
        for card in theme_cards
        if isinstance(card, dict) and card.get("subjects")
    }
    sign_effects = {
        "own_sign": "supports this planet's expression in this traditional framework",
        "moolatrikona": "supports this planet's expression in this traditional framework",
        "exaltation_sign": "supports this planet's expression in this traditional framework",
        "great_friend_sign": "is a favorable sign relationship for this planet's expression",
        "friend_sign": "is a favorable sign relationship for this planet's expression",
        "neutral_sign": "adds no separate sign-based reinforcement or qualification",
        "enemy_sign": "qualifies how this planet's theme is expressed",
        "great_enemy_sign": "qualifies how this planet's theme is expressed",
        "debilitation_sign": "qualifies the expression of this planet's theme",
    }
    baladi_effects = {
        "bala": "developing-expression band",
        "kumara": "developing-expression band",
        "yuva": "active-expression band",
        "vriddha": "reduced-expression qualification",
        "mrita": "reduced-expression qualification",
    }
    rows: List[Dict[str, str]] = []
    for name in ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"):
        item = by_name.get(name.casefold())
        if not item or item.get("position_status") == "unavailable":
            continue
        position = item.get("calculated_position") or {}
        sign_condition = item.get("sign_condition") or {}
        raw_status = str(sign_condition.get("sign_status") or "").casefold()
        label = str(item.get("sign_condition_label") or raw_status.replace("_", " ") or "not calculated")
        condition_parts = []
        effect = sign_effects.get(raw_status)
        if raw_status and raw_status not in {"not_configured", "unavailable"}:
            condition_parts.append("Sign condition: " + label + ("; " + effect if effect else ""))
        elif name not in {"Rahu", "Ketu"}:
            condition_parts.append("Sign condition not calculated")

        baladi = ((item.get("avasthas") or {}).get("baladi") or {})
        baladi_state = str(baladi.get("state") or "").casefold()
        if baladi_state in baladi_effects:
            condition_parts.append(
                "Baladi: " + baladi_state.title() + ", " + baladi_effects[baladi_state]
                + " under this convention"
            )

        retrograde = item.get("retrograde", position.get("retrograde"))
        if name not in {"Rahu", "Ketu"} and retrograde is not None:
            condition_parts.append(
                "Retrograde, a review or revision emphasis rather than a delay prediction"
                if retrograde else "Direct motion"
            )

        combustion = item.get("combustion") or {}
        combustion_status = str(combustion.get("classification") or "").casefold()
        combustion_label = str(item.get("combustion_label") or "").casefold()
        if combustion_status == "combust" or combustion_label == "combust":
            condition_parts.append("Combust, qualifying independent expression alongside solar themes")
        elif combustion_status == "not_combust" or combustion_label == "not combust":
            condition_parts.append("Not combust under the selected rule")

        dispositor = item.get("dispositor_condition") or {}
        if dispositor.get("status") == "calculated" and dispositor.get("planet"):
            placement = str(dispositor.get("planet"))
            if dispositor.get("sign"):
                placement += " in " + str(dispositor["sign"])
            if dispositor.get("house") is not None:
                placement += ", house " + str(dispositor["house"])
        else:
            placement = "Not calculated"
        condition_parts.append("Dispositor: " + placement)

        theme_card = themes.get(name.casefold()) or {}
        title = str(theme_card.get("title") or name + " work theme")
        title = re.sub(r"^" + re.escape(name) + r"\s*[-:]\s*", "", title, flags=re.IGNORECASE)
        rows.append({
            "planet": name,
            "theme": title,
            "conditions": ". ".join(condition_parts) + ".",
        })
    return rows


def _vedic_time_reliability_note(report: Dict[str, Any]) -> str:
    birth = report.get("birth_details") or {}
    sensitivity = report.get("birth_time_sensitivity") or (
        (report.get("divisional_charts") or {}).get("birth_time_sensitivity") or {}
    )
    if birth.get("time_known") is False:
        return (
            "Birth time is unknown. D9/D10 Ascendant- and house-dependent conclusions cannot be treated as reliable; "
            "use only chart details that do not depend on the birth time."
        )
    if sensitivity.get("status") == "evaluated":
        if sensitivity.get("result") == "birth_time_sensitive":
            return (
                "Birth-time sensitivity was evaluated across the supplied uncertainty interval and at least one "
                "Ascendant sign or house assignment changed. Affected D9/D10 house-based conclusions are withheld."
            )
        return (
            "The sampled D1, D9 and D10 Ascendant signs and house placements were stable within the supplied "
            "birth-time uncertainty. This is a finite sensitivity check, not proof that every possible time was tested."
        )
    precision = str(birth.get("birth_time_precision") or "unknown").casefold()
    if precision == "approximate":
        return (
            "The supplied time is marked approximate, and birth-time sensitivity was not evaluated over an "
            "uncertainty interval. Treat D9/D10 Ascendant- and house-based cross-checks as conditional."
        )
    return (
        "A clock time was supplied, but its accuracy and uncertainty interval were not established. "
        "Birth-time sensitivity was not evaluated, so D9/D10 Ascendant- and house-based cross-checks are conditional."
    )


def _vedic_planetary_analysis_section(report: Dict[str, Any], groups: Dict[str, Any]) -> Dict[str, Any]:
    combinations = list(groups.get("combinations") or [])
    conditions = list(groups.get("conditions") or [])
    # Keep the integrated Rahu-Ketu axis reading in 05F. Individual Rahu and
    # Ketu work-style cards are already represented in Section 04, 05B, and
    # 05C; repeating them here would make the combined evidence feel duplicative.
    nodes = [
        card for card in (groups.get("nodes") or [])
        if str(card.get("id") or "") == "nodes:axis"
    ]
    divisional_cards = list(groups.get("divisional") or [])
    nakshatra_cards = list(groups.get("nakshatras") or [])
    yoga_cards = list(groups.get("yogas") or [])
    supplementary = list(groups.get("supplementary") or [])
    synthesis = list(groups.get("synthesis") or [])
    divisional_factors = [
        item for item in ((report.get("divisional_career_context") or {}).get("factors") or [])
        if isinstance(item, dict) and item.get("status") not in {"unavailable", "division_boundary_sensitive"}
        and not item.get("division_boundary_sensitive")
    ]
    supportive_vargas = [item for item in divisional_factors if item.get("group") == "support"]
    qualifying_vargas = [item for item in divisional_factors if item.get("group") == "tension"]
    yoga_assessment = report.get("career_yoga_assessment") or {}
    yoga_records = list(yoga_assessment.get("records") or [])
    cancellation_records = [item for item in yoga_records if item.get("category") == "condition_and_modification"]
    formation_records = [item for item in yoga_records if item.get("category") != "condition_and_modification"]
    formed_yogas = [
        card for card in yoga_cards
        if card.get("status") != "partial" and not str(card.get("id") or "").endswith(":neecha_bhanga")
    ]
    partial_yogas = [card for card in yoga_cards if card.get("status") == "partial"]
    pair_tensions = [
        card for card in combinations
        if re.search(r"\b(square|opposition)\b|tension to negotiate", str(card.get("basis") or "") + " " + str(card.get("interpretation") or ""), re.IGNORECASE)
    ]
    direct_qualifiers = [
        card for card in conditions
        if str(card.get("id") or "").startswith(("retrograde:", "combustion:"))
    ]
    condition_records = (report.get("astrological_condition_context") or {}).get("planet_conditions") or []
    supportive_signs = [
        str(item.get("planet")) for item in condition_records
        if str(((item.get("sign_condition") or {}).get("sign_status") or "")).casefold()
        in {"own_sign", "moolatrikona", "exaltation_sign", "great_friend_sign", "friend_sign"}
    ]
    qualifying_signs = [
        str(item.get("planet")) for item in condition_records
        if str(((item.get("sign_condition") or {}).get("sign_status") or "")).casefold()
        in {"enemy_sign", "great_enemy_sign", "debilitation_sign"}
    ]
    reduced_baladi = [
        str(item.get("planet")) for item in condition_records
        if str((((item.get("avasthas") or {}).get("baladi") or {}).get("state") or "")).casefold()
        in {"vriddha", "mrita"}
    ]
    convergence = []
    if supportive_vargas:
        convergence.append(
            "D9/D10 add support through " + "; ".join(str(item.get("title") or "a selected cross-check") for item in supportive_vargas[:3])
            + ". These checks add context to D1; they do not replace it."
        )
    else:
        convergence.append("No supporting D9/D10 career rule was selected; D1 remains the primary career reading.")
    if supportive_signs:
        convergence.append(
            "Favorable calculated sign conditions support the expression of "
            + ", ".join(supportive_signs[:4]) + " themes under the selected Jyotisha convention."
        )
    if combinations:
        convergence.append(
            f"The selected D1 relationship rules describe {len(combinations)} planetary links; "
            + (f"{len(pair_tensions)} are explicitly framed as tensions to negotiate." if pair_tensions else
               "none is explicitly framed as a tension under these displayed rules.")
        )
    if nakshatra_cards:
        nakshatra_planets = list(dict.fromkeys(
            str((card.get("subjects") or [""])[0]) for card in nakshatra_cards if card.get("subjects")
        ))
        if nakshatra_planets:
            convergence.append(
                "Nakshatra-lord links refine D1 themes for " + ", ".join(nakshatra_planets[:4])
                + "; they add context rather than replace the D1 career reading."
            )
    if formed_yogas:
        convergence.append(
            "Complete formations under the selected D1 rules include "
            + "; ".join(str(card.get("title") or "a selected combination") for card in formed_yogas[:4])
            + ". A formed combination describes a traditional chart pattern, not a guaranteed result."
        )
    else:
        convergence.append("No selected career yoga met all of its configured D1 formation conditions.")
    node_axis = next((card for card in nodes if str(card.get("id") or "") == "nodes:axis"), None)
    if node_axis:
        node_parts = [
            str(node_axis.get(key) or "").strip()
            for key in ("interpretation", "career_implication", "watchpoint")
            if str(node_axis.get(key) or "").strip()
        ]
        if node_parts:
            convergence.append("Rahu-Ketu axis: " + " ".join(node_parts))

    qualifications = []
    if qualifying_vargas:
        qualifications.append(
            "D9/D10 also qualify the picture through "
            + "; ".join(str(item.get("title") or "a cross-check") for item in qualifying_vargas[:3]) + "."
        )
    elif divisional_factors:
        convergence.append("No selected D9/D10 factor was classified as a tension under these rules.")
    if pair_tensions:
        qualifications.append(
            "Selected planetary relationships requiring negotiation include "
            + "; ".join(str(card.get("title") or "a relationship") for card in pair_tensions[:3]) + "."
        )
    if qualifying_signs:
        qualifications.append(
            "Sign conditions that qualify specific planetary themes include "
            + ", ".join(qualifying_signs[:4]) + "."
        )
    if reduced_baladi:
        qualifications.append(
            "Baladi reduced-expression conditions qualify the themes associated with "
            + ", ".join(reduced_baladi[:4]) + " under this degree-based convention."
        )
    if direct_qualifiers:
        qualifications.append(
            "Motion or solar-proximity conditions to weigh include "
            + "; ".join(str(card.get("title") or "a planetary condition") for card in direct_qualifiers[:3]) + "."
        )
    if partial_yogas:
        qualifications.append(
            "Partial formations remain incomplete under their selected rules: "
            + "; ".join(str(card.get("title") or "a partial combination") for card in partial_yogas[:3]) + "."
        )
    if not qualifications:
        qualifications.append(
            "No selected factor in these checks was classified as a conflict. This does not mean every practical career condition will be easy."
        )
    formed_count = sum(item.get("status") == "formed" for item in formation_records)
    partial_count = sum(item.get("status") == "partial" for item in formation_records)
    not_formed_count = sum(item.get("status") == "not_formed" for item in formation_records)
    yoga_status_note = (
        f"The selected D1 formation rules found {formed_count} complete formation(s) and {partial_count} partial formation(s)"
        + (f", with {not_formed_count} checked combinations not formed" if formation_records else "")
        + ". A combination not formed under these rules is not a negative career prediction."
    )
    cancellation_note = (
        "The selected cancellation-condition check is shown separately; it does not automatically establish a complete Neecha-bhanga Raja Yoga."
        if cancellation_records else
        "Cancellation conditions are described only where the selected rules explicitly calculate them."
    )
    return {
        "id": "05", "title": "Planetary Relationships and Vedic-Specific Analysis",
        "deck": "Six focused readings bring together the selected Vedic relationships, planetary conditions, divisional checks and career combinations. D1 remains the primary chart.",
        "group": "vedic_analysis",
        "subsections": [
            {"id": "05A", "title": "Vedic Planetary Aspects, Conjunctions and Relationships",
             "intro": "These cards use the selected Vedic aspect rules and same-sign associations. A shared sign establishes an association; exact degree separation is shown separately and is not a close-conjunction verdict unless a degree rule is explicitly stated.",
             "cards": combinations},
            {"id": "05B", "title": "Planetary Dignities, Conditions and Dependencies",
             "intro": "Each condition modifies the D1 work theme named alongside it; none is a whole-chart strength score. A dispositor is the ruler of the planet's sign and shows where that theme connects. Baladi is a separate degree-based condition convention. The table includes only calculated conditions.",
             "condition_rows": _vedic_planet_condition_rows(report, groups)},
            {"id": "05C", "title": "Nakshatras, Padas and Their Lords",
             "intro": "A nakshatra lord adds a secondary link to a planet's D1 work theme. Nakshatra and pada refine an interpretation; they do not independently name an occupation or event.",
             "cards": list(groups.get("nakshatras") or [])},
            {"id": "05D", "title": "Navamsa (D9) and Dashamsa (D10) Career Cross-Checks",
             "intro": "D9 and D10 test whether selected career themes from D1 receive added support, qualification or descriptive context. They do not replace the D1 reading.",
             "warning": _vedic_time_reliability_note(report), "cards": divisional_cards},
            {"id": "05E", "title": "Career Yogas, Raja Yogas and Cancellation Conditions",
             "intro": yoga_status_note + " " + cancellation_note + " D9/D10 do not confirm, strengthen or cancel a D1 yoga.",
             "cards": yoga_cards},
            {"id": "05F", "title": "Combined Vedic Career Evidence",
             "intro": "Read the factors together before drawing a career conclusion. The summary below distinguishes D1 anchors, cross-chart reinforcement and conditions that qualify the picture.",
             "anchor_cards": synthesis,
             "convergence": convergence, "qualifications": qualifications},
        ],
        "supplementary_cards": supplementary,
    }


def career_inference_sections(
    report: Dict[str, Any], forecast: Dict[str, Any] | None = None
) -> List[Dict[str, Any]]:
    report_system = str(
        (report.get("header") or {}).get("system")
        or (forecast.get("header") or {}).get("system")
        or ""
    ).casefold()
    if report.get("career_story") and report_system == "western":
        is_western = str(
            (report.get("header") or {}).get("system")
            or (forecast.get("header") or {}).get("system")
            or ""
        ).casefold() == "western"

        section_ids = {"livelihood", "relationships", "knowledge"}
        house_data_available = bool((forecast or {}).get("career_profile", {}).get("house_data_available"))
        section_06_deck = (
            "Work conditions, income and shared resources, professional relationships, and mobility are read through "
            "the 2nd, 6th, 7th, 8th, 9th, 10th, 11th and 12th houses, their rulers, and measured natal links."
            if house_data_available else
            "Work conditions, income, professional relationships, learning and change are read through the available "
            "planetary links. House-based conclusions are withheld because reliable house data is unavailable."
        )
        group_specs = [
            ("work_conditions", "WORK CONDITIONS"),
            ("income", "INCOME AND SHARED RESOURCES"),
            ("networks", "CLIENTS, COLLEAGUES AND NETWORKS"),
            ("mobility", "LEARNING, CHANGE AND MOBILITY"),
        ]
        grouped = {key: [] for key, _title in group_specs}
        story_factors = {
            str(item.get("id") or ""): item
            for item in (report["career_story"].get("coverage") or {}).get("factors") or []
            if isinstance(item, dict) and item.get("id")
        }
        sections = []
        combined = None
        for chapter in report["career_story"]["chapters"]:
            chapter_id = str(chapter.get("id") or "")
            if chapter_id not in section_ids:
                sections.append({"id": chapter["number"], "title": chapter["title"], "deck": chapter["deck"],
                                 "group": chapter_id, "paragraphs": chapter["paragraphs"], "cards": []})
                continue
            if combined is None:
                combined = {
                    "id": "06",
                    "title": "Work Environment, Earnings, Relationships and Mobility",
                    "deck": section_06_deck,
                    "group": "work_environment",
                    "paragraphs": [],
                    "cards": [],
                    "topic_groups": [],
                    "axis_context": _western_section_06_axis_context(forecast),
                }
                sections.append(combined)
            for entry in chapter.get("paragraphs") or []:
                category = _western_section_06_category(chapter_id, entry)
                grouped[category].append(_western_section_06_copy(entry, story_factors))
        if combined is not None:
            display_number = 1
            combined["topic_groups"] = [
                {"id": key, "title": title, "paragraphs": grouped[key]}
                for key, title in group_specs if grouped[key]
            ]
            for topic in combined["topic_groups"]:
                for entry in topic["paragraphs"]:
                    entry["display_number"] = display_number
                    display_number += 1
            combined["paragraphs"] = [
                entry for topic in combined["topic_groups"] for entry in topic["paragraphs"]
            ]
            combined["relationship_note"] = _western_section_06_relationship_note(
                combined["paragraphs"], story_factors
            )
        # Keep the requested Western chapter sequence. The source story keeps
        # its stable internal chapter IDs for validation and LLM reuse.
        display_order = {
            "identity": 0,
            "authority": 1,
            "thinking": 2,
            "pathways": 3,
            "work_environment": 4,
        }
        sections.sort(key=lambda item: display_order.get(str(item.get("group") or ""), 90))
        return sections
    groups = (report.get("career_inferences") or {}).get("groups") or {}
    is_western = report_system == "western"
    if not is_western:
        vedic_house_data_available = _vedic_house_data_available(report)
        return [
            {
                "id": "04", "title": "Professional Identity, Strengths and Working Style",
                "deck": "How planetary placements relate to decision-making, communication, authority, leadership, collaboration and execution.",
                "cards": groups.get("planets") or [], "group": "planets",
            },
            _vedic_planetary_analysis_section(report, groups),
            {
                "id": "06", "title": "Career Paths, Leadership and Professional Growth",
                "deck": "Compare specialist, management, executive leadership and entrepreneurial paths. The chart evidence panel identifies factors for your stated direction when a preference is supplied; it does not rank real-world suitability.",
                "cards": groups.get("pathways") or [], "group": "pathways",
                "route_options": list(_VEDIC_CAREER_PATHS),
                "preferred_direction_evidence": _vedic_preferred_direction_evidence(report),
            },
            {
                "id": "07", "title": "Work Environment, Earnings, Relationships and Mobility",
                "deck": (
                    "Calculated house relationships organize work conditions, compensation, networks and colleagues, and international opportunities and mobility. Practical checks help compare real roles."
                    if vedic_house_data_available else
                    "Practical checks organize work conditions, compensation, networks and colleagues, and international opportunities and mobility. House-specific chart interpretation is omitted because reliable birth-time house data is unavailable."
                ),
                "cards": [], "group": "work_environment",
                "topic_groups": _vedic_work_environment_groups(report),
                "house_data_available": vedic_house_data_available,
            },
        ]
    section_05_title = "Career Paths, Leadership and Professional Growth"
    section_05_deck = (
        "Compare specialist, management, executive leadership and independent-business paths against the chart's public-role themes."
        if is_western else "Compare the chart themes with the duties and practical demands of a real role."
    )
    section_06_title = "Work Environment, Earnings, Relationships and Mobility"
    house_data_available = bool((forecast or {}).get("career_profile", {}).get("house_data_available"))
    section_06_deck = (
        (
            "Work conditions, income, professional relationships, and mobility through the 2nd, 6th, 7th, 8th, 9th, 10th, 11th and 12th houses, their rulers and natal links."
            if house_data_available else
            "Work conditions, income, professional relationships, learning and change through available planetary links. House-based conclusions are withheld because reliable house data is unavailable."
        ) if is_western else "How the planet themes connect with common work decisions."
    )
    definitions = [
        ("03", "Professional identity and work style", "What each planet's calculated position suggests about work.", "planets"),
        ("03B", "Combined planetary effects", "Read the linked planets together, including the parts that need care.", "combinations"),
        ("04", "Your career themes and timing", "Read new methods alongside the value of existing expertise.", "nodes"),
        ("04B", "Chiron and modern symbolism", "These modern interpretations are separate from the classical Vedic assessment.", "supplementary"),
        ("04C", "Retrogrades and planetary dependencies", "How motion, closeness to the Sun and sign rulers add detail to the reading.", "conditions"),
        ("04D", "Nakshatras and their lords", "A nakshatra is a division of the zodiac. Its ruling planet, called its lord, adds another link to the birth-chart reading.", "nakshatras"),
        ("04E", "D9 and D10 - what the cross-checks mean", "D9 checks the career ruler's sign condition. D10 adds a career perspective. These qualify the birth chart; unreliable placements are left out.", "divisional"),
        ("04F", "Yogas - the career implication", "A yoga is a named chart combination. Full and partial matches are shown separately.", "yogas"),
        ("05", section_05_title, section_05_deck, "pathways"),
        ("06", section_06_title, section_06_deck, "topics"),
    ]
    sections = []
    for identity, title, deck, key in definitions:
        cards = groups.get(key) or []
        if key == "pathways" and not (report.get("executive_reading") or {}).get("career_goal_supplied"):
            deck = "General advancement and livelihood themes from the calculated chart; no profession was supplied."
        if cards:
            sections.append({"id": identity, "title": title, "deck": deck, "cards": cards, "group": key})
    return sections


def western_planetary_analysis_context(
    forecast: Dict[str, Any], report: Dict[str, Any]
) -> Dict[str, Any]:
    """Prepare the existing Western Section 05 analysis for HTML rendering.

    The ReportLab and WeasyPrint renderers use the same calculated chart and
    career-story records. This keeps the HTML edition from silently dropping
    the analysis that is already included in the vector PDF.
    """
    header = report.get("header") or forecast.get("header") or {}
    if str(header.get("system") or "").casefold() != "western":
        return {}

    from .dignities import RULERS, dignity_for

    chart = forecast.get("career_chart") or {}
    profile = forecast.get("career_profile") or {}
    bundle = report.get("career_story") or {}
    chapters = {
        str(item.get("id") or ""): item
        for item in bundle.get("chapters") or []
        if isinstance(item, dict)
    }

    bodies = {
        str(item.get("name")): item
        for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
        and item.get("calculation_status") != "unavailable"
    }
    integration_entries = (chapters.get("integration") or {}).get("paragraphs") or []
    explanations = report.get("section_15_llm_explanations") or {}

    def chapter_entries(key: str) -> List[Dict[str, Any]]:
        return [
            entry for entry in (chapters.get(key) or {}).get("paragraphs") or []
            if isinstance(entry, dict) and entry.get("text")
        ]

    def integration_prefixes(*prefixes: str) -> List[Dict[str, Any]]:
        return [
            entry for entry in integration_entries
            if str(entry.get("id") or "").startswith(prefixes)
        ]

    def position(name: str, fallback: Dict[str, Any] | None = None) -> str:
        body = bodies.get(name) or fallback or {}
        parts = [name]
        if body.get("sign"):
            parts.extend(["in", str(body["sign"])])
        if body.get("house") is not None:
            parts.append("(house " + str(body["house"]) + ")")
        return " ".join(parts)

    # Combine planetary and angle contacts once. 02C remains untouched; this
    # is the expanded interpretive reference requested for Section 05A.
    contacts: List[Dict[str, Any]] = []
    seen_contacts = set()
    for item in [*(chart.get("aspects") or []), *(bundle.get("angle_aspects") or [])]:
        if not isinstance(item, dict):
            continue
        try:
            orb = float(item.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        first, second = str(item.get("p1") or ""), str(item.get("p2") or "")
        kind = str(item.get("type") or "").casefold()
        if not first or not second or not kind or not isfinite(orb) or orb < 0:
            continue
        key = (frozenset((first, second)), kind)
        if key in seen_contacts:
            continue
        seen_contacts.add(key)
        contacts.append({
            **item,
            "name": first + " " + kind.title() + " " + second,
            "orb_value": orb,
            "meaning": _aspect_meaning(item),
            "orb_limit": _aspect_orb_limit(item),
            "career_link": _aspect_career_relevance(item, chart, profile),
            "phase": (
                "Applying" if item.get("applying") is True else
                "Separating" if item.get("applying") is False else
                "Not classified"
            ),
        })

    phase_groups = []
    for label, state, description in (
        ("Applying", True, "At birth, relative motion was carrying the aspect toward exactness."),
        ("Separating", False, "At birth, relative motion was carrying the aspect away from exactness."),
        ("Not classified", None, "The calculation does not assign a phase. Angle contacts may be unclassified when angle speeds are unavailable."),
    ):
        phase_groups.append({
            "label": label,
            "contacts": [item["name"] for item in contacts if item.get("applying") is state],
            "description": description,
        })

    house_records = profile.get("career_houses") or {}
    ruler_rows = []
    if profile.get("house_data_available"):
        for number in range(1, 13):
            house = house_records.get(str(number)) or house_records.get(number) or {}
            ruler = house.get("ruler") or {}
            ruler_name = str(ruler.get("name") or "") if isinstance(ruler, dict) else str(ruler or "")
            ruler_body = bodies.get(ruler_name) or ruler
            disposer_name = RULERS.get(str(ruler_body.get("sign") or "")) if ruler_name else None
            ruler_rows.append({
                "house": number,
                "sign": house.get("sign") or "unavailable",
                "ruler": position(ruler_name, ruler) if ruler_name else "Unavailable",
                "dispositor": position(disposer_name) if disposer_name else "Unavailable",
            })

    classical = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
    dignity_rows = []
    for name in classical:
        body = bodies.get(name)
        if not body:
            continue
        sign = str(body.get("sign") or "")
        condition = dignity_for(name, sign) if sign else "unavailable"
        try:
            house_number = int(body.get("house"))
        except (TypeError, ValueError, OverflowError):
            house_number = None
        dignity_rows.append({
            "planet": name,
            "sign": sign or "Unavailable",
            "house": body.get("house"),
            "condition": {
                "domicile": "Domicile", "exaltation": "Exaltation",
                "detriment": "Detriment", "fall": "Fall",
                "neutral": "No listed major dignity",
            }.get(condition, "Unavailable"),
            "angularity": (
                "Not assessed" if not profile.get("house_data_available") or house_number is None else
                f"Angular (house {house_number})" if house_number in {1, 4, 7, 10} else
                f"Not angular (house {house_number})"
            ),
        })

    body_story = {}
    for chapter in chapters.values():
        for entry in chapter.get("paragraphs") or []:
            identity = str(entry.get("id") or "")
            if identity.startswith("story:body-"):
                body_story[identity.removeprefix("story:body-")] = str(entry.get("text") or "")

    retrogrades = []
    for name in classical:
        body = bodies.get(name)
        if body and body.get("retro") is True:
            key = "".join(char for char in name.casefold() if char.isalnum())
            retrogrades.append({"planet": name, "placement": position(name), "text": body_story.get(key, "")})
    modern = []
    for name in ("Uranus", "Neptune", "Pluto"):
        body = bodies.get(name)
        if not body:
            continue
        key = "".join(char for char in name.casefold() if char.isalnum())
        modern.append({
            "planet": name, "placement": position(name), "retrograde": body.get("retro") is True,
            "text": body_story.get(key, ""),
        })

    pattern_entries = integration_prefixes("story:rectangle-", "story:connected-rectangles-")
    contact_lookup = {
        (frozenset((str(item.get("p1") or ""), str(item.get("p2") or ""))), str(item.get("type") or "").casefold()): item
        for item in contacts
    }
    t_squares = []
    seen_t_squares = set()
    for opposition in contacts:
        if str(opposition.get("type") or "").casefold() != "opposition":
            continue
        first, second = str(opposition.get("p1") or ""), str(opposition.get("p2") or "")
        candidates = {
            endpoint for item in contacts if str(item.get("type") or "").casefold() == "square"
            for endpoint in (str(item.get("p1") or ""), str(item.get("p2") or ""))
            if endpoint not in {first, second}
        }
        for apex in candidates:
            links = [
                contact_lookup.get((frozenset((left, apex)), "square"))
                for left in (first, second)
            ]
            key = frozenset((first, second, apex))
            if all(links) and len(key) == 3 and key not in seen_t_squares:
                seen_t_squares.add(key)
                t_squares.append({
                    "text": (
                        f"{first} opposite {second}, with both square to {apex}, forms a T-square in the included contacts. "
                        f"The opposition brings {first}'s and {second}'s themes into tension; {apex} is the shared point where those demands need coordinating. "
                        f"The measured links are: {_aspect_meaning(opposition)} "
                        + " ".join(_aspect_meaning(link) for link in links if link)
                    )
                })

    stelliums = []
    traditional_bodies = [bodies[name] for name in classical if name in bodies]
    for dimension, getter in (
        ("sign", lambda item: item.get("sign")),
        ("house", lambda item: item.get("house") if profile.get("house_data_available") else None),
    ):
        grouped: Dict[str, List[str]] = {}
        for body in traditional_bodies:
            value = getter(body)
            if value is not None and str(value):
                grouped.setdefault(str(value), []).append(str(body.get("name")))
        for value, names in grouped.items():
            if len(names) >= 3:
                stelliums.append({
                    "label": f"{dimension.title()} {value}",
                    "planets": names,
                    "text": (
                        f"{dimension.title()} {value} groups {', '.join(names)}. This concentrates the themes of these placements in one area; "
                        "it is not proof of one occupation or a measure of ability."
                    ),
                })

    cycles = []
    dispositor_map = {
        name: RULERS.get(str(bodies[name].get("sign") or ""))
        for name in classical if name in bodies and RULERS.get(str(bodies[name].get("sign") or ""))
    }
    seen_cycles = set()
    for origin in dispositor_map:
        path, current = [], origin
        while current in dispositor_map and current not in path:
            path.append(current)
            current = dispositor_map[current]
        if current in path:
            cycle = path[path.index(current):]
            key = frozenset(cycle)
            if key not in seen_cycles:
                seen_cycles.add(key)
                cycles.append({"planets": cycle, "mutual": len(cycle) == 2, "text": " -> ".join([*cycle, cycle[0]])})

    aspect_groups = []
    for label, types, explanation in (
        ("Cooperative links", {"trine", "sextile"}, "Trines and sextiles are read as easier or cooperative connections; a sextile still needs deliberate use."),
        ("Combined functions", {"conjunction"}, "A conjunction brings two planetary themes together; it does not make them identical."),
        ("Links needing coordination", {"square", "opposition", "quincunx", "inconjunct"}, "Squares, oppositions and quincunxes describe themes that need balancing or adjustment; they are not automatic failures."),
    ):
        rank = {"High": 0, "Moderate": 1, "Supplementary": 2}
        selected = sorted(
            [item for item in contacts if str(item.get("type") or "").casefold() in types],
            key=lambda item: (rank.get(item.get("career_link"), 3), item.get("orb_value", float("inf"))),
        )
        aspect_groups.append({
            "label": label, "explanation": explanation,
            "examples": [item["name"] + ": " + item["meaning"] for item in selected[:2]],
        })

    return {
        "available": True,
        "title": "Planetary Relationships and System-Specific Analysis",
        "intro": "A detailed reference to natal aspects, house rulership, planetary condition and combined chart patterns. These are symbolic chart factors, not measures of ability or guaranteed outcomes.",
        "sections": {
            "05A": {"title": "Natal Aspects and Orbs", "intro": "This expanded reference keeps the original Planet Links table intact and adds contact meaning, configured orb limit and career relevance.", "contacts": contacts, "explanation": explanations.get("05A")},
            "05B": {"title": "Applying and Separating Aspects", "intro": "Applying and separating describe relative motion at birth. They do not date a future career event or rank a contact as beneficial or harmful.", "groups": phase_groups, "explanation": explanations.get("05B")},
            "05C": {"title": "House Rulers and Dispositors", "intro": "Each house depends on the planet ruling its sign. The ruler's placement shows where that theme is carried; its own sign ruler continues the chain.", "rulers": ruler_rows, "dependencies": integration_prefixes("story:cycle-", "story:dispositor-", "story:tradition", "story:unconfigured-"), "houses_available": bool(profile.get("house_data_available")), "explanation": explanations.get("05C")},
            "05D": {"title": "Planetary Dignity and Condition", "intro": "Traditional sign dignity and angularity are reported separately. Neither is an independent score of talent, employability or career success.", "planets": dignity_rows, "note": "Domicile, exaltation, detriment and fall are calculated by sign for the seven traditional planets. Angular houses are 1, 4, 7 and 10. Triplicity, bounds, faces and sect are not calculated and are not inferred.", "solar_method": next((item.get("text") for item in integration_entries if item.get("id") == "story:solar-method"), ""), "explanation": explanations.get("05D")},
            "05E": {"title": "Retrogrades and Modern Planets", "intro": "Retrograde notes describe measured motion at birth. Uranus, Neptune and Pluto are supplementary modern symbolism, not replacements for traditional house rulers.", "retrogrades": retrogrades, "modern": modern, "explanation": explanations.get("05E")},
            "05F": {"title": "North/South Nodes and Chiron", "intro": "The node axis is read as one developmental relationship. Chiron is a modern symbol and does not establish a personal history, diagnosis or required profession.", "nodes": chapter_entries("nodes"), "chiron": chapter_entries("chiron"), "explanation": explanations.get("05F")},
            "05G": {"title": "Combined Planetary Configurations", "intro": "Groups appear only when the calculated chart meets the stated rule. Each finding is explained in chart-specific terms; none is a career score or outcome guarantee.", "patterns": pattern_entries, "t_squares": t_squares, "stelliums": stelliums, "cycles": cycles, "aspect_groups": aspect_groups, "explanation": explanations.get("05G")},
        },
    }

def western_timing_reference_rows(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """Build the dated technical timing appendix shared with ReportLab output."""
    event_forecast = report.get("event_forecast") or {}
    if str(event_forecast.get("system") or "").casefold() != "western":
        return []
    monthly = report.get("monthly_forecast") or {}
    rows: List[Dict[str, str]] = []

    def date_window(item: Dict[str, Any], *, exclusive_end: bool = False) -> str:
        start = str(item.get("start_date") or "Date unavailable")
        end = str(item.get("end_date_exclusive" if exclusive_end else "end_date") or "")
        if not end or end == start:
            return start
        return start + (" to before " if exclusive_end else " to ") + end

    def chart_links(item: Dict[str, Any]) -> str:
        references = {str(value) for value in item.get("calculation_references") or []}
        roles = []
        if "angle:mc" in references or item.get("is_midheaven_contact"):
            roles.append("natal Midheaven")
        if "ruler:10" in references or item.get("is_career_ruler_contact"):
            roles.append("10th-house ruler")
        houses = item.get("relevant_houses") or item.get("houses") or []
        if houses:
            roles.append("house " + ", ".join(str(value) for value in houses))
        precision = []
        if item.get("closest_date"):
            precision.append("closest " + str(item["closest_date"]))
        orb = item.get("orb_degrees", item.get("orb"))
        if orb is not None:
            precision.append(str(orb) + " deg orb")
        return "; ".join(dict.fromkeys(roles + precision)) or "Career-related chart factor"

    for item in monthly.get("evidence") or []:
        if not isinstance(item, dict) or item.get("theme") == "period_context":
            continue
        transit = str(item.get("transit_body") or "Transit")
        relation = str(item.get("relation") or "contact")
        target = str(item.get("target") or "natal career factor")
        rows.append({
            "method": "Natal transit",
            "date_window": date_window(item),
            "contact": f"Transiting {transit} {relation} natal {target}",
            "chart_link": chart_links(item),
        })

    event_evidence = {
        str(item.get("id")): item
        for collection in (event_forecast.get("contacts") or [], event_forecast.get("periods") or [])
        for item in collection if isinstance(item, dict) and item.get("id")
    }
    for event in event_forecast.get("events") or []:
        if not isinstance(event, dict):
            continue
        topic = str(event.get("title") or "Career timing")
        for window in event.get("windows") or []:
            if not isinstance(window, dict):
                continue
            calculation = window.get("calculation") or {}
            activation = calculation.get("activation")
            evidence_ids = calculation.get("evidence_ids") or []
            evidence_names = []
            for identity in evidence_ids:
                evidence = event_evidence.get(str(identity))
                if not evidence:
                    continue
                if evidence.get("transit_body") and evidence.get("target") and evidence.get("relation"):
                    evidence_names.append(
                        f"Transiting {evidence['transit_body']} {evidence['relation']} natal {evidence['target']}"
                    )
                elif evidence.get("lord"):
                    evidence_names.append(str(evidence["lord"]) + " timing period")
            if activation == "converging":
                outcome = "Combined criteria met"
            else:
                criteria = calculation.get("criteria") or {}
                has_core, has_complement = bool(criteria.get("transit_core")), bool(criteria.get("transit_complement"))
                if has_core and not has_complement:
                    reason = "main topic link is present, but supporting link is absent"
                elif has_complement and not has_core:
                    reason = "supporting link is present, but main topic link is absent"
                else:
                    reason = "the full combination of distinct topic links is not present"
                outcome = "Partial: some criteria met; " + reason
            rows.append({
                "method": "Topic activation",
                "date_window": date_window(window),
                "contact": topic + (": " + "; ".join(dict.fromkeys(evidence_names)) if evidence_names else ""),
                "chart_link": f"{outcome}; {len(evidence_ids)} calculated evidence item(s)",
            })

    methods = ((event_forecast.get("complementary_timing") or {}).get("methods") or {})
    for key, label in (("secondary_progressions", "Progression"), ("solar_arcs", "Solar arc")):
        method = methods.get(key) or {}
        for item in method.get("contacts") or []:
            if not isinstance(item, dict):
                continue
            moving = str(item.get("moving_point") or "Point")
            prefix = "Progressed " if key == "secondary_progressions" else "Solar arc directed "
            if not moving.startswith(prefix):
                moving = prefix + moving
            relation = str(item.get("aspect") or item.get("relation") or "contact")
            target = str(item.get("natal_target") or "natal career factor")
            rows.append({
                "method": label,
                "date_window": date_window(item),
                "contact": f"{moving} {relation} natal {target}",
                "chart_link": chart_links(item),
            })

    for item in (methods.get("annual_profections") or {}).get("periods") or []:
        if not isinstance(item, dict) or item.get("career_relevant") is False:
            continue
        house = item.get("house")
        description = f"Whole-sign house {house} in {item.get('sign') or 'sign unavailable'}"
        if item.get("ruler"):
            description += f", ruled by {item['ruler']}"
            if item.get("ruler_natal_house"):
                description += f" in natal house {item['ruler_natal_house']}"
        rows.append({
            "method": "Annual profection",
            "date_window": date_window(item, exclusive_end=True),
            "contact": description,
            "chart_link": "Background year theme; not a transit event",
        })
    return rows


def vedic_monthly_label_rows(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """Expose reader-facing Vedic monthly tones and the daily counts behind them."""
    monthly = report.get("monthly_forecast") or {}
    if str(monthly.get("system") or "").casefold() != "vedic":
        return []
    from .career_monthly_forecast import monthly_career_display_tone

    evidence = {item.get("id"): item for item in monthly.get("evidence") or [] if item.get("id")}
    labels = {
        "supportive_only": "supportive only",
        "mixed": "mixed",
        "demanding_only": "demanding only",
        "unrated": "unrated",
        "no_selected_contact": "no selected contact",
    }
    rows = []
    for month in monthly.get("months") or []:
        themes = {
            str(evidence[identity].get("theme") or "")
            for identity in month.get("evidence_ids") or []
            if identity in evidence and evidence[identity].get("theme") != "period_context"
        }
        tone = monthly_career_display_tone(
            month, themes, str(monthly.get("transit_status") or "unavailable"),
        )
        counts = month.get("transit_day_breakdown") or {}
        count_text = "; ".join(
            f"{int(counts.get(key) or 0)} {labels[key]}"
            for key in labels if counts.get(key)
        ) or "No daily transit counts available"
        rows.append({
            "month": f"Month {month.get('index')} ({month.get('start_date')} to {month.get('end_date')})",
            "label": tone["label"],
            "data_status": str(month.get("status") or "unavailable").replace("_", " "),
            "daily_counts": count_text,
            "reason": tone["reason"],
        })
    return rows


def vedic_monthly_reference_rows(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """Keep the full monthly Vedic transit, Dasha and event evidence in one appendix."""
    monthly = report.get("monthly_forecast") or {}
    event_forecast = report.get("event_forecast") or {}
    if str(monthly.get("system") or event_forecast.get("system") or "").casefold() != "vedic":
        return []
    rows: List[Dict[str, str]] = []
    level_names = {1: "Mahadasha", 2: "Antardasha", 3: "Pratyantardasha"}

    def utc_time(value: Any) -> str:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            parsed = parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
            return parsed.strftime("%d %b %Y %H:%M UTC")
        except (TypeError, ValueError):
            return str(value or "Time unavailable")

    def date_window(item: Dict[str, Any], *, exact_time: bool = False) -> str:
        if exact_time and item.get("start_utc") and item.get("end_utc_exclusive"):
            return utc_time(item["start_utc"]) + " to before " + utc_time(item["end_utc_exclusive"])
        start = str(item.get("start_date") or "Date unavailable")
        end = str(item.get("end_date") or "")
        return start if not end or end == start else start + " to " + end

    # Preserve every Vimshottari period and every calculated Jupiter/Saturn
    # contact once, outside the concise reader-facing month table.
    evidence = [item for item in monthly.get("evidence") or [] if isinstance(item, dict)]
    periods = sorted(
        (item for item in evidence if item.get("theme") == "period_context"),
        key=lambda item: (item.get("start_utc") or "", int(item.get("level") or 0)),
    )
    transits = sorted(
        (item for item in evidence if item.get("theme") != "period_context"),
        key=lambda item: (item.get("start_date") or "", item.get("transit_body") or "", item.get("target") or ""),
    )
    for item in periods:
        houses = item.get("relevant_houses") or []
        d10 = item.get("d10_crosscheck") or {}
        chart_link = "Career link: " + ("selected" if item.get("career_linked") else "not selected")
        if houses:
            chart_link += "; related D1 houses: " + ", ".join(str(value) for value in houses)
        if d10.get("status"):
            chart_link += "; D10 cross-check: " + str(d10["status"]).replace("_", " ")
        rows.append({
            "method": "Vimshottari " + level_names.get(item.get("level"), "period"),
            "date_window": date_window(item, exact_time=True),
            "contact": str(item.get("lord") or "Period lord") + " period",
            "chart_link": chart_link,
        })
    for item in transits:
        transit_body = str(item.get("transit_body") or "Transit")
        relation = str(item.get("relation") or "sign-based contact")
        target = str(item.get("target") or "career factor")
        link_parts = []
        if item.get("transit_sign"):
            link_parts.append("transit sign " + str(item["transit_sign"]))
        if item.get("moon_relative_house"):
            link_parts.append("sign " + str(item["moon_relative_house"]) + " from natal Moon")
        tone = {"growth": "supportive", "development": "supportive", "review": "demanding", "emphasis": "unrated"}.get(str(item.get("theme") or ""))
        if tone:
            link_parts.append(tone + " in the monthly Moon-relative check")
        houses = item.get("relevant_houses") or []
        if houses:
            link_parts.append("D1 house(s) " + ", ".join(str(value) for value in houses))
        rows.append({
            "method": "Sidereal transit",
            "date_window": date_window(item),
            "contact": f"Transiting {transit_body} {relation} {target}",
            "chart_link": "; ".join(link_parts) or "Career-related factor",
        })

    event_evidence = {
        str(item.get("id")): item
        for collection in (event_forecast.get("contacts") or [], event_forecast.get("periods") or [])
        for item in collection if isinstance(item, dict) and item.get("id")
    }
    activation_labels = {
        "converging": "Combined criteria met",
        "partial_activation": "Partial: some criteria met",
        "no_activation": "no topic activation",
        "transit_only": "transit context only",
        "insufficient_data": "insufficient data",
    }
    for event in event_forecast.get("events") or []:
        if not isinstance(event, dict):
            continue
        for window in event.get("windows") or []:
            if not isinstance(window, dict):
                continue
            calculation = window.get("calculation") or {}
            activation = calculation.get("activation")
            evidence_ids = calculation.get("evidence_ids") or []
            evidence_names = []
            for identity in evidence_ids:
                item = event_evidence.get(str(identity))
                if not item:
                    continue
                if item.get("transit_body") and item.get("target") and item.get("relation"):
                    evidence_names.append(
                        f"{item['transit_body']} {item['relation']} {item['target']}"
                    )
                elif item.get("lord"):
                    evidence_names.append(level_names.get(item.get("level"), "Dasha") + " " + str(item["lord"]))
            criteria = calculation.get("criteria") or {}
            criteria_names = (
                ("D1 transit core", "transit_core"),
                ("transit complement", "transit_complement"),
                ("subperiod/shorter core", "subperiod_or_shorter_core"),
                ("different-lord complement", "different_lord_complement"),
                ("three-level chain", "nested_three_level_chain"),
            )
            outcome = activation_labels.get(str(activation), "activation status not recorded")
            criterion_outcomes = [
                label + (" met" if criteria.get(key) else " not met")
                for label, key in criteria_names if key in criteria
            ]
            if criterion_outcomes:
                outcome += "; " + "; ".join(criterion_outcomes)
            houses = calculation.get("activated_houses") or []
            if houses:
                outcome += "; activated D1 houses " + ", ".join(str(value) for value in houses)
            outcome += f"; {len(evidence_ids)} evidence item(s)"
            rows.append({
                "method": "Topic timing - " + str(event.get("title") or event.get("event_id") or "Career event"),
                "date_window": date_window(window),
                "contact": "; ".join(dict.fromkeys(evidence_names)) or "Calculated Dasha/transit combination",
                "chart_link": outcome,
            })
    return rows



def inference_reportlab_story(
    forecast: Dict[str, Any], report: Dict[str, Any], *, p: Callable,
    panel: Callable, width: float, colors: Any,
    paper: Any, line: Any, pale_blue: Any, accent_color: Any,
) -> List[Any]:
    """Build interpretation-led pages after the natal-chart foundations."""
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, PageBreak, Paragraph, Spacer, Table, TableStyle

    def heading(number: str, title: str, deck: str) -> List[Any]:
        # Keep this flat: nesting KeepTogether wrappers can force otherwise
        # short chapter starts onto another page with a large blank area.
        separator = " - " if western_timing_section else " / "
        return [p(number + separator + title.upper(), "label"), p(title, "heading"),
                p(deck, "small"), Spacer(1, 5)]

    def concise(text: Any, limit: int = 420) -> str:
        value = " ".join(str(text or "").split())
        if len(value) <= limit:
            return value
        clipped = value[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
        return clipped + "..."

    def promotion_objective_panel(evidence: Dict[str, Any] | None) -> List[Any]:
        """Render selected chart assessments only for a supplied promotion goal."""
        if not evidence:
            return []
        card_width = (width - 10) / 2
        cards = []
        for item in evidence.get("items") or []:
            contents = [
                p(item.get("title") or "Career indicator", "subheading"),
                p("SYMBOLIC RESULT  |  " + str(item.get("verdict") or "Assessment unavailable"), "label"),
                p(str(item.get("relevance") or ""), "small"),
                p(str(item.get("interpretation") or "No interpretation is available for this assessment."), "small"),
            ]
            supporting = item.get("supporting") or []
            qualifying = item.get("qualifying") or []
            contents.append(p("Supporting factors", "label"))
            contents.extend(p("- " + str(value), "small") for value in supporting)
            if not supporting:
                contents.append(p(
                    "A supporting assessment is unavailable from the chart data."
                    if item.get("category") == "insufficient_data"
                    else "No prominent supporting factor was identified by these selected rules.",
                    "small",
                ))
            contents.append(p("Qualifying factors", "label"))
            contents.extend(p("- " + str(value), "small") for value in qualifying)
            if not qualifying:
                contents.append(p(
                    "A qualifying assessment is unavailable from the chart data."
                    if item.get("category") == "insufficient_data"
                    else "No prominent qualifying factor was identified by these selected rules.",
                    "small",
                ))
            if item.get("non_prominent"):
                contents.append(p("Checked but not prominent is neutral; it is not evidence against promotion.", "small"))
            cards.append(panel(contents, card_width, fill=paper, compact=True))

        rows = []
        for index in range(0, len(cards), 2):
            rows.append([cards[index], cards[index + 1] if index + 1 < len(cards) else ""])
        grid = Table(rows, colWidths=[width / 2, width / 2], hAlign="LEFT") if rows else None
        if grid is not None:
            grid.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
        heading = panel([
            p("HOW THE CHART RULES RELATE TO YOUR PROMOTION GOAL", "label"),
            p(
                "Professional advancement is the direct comparison. Leadership and authority matter if the new role adds decision scope or people responsibility; recognition concerns visibility and credit, which are not the same as promotion.",
                "small",
            ),
        ], width, accent=True, fill=pale_blue, compact=True)
        return [
            heading,
            *([grid] if grid is not None else []),
            p(
                "For the decision, compare the proposed change in scope, authority, accountability and visibility with the written role criteria. These symbolic assessments do not measure readiness or predict promotion; advancement can also follow a specialist path.",
                "small",
            ),
        ]

    def display_period_dates(start: Any, end: Any) -> str:
        try:
            left, right = date.fromisoformat(str(start)), date.fromisoformat(str(end))
        except (TypeError, ValueError):
            return str(start or "date unavailable") + (" to " + str(end) if end else "")
        if left.month == right.month and left.year == right.year:
            return f"{left.day:02d}–{right.day:02d} {right.strftime('%b %Y')}"
        return left.strftime("%d %b") + "–" + right.strftime("%d %b %Y")

    def brief(text: Any, sentence_limit: int = 2) -> str:
        value = " ".join(str(text or "").split())
        sentences = re.findall(r"[^.!?]+[.!?](?:\s|$)", value)
        if len(sentences) > sentence_limit:
            return " ".join(sentence.strip() for sentence in sentences[:sentence_limit])
        return value

    story = []
    reader = report.get("reader_content") or {}
    from .career_reader_content import CAREER_READER_VERSION, build_career_reader_content
    if reader.get("version") != CAREER_READER_VERSION:
        reader = build_career_reader_content(forecast, report)

    def goal_practical_panel(planning: Dict[str, Any]) -> List[Any]:
        checks = planning.get("goal_practical_considerations") or []
        if not checks:
            return []
        contents = [p("PRACTICAL CONSIDERATIONS FOR YOUR CAREER CONTEXT", "label")]
        for check in checks:
            contents.extend([
                p(check.get("title") or "Practical check", "diagram_bold"),
                p(check.get("text") or "", "small"),
            ])
        return [Spacer(1, 4), panel(contents, width, accent=True, fill=pale_blue, compact=True), Spacer(1, 5)]

    profile = forecast.get("career_profile") or {}
    event_forecast = report.get("event_forecast") or {}
    western_timing_section = str(
        (report.get("header") or forecast.get("header") or {}).get("system")
        or event_forecast.get("system") or ""
    ).casefold() == "western"
    is_vedic = str(
        (report.get("header") or forecast.get("header") or {}).get("system") or ""
    ).casefold() == "vedic"
    divisional = report.get("divisional_charts") or {}
    charts = divisional.get("charts") or {}
    if divisional.get("status") == "calculated" and western_timing_section:
        story.extend(heading("02B", "D1, D9 and D10 chart reference", "D1 is your birth chart. D9 adds a sign-condition check; D10 adds a career perspective. The next pages explain what the placements mean."))
        maps = {key: {row.get("name"): row for row in (charts.get(key) or {}).get("placements") or []} for key in ("d1", "d9", "d10")}
        rows = [[p("PLANET", "label"), p("D1 / NATAL", "label"), p("D9 / NAVAMSA", "label"), p("D10 / DASHAMSA", "label")]]
        for name in ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"):
            cells = [p(name, "diagram_bold")]
            for key in ("d1", "d9", "d10"):
                position = maps[key].get(name) or {}
                text = str(position.get("sign") or "Unavailable")
                if position.get("house") is not None:
                    text += " | house " + str(position["house"])
                if position.get("near_division_boundary"):
                    text += " | boundary sensitive"
                cells.append(p(text, "small"))
            rows.append(cells)
        table = Table(rows, colWidths=[width * 0.16] + [width * 0.28] * 3, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.extend([table, Spacer(1, 6)])
        for key, label in (("d9", "D9"), ("d10", "D10")):
            division = charts.get(key) or {}
            status = str(division.get("house_data_status") or "unavailable")
            display_status = "calculated from the supplied time; its accuracy was not specified" if status == "point_calculated_time_precision_unspecified" else status.replace("_", " ")
            story.append(p(label + " house reliability: " + display_status + ".", "small"))
        story.append(p("D1 remains the main career chart. D9 and D10 add detail. House placements that change within a supplied birth-time range are left out of the reading.", "body"))
        supplementary = [row for row in report.get("planetary_positions") or [] if row.get("name") in {"Uranus", "Neptune", "Pluto", "Chiron"}]
        if supplementary:
            story.append(p("Additional calculated points (supplementary modern reading): " + "; ".join(
                str(row["name"]) + " in " + str(row.get("sign")) + " " + str(row.get("degree") or "")
                for row in supplementary
            ) + ".", "small"))
        story.append(PageBreak())
    elif western_timing_section:
        story.extend(heading("02B", "Birth-chart positions", "These are the positions used in the story."))
        calculation = report.get("calculation") or {}
        chart_header = forecast.get("header") or {}
        is_western = str(chart_header.get("system") or calculation.get("system") or "").casefold() == "western"
        rows = [[p(value, "label") for value in (
            "PLANET / ANGLE" if is_western else "BODY", "SIGN", "DEGREE", "HOUSE", "MOTION"
        )]]
        if is_western:
            angles = (forecast.get("career_chart") or {}).get("angles") or {}
            for angle_key, angle_name in (("ascendant", "Ascendant (ASC)"), ("mc", "Midheaven (MC)")):
                try:
                    longitude = float(angles.get(angle_key))
                    if not isfinite(longitude):
                        continue
                    rounded_longitude = round(longitude % 360.0, 2) % 360.0
                    sign = ZODIAC_NAMES[int(rounded_longitude // 30)]
                    degree = f"{rounded_longitude % 30.0:.2f}°"
                except (TypeError, ValueError, OverflowError):
                    continue
                rows.append([
                    p(angle_name, "diagram_bold"), p(sign, "small"), p(degree, "small"),
                    p("-", "small"), p("-", "small"),
                ])
        for body in report.get("planetary_positions") or []:
            rows.append([p(body.get("name"), "diagram_bold"), p(body.get("sign"), "small"),
                         p(body.get("degree"), "small"), p(str(body.get("house") or "Unavailable"), "small"),
                         p("Retrograde" if body.get("retro") else "Direct", "small")])
        table = Table(rows, colWidths=[width * 0.28, width * 0.22, width * 0.17, width * 0.16, width * 0.17], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.extend([table, Spacer(1, 5)])
        if is_western:
            house_system = str(chart_header.get("house_system") or "whole_sign").replace("_", " ").replace("-", " ").title()
            if house_system.casefold().endswith(" houses"):
                house_system = house_system[:-7]
            story.append(p(
                f"About these calculations: Positions use the tropical zodiac and {house_system} houses. "
                "Traditional planetary rulers are used for house interpretation, with modern planets included "
                "as supplementary influences. ASC and MC are calculated chart angles rather than planets.",
                "small",
            ))
        story.extend([
            Spacer(1, 4),
            p("A house ruler is the planet assigned to the sign at that house's starting point. Missing positions are not guessed. Houses and chart angles are left out when birth-time information is not reliable enough.", "body"),
            PageBreak(),
        ])

    western_report = str(
        ((report.get("header") or forecast.get("header") or {}).get("system") or "")
    ).casefold() == "western"
    if report.get("career_story") and (forecast.get("career_chart") or {}).get("aspects"):
        story.extend(heading("02C", "Planet links: the reference table", "An aspect is an angle between two chart positions. The story explains how each link affects the reading."))
        rows = [[p(value, "label") for value in ("CALCULATED CONTACT", "ORB", "NATAL PHASE")]]
        for aspect in [*forecast["career_chart"]["aspects"], *report["career_story"].get("angle_aspects", [])]:
            phase = "Applying" if aspect.get("applying") is True else "Separating" if aspect.get("applying") is False else "Unclassified"
            rows.append([
                p(str(aspect["p1"]) + " " + str(aspect["type"]) + " " + str(aspect["p2"]), "small"),
                p(f"{aspect['orb']:.2f} deg", "small"),
                p(phase, "small"),
            ])
        table = Table(rows, colWidths=[width * 0.61, width * 0.15, width * 0.24], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.extend([
            table, Spacer(1, 7),
            p("Orb means the gap from an exact aspect. Applying means the gap was getting smaller at birth; separating means it was getting larger. These terms do not date a future event. Unclassified means the motion was not calculated for that link.", "small"),
            PageBreak(),
        ])

    if reader:
        fields = reader["fields"]
        fields_title = (
            "Career Aptitude and Promising Professional Fields"
            if western_timing_section or is_vedic
            else fields["title"]
        )
        fields_deck = fields["intro"]
        if is_vedic:
            fields_deck = (
                "Ranked chart themes show which professional fields the selected Jyotisha rules connect with this birth chart. "
                "They are symbolic comparisons, not proof of aptitude, qualification, hiring prospects or prosperity."
            )
        story.extend(heading("03", fields_title, fields_deck))
        vocational_context = fields.get("vocational_context") or {}
        if vocational_context.get("status") == "available":
            context_factors = [
                item for item in vocational_context.get("factors") or []
                if isinstance(item, dict) and item.get("label")
            ]
            foundations = [
                item["label"] for item in context_factors
                if not str(item.get("id") or "").startswith("aspect:")
            ]
            context_contents = [
                p("General vocational context", "subheading"),
                p(
                    vocational_context.get("llm_interpretation")
                    or vocational_context.get("interpretation")
                    or "The calculated houses, Midheaven and their rulers frame the general vocational reading.",
                    "body",
                ),
            ]
            if foundations:
                context_contents.append(p(
                    "Calculated houses, angles and rulers: " + "; ".join(foundations) + ".",
                    "small",
                ))
            story.append(panel(context_contents, width, fill=paper, compact=True))
            story.append(Spacer(1, 5))

        def field_factor_text(factor: Dict[str, Any]) -> str:
            parts = [str(factor.get("title") or "Selected field factor").strip() + "."]
            rationale = str(factor.get("traditional_rationale") or "").strip()
            evidence_labels = [
                str(label).strip() for label in factor.get("evidence_labels") or []
                if str(label).strip()
            ]
            if rationale:
                parts.append(rationale)
            if evidence_labels:
                parts.append("Calculated chart evidence: " + "; ".join(evidence_labels) + ".")
            return " ".join(parts)

        def field_factor_evidence(factor: Dict[str, Any]) -> str:
            title = str(factor.get("title") or "Selected field factor").strip()
            labels = [
                str(label).strip() for label in factor.get("evidence_labels") or []
                if str(label).strip()
            ]
            return title + (": " + "; ".join(labels) if labels else "")

        prosperity_summary = next((
            card for card in (reader.get("summary") or {}).get("cards") or []
            if card.get("id") == "reader:summary:fields"
        ), None)
        if is_vedic and prosperity_summary and prosperity_summary.get("paragraphs"):
            story.append(panel([
                p("HOW THESE THEMES MAY FIND EXPRESSION", "subheading"),
                p(" ".join(str(value) for value in prosperity_summary["paragraphs"]), "body"),
            ], width, accent=True, fill=pale_blue, compact=True))
            story.append(Spacer(1, 4))

        # When no field reaches the configured strong/moderate threshold, put
        # the transferable chart evidence before any exploratory field card.
        # This makes clear that an exploratory example is not the chart's
        # leading career verdict.
        exploration = fields.get("exploration_guidance") or {}
        if exploration:
            contents = [p(exploration.get("title") or "Transferable themes to investigate", "subheading")]
            if exploration.get("note"):
                contents.append(p(exploration["note"], "body"))
            evidence_theme_rows = [
                item for item in exploration.get("evidence_theme_rows") or []
                if isinstance(item, dict)
            ]
            if evidence_theme_rows:
                contents.append(p("CHART EVIDENCE TO CAREER THEMES", "label"))
                rows = [[
                    p("CHART EVIDENCE", "label"),
                    p("CAREER THEME TO EXPLORE", "label"),
                    p("IMPORTANT LIMITATION", "label"),
                ]]
                rows.extend([
                    p(str(item.get("chart_evidence") or "Calculated placement unavailable"), "small"),
                    p(str(item.get("career_theme") or "Broad work theme unavailable"), "small"),
                    p(str(item.get("limitation") or "Does not establish occupational suitability or qualifications."), "small"),
                ] for item in evidence_theme_rows[:4])
                theme_table = Table(
                    rows,
                    colWidths=[width * 0.32, width * 0.36, width * 0.32],
                    repeatRows=1,
                    hAlign="LEFT",
                )
                theme_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
                    ("GRID", (0, 0), (-1, -1), 0.35, line),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                contents.extend([theme_table, Spacer(1, 4)])
            elif exploration.get("themes"):
                contents.append(p("STRONGEST TRANSFERABLE WORK THEMES", "label"))
                contents.extend(p(text, "small") for text in exploration["themes"])
            if exploration.get("role_families"):
                contents.append(p("POSSIBLE ROLE FAMILIES TO INVESTIGATE", "label"))
                contents.extend(
                    p(str(item.get("title") or "Role family") + ": " + str(item.get("text") or ""), "small")
                    for item in exploration["role_families"]
                )
            story.append(panel(contents, width, accent=True, fill=pale_blue, compact=True))
            story.append(Spacer(1, 4))

        for field_rank, card in enumerate(fields["cards"], start=1):
            paragraphs = list(card["paragraphs"])
            theme = card.get("llm_interpretation") or (paragraphs[0] if paragraphs else "")
            if vocational_context:
                contents = [p(card["title"], "subheading")]
                if theme:
                    contents.append(p(theme, "body"))

                supporting_factors = card.get("supporting_factors") or []
                contents.append(p("Supporting field factors", "label"))
                support_copy = card.get("llm_support_interpretation")
                if support_copy:
                    contents.append(p(support_copy, "small"))
                if supporting_factors and support_copy:
                    contents.append(p(
                        "Selected rules and chart evidence: "
                        + "; ".join(field_factor_evidence(factor) for factor in supporting_factors) + ".",
                        "small",
                    ))
                elif supporting_factors:
                    contents.extend(p(field_factor_text(factor), "small") for factor in supporting_factors)
                else:
                    contents.append(p("No selected field rule supplied a supporting match.", "small"))

                if len(paragraphs) > 2 and paragraphs[2]:
                    contents.append(p(paragraphs[2], "small"))

                conflicting_factors = card.get("conflicting_factors") or []
                contents.append(p("Qualifying field factors", "label"))
                conflict_copy = card.get("llm_conflict_interpretation")
                if conflict_copy:
                    contents.append(p(conflict_copy, "small"))
                if conflicting_factors and conflict_copy:
                    contents.append(p(
                        "Selected rule evidence: "
                        + "; ".join(field_factor_evidence(factor) for factor in conflicting_factors) + ".",
                        "small",
                    ))
                elif conflicting_factors:
                    contents.extend(p(field_factor_text(factor), "small") for factor in conflicting_factors)
                else:
                    contents.append(p(
                        "No specific tension matched within the selected field rules. This does not rule out practical challenges.",
                        "small",
                    ))
            elif is_vedic:
                confidence_labels = {
                    "strong_symbolic_alignment": "High symbolic support",
                    "moderate_symbolic_alignment": "Moderate symbolic support",
                    "mixed_indications": "Mixed chart evidence",
                    "limited_conventional_support": "Exploratory, limited support",
                    "insufficient_data": "Insufficient field-specific evidence",
                }
                evidence_band = confidence_labels.get(
                    str(card.get("alignment_category") or "insufficient_data"),
                    "Insufficient field-specific evidence",
                )
                contents = [
                    p(f"{field_rank}. {card.get('title') or 'Professional field'}", "subheading"),
                    p("Symbolic comparison: " + evidence_band, "label"),
                ]
                if theme:
                    contents.append(p(theme, "body"))
                supporting_factors = card.get("supporting_factors") or []
                contents.append(p("Supporting chart factors", "label"))
                if card.get("llm_support_interpretation"):
                    contents.append(p(card["llm_support_interpretation"], "small"))
                if supporting_factors:
                    contents.extend(p(field_factor_text(factor), "small") for factor in supporting_factors[:3])
                else:
                    contents.append(p("No supporting field-specific factor was selected by these rules.", "small"))
                if len(paragraphs) > 2 and paragraphs[2]:
                    contents.append(p(paragraphs[2], "small"))
                contents.append(p("What qualifies the comparison", "label"))
                qualifying_factors = card.get("conflicting_factors") or []
                non_prominent_factors = card.get("non_prominent_factors") or []
                if card.get("llm_conflict_interpretation"):
                    contents.append(p(card["llm_conflict_interpretation"], "small"))
                if qualifying_factors:
                    contents.extend(p(field_factor_text(factor), "small") for factor in qualifying_factors[:2])
                elif not card.get("llm_conflict_interpretation") and len(paragraphs) > 3:
                    contents.append(p(paragraphs[3], "small"))
                if non_prominent_factors:
                    contents.append(p(
                        "Checked factors that were not prominent: "
                        + "; ".join(field_factor_evidence(factor) for factor in non_prominent_factors[:2]) + ".",
                        "small",
                    ))
                contents.append(p(
                    "This evidence band reflects the selected symbolic rules; it is not statistical confidence, a skill assessment or a career prediction.",
                    "small",
                ))
            else:
                contents = [p(card["title"], "subheading"), *[p(text, "body") for text in paragraphs]]
                if paragraphs and card.get("llm_interpretation"):
                    contents[1] = p(card["llm_interpretation"], "body")
            story.append(panel(contents, width, fill=paper, compact=True))
            story.append(Spacer(1, 5))
        if fields.get("secondary_fields") and not is_vedic:
            story.append(p("Additional fields with some support: " + "; ".join(fields["secondary_fields"]) + ".", "small"))
        ambition = fields.get("ambition_guidance") or {}
        if ambition:
            ambition_contents = [
                p(ambition.get("title") or "Practical options related to your direction", "subheading"),
                p(ambition.get("aim") or "", "body"),
            ]
            if ambition.get("experience_basis"):
                ambition_contents.append(p("EXPERIENCE YOU REPORTED", "label"))
                ambition_contents.extend(p(str(item), "small") for item in ambition["experience_basis"])
            if ambition.get("opportunities"):
                ambition_contents.append(p("PRACTICAL POSSIBILITIES TO INVESTIGATE", "label"))
                ambition_contents.extend(p(str(item), "small") for item in ambition["opportunities"])
            if ambition.get("note"):
                ambition_contents.append(p(ambition["note"], "small"))
            story.append(panel(ambition_contents, width, accent=True, fill=pale_blue, compact=True))
            story.append(Spacer(1, 5))
        if fields.get("empty_note") and not exploration:
            story.append(panel([
                p("No leading field was selected", "subheading"),
                p(fields["empty_note"], "body"),
            ], width, accent=True, fill=pale_blue, compact=True))
        story.append(Spacer(1, 8))
        if is_vedic:
            story.append(PageBreak())
    sections = career_inference_sections(report, forecast)
    story_bundle = report.get("career_story") or {}
    story_factors = {
        str(item.get("id") or ""): item
        for item in (story_bundle.get("coverage") or {}).get("factors") or []
        if isinstance(item, dict) and item.get("id")
    }

    def paragraph_kinds(entry: Dict[str, Any]) -> set[str]:
        return {
            str(story_factors.get(str(identity), {}).get("kind") or "")
            for identity in entry.get("factor_ids") or []
        }

    def symbol_paragraph(glyph: str, color: Any) -> Paragraph:
        return Paragraph(glyph, ParagraphStyle(
            f"CareerStorySymbol{ord(glyph)}",
            fontName=symbol_font(glyph), fontSize=11.5, leading=12,
            alignment=TA_CENTER, textColor=color, spaceAfter=0,
        ))

    def story_card(entry: Dict[str, Any], index: int, section_id: str, card_width: float) -> Table:
        kinds = paragraph_kinds(entry)
        factor_ids = {str(identity).casefold() for identity in entry.get("factor_ids") or []}
        if section_id == "03A" and "angle_aspect" in kinds and factor_ids & {"angle:mc", "angle:midheaven"}:
            category = "PUBLIC ROLE LINK"
        elif section_id == "06" and "angle_aspect" in kinds:
            category = "MIDHEAVEN CONTACT"
        elif section_id == "06" and "aspect" in kinds:
            category = "NATAL ASPECT"
        elif "aspect" in kinds or "angle_aspect" in kinds:
            category = "PLANET CONNECTION"
        elif "house" in kinds:
            category = "HOUSE AND RULER"
        elif "body" in kinds:
            category = "PLANET PLACEMENT" if section_id == "06" else "PLANET IN YOUR CHART"
        else:
            category = "CHART LINK"

        category_color = accent_color if section_id == "03A" else colors.HexColor("#305B77")
        tint = colors.Color(
            min(1.0, category_color.red * 0.10 + 0.90),
            min(1.0, category_color.green * 0.10 + 0.90),
            min(1.0, category_color.blue * 0.10 + 0.90),
        )
        symbol_codes: List[int] = []
        orb_values: List[str] = []
        for identity in entry.get("factor_ids") or []:
            parts = str(identity).split(":")
            if parts[0] == "aspect" and len(parts) >= 5:
                for body_name in parts[1:3]:
                    glyph = planet_glyph(body_name)
                    if glyph and ord(glyph) not in symbol_codes:
                        symbol_codes.append(ord(glyph))
                aspect_code = ASPECT_CODEPOINTS.get(parts[3].casefold())
                if aspect_code and aspect_code not in symbol_codes:
                    symbol_codes.append(aspect_code)
                try:
                    orb_values.append(f"{float(parts[4]):.2f}°")
                except (TypeError, ValueError):
                    pass
            elif parts[0] in {"body", "planet"} and len(parts) > 1:
                glyph = planet_glyph(parts[1])
                if glyph and ord(glyph) not in symbol_codes:
                    symbol_codes.append(ord(glyph))
            elif parts[0] == "house" and len(parts) > 1:
                try:
                    house_number = int(parts[1])
                except (TypeError, ValueError):
                    house_number = 0
                if 1 <= house_number <= len(HOUSE_ICON_CODEPOINTS):
                    house_code = HOUSE_ICON_CODEPOINTS[house_number - 1]
                    if house_code not in symbol_codes:
                        symbol_codes.append(house_code)

        # Keep the visual key compact if a paragraph cites several factors;
        # the narrative still carries the complete evidence.
        symbol_codes = symbol_codes[:4]
        glyphs = [chr(code) for code in symbol_codes]
        orb_label = "orb " + orb_values[0] if len(set(orb_values)) == 1 else ""
        cell_count = 1 + bool(glyphs) + bool(orb_label)
        inner_width = card_width - 16
        cell_padding = 4 * cell_count
        symbol_width = 13 * len(glyphs)
        orb_width = 56 if orb_label else 0
        number_width = 24
        category_width = max(55, inner_width - cell_padding - symbol_width - orb_width - number_width)
        row, col_widths = [], []
        if glyphs:
            glyph_table = Table(
                [[symbol_paragraph(glyph, category_color) for glyph in glyphs]],
                colWidths=[13] * len(glyphs),
            )
            glyph_table.setStyle(TableStyle([
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]))
            row.append(glyph_table)
            col_widths.append(symbol_width)
        row.append(p(category, "label"))
        col_widths.append(category_width)
        if orb_label:
            row.append(p(orb_label, "label"))
            col_widths.append(orb_width)
        row.append(p(f"{index:02d}", "label"))
        col_widths.append(number_width)
        header = Table([row], colWidths=col_widths)
        header.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), tint),
            ("TEXTCOLOR", (-1, 0), (-1, 0), category_color),
            ("ALIGN", (-1, 0), (-1, 0), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        if section_id == "06" and entry.get("display_lead"):
            card_copy: List[Any] = [p(entry.get("display_lead"), "diagram_bold")]
            details = entry.get("display_details") or []
            if details:
                card_copy.append(p("\n".join(details), "executive_inline"))
        else:
            card_copy = [p(entry.get("text"), "body")]
        card = Table([[[header, Spacer(1, 5), *card_copy]]], colWidths=[card_width])
        card.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), paper),
            ("BOX", (0, 0), (-1, -1), 0.45, line),
            ("LINEBEFORE", (0, 0), (0, -1), 2.5, category_color),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return card

    def story_card_grid(entries: List[Dict[str, Any]], section_id: str, start_index: int = 1) -> List[Any]:
        blocks = []
        column_width = width / 2
        pair_style = TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ])
        for offset in range(0, len(entries) - 1, 2):
            row = [
                story_card(entries[offset], start_index + offset, section_id, column_width - 6),
                story_card(entries[offset + 1], start_index + offset + 1, section_id, column_width - 6),
            ]
            blocks.append(Table([row], colWidths=[column_width, column_width], style=pair_style))
            blocks.append(Spacer(1, 4))
        if len(entries) % 2:
            final_index = len(entries) - 1
            blocks.append(story_card(entries[final_index], start_index + final_index, section_id, width))
            blocks.append(Spacer(1, 4))
        return blocks

    def append_western_planetary_analysis() -> None:
        header = report.get("header") or forecast.get("header") or {}
        if str(header.get("system") or "").casefold() != "western":
            return

        from .dignities import RULERS, dignity_for

        chart = forecast.get("career_chart") or {}
        profile = forecast.get("career_profile") or {}
        bundle = report.get("career_story") or {}
        chapters = {
            str(item.get("id") or ""): item
            for item in bundle.get("chapters") or []
            if isinstance(item, dict)
        }
        body_rows = [
            item for item in chart.get("bodies") or []
            if isinstance(item, dict) and item.get("name")
        ]
        bodies = {str(item["name"]): item for item in body_rows}
        integration = chapters.get("integration") or {}
        section_15_explanations = report.get("section_15_llm_explanations") or {}
        subsection_code_style = ParagraphStyle(
            "CareerAnalysisSubsectionCode", fontName="Inter-Bold", fontSize=8.2,
            leading=10, textColor=colors.white, alignment=TA_CENTER, spaceAfter=0,
        )
        def chapter_entries(key: str) -> List[Dict[str, Any]]:
            return [
                entry for entry in (chapters.get(key) or {}).get("paragraphs") or []
                if isinstance(entry, dict) and entry.get("text")
            ]

        def subsection(code: str, title_text: str, deck_text: str) -> List[Any]:
            title_bar = Table(
                [[
                    Paragraph(code, subsection_code_style),
                    p(title_text, "subheading"),
                ]],
                colWidths=[42, width - 42],
                hAlign="LEFT",
            )
            title_bar.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (0, 0), accent_color),
                ("BACKGROUND", (1, 0), (1, 0), pale_blue),
                ("BOX", (0, 0), (-1, -1), 0.35, line),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            return [KeepTogether([
                title_bar,
                p(deck_text, "small"),
            ])]

        def append_section_15_explanation(code: str) -> None:
            explanation = section_15_explanations.get(code)
            if isinstance(explanation, str) and explanation.strip():
                story.append(panel([
                    p("ADDITIONAL EXPLANATION", "label"),
                    p(explanation.strip(), "body"),
                ], width, accent=True, fill=pale_blue, compact=True))

        def reference_table(rows: List[List[Any]], col_widths: List[float]) -> Table:
            table = Table(rows, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, colors.white]),
                ("GRID", (0, 0), (-1, -1), 0.3, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            return table

        def position_label(name: str, fallback: Dict[str, Any] | None = None) -> str:
            body = bodies.get(name) or fallback or {}
            parts = [name]
            if body.get("sign"):
                parts.extend(["in", str(body["sign"])])
            if body.get("house") is not None:
                parts.append("(house " + str(body["house"]) + ")")
            return " ".join(parts)

        def planetary_story_card(name: str, text: str, color: Any, fill: Any) -> Table:
            glyph = planet_glyph(name)
            title = (
                Table([[symbol_paragraph(glyph, color), p(name, "diagram_bold")]], colWidths=[17, width - 31])
                if glyph else p(name, "diagram_bold")
            )
            if isinstance(title, Table):
                title.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]))
            card = Table([[[title, Spacer(1, 3), p(text, "body")]]], colWidths=[width])
            card.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), fill),
                ("BOX", (0, 0), (-1, -1), 0.45, line),
                ("LINEBEFORE", (0, 0), (0, -1), 2.2, color),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            return card

        story.append(PageBreak())
        story.extend(heading(
            "05", "Planetary Relationships and System-Specific Analysis",
            "A detailed reference to natal aspects, house rulership, planetary condition and combined chart patterns. These are symbolic chart factors, not measures of ability or guaranteed outcomes.",
        ))

        # 05A - Keep an expanded reference here; 02C retains its original table.
        raw_contacts = [
            *(chart.get("aspects") or []),
            *(bundle.get("angle_aspects") or []),
        ]
        contacts: List[Dict[str, Any]] = []
        seen_contacts = set()
        for item in raw_contacts:
            if not isinstance(item, dict):
                continue
            try:
                orb = float(item.get("orb"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not isfinite(orb) or orb < 0:
                continue
            first, second = str(item.get("p1") or ""), str(item.get("p2") or "")
            aspect_type = str(item.get("type") or "").casefold()
            if not first or not second or not aspect_type:
                continue
            key = (frozenset((first, second)), aspect_type)
            if key in seen_contacts:
                continue
            seen_contacts.add(key)
            contacts.append(item)

        story.extend(subsection(
            "05A", "Natal Aspects and Orbs",
            "This is the complete calculated contact reference, including the aspect meaning, measured orb, permitted limit and career-link label.",
        ))
        if contacts:
            aspect_rows = [[
                p("CALCULATED CONTACT / MEANING", "label"),
                p("ORB / LIMIT (DEG)", "label"),
                p("CAREER LINK", "label"),
            ]]
            for item in contacts:
                orb = float(item["orb"])
                relevance = _aspect_career_relevance(item, chart, profile)
                aspect_type = str(item.get("type") or "").casefold()
                aspect_code = ASPECT_CODEPOINTS.get(aspect_type)
                contact_name = str(item.get("p1")) + " " + str(item.get("type") or "").capitalize() + " " + str(item.get("p2"))
                contact_heading = (
                    Table(
                        [[symbol_paragraph(chr(aspect_code), accent_color), p(contact_name, "diagram_bold")]],
                        colWidths=[16, width * 0.57 - 24],
                    )
                    if aspect_code
                    else p(contact_name, "diagram_bold")
                )
                if isinstance(contact_heading, Table):
                    contact_heading.setStyle(TableStyle([
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                        ("TOPPADDING", (0, 0), (-1, -1), 0),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                    ]))
                aspect_rows.append([
                    [
                        contact_heading,
                        p(_aspect_meaning(item), "small"),
                    ],
                    p(f"{orb:.2f} / {_aspect_orb_limit(item):.2f}", "small"),
                    p(relevance, "small"),
                ])
            story.append(reference_table(aspect_rows, [width * 0.57, width * 0.19, width * 0.24]))
            story.extend([
                Spacer(1, 4),
                p("Career-link labels: High identifies a direct link to ASC/MC, a 1st- or 10th-house ruler, or a planet in the 10th. Moderate identifies a major contact tied to another career-priority house or an adjustment contact to a direct anchor. Supplementary means no such direct career-house or angle link was identified. These labels describe chart connections, not strength or predicted results.", "small"),
                p("Orb rule: a contact is included when its measured orb is within the configured limit. The calculator uses the larger configured allowance of the two endpoints. " + _orb_policy_summary() + " Configured aspect types: " + _aspect_type_list() + ". The orb limit determines inclusion, not career relevance.", "small"),
            ])
        else:
            story.append(p("No natal aspects or angle contacts are available in the calculated chart.", "body"))
        withheld_contacts = [
            entry for entry in (integration.get("paragraphs") or [])
            if str(entry.get("id") or "").startswith("story:withheld-")
        ]
        if withheld_contacts:
            story.append(p("CONTACTS RETAINED BUT WITHHELD FROM INTERPRETATION", "label"))
            story.extend(p(entry["text"], "small") for entry in withheld_contacts)
        append_section_15_explanation("05A")

        # 05B - Explain the natal motion phase separately from future timing.
        # The contact register can fill multiple pages; begin the smaller
        # phase summary at the top of a fresh page rather than leaving its
        # heading at the bottom of the final register page.
        story.append(PageBreak())
        story.extend(subsection(
            "05B", "Applying and Separating Aspects",
            "Applying and separating describe the relative motion at the birth moment. They do not date a future career event and do not rank a contact as beneficial or harmful.",
        ))
        phase_rows = [[p("NATAL PHASE", "label"), p("CONTACTS", "label"), p("WHAT THE PHASE MEANS", "label")]]
        phase_groups = (
            ("Applying", True, "At birth, relative motion was carrying the aspect toward exactness."),
            ("Separating", False, "At birth, relative motion was carrying the aspect away from exactness."),
            ("Not classified", None, "The calculation does not assign a phase. Angle contacts may be unclassified when angle speeds are unavailable."),
        )
        for label, state, explanation in phase_groups:
            selected = []
            for item in contacts:
                phase = item.get("applying") if isinstance(item.get("applying"), bool) else None
                if phase is state:
                    selected.append(
                        str(item.get("p1")) + " " + str(item.get("type") or "").capitalize() + " " + str(item.get("p2"))
                    )
            phase_rows.append([
                p(label, "diagram_bold"),
                p("; ".join(selected) if selected else "None", "small"),
                p(explanation, "small"),
            ])
        story.append(reference_table(phase_rows, [width * 0.18, width * 0.45, width * 0.37]))
        story.append(p("A separating aspect still belongs to the natal chart; an applying aspect is not a promise that the contact will become a career event. This classification concerns natal relative motion only.", "small"))
        append_section_15_explanation("05B")

        # 05C - Show every house ruler's placement and its next sign dispositor.
        story.extend(subsection(
            "05C", "House Rulers and Dispositors",
            "Each house depends on the planet ruling its cusp sign. That ruler's placement shows where the house theme is carried; its own sign ruler continues the dependency chain.",
        ))
        career_houses = profile.get("career_houses") or {}
        house_rows = [[
            p("HOUSE / CUSP SIGN", "label"),
            p("RULER PLACEMENT", "label"),
            p("NEXT SIGN DISPOSITOR", "label"),
        ]]
        if profile.get("house_data_available") and career_houses:
            for number in range(1, 13):
                definition = career_houses.get(str(number)) or career_houses.get(number) or {}
                ruler = definition.get("ruler") or {}
                ruler_name = str(ruler.get("name") or "")
                ruler_text = position_label(ruler_name, ruler) if ruler_name else "Unavailable"
                ruler_body = bodies.get(ruler_name) or ruler
                disposer_name = RULERS.get(ruler_body.get("sign")) if ruler_name else None
                disposer = position_label(disposer_name) if disposer_name else "Unavailable"
                house_rows.append([
                    p(f"House {number} / {definition.get('sign') or 'unavailable'}", "small"),
                    p(ruler_text, "small"),
                    p(disposer, "small"),
                ])
            story.append(reference_table(house_rows, [width * 0.29, width * 0.36, width * 0.35]))
            story.append(p("A dispositor is the traditional ruler of the sign occupied by a planet. Following these links can end at a self-dispositor or return through a mutual reception or closed loop; a loop is a dependency, not proof that one planet controls the whole chart.", "small"))
        else:
            story.append(p("Reliable house cusps are unavailable, so a 12-house ruler table is not inferred.", "body"))
        dependency_entries = [
            entry for entry in (integration.get("paragraphs") or [])
            if str(entry.get("id") or "").startswith(("story:cycle-", "story:dispositor-"))
        ]
        if dependency_entries:
            story.append(KeepTogether([
                p("Final dispositors, mutual reception and chart dependencies", "label"),
                p(dependency_entries[0]["text"], "story"),
                Spacer(1, 3),
            ]))
            for entry in dependency_entries[1:]:
                story.append(KeepTogether([p(entry["text"], "story"), Spacer(1, 3)]))
        else:
            story.append(p("No complete final-dispositor or mutual-reception statement is available from the calculated sign-rulership chains.", "small"))
        method_scope = next(
            (entry for entry in integration.get("paragraphs") or [] if entry.get("id") == "story:tradition"),
            None,
        )
        if method_scope:
            story.append(p("Whole-chart method and scope", "label"))
            story.append(p(method_scope["text"], "small"))
        unconfigured_entries = [
            entry for entry in (integration.get("paragraphs") or [])
            if str(entry.get("id") or "").startswith("story:unconfigured-")
        ]
        if unconfigured_entries:
            story.append(p("CALCULATED POINTS WITHOUT A CAREER INTERPRETATION", "label"))
            story.extend(p(entry["text"], "small") for entry in unconfigured_entries)
        append_section_15_explanation("05C")

        # 05D - Keep sign dignity and angularity as separate calculated factors.
        story.extend(subsection(
            "05D", "Planetary Dignity and Condition",
            "Traditional sign dignity and angularity are reported separately. Neither is an independent score of talent, employability or career success.",
        ))
        dignity_rows = [[
            p("PLANET", "label"), p("SIGN / HOUSE", "label"),
            p("SIGN CONDITION", "label"), p("ANGULARITY", "label"),
        ]]
        classical_planets = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
        present_classical = [name for name in classical_planets if name in bodies]
        for name in present_classical:
            body = bodies[name]
            sign = str(body.get("sign") or "")
            dignity = dignity_for(name, sign) if sign else "unavailable"
            dignity_label = {
                "domicile": "Domicile",
                "exaltation": "Exaltation",
                "detriment": "Detriment",
                "fall": "Fall",
                "neutral": "No listed major dignity",
            }.get(dignity, "Unavailable")
            try:
                house_number = int(body.get("house"))
            except (TypeError, ValueError, OverflowError):
                house_number = None
            if house_number is None or not profile.get("house_data_available"):
                angularity = "Not assessed"
            elif house_number in {1, 4, 7, 10}:
                angularity = f"Angular (house {house_number})"
            else:
                angularity = f"Not angular (house {house_number})"
            dignity_rows.append([
                p(name, "diagram_bold"),
                p((sign or "Unavailable") + (f" / house {house_number}" if house_number else ""), "small"),
                p(dignity_label, "small"),
                p(angularity, "small"),
            ])
        if len(dignity_rows) > 1:
            story.append(reference_table(dignity_rows, [width * 0.17, width * 0.27, width * 0.28, width * 0.28]))
        else:
            story.append(p("Classical planetary positions are unavailable for the dignity and angularity table.", "body"))
        story.append(p("This report calculates domicile, exaltation, detriment and fall by sign for the seven traditional planets. Angular houses are 1, 4, 7 and 10. Triplicity, bounds (terms), faces (decans) and sect are not calculated here and are not inferred.", "small"))
        solar_method = next((entry for entry in integration.get("paragraphs") or [] if entry.get("id") == "story:solar-method"), None)
        if solar_method:
            story.append(p(solar_method["text"], "small"))
        append_section_15_explanation("05D")

        # 05E - Consolidate classical retrogrades and the three outer planets.
        story.extend(subsection(
            "05E", "Retrogrades and Modern Planets",
            "Retrograde notes describe measured motion at birth. Uranus, Neptune and Pluto are included as supplementary modern symbolism, not as replacements for traditional house rulers.",
        ))
        body_story = {}
        for chapter in chapters.values():
            for entry in chapter.get("paragraphs") or []:
                identity = str(entry.get("id") or "")
                if identity.startswith("story:body-"):
                    body_story[identity.removeprefix("story:body-")] = entry
        outer_names = ("Uranus", "Neptune", "Pluto")
        retrograde_names = [
            name for name in classical_planets
            if name in bodies and bodies[name].get("retro") is True
        ]
        story.append(p("Retrograde placements", "label"))
        if retrograde_names:
            for name in retrograde_names:
                entry = body_story.get("".join(char for char in name.casefold() if char.isalnum()))
                if entry:
                    story.append(planetary_story_card(name, entry["text"], accent_color, paper))
                    story.append(Spacer(1, 4))
                else:
                    story.append(p(position_label(name) + " (retrograde).", "diagram_bold"))
        else:
            story.append(p("No classical planet is marked retrograde among the calculated positions.", "body"))
        story.append(p("Uranus, Neptune and Pluto", "label"))
        modern_count = 0
        for name in outer_names:
            if name not in bodies:
                continue
            modern_count += 1
            entry = body_story.get("".join(char for char in name.casefold() if char.isalnum()))
            motion = " (retrograde)" if bodies[name].get("retro") is True else ""
            if entry:
                story.append(planetary_story_card(name, entry["text"], colors.HexColor("#305B77"), pale_blue))
                story.append(Spacer(1, 4))
            else:
                story.append(p(position_label(name) + motion, "diagram_bold"))
        if not modern_count:
            story.append(p("No Uranus, Neptune or Pluto placement is available in this calculation.", "body"))
        story.append(p("Retrograde node motion is treated as normal for the selected node calculation; node and Chiron interpretations are grouped in 05F.", "small"))
        append_section_15_explanation("05E")

        # 05F - Reuse the existing node-axis and Chiron narrative.
        story.extend(subsection(
            "05F", "North/South Nodes and Chiron",
            "The node axis is read as one developmental relationship. Chiron is a modern symbol and does not establish a personal history, diagnosis or required profession.",
        ))
        node_entries = chapter_entries("nodes")
        chiron_entries = chapter_entries("chiron")
        if node_entries:
            story.append(p("North and South Nodes", "label"))
            for entry in node_entries:
                story.append(KeepTogether([p(entry["text"], "story"), Spacer(1, 3)]))
        else:
            story.append(p("No node-axis interpretation is available from this chart.", "small"))
        if chiron_entries:
            story.append(p("Chiron", "label"))
            for entry in chiron_entries:
                story.append(KeepTogether([p(entry["text"], "story"), Spacer(1, 3)]))
        else:
            story.append(p("No Chiron interpretation is available from this chart.", "small"))
        append_section_15_explanation("05F")

        # Start the combined synthesis on a clean page; it is a useful
        # reference panel and should not be stranded after the node reading.
        story.append(PageBreak())
        # 05G - Explain only configurations that meet explicit chart rules.
        story.extend(subsection(
            "05G", "Combined Planetary Configurations",
            "Groups appear only when the calculated chart meets the stated rule. Each finding is explained in chart-specific terms; none is a career score or outcome guarantee.",
        ))
        from .career_inferences import _HOUSE_AREAS, _ROLES, _SIGN_STYLE

        pattern_entries = [
            entry for entry in integration.get("paragraphs") or []
            if str(entry.get("id") or "").startswith(("story:rectangle-", "story:connected-rectangles-"))
        ]
        pattern_contents = [p("ASPECT PATTERN CHECKS", "label")]
        for entry in pattern_entries:
            pattern_contents.append(p(entry["text"], "story"))

        # A T-square is one opposition with a third point square to both ends.
        # Only already-calculated contacts inside the configured orb limits
        # enter `contacts`, so this check does not create new aspects.
        contact_lookup = {
            (frozenset((str(item.get("p1") or ""), str(item.get("p2") or ""))), str(item.get("type") or "").casefold()): item
            for item in contacts
        }
        t_squares = []
        seen_t_squares = set()
        for opposition in contacts:
            if str(opposition.get("type") or "").casefold() != "opposition":
                continue
            first, second = str(opposition.get("p1") or ""), str(opposition.get("p2") or "")
            candidates = {
                endpoint
                for item in contacts
                if str(item.get("type") or "").casefold() == "square"
                for endpoint in (str(item.get("p1") or ""), str(item.get("p2") or ""))
                if endpoint not in {first, second}
            }
            for apex in candidates:
                first_square = contact_lookup.get((frozenset((first, apex)), "square"))
                second_square = contact_lookup.get((frozenset((second, apex)), "square"))
                key = frozenset((first, second, apex))
                if first_square and second_square and len(key) == 3 and key not in seen_t_squares:
                    seen_t_squares.add(key)
                    t_squares.append((opposition, first_square, second_square, apex))

        if t_squares:
            pattern_contents.append(p("Calculated T-square pattern(s)", "diagram_bold"))
            for opposition, first_square, second_square, apex in t_squares:
                first, second = str(opposition.get("p1")), str(opposition.get("p2"))
                pattern_contents.append(p(
                    f"{first} opposite {second}, with both square to {apex}, forms a T-square in the included contacts. "
                    f"The opposition brings {first}'s and {second}'s themes into tension; {apex} is the shared point where those demands need coordinating. "
                    f"The measured links are: {_aspect_meaning(opposition)} {_aspect_meaning(first_square)} {_aspect_meaning(second_square)}",
                    "story",
                ))
        if not pattern_entries and not t_squares:
            pattern_contents.append(p(
                "The pattern check looks for a complete rectangle (two oppositions, two trines and two sextiles) or a T-square (one opposition and two squares to the same third point), using contacts already admitted by the configured orb rules. Neither pattern is complete here. This says nothing about the chart's overall promise; individual contacts are listed in 02C and explained in 05A.",
                "small",
            ))
        story.append(panel(pattern_contents, width, accent=True, fill=pale_blue, compact=True))

        traditional = [bodies[name] for name in classical_planets if name in bodies]
        stellium_groups = []
        for dimension, getter in (
            ("sign", lambda item: item.get("sign")),
            ("house", lambda item: item.get("house") if profile.get("house_data_available") else None),
        ):
            grouped: Dict[str, List[str]] = {}
            for item in traditional:
                value = getter(item)
                if value is not None and str(value):
                    grouped.setdefault(str(value), []).append(str(item.get("name")))
            for value, names in grouped.items():
                if len(names) >= 3:
                    label = "sign " + value if dimension == "sign" else "house " + value
                    stellium_groups.append((label, names))
        stellium_contents = [p("PLANETS SHARING A SIGN OR HOUSE", "label")]
        if stellium_groups:
            for label, names in stellium_groups:
                dimension, value = label.split(" ", 1)
                if dimension == "house":
                    try:
                        context = _HOUSE_AREAS.get(int(value))
                    except (TypeError, ValueError):
                        context = None
                    area_text = f"House {value} is associated here with {context}. " if context else f"The shared area is house {value}. "
                else:
                    context = _SIGN_STYLE.get(value)
                    area_text = f"{value} emphasizes {context}. " if context else f"The shared sign is {value}. "
                planet_themes = [
                    f"{name} brings {_ROLES[name][0]}" for name in names if name in _ROLES
                ]
                distinct_themes = "; ".join(planet_themes)
                stellium_contents.append(p(
                    f"{label.title()} groups {', '.join(names)}. {area_text}"
                    f"Their distinct work themes come together here: {distinct_themes}. "
                    "This is a concentration of chart symbolism, not proof of one occupation or a measure of ability.",
                    "body",
                ))
            stellium_contents.append(p("A group is counted when at least three of the seven traditional planets share the sign or house.", "small"))
        else:
            stellium_contents.append(p(
                "No sign or reliable house contains three or more of the seven traditional planets. The report therefore finds no concentration by this rule; individual placements and aspect links still matter.",
                "small",
            ))

        cycle_entries = [
            entry for entry in integration.get("paragraphs") or []
            if str(entry.get("id") or "").startswith("story:cycle-")
        ]
        dispositor_map = {
            name: RULERS.get(str(bodies[name].get("sign") or ""))
            for name in classical_planets
            if name in bodies and RULERS.get(str(bodies[name].get("sign") or ""))
        }
        rulership_cycles = []
        seen_cycles = set()
        for origin in dispositor_map:
            path = []
            current = origin
            while current in dispositor_map and current not in path:
                path.append(current)
                current = dispositor_map[current]
            if current in path:
                cycle = path[path.index(current):]
                cycle_key = frozenset(cycle)
                if cycle_key not in seen_cycles:
                    seen_cycles.add(cycle_key)
                    rulership_cycles.append(cycle)
        mutual_cycles = [cycle for cycle in rulership_cycles if len(cycle) == 2]
        longer_cycles = [cycle for cycle in rulership_cycles if len(cycle) >= 3]
        mutual_entries = [
            entry for entry in cycle_entries
            if "mutual reception" in str(entry.get("text") or "").casefold()
            and any(all(name in str(entry.get("text") or "") for name in cycle) for cycle in mutual_cycles)
        ]
        mutual_contents = [p("SIGN-RULER EXCHANGES AND LOOPS", "label")]
        if mutual_cycles:
            if mutual_entries:
                for entry in mutual_entries:
                    mutual_contents.append(p(entry["text"], "story"))
            else:
                mutual_contents.append(p(
                    "A two-planet mutual reception is present: each planet occupies a sign traditionally ruled by the other. This exchange connects their chart themes; it is not a success score.",
                    "small",
                ))
        else:
            mutual_contents.append(p(
                "No two-planet mutual reception is identified. This requires each planet to occupy a sign traditionally ruled by the other; it is different from a longer chain of sign rulers.",
                "small",
            ))
        if longer_cycles:
            for cycle in longer_cycles:
                cycle_set = set(cycle)
                entry = next((
                    candidate for candidate in cycle_entries
                    if all(name in str(candidate.get("text") or "") for name in cycle_set)
                    and any(word in str(candidate.get("text") or "").casefold() for word in ("chain", "loop"))
                ), None)
                if entry:
                    mutual_contents.append(p(entry["text"], "small"))
                else:
                    route = " -> ".join([*cycle, cycle[0]])
                    themes = "; ".join(
                        f"{name}: {_ROLES[name][0]}" for name in cycle if name in _ROLES
                    )
                    mutual_contents.append(p(
                        f"A longer sign-rulership cycle is {route}. The chain returns to its starting point rather than ending with one final planet. It connects these chart themes: {themes}. This is a dependency pattern, not a career result.",
                        "small",
                    ))
        else:
            mutual_contents.append(p("No longer three-or-more-planet sign-rulership loop is present in the seven traditional planets.", "small"))
        half_width = width / 2
        card_width = half_width - 12
        paired_cards = Table(
            [[
                panel(stellium_contents, card_width, fill=paper, compact=True),
                panel(mutual_contents, card_width, fill=paper, compact=True),
            ]],
            colWidths=[half_width, half_width],
            hAlign="LEFT",
        )
        paired_cards.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(paired_cards)

        aspect_groups = (
            ("Cooperative links", {"trine", "sextile"}, "Trines and sextiles are read as easier or cooperative connections; a sextile still needs deliberate use."),
            ("Combined functions", {"conjunction"}, "A conjunction brings two planetary themes together; it does not make them identical."),
            ("Links needing coordination", {"square", "opposition", "quincunx", "inconjunct"}, "Squares, oppositions and quincunxes describe themes that need balancing or adjustment; they are not automatic failures."),
        )
        relationship_rows = [[p("HOW THE LINKS RELATE", "label"), p("CHART EXAMPLES AND THEIR MEANING", "label")]]
        relevance_rank = {"High": 0, "Moderate": 1, "Supplementary": 2}
        for label, types, description in aspect_groups:
            selected = [item for item in contacts if str(item.get("type") or "").casefold() in types]
            selected.sort(key=lambda item: (
                relevance_rank.get(_aspect_career_relevance(item, chart, profile), 3),
                float(item.get("orb", float("inf"))),
            ))
            examples = [
                str(item.get("p1")) + " " + str(item.get("type") or "").capitalize() + " " + str(item.get("p2")) + ": " + _aspect_meaning(item)
                for item in selected[:2]
            ]
            example_text = description + (" Examples: " + " ".join(examples) if examples else " No included contacts in this group.")
            relationship_rows.append([
                p(label, "diagram_bold"),
                p(example_text, "small"),
            ])
        story.extend([
            p("HOW ASPECT LINKS WORK TOGETHER", "label"),
            reference_table(relationship_rows, [width * 0.32, width * 0.68]),
            p("Examples are selected by the report's existing Career Link label (High, then Moderate, then Supplementary), with smaller orb first within each label. Section 02C lists every contact, orb and natal phase; 05A adds each contact's meaning and Career Link label. Aspect geometry describes how chart themes relate; it does not rate the person or predict an outcome.", "small"),
        ])
        append_section_15_explanation("05G")

    def append_western_career_path_comparison(section: Dict[str, Any], intro: List[Any]) -> None:
        """Compare work structures using the report's calculated Western chart."""
        from .career_pathways import (
            western_career_path_context,
            western_career_path_overview_context,
        )

        chart = forecast.get("career_chart") or {}
        profile = forecast.get("career_profile") or {}
        comparison_header = report.get("header") or forecast.get("header") or {}
        house_system_key = re.sub(
            r"[^a-z0-9]+", "", str(comparison_header.get("house_system") or "").casefold()
        )
        western_whole_sign = (
            str(comparison_header.get("system") or "").casefold() == "western"
            and house_system_key == "wholesign"
        )
        house_data = bool(profile.get("house_data_available"))
        body_names = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto")
        bodies = {
            str(item.get("name")): item
            for item in chart.get("bodies") or []
            if isinstance(item, dict) and item.get("name")
                and item.get("calculation_status") != "unavailable"
        }
        house_sections = profile.get("career_houses") or {}
        house_area_labels = {
            2: "income and resources", 3: "communication and everyday learning",
            4: "home and private foundations",
            6: "daily work and service", 7: "clients and partnerships",
            8: "shared resources and significant changes",
            9: "advanced learning and wider reach",
            10: "career and public role", 11: "teams, networks and rewards",
            12: "work behind the scenes, overseas links or obligations to others",
        }
        if western_whole_sign:
            house_area_labels[1] = "personal approach and initiative"
            house_area_labels[4] = "home, support and security"

        def house_definition(number: int) -> Dict[str, Any]:
            definition = house_sections.get(str(number)) or house_sections.get(number)
            if isinstance(definition, dict):
                return definition
            fallback_key = {
                2: "second_house", 6: "sixth_house", 7: "seventh_house",
                9: "ninth_house", 10: "tenth_house", 11: "eleventh_house",
            }.get(number)
            fallback = profile.get(fallback_key) if fallback_key else None
            return fallback if isinstance(fallback, dict) else {}

        def panel_grid(cards: List[tuple[str, str]]) -> Table:
            column_width = width / 2
            card_width = column_width - 10
            rows = []
            for index in range(0, len(cards), 2):
                left_title, left_text = cards[index]
                left = panel([p(left_title, "label"), p(left_text, "small")], card_width, fill=paper, compact=True)
                if index + 1 < len(cards):
                    right_title, right_text = cards[index + 1]
                    right = panel([p(right_title, "label"), p(right_text, "small")], card_width, fill=paper, compact=True)
                else:
                    right = ""
                rows.append([left, right])
            grid = Table(rows, colWidths=[column_width, column_width], hAlign="LEFT")
            grid.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            return grid

        tenth = profile.get("tenth_house") or {}
        tenth_ruler = tenth.get("ruler") or {}
        overview = western_career_path_overview_context(forecast, report)
        supportive_contacts = overview.get("supportive_contacts") or []
        qualifying_contacts = overview.get("qualifying_contacts") or []
        llm_balance = report.get("section_05_llm_evidence_balance") or {}
        llm_synthesis = report.get("section_05_llm_reader_synthesis")
        reader_context = " ".join(str(item) for item in report.get("professional_context") or [])
        job_search_context = any(
            marker in reader_context.casefold()
            for marker in ("unemployed", "searching for a job", "preferred path: job", "job search")
        )

        def placement_work_area(name: str) -> str | None:
            body = bodies.get(name) or {}
            raw_house = body.get("house")
            if not str(raw_house or "").isdigit():
                return None
            return house_area_labels.get(int(raw_house), f"house {raw_house}")

        def balance_copy(key: str, contacts: List[Dict[str, Any]]) -> str:
            generated = llm_balance.get(key)
            if isinstance(generated, str) and generated.strip():
                return generated.strip()
            if key == "supportive":
                career_area = placement_work_area(str(tenth_ruler.get("name") or "")) if isinstance(tenth_ruler, dict) else None
                if career_area and any(word in career_area for word in ("teams", "networks")):
                    task_text, chart_theme = "team coordination and shared goals", "teams and networks"
                elif career_area and "communication" in career_area:
                    task_text, chart_theme = "explaining information and coordinating communication", "communication"
                elif career_area and "clients" in career_area:
                    task_text, chart_theme = "client contact and clear agreements", "clients and agreements"
                elif career_area and "behind the scenes" in career_area:
                    task_text, chart_theme = "focused support and clear ownership of work", "behind-the-scenes responsibilities"
                elif career_area:
                    task_text, chart_theme = career_area, career_area
                else:
                    task_text, chart_theme = "tasks that match your experience and current openings", "a broad work theme"
                direction = "For your job search, prioritize" if job_search_context else "When comparing roles, prioritize"
                daily_ruler = house_definition(6).get("ruler") or {} if house_data else {}
                daily_name = str(daily_ruler.get("name") or "") if isinstance(daily_ruler, dict) else str(daily_ruler or "")
                daily_area = placement_work_area(daily_name) if daily_name else None
                daily_note = (
                    "Daily work also links with communication and learning. "
                    if daily_area and "communication" in daily_area else ""
                )
                return (
                    f"{direction} roles involving {task_text}. The chart links career direction with {chart_theme}. "
                    f"{daily_note}Compare the actual duties with your experience and available openings; use this as a search filter, not proof of fit."
                )
            else:
                why = []
                income_ruler = house_definition(2).get("ruler") or {}
                income_name = str(income_ruler.get("name") or "") if isinstance(income_ruler, dict) else str(income_ruler or "")
                income_area = placement_work_area(income_name) if income_name else None
                if income_area:
                    if "behind the scenes" in income_area:
                        why.append("The chart links income themes with behind-the-scenes work, so ask how contribution will be recognized and paid.")
                    else:
                        why.append(f"The chart connects income themes with {income_area}, so confirm the pay arrangement.")
                relevant = [item for item in contacts if "Midheaven" in {str(item.get("p1") or ""), str(item.get("p2") or "")}]
                if relevant:
                    why.append(_aspect_meaning(relevant[0]))
                context_note = " ".join(why) or "Reliable house-based context is unavailable."
                return (
                    "Before accepting, confirm pay and how your work will be recognized; put role scope and decision rights in writing. "
                    + context_note + " Treat this as a negotiation check, not a prediction that something will go wrong."
                )

        def synthesis_copy() -> str:
            if isinstance(llm_synthesis, str) and llm_synthesis.strip():
                return llm_synthesis.strip()
            career_area = placement_work_area(str(tenth_ruler.get("name") or "")) if isinstance(tenth_ruler, dict) else None
            daily_ruler = house_definition(6).get("ruler") or {} if house_data else {}
            daily_name = str(daily_ruler.get("name") or "") if isinstance(daily_ruler, dict) else str(daily_ruler or "")
            daily_area = placement_work_area(daily_name) if daily_name else None
            if not house_data:
                return (
                    "For your job search, start by testing roles against the tasks you already know how to do and the openings available now. "
                    "Reliable birth-time house data is not available here, so this chart cannot ground a specific work-pattern suggestion. "
                    "Use actual duties, pay, supervision and growth opportunities to compare offers; the chart cannot establish aptitude or hiring prospects."
                )
            if western_whole_sign:
                if career_area and any(word in career_area for word in ("teams", "networks")):
                    direction = "roles where communication helps a team coordinate shared goals"
                elif career_area and "communication" in career_area:
                    direction = "roles built around explaining information and coordinating communication"
                elif career_area and "clients" in career_area:
                    direction = "roles involving client contact and clear agreements"
                elif career_area and "behind the scenes" in career_area:
                    direction = "roles combining focused support with clear ownership of work"
                else:
                    direction = "roles whose core tasks match your experience and current openings"
                career_link = (
                    f"The 10th-house ruler links career themes with {career_area}"
                    if career_area else "The career-house ruler gives a broad symbolic theme"
                )
                daily_link = (
                    f"the 6th-house ruler links daily work with {daily_area}"
                    if daily_area else "the chart does not provide a reliable daily-work house link"
                )
                preference = "For your stated job search, first test " if job_search_context else "As a work-pattern hypothesis, test "
                return (
                    preference + direction + ". " + career_link + ", while " + daily_link + ". "
                    "Use those themes to decide what to ask about in real openings; compare the actual duties with your experience and needs. "
                    "They are search prompts, not proof of fit or a prediction of hiring."
                )
            if career_area and any(word in career_area for word in ("teams", "networks")):
                direction = "roles where communication helps a team coordinate shared goals"
                career_link = "The career ruler connects public work with teams and networks"
            elif career_area and "communication" in career_area:
                direction = "roles built around explaining information and coordinating communication"
                career_link = "The career ruler connects public work with communication"
            elif career_area and "clients" in career_area:
                direction = "roles involving client contact and clear agreements"
                career_link = "The career ruler connects public work with clients and agreements"
            elif career_area and "behind the scenes" in career_area:
                direction = "roles combining focused support with clear ownership of work"
                career_link = "The career ruler connects public work with behind-the-scenes responsibilities"
            else:
                direction = "roles whose core tasks match your experience and current openings"
                career_link = "The available career-house ruler gives a broad symbolic theme, not an occupation"
            daily_link = (
                "Daily work and learning also connect through communication."
                if daily_area and "communication" in daily_area
                else f"The daily-work ruler connects routines with {daily_area}."
                if daily_area else "The daily-work connection cannot be read from the available chart data."
            )
            preference = "For your stated job search, " if job_search_context else "As a first work-pattern hypothesis, "
            return (
                preference + f"test {direction}. {career_link}; {daily_link} "
                "Use this as a filter for duties to investigate, not as proof that you are qualified or that a role will be available. "
                "Compare real openings with your experience, and clarify pay, recognition and decision authority before accepting an offer."
            )

        balance_cards = [
            ("WHAT TO PRIORITIZE IN YOUR SEARCH", balance_copy("supportive", supportive_contacts)),
            ("WHAT TO CLARIFY BEFORE ACCEPTING", balance_copy("qualifying", qualifying_contacts)),
        ]

        angular = [
            name for name in body_names
            if house_data and name in bodies and str(bodies[name].get("house") or "").isdigit()
            and int(bodies[name]["house"]) in {1, 4, 7, 10}
        ]
        angular_note = None
        if angular:
            angular_areas = list(dict.fromkeys(
                house_area_labels.get(int(bodies[name]["house"]), "public or private foundations")
                for name in angular
            ))
            angular_references = []
            for name in angular:
                body = bodies[name]
                location = name + (" in " + str(body.get("sign")) if body.get("sign") else "")
                location += ", house " + str(body["house"])
                angular_references.append(location)
            if western_whole_sign:
                area_sentence = (
                    f"These placements bring {angular_areas[0]} into focus."
                    if len(angular_areas) == 1 else
                    "These placements bring several chart areas into focus: "
                    + "; ".join(angular_areas) + "."
                )
                angular_note = (
                    ("Angular placement: " if len(angular) == 1 else "Angular placements: ")
                    + "; ".join(angular_references)
                    + ". " + area_sentence + " "
                    "When comparing jobs, check how the role's routine, setting and support fit your real needs; the chart cannot determine those needs."
                )
            else:
                angular_note = (
                    ("Angular placement: " if len(angular) == 1 else "Angular placements: ")
                    + "; ".join(angular_references) + (" makes " if len(angular) == 1 else " make ")
                    + " and ".join(angular_areas)
                    + " a prominent symbolic theme. When comparing jobs, consider whether the schedule and location support your needs outside work; the chart cannot tell us what those needs are."
                )

        def placement_reference(name: str) -> str:
            body = bodies.get(name) or {}
            place = name
            if body.get("sign"):
                place += " in " + str(body["sign"])
            if house_data and str(body.get("house") or "").isdigit():
                place += ", house " + str(body["house"])
            return place

        chart_anchor_rows: List[List[Any]] = []
        mc_ruler_data = profile.get("midheaven_ruler") or {}
        mc_ruler_name = str(mc_ruler_data.get("name") or "") if isinstance(mc_ruler_data, dict) else str(mc_ruler_data or "")
        mc_sign = str(profile.get("midheaven_sign") or "")
        tenth_sign = str(tenth.get("sign") or "") if isinstance(tenth, dict) else ""
        if mc_sign or tenth_sign:
            mc_ruler_place = placement_reference(mc_ruler_name) if mc_ruler_name else "ruler unavailable"
            tenth_ruler_place = placement_reference(str(tenth_ruler.get("name") or "")) if isinstance(tenth_ruler, dict) and tenth_ruler.get("name") else "ruler unavailable"
            if mc_ruler_name and isinstance(tenth_ruler, dict) and mc_ruler_name == str(tenth_ruler.get("name") or ""):
                public_text = (
                    f"Midheaven angle (public role): {mc_sign or 'sign unavailable'}, ruled by {mc_ruler_place}. "
                    f"The separate 10th-house career cusp starts in {tenth_sign or 'an unavailable sign'} and shares that ruler. "
                    "This connects both career references with the ruler's sign and house themes."
                )
            else:
                public_text = (
                    f"Midheaven angle (public role): {mc_sign or 'sign unavailable'}, ruled by {mc_ruler_place}. "
                    f"The separate 10th-house career cusp starts in {tenth_sign or 'an unavailable sign'}, ruled by {tenth_ruler_place}. "
                    "These are related but distinct career references."
                )
            chart_anchor_rows.append([p("PUBLIC DIRECTION", "label"), p(public_text, "small")])

        sixth_ruler = house_definition(6).get("ruler") or {}
        ninth_ruler = house_definition(9).get("ruler") or {}
        sixth_ruler_name = str(sixth_ruler.get("name") or "") if isinstance(sixth_ruler, dict) else str(sixth_ruler or "")
        ninth_ruler_name = str(ninth_ruler.get("name") or "") if isinstance(ninth_ruler, dict) else str(ninth_ruler or "")
        if sixth_ruler_name and sixth_ruler_name == ninth_ruler_name:
            work_sign = str(house_definition(6).get("sign") or "")
            ninth_sign = str(house_definition(9).get("sign") or "")
            ruler_work_area = placement_work_area(sixth_ruler_name)
            daily_text = (
                f"The 6th house (daily work) starts in {work_sign or 'an unavailable sign'} and the 9th (wider learning) in {ninth_sign or 'an unavailable sign'}; "
                f"both are ruled by {placement_reference(sixth_ruler_name)}. "
                + (f"This links routines and learning with the placement's own themes of {ruler_work_area}."
                   if ruler_work_area else
                   "This links routines and learning with the ruler's placement and other chart contacts.")
            )
            chart_anchor_rows.append([p("DAILY WORK AND LEARNING", "label"), p(daily_text, "small")])

        income_ruler = house_definition(2).get("ruler") or {}
        income_ruler_name = str(income_ruler.get("name") or "") if isinstance(income_ruler, dict) else str(income_ruler or "")
        seventh_ruler = house_definition(7).get("ruler") or {}
        eighth_ruler = house_definition(8).get("ruler") or {}
        seventh_ruler_name = str(seventh_ruler.get("name") or "") if isinstance(seventh_ruler, dict) else str(seventh_ruler or "")
        eighth_ruler_name = str(eighth_ruler.get("name") or "") if isinstance(eighth_ruler, dict) else str(eighth_ruler or "")
        if income_ruler_name or (seventh_ruler_name and seventh_ruler_name == eighth_ruler_name):
            income_sign = str(house_definition(2).get("sign") or "")
            income_text = (
                f"Income/resources: 2nd-house cusp {income_sign or '(sign unavailable)'}, ruled by {placement_reference(income_ruler_name)}. "
                if income_ruler_name else "Income/resources: the 2nd-house ruler is unavailable. "
            )
            if seventh_ruler_name and seventh_ruler_name == eighth_ruler_name:
                income_text += (
                    f"The 7th-house client/partnership and 8th-house shared-resource themes share {placement_reference(seventh_ruler_name)}. "
                    "In practice, clarify pay, recognition, responsibilities and decision rights in writing."
                )
            else:
                income_text += "Clarify pay, recognition and role responsibilities in writing."
            chart_anchor_rows.append([p("PAY AND AGREEMENTS", "label"), p(income_text, "small")])

        mc_contacts = [
            item for item in [*supportive_contacts, *qualifying_contacts]
            if "Midheaven" in {str(item.get("p1") or ""), str(item.get("p2") or "")}
        ]
        if mc_contacts:
            contact_notes = []
            for item in mc_contacts[:2]:
                orb = item.get("orb")
                orb_text = f" (orb {float(orb):.2f}°)" if isinstance(orb, (int, float)) else ""
                contact_name = (
                    f"{item.get('p1')} {str(item.get('type') or '').title()} {item.get('p2')}: "
                )
                contact_notes.append(contact_name + _aspect_meaning(item) + orb_text)
            chart_anchor_rows.append([
                p("MIDHEAVEN CONTACTS", "label"),
                p(" ".join(contact_notes) + " These describe symbolic themes to discuss, not measured career scores.", "small"),
            ])
        if angular_note:
            chart_anchor_rows.append([p("ANGULAR PLANET", "label"), p(angular_note, "small")])

        chart_anchor_table = None
        if chart_anchor_rows:
            chart_anchor_table = Table(
                chart_anchor_rows,
                colWidths=[width * 0.25, width * 0.75],
                hAlign="LEFT",
                splitByRow=1,
            )
            chart_anchor_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (0, -1), pale_blue),
                ("ROWBACKGROUNDS", (1, 0), (1, -1), [paper, colors.white]),
                ("GRID", (0, 0), (-1, -1), 0.35, line),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))

        story.extend([
            PageBreak(),
            *intro,
            p("THE PRACTICAL TAKEAWAY", "label"),
            panel([p(synthesis_copy(), "body")], width, fill=paper, compact=True),
            p("CHART PLACEMENTS BEHIND THIS READING", "label"),
            p("These selected anchors show how the reading follows from the chart; they are context, not a ranking.", "small"),
            *([chart_anchor_table] if chart_anchor_table is not None else []),
            p("WHAT TO DO WITH THAT READING", "label"),
            panel_grid(balance_cards),
        ])

        promotion_panel = promotion_objective_panel(_promotion_objective_evidence(report))
        if promotion_panel:
            story.extend([Spacer(1, 5), *promotion_panel])

        path_specs = western_career_path_context(forecast, report)
        path_heading = [
            Spacer(1, 7),
            p("COMPARE FOUR PROFESSIONAL PATHS", "label"),
            p("Each card describes a different work structure. Use the chart reading to identify questions to test; compare the actual duties and authority in each opening.", "small"),
        ]
        path_flowables = []
        path_width = width / 2 - 10
        path_fallbacks = {
            "specialist": "Compare this path with roles that reward deep expertise, accurate communication and clear ownership of quality. Check whether the work includes focused time, useful feedback and a real learning route; the chart cannot establish your current expertise.",
            "management": "Compare the responsibility for people, priorities and delivery with the authority the role actually grants. Check that staffing, time and decision rights match the outcomes you would own; the chart does not establish leadership ability.",
            "executive_leadership": "Separate title and visibility from real authority. Check whether budget, governance, decision rights and organizational support match the outcomes attached to the role; the chart cannot tell whether you will attain or succeed in this position.",
            "independent_business": "This path makes customer demand, pricing, costs and cash flow part of the daily work. Test those with real customer and financial evidence before committing money; the chart does not establish market demand or business viability.",
        }
        for start in range(0, len(path_specs), 2):
            row = []
            for spec in path_specs[start:start + 2]:
                path_readings = report.get("section_05_llm_interpretations") or {}
                chart_reading = path_readings.get(spec["id"])
                if not isinstance(chart_reading, str) or not chart_reading.strip():
                    chart_reading = path_fallbacks.get(spec["id"], "Use this as a work-structure comparison, not a chart-based ranking.")
                card = panel([
                    p(spec["title"], "subheading"),
                    p("This path involves: " + spec["work"], "body"),
                    p("What to consider: " + chart_reading, "small"),
                    p("What to verify: " + spec["test"], "small"),
                ], path_width, fill=paper, compact=True)
                row.append(card)
            if len(row) == 1:
                row.append("")
            table = Table([row], colWidths=[width / 2, width / 2], hAlign="LEFT")
            table.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            path_flowables.append(table)
        if path_flowables:
            story.append(KeepTogether([*path_heading, path_flowables[0]]))
            story.extend(path_flowables[1:])
        else:
            story.extend(path_heading)

        if section.get("paragraphs"):
            story.append(KeepTogether([
                p("OTHER CALCULATED CAREER THEMES", "label"),
                *(p(entry.get("text") or "", "story") for entry in section["paragraphs"]),
                Spacer(1, 5),
            ]))
        else:
            for card in section.get("cards") or []:
                story.append(panel([
                    p(card.get("title") or "Career theme", "subheading"),
                    p(card.get("interpretation") or "No interpretation is available.", "body"),
                    p(card.get("career_implication") or "Compare this theme with actual role responsibilities.", "small"),
                ], width, fill=paper, compact=True))
                story.append(Spacer(1, 4))

    for section in sections:
        report_header = report.get("header") or forecast.get("header") or {}
        report_system = str(report_header.get("system") or "").casefold()
        if is_vedic and section.get("id") in {"04", "05", "06", "07"}:
            if not story or not isinstance(story[-1], PageBreak):
                story.append(PageBreak())
        if report_system == "western" and section.get("group") in {"nodes", "chiron", "integration"}:
            # These story chapters are rendered in the detailed 05F, 05C-05G
            # analysis immediately after 03B. Keep their source paragraphs in
            # career_story so Section 05 can reuse them, but do not print a
            # second copy later in the report.
            continue
        title = section["title"]
        deck = section["deck"]
        if section["id"] == "05" and report_system == "western":
            title = "Career Paths, Leadership and Professional Growth"
            deck = "Compare specialist, management, executive leadership and independent-business paths against the chart's public-role themes and real work responsibilities."
        if section["id"] == "04" and report_system == "vedic":
            title = "Professional Identity, Strengths and Working Style"
            deck = "How planetary placements relate to decision-making, communication, authority, leadership, collaboration and execution."
        if section["id"] == "03" and report_system == "western":
            title = "Professional Identity, Strengths and Working Style"
            story.append(PageBreak())
            intro = heading("04", title, deck)
        elif section["id"] in {"03A", "03B"} and report_system == "western":
            # These remain meaningful subsection titles within Section 04;
            # the former chapter numbers are internal source IDs only.
            intro = [p(section["title"], "subheading"), p(deck, "small"), Spacer(1, 5)]
        elif section["id"] == "05" and report_system == "western":
            intro = heading("06", title, deck)
        elif section["id"] == "06" and report_system == "western":
            intro = heading("07", title, deck)
        else:
            intro = heading(section["id"], title, deck)
        if section["id"] == "05" and report_system == "vedic" and section.get("group") == "vedic_analysis":
            story.extend(intro)

            def append_vedic_analysis_card(card: Dict[str, Any], *, group: str) -> None:
                card_title = str(card.get("title") or "Calculated chart factor")
                contents = [p(card_title, "subheading")]
                if group == "yogas":
                    if str(card.get("id") or "").endswith(":neecha_bhanga"):
                        contents.append(p("SELECTED CANCELLATION CONDITION", "label"))
                    elif card.get("status") == "partial":
                        contents.append(p("PARTIAL UNDER THE SELECTED RULES", "label"))
                    else:
                        contents.append(p("COMPLETE UNDER THE SELECTED RULES", "label"))
                interpretation = (
                    card.get("llm_interpretation") or card.get("interpretation")
                    or "No interpretation is available for this calculated factor."
                )
                contents.append(p(interpretation, "body"))
                implication = card.get("llm_career_implication") or card.get("career_implication")
                if implication:
                    contents.append(p("Career reading: " + str(implication), "small"))
                if card.get("watchpoint"):
                    contents.append(p("Keep in view: " + str(card["watchpoint"]), "small"))
                if card.get("basis"):
                    contents.append(p("Calculated basis: " + str(card["basis"]), "small"))
                story.append(panel(contents, width, fill=paper, compact=True))
                story.append(Spacer(1, 4))

            for subsection_index, subsection in enumerate(section.get("subsections") or []):
                if subsection_index:
                    story.append(PageBreak())
                story.append(p(subsection["id"] + " / " + subsection["title"].upper(), "label"))
                story.append(p(subsection.get("intro") or "", "small"))
                if subsection.get("warning"):
                    story.append(panel([
                        p("BIRTH-TIME RELIABILITY", "label"),
                        p(subsection["warning"], "small"),
                    ], width, fill=pale_blue, compact=True))
                    story.append(Spacer(1, 4))
                condition_rows = subsection.get("condition_rows") or []
                if condition_rows:
                    rows = [[p("PLANET", "label"), p("D1 WORK THEME", "label"), p("CALCULATED CONDITION AND MEANING", "label")]]
                    rows.extend([
                        [p(row["planet"], "diagram_bold"), p(row["theme"], "small"), p(row["conditions"], "small")]
                        for row in condition_rows
                    ])
                    table = Table(rows, colWidths=[width * 0.14, width * 0.24, width * 0.62], repeatRows=1, splitByRow=1)
                    table.setStyle(TableStyle([
                        ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                        ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]))
                    story.append(table)
                    story.append(Spacer(1, 5))
                for card in subsection.get("cards") or []:
                    card_group = {
                        "05A": "combinations", "05C": "nakshatras",
                        "05D": "divisional", "05E": "yogas",
                    }.get(subsection["id"], subsection["id"])
                    append_vedic_analysis_card(card, group=card_group)
                if subsection["id"] == "05F":
                    anchor_cards = subsection.get("anchor_cards") or []
                    if anchor_cards:
                        story.append(p("D1 CAREER ANCHOR", "subheading"))
                        for card in anchor_cards:
                            append_vedic_analysis_card(card, group="synthesis")
                    story.append(p("WHERE EVIDENCE CONVERGES", "subheading"))
                    for item in subsection.get("convergence") or []:
                        story.append(p(item, "body"))
                    story.append(p("WHAT QUALIFIES OR CONFLICTS", "subheading"))
                    for item in subsection.get("qualifications") or []:
                        story.append(p(item, "body"))
            if section.get("supplementary_cards"):
                story.append(PageBreak())
                story.append(p("SUPPLEMENTARY MODERN SYMBOLISM", "label"))
                story.append(p(
                    "These modern symbolic interpretations are kept separate from the classical Vedic assessment and do not change its conclusions.",
                    "small",
                ))
                for card in section["supplementary_cards"]:
                    append_vedic_analysis_card(card, group="supplementary")
            continue
        if section["id"] == "04" and report_system == "vedic":
            story.extend(intro)
            category_plan = [
                ("DECISION-MAKING AND COMMUNICATION", {"mercury", "jupiter"}),
                ("AUTHORITY AND LEADERSHIP", {"sun", "saturn"}),
                ("COLLABORATION", {"venus", "moon"}),
                ("EXECUTION", {"mars"}),
            ]
            categorized = {name: [] for name in ("mercury", "jupiter", "sun", "saturn", "venus", "moon", "mars")}
            additional_cards = []
            for card in section.get("cards") or []:
                identity = str(card.get("id") or "").casefold()
                planet_name = identity.removeprefix("planet:")
                if planet_name not in categorized:
                    title_match = re.match(r"\s*([a-z]+)\b", str(card.get("title") or ""), re.IGNORECASE)
                    planet_name = title_match.group(1).casefold() if title_match else ""
                if planet_name in categorized:
                    categorized[planet_name].append(card)
                else:
                    additional_cards.append(card)

            for category_title, planet_names in category_plan:
                category_cards = [
                    card for planet_name in ("mercury", "jupiter", "sun", "saturn", "venus", "moon", "mars")
                    if planet_name in planet_names
                    for card in categorized[planet_name]
                ]
                if not category_cards:
                    continue
                category_flowables = [p(category_title, "subheading")]
                for card in category_cards:
                    contents = [p(card.get("title") or "Planetary influence", "subheading")]
                    if card.get("status") == "partial":
                        contents.append(p("PARTIAL FORMATION", "label"))
                    contents.append(p(
                        card.get("llm_interpretation") or card.get("interpretation")
                        or "No interpretation is available for this calculated position.",
                        "body",
                    ))
                    implication = card.get("llm_career_implication") or card.get("career_implication")
                    if implication:
                        contents.append(p("Career implication: " + implication, "body"))
                    if card.get("watchpoint"):
                        contents.append(p("Keep in view: " + card["watchpoint"], "small"))
                    if card.get("basis"):
                        contents.append(p("Basis: " + card["basis"], "small"))
                    block = panel(contents, width, fill=paper, compact=True)
                    category_flowables.extend([block, Spacer(1, 4)])
                story.append(KeepTogether(category_flowables))

            if additional_cards:
                story.append(p("OTHER PLANETARY WORK THEMES", "subheading"))
                for card in additional_cards:
                    contents = [p(card.get("title") or "Planetary influence", "subheading")]
                    contents.append(p(
                        card.get("llm_interpretation") or card.get("interpretation")
                        or "No interpretation is available for this calculated position.",
                        "body",
                    ))
                    implication = card.get("llm_career_implication") or card.get("career_implication")
                    if implication:
                        contents.append(p("Career implication: " + implication, "body"))
                    if card.get("watchpoint"):
                        contents.append(p("Keep in view: " + card["watchpoint"], "small"))
                    if card.get("basis"):
                        contents.append(p("Basis: " + card["basis"], "small"))
                    story.append(panel(contents, width, fill=paper, compact=True))
                    story.append(Spacer(1, 4))
            continue
        if section["id"] == "06" and report_system == "vedic":
            story.extend(intro)
            direction = section.get("preferred_direction_evidence") or {}
            promotion_evidence = _promotion_objective_evidence(report)
            direction_contents = [
                p("CHART EVIDENCE FOR YOUR STATED DIRECTION" if direction.get("preferred") not in {None, "Not specified"} else "GENERAL CHART CONTEXT", "label"),
                p(str(direction.get("preferred") or "Not specified"), "subheading"),
            ]
            if direction.get("mapped_category"):
                direction_contents.extend([
                    p("MAPPED CAREER CATEGORY", "label"),
                    p(str(direction["mapped_category"]), "body"),
                ])
            direction_contents.extend([
                p(str(direction.get("summary") or "No preference-specific assessment is available."), "body"),
                p(str(direction.get("scope_note") or "No preferred career route was supplied for a direction-specific comparison."), "small"),
            ])
            support = direction.get("supporting") or []
            qualifiers = direction.get("qualifying") or []
            if promotion_evidence:
                direction_contents.append(p(
                    "The factor cards below separate professional growth from leadership scope and recognition.",
                    "small",
                ))
                direction_contents.append(p(
                    "These traditional comparisons do not measure ability, readiness or promotion outcomes. An inconclusive result does not rule out the stated direction.",
                    "small",
                ))
            else:
                factor_cells = []
                for title, items in (("SUPPORTING FACTORS", support), ("QUALIFYING FACTORS", qualifiers)):
                    contents = [p(title, "label")]
                    if items:
                        contents.extend(p("- " + str(item), "small") for item in items)
                    elif direction.get("assessment_available"):
                        contents.append(p("No factor in this group met the traditional comparison criteria.", "small"))
                    elif direction.get("preferred") == "Not specified":
                        contents.append(p("No preferred direction was supplied for a route-specific comparison.", "small"))
                    else:
                        contents.append(p("A chart comparison for this direction is unavailable.", "small"))
                    factor_cells.append(panel(contents, width / 2 - 4, fill=paper, compact=True))
                direction_contents.extend([
                    Table([factor_cells], colWidths=[width / 2, width / 2], hAlign="LEFT"),
                    p("These traditional comparisons do not measure ability, readiness, hiring prospects or business success. An inconclusive result does not rule out the stated direction.", "small"),
                ])
            story.append(panel(direction_contents, width, accent=True, fill=pale_blue, compact=True))
            story.append(Spacer(1, 5))
            if promotion_evidence:
                story.extend(promotion_objective_panel(promotion_evidence))
                story.append(Spacer(1, 5))

            story.append(p("COMPARE FOUR PROFESSIONAL PATHS", "label"))
            story.append(p(
                "These are work-structure comparisons, not a chart-based ranking. Compare the stated direction with experience, qualifications, decision rights, support and financial constraints.",
                "small",
            ))
            path_cards = section.get("route_options") or []
            path_rows = []
            for start in range(0, len(path_cards), 2):
                cells = []
                for path in path_cards[start:start + 2]:
                    cells.append(panel([
                        p(path.get("title") or "Career path", "subheading"),
                        p("Work focus: " + str(path.get("focus") or ""), "body"),
                        p("Trade-off: " + str(path.get("tradeoff") or ""), "small"),
                        p("Check: " + str(path.get("check") or ""), "small"),
                    ], width / 2 - 5, fill=paper, compact=True))
                if len(cells) == 1:
                    cells.append("")
                path_rows.append(cells)
            if path_rows:
                route_table = Table(path_rows, colWidths=[width / 2, width / 2], hAlign="LEFT")
                route_table.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(route_table)

            if section.get("cards"):
                represented = set(direction.get("assessment_archetype_ids") or []) if direction.get("assessment_available") else set()
                additional_cards = [
                    card for card in section.get("cards") or []
                    if not any(str(card.get("id") or "").endswith(":" + archetype_id) for archetype_id in represented)
                ]
                if additional_cards:
                    cards_label = (
                        "ADDITIONAL CHART THEMES"
                        if represented else "CHART EVIDENCE FOR EMPLOYMENT AND INDEPENDENT WORK"
                    )
                    story.append(p(cards_label, "label"))
                for card in additional_cards:
                    story.append(panel([
                        p(card.get("title") or "Career path", "subheading"),
                        p(card.get("llm_interpretation") or card.get("interpretation") or "No interpretation is available.", "body"),
                        p(card.get("llm_career_implication") or card.get("career_implication") or "Compare this theme with actual role responsibilities.", "small"),
                        *([p("Calculated basis: " + str(card.get("basis")), "small")] if card.get("basis") else []),
                    ], width, fill=paper, compact=True))
                    story.append(Spacer(1, 4))
            continue
        if section["id"] == "07" and report_system == "vedic":
            story.extend(intro)
            if not section.get("house_data_available"):
                story.append(panel([
                    p("HOUSE PLACEMENTS NOT AVAILABLE", "label"),
                    p("House-specific chart links are omitted because reliable birth-time house data is unavailable. The practical checks below remain useful for comparing real work options.", "small"),
                ], width, fill=pale_blue, compact=True))
                story.append(Spacer(1, 5))
            for topic in section.get("topic_groups") or []:
                story.append(p(topic.get("title") or "Work area", "subheading"))
                house_context = topic.get("house_context") or []
                if house_context:
                    context_panel = [p("RELEVANT HOUSE RELATIONSHIPS", "label")]
                    context_panel.extend(p(text, "small") for text in house_context)
                    story.append(panel(context_panel, width, fill=pale_blue, compact=True))
                    story.append(Spacer(1, 4))
                cards = topic.get("cards") or []
                if cards:
                    for card in cards:
                        contents = [
                            p(card.get("title") or "Chart reading", "subheading"),
                            p(card.get("llm_interpretation") or card.get("interpretation") or card.get("title") or "Chart reading", "body"),
                        ]
                        implication = card.get("llm_career_implication") or card.get("career_implication")
                        if implication:
                            contents.append(p("Practical reading: " + str(implication), "small"))
                        if card.get("watchpoint"):
                            contents.append(p("Keep in view: " + str(card["watchpoint"]), "small"))
                        if card.get("basis"):
                            contents.append(p("Chart placements: " + str(card["basis"]), "small"))
                        story.append(panel(contents, width, fill=paper, compact=True))
                        story.append(Spacer(1, 4))
                if topic.get("practical_check"):
                    story.append(panel([
                        p("PRACTICAL CHECK", "label"),
                        p(str(topic["practical_check"]), "small"),
                    ], width, fill=paper, compact=True))
                    story.append(Spacer(1, 5))
            story.append(p(
                "These house links describe symbolic work themes. They do not establish salary, a job offer, a visa, relocation or business results.",
                "small",
            ))
            continue
        if section["id"] == "05":
            selected = ((report.get("visuals") or {}).get("pathway_matrix") or {}).get("selected")
            if selected and selected != "Not specified":
                selected_header = report.get("header") or forecast.get("header") or {}
                selected_house_system = re.sub(
                    r"[^a-z0-9]+", "", str(selected_header.get("house_system") or "").casefold()
                )
                if report_system == "western" and selected_house_system == "wholesign":
                    intro.append(p("Your stated work preference informs this comparison; it comes from you, not the chart.", "small"))
                else:
                    intro.append(p("You said your preferred path is " + str(selected) + ". This reading treats it as your choice, not a conclusion drawn from the chart.", "small"))
        if section["id"] == "05" and report_system == "western":
            append_western_career_path_comparison(section, intro)
            continue
        if section["id"] == "06" and report_system == "western" and section.get("topic_groups"):
            # Keep the original chapter paragraphs, but bring the three legacy
            # chapters together under one reader-facing section and organize
            # them by the practical question they address.
            story.append(PageBreak())
            story.extend(heading("07", title, deck))
            if section.get("axis_context"):
                story.append(panel([
                    p("CAREER DIRECTION AND DAILY WORK", "label"),
                    p(section["axis_context"], "small"),
                ], width, fill=pale_blue, compact=True))
                story.append(Spacer(1, 6))
            if section.get("relationship_note"):
                story.append(panel([
                    p("HOW TO READ THE ASPECT LINKS", "label"),
                    p(section["relationship_note"], "small"),
                ], width, fill=paper, compact=True))
                story.append(Spacer(1, 6))
            card_index = 1
            for topic in section["topic_groups"]:
                entries = topic.get("paragraphs") or []
                if not entries:
                    continue
                blocks = story_card_grid(entries, "06", card_index)
                story.append(KeepTogether([p(topic["title"], "label"), blocks[0]]))
                story.extend(blocks[1:])
                card_index += len(entries)
            continue
        if section["id"] == "03" and report_system == "western" and section.get("paragraphs"):
            # Keep Western's full angle/aspect synthesis, but present the core
            # identity reading in the same planet-card structure as the Vedic
            # report. This retains the calculations while making the section
            # easier to scan.
            intro = heading(
                "04", "Professional Identity, Strengths and Working Style",
                "What each planet's calculated position suggests about work.",
            )
            cards = (((report.get("career_inferences") or {}).get("groups") or {}).get("planets") or [])
            for index, card in enumerate(cards):
                contents = [p(card.get("title") or "Planetary influence", "subheading")]
                if card.get("status") == "partial":
                    contents.append(p("PARTIAL FORMATION", "label"))
                contents.append(p(card.get("llm_interpretation") or card.get("interpretation") or "No interpretation is available for this calculated position.", "body"))
                implication = card.get("llm_career_implication") or card.get("career_implication")
                if implication:
                    contents.append(p("Career implication: " + implication, "body"))
                if card.get("watchpoint"):
                    contents.append(p("Keep in view: " + card["watchpoint"], "small"))
                if card.get("basis"):
                    contents.append(p("Basis: " + card["basis"], "small"))
                block = panel(contents, width, fill=paper, compact=True)
                if index == 0:
                    story.append(KeepTogether([*intro, block]))
                else:
                    story.append(block)
                story.append(Spacer(1, 5))
            if not cards:
                story.extend(intro)
                story.append(p("No planet-by-planet identity interpretation is available for this chart.", "body"))
            story.append(p("How the chart factors work together", "subheading"))
            for entry in section["paragraphs"]:
                story.append(panel([p(entry["text"], "story")], width, fill=paper, compact=True))
                story.append(Spacer(1, 4))
            story.append(Spacer(1, 5))
            continue
        if section["id"] in {"03A", "03B"} and report_system == "western" and section.get("paragraphs"):
            intro = [p(section["title"], "subheading"), p(section.get("deck") or "", "small"), Spacer(1, 5)]
            paragraphs = section["paragraphs"]
            kinds_by_id = {entry.get("id"): paragraph_kinds(entry) for entry in paragraphs}
            if section["id"] == "03A":
                emphasized = [
                    entry for entry in paragraphs
                    if "angle_aspect" in kinds_by_id.get(entry.get("id"), set())
                ]
                context = [entry for entry in paragraphs if entry not in emphasized]
                groups = [
                    ("PLANETS LINKED TO YOUR PUBLIC ROLE", emphasized),
                    ("PLANET PLACEMENTS AND THE 10TH HOUSE", context),
                ]
            else:
                placements = [
                    entry for entry in paragraphs
                    if (
                        kinds_by_id.get(entry.get("id"), set()) & {"body", "house"}
                        and not kinds_by_id.get(entry.get("id"), set()) & {"aspect", "angle_aspect"}
                    )
                ]
                relationships = [entry for entry in paragraphs if entry not in placements]
                groups = [
                    ("PLANETS AND HOUSE THEMES", placements),
                    ("HOW THE CHART FACTORS CONNECT", relationships),
                ]

            first_group_rendered = False
            for group_title, entries in groups:
                if not entries:
                    continue
                start_index = paragraphs.index(entries[0]) + 1
                group_intro = [p(group_title, "label"), Spacer(1, 3)]
                if not first_group_rendered:
                    # Keep the chapter title, group heading, and first evidence
                    # row together so neither 03A nor 03B starts stranded.
                    first_row = story_card_grid(entries[:2], section["id"], start_index)
                    if first_row:
                        story.append(KeepTogether([*intro, Spacer(1, 8), *group_intro, first_row[0]]))
                        story.extend(first_row[1:])
                    else:
                        story.extend([*intro, Spacer(1, 8), *group_intro])
                    if len(entries) > 2:
                        story.extend(story_card_grid(entries[2:], section["id"], start_index + 2))
                    first_group_rendered = True
                else:
                    first_row = story_card_grid(entries[:2], section["id"], start_index)
                    if first_row:
                        story.append(KeepTogether([*group_intro, first_row[0]]))
                        story.extend(first_row[1:])
                    else:
                        story.extend(group_intro)
                    if len(entries) > 2:
                        story.extend(story_card_grid(entries[2:], section["id"], start_index + 2))
            if section["id"] == "03B":
                append_western_planetary_analysis()
            continue
        if section.get("paragraphs"):
            if sum(len(entry["text"].split()) for entry in section["paragraphs"]) <= 270:
                story.append(KeepTogether([*intro, *[p(entry["text"], "story") for entry in section["paragraphs"]]]))
                story.append(Spacer(1, 5))
                if section["id"] == "03B":
                    append_western_planetary_analysis()
                continue
            for index, entry in enumerate(section["paragraphs"]):
                block = p(entry["text"], "story")
                if index == 0:
                    story.append(KeepTogether([*intro, block]))
                else:
                    story.append(block)
                story.append(Spacer(1, 5))
            if section["id"] == "03B":
                append_western_planetary_analysis()
            continue
        for index, card in enumerate(section["cards"]):
            contents = [p(card["title"], "subheading")]
            if card.get("tradition", "").startswith("Supplementary"):
                contents.append(p(card["tradition"], "label"))
            if card.get("status") == "partial":
                contents.append(p("PARTIAL FORMATION", "label"))
            contents.append(p(card["interpretation"], "body"))
            if card.get("career_implication") and section["group"] in {"planets", "nodes", "topics", "pathways"}:
                contents.append(p("Career implication: " + card["career_implication"], "body"))
            if card.get("watchpoint") and section["group"] in {"planets", "combinations", "nodes", "conditions", "topics"}:
                contents.append(p("Keep in view: " + card["watchpoint"], "small"))
            if card.get("basis"):
                contents.append(p("Basis: " + card["basis"], "small"))
            block = panel(contents, width, fill=paper, compact=True)
            if index == 0:
                story.append(KeepTogether([*intro, block]))
            else:
                story.append(block)
            story.append(Spacer(1, 5))
        if section["id"] == "03B":
            append_western_planetary_analysis()
    reading = report.get("executive_reading") or {}
    timing = reading.get("timing_assessment") or {}
    timing_items = timing.get("items") or []
    story_bundle = report.get("career_story") or {}
    # The expanded Western path comparison can end near the page footer; keep
    # the timing section heading with its own content on a fresh page.
    if western_timing_section or is_vedic:
        story.append(PageBreak())
    timing_start = len(story)
    timing_title = (
        "Career Timing " + chr(0x2014) + " Promotion, Job Change and Financial Growth"
        if western_timing_section or is_vedic else "Timing: how to read the dates"
    )
    timing_deck = (
        "Separate assessments for promotion, job change and financial growth, with chart evidence and practical questions for each. Timing themes are not outcome predictions."
        if western_timing_section or is_vedic else "The dates highlight work themes to consider. They do not promise an event."
    )
    story.extend(heading("08" if western_timing_section or is_vedic else "04T", timing_title, timing_deck))
    if story_bundle.get("timing_paragraphs"):
        story.append(p("HOW TO READ THE TIMING CONTEXT", "subheading"))
        all_contacts = timing.get("all_items") or timing_items
        timing_blocks = []
        for index, entry in enumerate(story_bundle["timing_paragraphs"]):
            block = [p(entry["text"], "body")]
            if index and all_contacts[index - 1].get("exact_calculation"):
                block.append(p("Calculation reference: " + all_contacts[index - 1]["exact_calculation"], "small"))
            timing_blocks.append(block)
        if len(timing_blocks) >= 2:
            tail = timing_blocks[-2] + timing_blocks[-1]
            height = sum(item.wrap(width, 10000)[1] + item.getSpaceBefore() + item.getSpaceAfter() for item in tail)
            if height <= 650:
                timing_blocks[-2:] = [tail]
        for block in timing_blocks:
            story.append(KeepTogether(block))
    elif timing_items:
        story.append(p("HOW TO READ THE TIMING CONTEXT", "subheading"))
        for item in timing_items[:3]:
            story.append(panel([
                p(str(item.get("planet_or_point") or item.get("technique")) + " | " + str(item.get("start_date")) + " to " + str(item.get("end_date")), "subheading"),
                p(item.get("llm_interpretation") or item.get("plain_interpretation") or item.get("traditional_interpretation"), "body"),
                p("Technique: " + str(item.get("technique")), "small"),
                p(item.get("exact_calculation"), "small"),
                p("Use the interval to review the linked responsibilities and actual opportunities. A single technique is not confirmation of an event.", "body"),
            ], width, fill=paper, compact=True))
    elif not (is_vedic and event_forecast):
        story.append(p(timing.get("unavailable_reason") or "No selected-goal timing contact was calculated. The separate monthly timeline still shows its available sources.", "body"))
    if not story_bundle:
        story[timing_start:] = [KeepTogether(story[timing_start:])]

    monthly = report.get("monthly_forecast") or forecast.get("monthly_forecast") or {}
    merge_vedic_monthly = is_vedic and bool(monthly.get("months"))
    if event_forecast:
        from .career_event_forecast import monthly_event_rows, monthly_event_summary_rows
        event_months = monthly_event_summary_rows(event_forecast) if western_timing_section else []
        event_horizon_months = int(event_forecast.get("horizon_months") or 0)
        event_horizon_label = f"{event_horizon_months}-month" if event_horizon_months else "selected"
        if western_timing_section:
            contacts = event_forecast.get("contacts") or []
            mc_contacts = [c for c in contacts if "angle:mc" in (c.get("calculation_references") or [])]
            tenth_house = (profile.get("career_houses") or {}).get("10") or profile.get("tenth_house") or {}
            career_ruler = (tenth_house.get("ruler") or {}).get("name")
            ruler_contacts = [c for c in contacts if "ruler:10" in (c.get("calculation_references") or [])]
            method_content = [
                p("TIMING METHODS AND CHART EVIDENCE", "label"),
                p("CALCULATED HERE - WESTERN PLANETARY TRANSITS", "diagram_bold"),
                p(f"The event method samples planetary transits daily across the {event_horizon_label} window. Each assessment below identifies active dates, the transiting planet, aspect, natal target, the target's career role and a practical interpretation. This evidence organizes periods for review; it does not estimate the chance of an event.", "small"),
            ]
            if str(event_forecast.get("transit_status") or "").startswith("calculated"):
                mc_text = f"Midheaven (MC): {len(mc_contacts)} calculated contact window(s)."
                if mc_contacts:
                    mc_examples = [f"Transiting {c.get('transit_body')} {c.get('relation')} natal Midheaven, {c.get('start_date')} to {c.get('end_date')}" for c in mc_contacts[:2]]
                    mc_text += " Examples: " + "; ".join(mc_examples) + "."
                method_content.append(p(mc_text, "small"))
                if career_ruler:
                    ruler_text = f"10th-house ruler ({career_ruler}): {len(ruler_contacts)} calculated contact window(s)."
                    if ruler_contacts:
                        ruler_examples = [f"Transiting {c.get('transit_body')} {c.get('relation')} natal {career_ruler}, {c.get('start_date')} to {c.get('end_date')}" for c in ruler_contacts[:2]]
                        ruler_text += " Examples: " + "; ".join(ruler_examples) + "."
                    method_content.append(p(ruler_text, "small"))
                else:
                    method_content.append(p("10th-house ruler contacts are unavailable because the calculated career-house ruler is not available.", "small"))
            else:
                method_content.append(p("The transit calculation is unavailable for this period, so no MC or 10th-house-ruler contact counts are shown.", "small"))
            complementary = event_forecast.get("complementary_timing") or {}
            supplementary_methods = complementary.get("methods") or {}
            story.append(panel(method_content, width, accent=True, fill=paper, compact=True))
            story.extend([
                p("COMPLEMENTARY METHODS - SEPARATE CALCULATED EVIDENCE", "diagram_bold"),
                p("Progressions and solar arcs compare to the natal Midheaven and 10th-house ruler, using a 1-degree maximum orb, weekly candidate sampling and daily contact refinement. Solar returns show career-house emphasis at the supplied birthplace. These readings add context; they do not alter the transit event labels or predict outcomes.", "small"),
            ])
            for key, label in (("secondary_progressions", "Secondary progressions"), ("solar_arcs", "Solar arcs")):
                evidence = supplementary_methods.get(key) or {}
                status = evidence.get("status") or "unavailable"
                evidence_content = [p(label.upper() + " - " + status.replace("_", " ").upper(), "label")]
                if evidence.get("method"):
                    evidence_content.append(p(evidence["method"], "small"))
                if status == "unavailable":
                    evidence_content.append(p(evidence.get("unavailable_reason") or "This calculation is unavailable from the supplied chart data.", "small"))
                elif evidence.get("contacts"):
                    examples = []
                    closest_contacts = sorted(
                        evidence["contacts"],
                        key=lambda item: (float(item.get("orb_degrees", 999)), item.get("start_date") or ""),
                    )[:3]
                    for contact in closest_contacts:
                        date_range = contact.get("start_date") or ""
                        if contact.get("end_date") and contact.get("end_date") != date_range:
                            date_range += " to " + contact["end_date"]
                        role = "Midheaven" if contact.get("is_midheaven_contact") else "10th-house ruler" if contact.get("is_career_ruler_contact") else "career factor"
                        examples.append(
                            f"{date_range}: {contact.get('moving_point')} {contact.get('aspect')} natal {contact.get('natal_target')} ({role}); "
                            f"closest {contact.get('closest_date')} ({contact.get('orb_degrees')} deg orb)"
                        )
                    evidence_content.append(p("Contacts closest to exact (up to three): " + "; ".join(examples) + ".", "small"))
                else:
                    evidence_content.append(p("Calculated across the report window; no career-factor contact fell within the 1-degree orb.", "small"))
                story.append(panel(evidence_content, width, accent=True, fill=paper, compact=True))
            return_evidence = supplementary_methods.get("solar_returns") or {}
            return_status = return_evidence.get("status") or "unavailable"
            return_content = [p("SOLAR RETURNS - " + return_status.replace("_", " ").upper(), "label")]
            if return_evidence.get("method"):
                return_content.append(p(return_evidence["method"], "small"))
            if return_status == "unavailable":
                return_content.append(p(return_evidence.get("unavailable_reason") or "This calculation is unavailable from the supplied chart data.", "small"))
            else:
                if return_evidence.get("location_assumption"):
                    return_content.append(p(return_evidence["location_assumption"], "small"))
                return_content.append(p("The return-chart Midheaven describes the year's symbolic public-role theme; the natal career ruler's return house shows where that theme connects in the annual chart. Neither predicts an event.", "small"))
                annual_returns = (return_evidence.get("returns") or [])[:3]
                for annual in annual_returns:
                    ruler_placement = annual.get("career_ruler_placement") or {}
                    return_line = (
                        f"{annual.get('return_datetime_display') or annual.get('return_datetime_local') or annual.get('return_datetime_utc')}: "
                        f"return MC in {annual.get('mc_sign') or 'unavailable'}; "
                        f"natal 10th-house ruler {annual.get('career_ruler') or 'unavailable'} "
                        f"in return {('house ' + str(ruler_placement.get('house')) + ', ' + str(ruler_placement.get('sign'))) if ruler_placement else 'placement unavailable'}"
                    )
                    occupants = annual.get("career_house_occupants") or {}
                    house_labels = {2: "income", 6: "daily work", 10: "career", 11: "networks and gains"}
                    populated = [f"{house_labels[house]}: {', '.join(occupants.get(str(house)) or []) or 'none'}" for house in (2, 6, 10, 11)]
                    return_line += "; return-chart planets: " + "; ".join(populated)
                    close_contacts = annual.get("natal_career_contacts") or []
                    if close_contacts:
                        first = close_contacts[0]
                        return_line += f"; closest return-to-natal contact: {first.get('return_planet')} {first.get('aspect')} natal {first.get('natal_target')} ({first.get('orb_degrees')} deg)"
                    return_content.append(p(return_line + ".", "small"))
                if not annual_returns:
                    return_content.append(p("No annual return date falls inside this report window.", "small"))
            story.append(panel(return_content, width, accent=True, fill=paper, compact=True))
            story.append(p("Timing evidence shows whether the combined criteria for a listed window were met. Contact tone classifies selected symbolic contacts as supportive, demanding, mixed or unrated. Neither label predicts a promotion, job offer or pay change.", "small"))
        else:
            dasha_requested = bool(event_forecast.get("include_dasha"))
            periods_available = bool(event_forecast.get("periods"))
            transits_available = str(event_forecast.get("transit_status") or "").startswith("calculated")
            vedic_method = [
                p("VIMSHOTTARI DASHAS AND SIDEREAL TRANSITS" if dasha_requested else "SIDEREAL TRANSIT CONTEXT", "label"),
            ]
            if dasha_requested and periods_available and transits_available:
                vedic_method.append(p("Mahadasha provides the wider period context. Antardasha and Pratyantardasha are checked for links to the houses used in each assessment, alongside calculated sidereal transits. A combined window requires transit links to both core and complementary houses, a linked Antardasha or Pratyantardasha for a core house, a different period lord linked to a complementary house, and a complete three-level Dasha chain.", "small"))
            elif dasha_requested and periods_available:
                vedic_method.append(p("Vimshottari periods were calculated, but transit contacts are unavailable. The report cannot evaluate the combined Dasha-and-transit criteria; the selected dates do not establish a combined timing window.", "small"))
            elif dasha_requested:
                vedic_method.append(p("A combined Dasha-and-transit assessment is unavailable because required period links or reliable house data could not be established for this chart.", "small"))
            elif transits_available:
                vedic_method.append(p("Vimshottari periods were not requested. These results use sidereal transit contacts only; they do not assess a combined Dasha-and-transit activation.", "small"))
            else:
                vedic_method.append(p("Vimshottari periods were not requested, and the transit calculation is unavailable. No timing assessment is shown.", "small"))
            vedic_method.append(p("HOUSE CRITERIA BY ASSESSMENT", "label"))
            event_house_roles = ((event_forecast.get("method") or {}).get("event_house_roles") or [])
            for rule in event_house_roles:
                def describe_houses(items: List[Dict[str, Any]]) -> str:
                    return ", ".join(f"house {item['number']} ({item['theme']})" for item in items) or "none selected"
                rule_text = (
                    str(rule.get("title") or "Career assessment") + ": core " + describe_houses(rule.get("core_houses") or [])
                    + "; complementary " + describe_houses(rule.get("complementary_houses") or [])
                )
                context_houses = rule.get("context_houses") or []
                if context_houses:
                    rule_text += "; additional context " + describe_houses(context_houses)
                vedic_method.append(p(rule_text + ".", "small"))
            if not event_house_roles:
                vedic_method.append(p("The house-role mapping for these assessments is unavailable.", "small"))
            vedic_method.append(p("Supportive, demanding or mixed describes the symbolic tone of selected transit contacts; it is separate from the timing-criteria label. Dates use UTC, and labels are not event predictions.", "small"))
            story.append(panel(vedic_method, width, accent=True, fill=paper, compact=True))
            story.append(p("THREE SEPARATE CAREER TIMING ASSESSMENTS", "diagram_bold"))
            if dasha_requested and periods_available and transits_available:
                scope_text = "Each assessment below keeps its own house criteria, Dasha links, transit evidence and practical reading."
            elif dasha_requested and periods_available:
                scope_text = "Each assessment below keeps its own house criteria and calculated Dasha links; transit evidence is unavailable, so combined triggers are not established."
            elif dasha_requested:
                scope_text = "Dasha was requested but is unavailable; any transit contacts shown are separate context, not combined event timing."
            elif transits_available:
                scope_text = "Each assessment below uses its own house criteria and sidereal transit evidence; Dasha links are not part of this view."
            else:
                scope_text = "The calculations are unavailable, so no topic-specific timing conclusion is assigned."
            story.append(p(scope_text + " The dates are planning checkpoints, not guarantees of promotion, a job offer or financial growth.", "small"))
        promotion_timing = promotion_objective_timing_highlight(report)
        if promotion_timing:
            horizon_months = promotion_timing.get("horizon_months")
            horizon_label = f"{horizon_months}-month" if horizon_months else "selected"
            promotion_contents = [
                p("PROMOTION TIMING FOR YOUR STATED GOAL", "label"),
                p(
                    (
                        f"These are the promotion-topic windows selected by the report's calculated timing rules for the {horizon_label} horizon. Job-change and financial windows are assessed separately. The detailed cards below show the promotion evidence and practical reading."
                        if promotion_timing["windows"] else
                        f"This is the promotion assessment for the {horizon_label} horizon. No date is assigned unless an existing calculated promotion window was selected."
                    ),
                    "small",
                ),
            ]
            for window in promotion_timing["windows"]:
                status = str(window.get("timing_label") or "").strip()
                tone = str(window.get("contact_tone") or "").strip()
                badges = " | ".join(
                    part for part in (
                        "Timing: " + status if status else "",
                        "Tone: " + tone if tone else "",
                    ) if part
                )
                promotion_contents.append(p(
                    str(window["date_range"]) + (" | " + badges if badges else ""),
                    "diagram_bold",
                ))
                if window.get("headline"):
                    promotion_contents.append(p(window["headline"], "small"))
            if not promotion_timing["windows"]:
                promotion_contents.append(p(
                    promotion_timing.get("summary")
                    or "No promotion timing window was selected from the available calculations for this horizon.",
                    "small",
                ))
            if promotion_timing.get("highlight_note"):
                promotion_contents.append(p(promotion_timing["highlight_note"], "small"))
            promotion_contents.append(p(
                "Treat any listed dates as planning checkpoints; they do not predict an employer decision or promotion.",
                "small",
            ))
            story.append(panel(
                promotion_contents, width, accent=True, fill=pale_blue, compact=True
            ))
        for topic in event_forecast["reading"]:
            topic_intro = [p(topic["title"], "subheading")]
            if western_timing_section and topic.get("summary"):
                topic_intro.append(p(topic["summary"], "small"))
                if topic.get("natal_basis"):
                    topic_intro.append(p("Natal basis: " + " ".join(str(text) for text in topic["natal_basis"] if text), "small"))
            elif not western_timing_section and not topic["highlights"]:
                topic_intro.append(p(topic["summary"], "body"))
            if topic["highlights"]:
                topic_intro.append(p(topic.get("highlight_note") or f"Selected timing windows are shown; the monthly event breakdown covers the full {event_horizon_label} horizon.", "small"))
            story.append(KeepTogether(topic_intro) if western_timing_section else topic_intro[0])
            if not western_timing_section:
                story.extend(topic_intro[1:])
            for item in topic["highlights"]:
                card = item["card"]
                timing_badge = card.get("timing_evidence") or card["status"]
                tone_badge = card["contact_tone"]
                badge = Table([["Timing: " + timing_badge["label"], "Tone: " + tone_badge["label"]]], hAlign="LEFT")
                badge.setStyle(TableStyle([
                    ("FONTNAME", (0, 0), (-1, -1), "Inter-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("TEXTCOLOR", (0, 0), (0, 0), colors.HexColor(timing_badge["foreground"])),
                    ("BACKGROUND", (0, 0), (0, 0), colors.HexColor(timing_badge["background"])),
                    ("TEXTCOLOR", (1, 0), (1, 0), colors.HexColor(tone_badge["foreground"])),
                    ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(tone_badge["background"])),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                contents = [p(card["dates"] + (" " + card["year"] if card["year"] else ""), "diagram_bold"),
                            badge, Spacer(1, 4), p(card["headline"], "diagram_bold")]
                if card["period_line"] and not western_timing_section:
                    contents.append(p("VIMSHOTTARI PERIODS", "label"))
                if card["period_line"]:
                    contents.append(p(card["period_line"], "small"))
                if card["factors"]:
                    contents.append(p("CALCULATED TRANSIT EVIDENCE" if western_timing_section else "CALCULATED SIDEREAL TRANSIT EVIDENCE", "label"))
                contents += [p("- " + f["text"], "small") for f in card["factors"]]
                contents.append(p("Why this matters in your chart", "diagram_bold"))
                contents += [p(str(i) + ". " + text, "small") for i, text in enumerate(card["why"], 1)]
                contents += [p("Interpretation", "diagram_bold"), p(card["interpretation"], "small")]
                if card.get("example"):
                    contents.append(p(("" if card["example"].startswith("For example") else "Example: ") + card["example"], "small"))
                contents += [p("Practical reading", "diagram_bold"), p(card["practical_reading"], "small")]
                if card["qualifications"]:
                    contents += [p("Qualifications", "diagram_bold"), p(" ".join(card["qualifications"]), "small")]
                if card.get("difference"):
                    contents += [p("How this window differs", "diagram_bold"), p(card["difference"], "small")]
                story.append(panel(contents, width, accent=western_timing_section, fill=paper, compact=True))
                story.append(Spacer(1, 5))
        if not merge_vedic_monthly:
            story.append(PageBreak())
            event_horizon_text = event_horizon_label
            forecast_heading = (
                "Month Forecast and Monthly Event Breakdown" if is_vedic else
                f"{event_horizon_months}-Month Forecast and Monthly Event Breakdown"
                if event_horizon_months else "Monthly Forecast and Event Breakdown"
            )
            event_deck = (
                f"A chronological Vedic assessment across the selected {event_horizon_text} horizon."
                if is_vedic else
                f"This table covers the {event_horizon_text} horizon. It labels windows as Combined criteria met or Partial: some criteria met and shows exact active dates with leading contacts; Section 12 retains full timing records. Dates do not predict an event."
                if western_timing_section else
                f"This table covers the {event_horizon_text} horizon. Each topic shows timing-criteria coverage and contacts within complete or partial topic windows; background period context is separate. Day totals show duration, not success scores."
            )
            story.extend(heading("09" if western_timing_section or is_vedic else "04PM", forecast_heading if western_timing_section or is_vedic else "Your Monthly Event Breakdown", event_deck))
            if western_timing_section:
                story.append(p(
                    "No complete topic-specific event window was selected for this horizon. Partial activations and other career contacts remain visible in the monthly summary and technical reference."
                    if not event_months else
                    "Section 08 highlights combined event windows. This table also shows Partial: some criteria met when a relevant activation appears without the full combination. Months without an activation may still contain other career contacts listed in the technical reference.",
                    "small",
                ))
            rows = [[p(text, "label") for text in ("MONTH / EXACT DATES", "PROMOTION TIMING", "JOB-CHANGE TIMING", "PAY-REVIEW TIMING")]]
            selected_event_rows = event_months if western_timing_section else monthly_event_rows(event_forecast)
            for row in selected_event_rows:
                month_word = "Month " if western_timing_section else "Period "
                event_cells = []
                for event_index, cell in enumerate(row["cells"]):
                    contents = []
                    statuses = (row.get("timing_statuses") or [])
                    if western_timing_section and event_index < len(statuses):
                        contents.extend(
                            p(status.get("label"), "event_" + str(status.get("key") or "insufficient_data"))
                            for status in statuses[event_index]
                        )
                    elif not western_timing_section and event_index < len(row.get("topics") or []):
                        assessment = row["topics"][event_index]
                        for status in assessment.get("timing_statuses") or []:
                            duration = " (" + str(status.get("duration")) + ")" if status.get("duration") else ""
                            contents.append(p(
                                str(status.get("label") or "Timing status") + duration,
                                "event_" + str(status.get("key") or "insufficient_data"),
                            ))
                        cell = cell[1:] if assessment.get("timing_statuses") else cell
                    contents.extend(p(text, "small") for text in cell)
                    event_cells.append(contents)
                rows.append([
                    [p(month_word + str(row["index"]), "diagram_bold"), p(row["start_date"] + " to " + row["end_date"], "small")],
                    *event_cells,
                ])
            table = Table(rows, colWidths=[width * 0.2] + [width * 0.8 / 3] * 3, repeatRows=1)
            table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                                      ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                      ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            table.wrap(width, 10000)
            if table._rowHeights[0] + sum(table._rowHeights[-4:]) <= 700:
                table.setStyle(TableStyle([("NOSPLIT", (0, -4), (-1, -1))]))
            story.append(table)

    months = monthly.get("months") or []
    if months:
        from .career_monthly_forecast import monthly_career_display_rows, monthly_career_method_summary
        display_months = monthly_career_display_rows(monthly, event_forecast)
        monthly_dasha_calculated = monthly.get("dasha_status") == "calculated"
        display_by_index = {item["index"]: item for item in display_months}
        if not (western_timing_section and event_forecast):
            story.append(PageBreak())
        if not event_forecast and western_timing_section:
            forecast_months = monthly.get("horizon_months") or len(months)
            story.extend(heading("09", f"{forecast_months}-Month Forecast and Monthly Event Breakdown", "Monthly transit contacts and event timing across the selected horizon."))
        elif is_vedic:
            forecast_months = monthly.get("horizon_months") or len(months)
            story.extend(heading(
                "09",
                "Month Forecast and Monthly Event Breakdown",
                f"A month-by-month reading across the selected {forecast_months}-month horizon. Each entry explains its leading selected career contact, or notes when none is active, alongside separate promotion, job-change and income timing.",
            ))
        story.append(p("MONTH-BY-MONTH FORECAST", "subheading" if western_timing_section or is_vedic else "heading"))
        story.append(p(
            "Monthly transit tone: Supportive means selected supportive contacts and no selected demanding contact; Mixed means both tones are present; Demanding means a demanding contact is selected without a supportive one. Emphasis only marks duties, choices or change without a directional tone; No clear signal means this method selected no directional contact; Unavailable means required timing data is incomplete. These labels describe symbolic contacts, not career outcomes.",
            "small",
        ))
        if western_timing_section or is_vedic:
            story.append(p(
                "Topic timing is a separate classification: Combined criteria met means all configured conditions align. Partial: some criteria met means at least one relevant activation appears, but the complete combination is not met. A topic window can occur in a month with any transit tone; neither label predicts an event.",
                "small",
            ))
        else:
            story.append(p("Monthly periods are listed in date order across the selected horizon. The monthly transit label and the three career-event assessments use different rules and may not match; the labels answer different questions.", "small"))
            story.append(p("Background themes provide context. Active transit contacts give dated links to natal factors, while promotion, job-change and income assessments combine their own house, Dasha and transit criteria. Dates are planning prompts, not predictions of outcomes.", "small"))
            for method_note in monthly_career_method_summary(monthly, event_forecast):
                story.append(p(method_note, "small"))
        if monthly.get("remedies_enabled"):
            story.append(p(monthly["remedy_note"], "small"))
        if monthly.get("label_scope") and not is_vedic:
            story.append(p("These are Jupiter/Saturn transit checks from your birth Moon. Dasha periods, natal strengths, yogas, D9 and D10 do not set these labels. " + ("The promotion, job-change and financial assessments above use their own event-specific timing evidence." if event_forecast else "A combined monthly career assessment has not been calculated."), "small"))
            story.append(p("Supportive requires a selected helpful contact and no demanding contact in the interval. Any supportive-and-demanding mix is labeled Mixed, even if one tone lasts only a short time. The day counts show duration; the label does not rate the dominant part of the month.", "small"))
            diagnostics = monthly.get("label_diagnostics") or {}
            blockers = diagnostics.get("persistent_demanding_bodies") or []
            if diagnostics.get("month_counts", {}).get("Positive") == 0 and blockers:
                story.append(p("None of these months meets the Supportive transit condition. " + " and ".join(blockers) + (" has" if len(blockers) == 1 else " have") + " a demanding position throughout this window under the selected rule.", "small"))
        elif monthly.get("label_basis") and not is_vedic:
            dasha_label = (
                "Vimshottari period changes are shown below."
                if monthly_dasha_calculated else
                "Vimshottari periods were not requested."
                if monthly.get("dasha_status") == "not_requested" else
                "Vimshottari period data is unavailable in this report."
            )
            story.append(p("This limited Jupiter/Saturn check uses selected transit positions counted from your birth Moon. Both supportive and demanding positions give a Mixed tone; no directional contact is shown as No clear signal. " + dasha_label + " This is not a full Gochara or promotion verdict.", "small"))
        story.append(Spacer(1, 6))
        rows = (
            [[p("PERIOD", "label"), p("CONTACTS AND CHART INTERPRETATION", "label")]] if western_timing_section else
            [[p("MONTH / DATES AND TRANSIT TONE", "label"), p("LEADING CONTACT AND INTERPRETATION", "label"), p("PROMOTION, JOB CHANGE AND INCOME TIMING", "label")]] if is_vedic else
            [[p("MONTH / EXACT DATES", "label"), p("MONTHLY TRANSIT, CAREER EVENT ASSESSMENTS", "label")]]
        )
        month_stories = {item["index"]: item for item in story_bundle.get("months") or []}
        seen_western_narratives: Dict[str, int] = {}
        for month in months:
            display_month = display_by_index.get(month["index"], {})
            if is_vedic:
                event_statuses = display_month.get("event_timing_summary") or []
                label = str(display_month.get("career_inference_display_label") or "Unavailable")
                label_style = "month_" + label.casefold().replace(" ", "_")
                rows.append([
                    [p("Month " + str(month.get("index")), "diagram_bold"),
                     p(str(month.get("start_date") or "") + " to " + str(month.get("end_date") or ""), "small"),
                     p(label, label_style)],
                    [p("MONTHLY TONE", "label"),
                     p(display_month.get("career_inference_display_reason") or "No monthly tone explanation is available.", "small"),
                     p("LEADING CHART CONTACT AND INTERPRETATION", "label"),
                     p(display_month.get("monthly_interpretation") or "No separate monthly interpretation is available.", "body")],
                    ([p(text, "small") for text in event_statuses]
                     if event_statuses else [p("No topic-specific timing status is available for this period.", "small")]),
                ])
                continue
            if not western_timing_section:
                detail = ([p("MONTHLY INTERPRETATION", "label"), p(month.get("summary") or "No monthly summary is available.", "small")]
                          if is_vedic else
                          [p("BACKGROUND THEME", "label"), p(month.get("outlook_label") or "Timing unavailable", "diagram_bold"),
                           p(month.get("summary") or "No monthly summary is available.", "small")])
                if is_vedic and display_month.get("transit_day_summary"):
                    detail.extend([p("MOON-RELATIVE JUPITER/SATURN TRANSIT DAYS", "label"),
                                   p(display_month["transit_day_summary"], "small")])
                if display_month.get("background_period_context"):
                    detail.append(p("VIMSHOTTARI PERIOD CONTEXT" if is_vedic else "BACKGROUND PERIOD CONTEXT", "label"))
                    detail.extend(p(text, "small") for text in display_month["background_period_context"][:3])
                if is_vedic and display_month.get("event_assessments"):
                    detail.append(p("PROMOTION, JOB-CHANGE AND INCOME ASSESSMENTS", "label"))
                    for assessment in display_month["event_assessments"]:
                        detail.append(p(assessment.get("title") or "Career event", "diagram_bold"))
                        assessment_details = assessment.get("details") or []
                        for status in assessment.get("timing_statuses") or []:
                            duration = " (" + str(status.get("duration")) + ")" if status.get("duration") else ""
                            detail.append(p(
                                str(status.get("label") or "Timing status") + duration,
                                "event_" + str(status.get("key") or "insufficient_data"),
                            ))
                        if assessment_details:
                            remaining = assessment_details[1:] if assessment.get("timing_statuses") else assessment_details
                            if not assessment.get("timing_statuses"):
                                detail.append(p(remaining[0], "diagram_bold"))
                                remaining = remaining[1:]
                            detail.extend(p(text, "small") for text in remaining)
                if display_month.get("active_natal_contacts"):
                    detail.append(p("ACTIVE ROLLING TRANSIT WINDOWS TO NATAL FACTORS", "label"))
                    detail.extend(p(text, "small") for text in display_month["active_natal_contacts"])
                    if display_month.get("active_natal_contact_count", 0) > len(display_month["active_natal_contacts"]):
                        detail.append(p(str(display_month["active_natal_contact_count"] - len(display_month["active_natal_contacts"])) + " additional active contact(s) in this period.", "small"))
                elif monthly.get("transit_status") == "unavailable":
                    detail.append(p("Active transit contacts: unavailable for this period.", "small"))
                else:
                    detail.append(p("No career-relevant natal transit contact is active in this rolling month; the broader theme is not an event trigger.", "small"))
                if display_month.get("progressed_contacts"):
                    detail.append(p("SECONDARY PROGRESSED ASPECTS", "label"))
                    detail.extend(p(text, "small") for text in display_month["progressed_contacts"])
                if display_month.get("solar_arc_contacts"):
                    detail.append(p("SOLAR ARC CONTACTS", "label"))
                    detail.extend(p(text, "small") for text in display_month["solar_arc_contacts"])
                if display_month.get("annual_profection_context"):
                    detail.append(p("OPTIONAL ANNUAL PROFECTION CONTEXT", "label"))
                    detail.extend(p(text, "small") for text in display_month["annual_profection_context"])
                if month["index"] in month_stories:
                    detail.extend([p("CHART INTERPRETATION", "label"), *[p(text, "small") for text in month_stories[month["index"]]["paragraphs"]]])
                elif month.get("interpretation_paragraphs"):
                    detail.extend([p("CHART INTERPRETATION", "label"), *[p(text, "small") for text in month["interpretation_paragraphs"]]])
                label = display_month.get("career_inference_display_label") or "Unavailable"
                reason = display_month.get("career_inference_display_reason") or "A label was not calculated for this stored report."
                groups = [[p((month.get("label_heading") or "Monthly transit tone") + ": " + label, "month_" + label.casefold().replace(" ", "_")), p(reason, "small")], *[[item] for item in detail]]
                if monthly.get("remedies_enabled"):
                    for remedy in month.get("remedies") or []:
                        groups.append([p("Optional remedy - " + remedy["planet"], "diagram_bold"), p(remedy["reason"], "small"), p(remedy["practice"] + " " + remedy["alternative"], "small")])
                    if month.get("remedy_status") == "no_targeted_remedy":
                        groups.append([p("No targeted remedy is indicated by the available transit contacts this month.", "small")])
                chunks, height = [[]], 0
                for group in groups:
                    group_height = sum(item.wrap(width * 0.77 - 12, 10000)[1] + item.getSpaceBefore() + item.getSpaceAfter() for item in group)
                    if chunks[-1] and height + group_height > 650:
                        chunks.append([])
                        height = 0
                    chunks[-1].extend(group)
                    height += group_height
                for part, chunk in enumerate(chunks):
                    rows.append([[p("Period " + str(month["index"]) + (" (continued)" if part else ""), "diagram_bold"),
                                  p(month["start_date"] + " to " + month["end_date"], "small")], chunk])
                continue
            detail = []
            if month["index"] in month_stories:
                narrative = (month_stories[month["index"]].get("paragraphs") or [""])[0]
            elif month.get("interpretation_paragraphs"):
                narrative = month["interpretation_paragraphs"][0]
            else:
                narrative = month.get("summary") or "No monthly summary is available."
            if western_timing_section:
                narrative = re.sub(
                    r"^(?:.+? is active from |[^:]+: )\d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}\.\s*",
                    "",
                    narrative,
                    count=1,
                )
                narrative = re.sub(
                    r"^It brings the transit theme into",
                    "The transit theme brings focus to",
                    narrative,
                    count=1,
                )
                narrative_key = " ".join(re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", narrative).casefold().split())
                repeated_narrative_period = seen_western_narratives.get(narrative_key) if narrative_key else None
                if narrative_key and repeated_narrative_period is None:
                    seen_western_narratives[narrative_key] = int(month["index"])
            detail = []
            if western_timing_section:
                for contact in (display_month.get("active_natal_contact_briefs") or []):
                    detail.append(p(contact, "diagram_bold"))
                extra_contacts = max(
                    0,
                    int(display_month.get("active_natal_contact_count") or 0)
                    - len(display_month.get("active_natal_contact_briefs") or []),
                )
                if extra_contacts:
                    detail.append(p(f"Also {extra_contacts} additional active contact(s).", "small"))
                narrative_summary = brief(narrative, sentence_limit=1 if repeated_narrative_period else 2)
                detail.append(p("Chart reading: " + concise(narrative_summary, 360), "small"))
            else:
                detail.append(p(concise(narrative), "small"))
            label = display_month.get("career_inference_display_label") or "Unavailable"
            reason = display_month.get("career_inference_display_reason") or "A label was not calculated for this stored report."
            label_heading = month.get("label_heading") or "Career inference"
            label_cell = [p(label, "month_" + label.casefold().replace(" ", "_"))]
            if not western_timing_section:
                label_name = "Monthly Jupiter/Saturn transit check" if is_vedic else (month.get("label_heading") or "Career inference")
                label_cell.insert(0, p(label_name + ": " + label, "diagram_bold"))
                label_cell.append(p(reason, "small"))
            if not western_timing_section and monthly.get("remedies_enabled"):
                for remedy in month.get("remedies") or []:
                    detail.extend([p("Optional remedy - " + remedy["planet"], "diagram_bold"),
                                   p(remedy["reason"], "small"),
                                   p(remedy["practice"] + " " + remedy["alternative"], "small")])
                if month.get("remedy_status") == "no_targeted_remedy":
                    detail.append(p("No targeted remedy is indicated by the available transit contacts this month.", "small"))
            elif western_timing_section and monthly.get("remedies_enabled"):
                remedy = next(iter(display_month.get("display_remedies") or month.get("remedies") or []), None)
                if remedy:
                    repeat_of = remedy.get("repeat_of_period")
                    planet = str(remedy.get("planet") or "")
                    if repeat_of:
                        practice = f"Optional reflection ({planet}) repeats Period {repeat_of}."
                    else:
                        practice = str(remedy.get("practice") or "").strip()
                        practice = re.sub(r"^During these dates, take a few quiet minutes to reflect on ", "Reflect on ", practice, flags=re.I)
                        practice = re.sub(r"\s*This is a reflective practice associated with the planet's theme\.?", "", practice, flags=re.I).strip()
                        practice = "Optional reflection (" + planet + "): " + practice
                    detail.append(p(concise(practice, 180), "small"))
            if western_timing_section:
                left_cell = [
                    p("Period " + str(month["index"]), "diagram_bold"),
                    p(display_period_dates(month.get("start_date"), month.get("end_date")), "small"),
                    label_cell[0],
                ]
                rows.append([left_cell, detail])
            else:
                rows.append([
                    [p("Period " + str(month["index"]), "diagram_bold"),
                     p(str(month.get("start_date") or "") + " to " + str(month.get("end_date") or ""), "small"),
                     *label_cell],
                    detail,
                ])
        if is_vedic:
            column_widths = [width * 0.19, width * 0.45, width * 0.36]
        else:
            date_column = 0.23 if is_vedic else 0.18
            column_widths = [width * date_column, width * (1 - date_column)]
        table = Table(rows, colWidths=column_widths, repeatRows=1, splitByRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        # The left panel makes period and status easy to scan at a glance.
        if western_timing_section or is_vedic:
            status_fills = {
                "supportive": colors.HexColor("#EAF3ED"),
                "mixed": colors.HexColor("#EEF2F6"),
                "demanding": colors.HexColor("#FEF3C7"),
                "emphasis_only": colors.HexColor("#EEF2F6"),
                "no_clear_signal": colors.HexColor("#EEF2F6"),
                "unavailable": colors.HexColor("#F0F0F0"),
            }
            status_styles = []
            for row_number, display_month in enumerate(display_months, start=1):
                status = str(display_month.get("career_inference_display_label") or "Unavailable").casefold().replace(" ", "_")
                status_styles.append(("BACKGROUND", (0, row_number), (0, row_number), status_fills.get(status, status_fills["unavailable"])))
                status_styles.append(("LINEBEFORE", (1, row_number), (1, row_number), 1.2, accent_color))
                status_styles.append(("NOSPLIT", (0, row_number), (-1, row_number)))
            table.setStyle(TableStyle(status_styles))
        if len(rows) >= 3:
            table.wrap(width, 10000)
            if table._rowHeights[0] + sum(table._rowHeights[-2:]) <= 700:
                table.setStyle(TableStyle([("NOSPLIT", (0, -2), (-1, -1))]))
        story.append(table)
        if is_vedic and monthly.get("remedies_enabled"):
            remedy_rows = [[p("DATES", "label"), p("OPTIONAL PRACTICE", "label")]]
            grouped_practices: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
            for month, display_month in zip(months, display_months):
                practices = display_month.get("display_remedies") or month.get("remedies") or []
                for remedy in practices:
                    planet = str(remedy.get("planet") or "Planet")
                    practice = str(remedy.get("practice") or "").strip()
                    alternative = str(remedy.get("alternative") or "").strip()
                    key = (planet.casefold(), " ".join(practice.casefold().split()), " ".join(alternative.casefold().split()))
                    group = grouped_practices.setdefault(key, {
                        "planet": planet, "practice": practice, "alternative": alternative, "periods": [],
                    })
                    period = (str(month.get("start_date") or ""), str(month.get("end_date") or ""))
                    if period not in group["periods"]:
                        group["periods"].append(period)
            for group in grouped_practices.values():
                title = "Optional reflection (" + group["planet"] + ")"
                text = " ".join(value for value in (group["practice"], group["alternative"]) if value)
                merged_periods: List[Tuple[str, str]] = []
                for start_value, end_value in sorted(group["periods"]):
                    try:
                        start_date = date.fromisoformat(start_value)
                        end_date = date.fromisoformat(end_value)
                    except ValueError:
                        continue
                    if merged_periods:
                        previous_start, previous_end = merged_periods[-1]
                        if date.fromisoformat(previous_end) + timedelta(days=1) == start_date:
                            merged_periods[-1] = (previous_start, end_value)
                            continue
                    merged_periods.append((start_value, end_value))
                dates = "; ".join(
                    start_value if start_value == end_value else start_value + " to " + end_value
                    for start_value, end_value in merged_periods
                ) or "Dates unavailable"
                remedy_rows.append([
                    p(dates, "small"),
                    p(title + (": " + text if text else "."), "small"),
                ])
            if len(remedy_rows) > 1:
                story.extend([Spacer(1, 6), p("OPTIONAL MONTHLY PRACTICES", "label")])
                remedy_table = Table(remedy_rows, colWidths=[width * 0.28, width * 0.72], repeatRows=1)
                remedy_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                    ("GRID", (0, 0), (-1, -1), 0.3, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(remedy_table)

    visuals = report.get("visuals") or {}
    roadmap = visuals.get("roadmap") or []
    story.append(PageBreak())
    if reader and (is_vedic or report.get("is_vedic") or not story_bundle):
        planning = reader["planning"]
        if is_vedic:
            story.extend(heading("10", planning["title"], planning["intro"]))
            story.append(panel([
                p("PLANNING HORIZON AND FORECAST COVERAGE", "label"),
                p(planning.get("horizon_summary") or planning.get("note"), "body"),
            ], width, accent=True, fill=pale_blue, compact=True))
            story.extend(goal_practical_panel(planning))
            story.extend([
                Spacer(1, 6),
                p("DECISION CALENDAR", "diagram_bold"),
                p(planning.get("calendar_intro"), "small"),
            ])
            calendar = planning.get("decision_calendar") or []
            if calendar:
                cards = []
                card_width = (width - 10) / 2
                for stage in calendar:
                    contents = [
                        p(str(stage.get("period") or "Planning checkpoint") + "  |  " + str(stage.get("date_range") or stage.get("range") or ""), "label"),
                        p(stage.get("title"), "diagram_bold"),
                        p(stage.get("action"), "body"),
                        p("Evidence to review: " + str(stage.get("evidence") or "Work evidence, feedback and a written decision."), "small"),
                    ]
                    highlights = stage.get("timing_highlights") or []
                    if highlights:
                        highlight = highlights[0]
                        timing_text = str(highlight.get("date_range") or "") + " | " + str(highlight.get("title") or "Calculated timing")
                        contents.extend([
                            p("CALCULATED ASTROLOGICAL CONTEXT", "label"),
                            p(timing_text, "small"),
                        ])
                        if highlight.get("summary"):
                            contents.append(p(highlight["summary"], "small"))
                    else:
                        contents.append(p(stage.get("coverage_note") or "Use the monthly forecast for dated chart context.", "small"))
                    cards.append(panel(contents, card_width, accent=True, fill=paper, compact=True))
                for card_index in range(0, len(cards), 2):
                    row = [cards[card_index]]
                    if card_index + 1 < len(cards):
                        row.append(cards[card_index + 1])
                    else:
                        row.append("")
                    card_row = Table([row], colWidths=[card_width, card_width])
                    card_row.setStyle(TableStyle([
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                        ("TOPPADDING", (0, 0), (-1, -1), 2),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ]))
                    if card_index:
                        story.append(KeepTogether([p("DECISION CALENDAR, CONTINUED", "label"), card_row]))
                    else:
                        story.append(card_row)
            else:
                story.append(panel([
                    p("No practical stage calendar was supplied for this report.", "body"),
                    p(planning.get("forecast_coverage") or planning.get("note"), "small"),
                ], width, fill=paper, compact=True))
            story.append(p(planning.get("note"), "small"))
        else:
            planning_title = (
                "Career Planning Horizon and Practical Implications"
                if western_timing_section else planning["title"]
            )
            story.extend(heading("10" if western_timing_section else "07", planning_title, planning["intro"]))
            story.extend(goal_practical_panel(planning))
            story.append(p(planning.get("note"), "small"))
            if report.get("professional_context"):
                story.append(p("Your supplied career context: " + "; ".join(report["professional_context"]), "small"))
            for question in report.get("reader_questions") or []:
                story.append(p("Your question: " + question, "body"))
            for phase in planning["phases"]:
                title = phase["start_date"] + " to " + phase["end_date"] + " | " + phase["title"]
                story.append(panel([p(title, "subheading"), *[p(text, "body") for text in phase["paragraphs"]]], width, fill=paper, compact=True))
                story.append(Spacer(1, 6))
    elif story_bundle:
        story.extend(heading(
            "10",
            "Career Planning Horizon and Practical Implications",
            "Read the longer-duration contacts through your natal career themes, then use each interval as a practical review point. Dates do not promise an offer, promotion or pay change.",
        ))
        story.append(p(
            "The transit sequence is the main timing picture. The horizon cards highlight the Progressed Moon and selected contacts to the natal Midheaven or 10th-house ruler; solar returns add annual-chart context calculated for the supplied birth location. These complementary methods do not change transit event assessments.",
            "small",
        ))
        story.extend(goal_practical_panel(reader.get("planning") or {}))
        story.append(p("THE STORY THROUGH THE SELECTED HORIZON", "diagram_bold"))
        for entry in story_bundle["development_arc"]:
            story.append(p(entry["text"], "small"))
        story.append(p("NATAL WORK THEMES TO CARRY FORWARD", "diagram_bold"))
        for entry in story_bundle["work_implications"]:
            story.append(p(entry["text"], "body"))
        for phase in story_bundle.get("planning_horizons") or []:
            phase_content = [
                *([p("PLANNING IMPLICATIONS BY HORIZON", "diagram_bold")] if phase.get("start_month") == 0 else []),
                p(phase.get("title") or "Planning interval", "subheading"),
                p(phase.get("coverage_note") or "Coverage follows the selected planning horizon.", "small"),
                p("LONG-DURATION TRANSITS TO NATAL CAREER FACTORS", "label"),
            ]
            phase_content.extend(p(text, "small") for text in phase.get("long_duration_transits") or [])
            phase_content.append(p("PROGRESSED MOON AND NATAL CAREER-FACTOR CONTACTS", "label"))
            phase_content.extend(p(text, "small") for text in phase.get("progression_contacts") or [])
            phase_content.append(p("SOLAR-RETURN CONTEXT", "label"))
            phase_content.extend(p(text, "small") for text in phase.get("solar_return_context") or [])
            phase_content.extend([
                p("PRACTICAL IMPLICATION", "label"),
                p(phase.get("practical_implication"), "body"),
            ])
            story.append(panel(phase_content, width, accent=True, fill=paper, compact=True))
            story.append(Spacer(1, 5))
    else:
        planning_title = (
            "Career Planning Horizon and Practical Implications"
            if western_timing_section or is_vedic else visuals.get("roadmap_title") or "Your planning horizon"
        )
        story.extend(heading("10" if western_timing_section or is_vedic else "07", planning_title, "Use the selected horizon as a sequence of practical decision checkpoints. Review actual work evidence and constraints; dates do not promise outcomes."))
        story.extend(goal_practical_panel(reader.get("planning") or {}))
        for stage in roadmap:
            title = stage.get("llm_title") or stage.get("title")
            action = stage.get("llm_action") or stage.get("action")
            story.extend([p(str(stage.get("range") or stage.get("quarter") or "") + " | " + str(title or ""), "subheading"),
                          p(action, "body")])
        if not roadmap:
            story.append(p("No calendar planning horizon was supplied. Use the available monthly timing as symbolic context and choose practical review points that fit your responsibilities.", "body"))
        if western_timing_section:
            story.append(p("YOUR 90-DAY DEVELOPMENT PLAN", "subheading"))
        else:
            story.append(p("YOUR 90-DAY DEVELOPMENT PLAN", "subheading"))
        if report.get("professional_context"):
            story.append(p("User-provided professional context: " + "; ".join(report["professional_context"]), "small"))
        plan = report.get("plan") or {}
        for label, key in (("Days 1-30", "days_01_30"), ("Days 31-60", "days_31_60"), ("Days 61-90", "days_61_90")):
            if plan.get(key):
                story.extend([p(label, "subheading"), p(plan[key], "body")])
        for question in report.get("reader_questions") or []:
            story.append(p("Your question: " + question, "body"))

    if western_timing_section or is_vedic or story_bundle:
        story.append(PageBreak())
    closing_start = len(story)
    summary_tail_start = None
    if reader:
        summary = reader["summary"]
        summary_title = "Detailed Career Synthesis" if western_timing_section or is_vedic else summary["title"]
        summary_intro = summary["intro"]
        if is_vedic:
            summary_intro = (
                "A focused conclusion on your D1 career direction, selected professional paths, supporting and qualifying factors, D9/D10 context, and calculated timing. It is symbolic guidance, not a prediction or measure of ability."
            )
        story.extend(heading("11" if western_timing_section or is_vedic else "09", summary_title, summary_intro))
        synthesis = summary.get("synthesis") or {}
        if is_vedic and synthesis.get("sections"):
            for section in synthesis["sections"]:
                paragraphs = list(section.get("paragraphs") or [])
                if not paragraphs:
                    continue
                contextual_index = section.get("contextual_synthesis_index")
                contextual_text = section.get("llm_contextual_synthesis")
                section_flowables = [
                    p(section.get("title") or "Career synthesis", "subheading"),
                    *[
                        p(
                            contextual_text if contextual_text and paragraph_index == contextual_index else text,
                            "body",
                        )
                        for paragraph_index, text in enumerate(paragraphs)
                    ],
                ]
                # Keep the final action-and-timing block intact, as the Western
                # synthesis does, so a page never opens with its continuation.
                if str(section.get("title") or "").startswith("E."):
                    story.append(KeepTogether(section_flowables))
                else:
                    story.append(KeepTogether(section_flowables[:2]))
                    story.extend(section_flowables[2:])
        elif is_vedic and synthesis.get("paragraphs"):
            story.extend(p(text, "body") for text in synthesis["paragraphs"])
        else:
            summary_cards = [
                card for card in summary["cards"]
                if not (
                    is_vedic and card.get("id") in {
                        "reader:summary:fields", "reader:summary:conditions", "reader:summary:crosschecks",
                    }
                )
            ]
            for summary_index, card in enumerate(summary_cards):
                paragraphs = list(card.get("paragraphs") or [])
                llm_interpretation = card.get("llm_interpretation")
                contextual_index = card.get("contextual_synthesis_index")
                contextual_text = card.get("llm_contextual_synthesis")
                opening = [p(card["title"], "subheading")]
                if paragraphs:
                    opening.append(p(
                        contextual_text if contextual_text and contextual_index == 0 else paragraphs[0],
                        "body",
                    ))
                if summary_index == len(summary_cards) - 1:
                    summary_tail_start = len(story)
                    # The final card is joined to the reading note below. Keep
                    # this flat so nested KeepTogether wrappers do not force an
                    # unnecessary extra page.
                    story.extend(opening)
                else:
                    story.append(KeepTogether(opening))
                for paragraph_index, text in enumerate(paragraphs[1:], start=1):
                    story.append(p(
                        contextual_text if contextual_text and paragraph_index == contextual_index else text,
                        "body",
                    ))
                if llm_interpretation:
                    story.append(p(llm_interpretation, "body"))
    else:
        story.extend(heading("11" if western_timing_section or is_vedic else "08" if story_bundle else "09", "Detailed Career Synthesis" if western_timing_section or is_vedic else "Your career story at a glance" if story_bundle else "Your main career message", "Read the helpful and demanding themes together."))
    groups = (report.get("career_inferences") or {}).get("groups") or {}
    if not reader and story_bundle.get("conclusion"):
        story.append(p(story_bundle["conclusion"]["text"], "story"))
    for card in ([] if reader or story_bundle else groups.get("synthesis") or []):
        story.extend([p(card["title"], "subheading"), p(card["interpretation"], "body"), p(card["career_implication"], "body")])
    if not reader and not story_bundle and not groups.get("synthesis"):
        story.append(p(reading.get("executive_answer") or report.get("executive_summary"), "body"))

    note = reader.get("reading_note") or {"title": "About your reading", "paragraphs": ["This report interprets the birth details you supplied. Read the strengths and pressures together; the dates describe changing themes, and career outcomes remain open."]}
    chart_header = forecast.get("header") or {}
    calculation = report.get("calculation") or {}
    is_western = str(chart_header.get("system") or calculation.get("system") or "").casefold() == "western"
    note_deck = (
        "How the chart and timing calculations are built; optional practices are separate."
        if is_western or is_vedic else "A personal reading of your career themes."
    )
    note_number = "12" if is_western or is_vedic else "10" if reader or not story_bundle else "09"
    note_title = "Methodology, Calculation Notes and Optional Practices" if is_western or is_vedic else note["title"]
    note_blocks = [*heading(note_number, note_title, note_deck)]
    note_blocks.extend(p(text, "small") for text in note.get("paragraphs") or [])
    if is_western and monthly.get("remedies_enabled"):
        note_blocks.extend([
            p("Optional practices", "subheading"),
            p(monthly.get("remedy_note") or "Optional practices were requested and are listed with the monthly readings.", "small"),
        ])
    if is_western or is_vedic:
        # Keep methodology readable as its own chapter. It can flow to a
        # second page without being forced into the final synthesis card.
        story.append(PageBreak())
        story.extend(note_blocks)
        for subsection in note.get("subsections") or []:
            paragraphs = list(subsection.get("paragraphs") or [])
            if paragraphs:
                story.append(KeepTogether([p(subsection.get("title"), "subheading"), p(paragraphs[0], "small")]))
                story.extend(p(text, "small") for text in paragraphs[1:])
            else:
                story.append(p(subsection.get("title"), "subheading"))
        if monthly and str(monthly.get("system") or "").casefold() == "western":
            story.extend([
                Spacer(1, 8),
                p("MONTHLY CONTACT REFERENCE", "subheading"),
                p(
                    "Dated transit, progression, solar-arc contacts and topic-specific event windows are listed once here instead of repeating them under every month. "
                    "Monthly label inputs and rule outcomes are retained in the report data.",
                    "small",
                ),
            ])
            reference_rows = [[
                p("METHOD", "label"), p("DATE WINDOW", "label"),
                p("CALCULATED CONTACT", "label"), p("CHART LINK / ORB", "label"),
            ]]

            def date_window(record: Dict[str, Any], *, exclusive_end: bool = False) -> str:
                start_value = str(record.get("start_date") or "Date unavailable")
                end_value = str(record.get("end_date_exclusive" if exclusive_end else "end_date") or "")
                if not end_value or end_value == start_value:
                    return start_value
                return start_value + (" to before " if exclusive_end else " to ") + end_value

            def chart_links(record: Dict[str, Any]) -> str:
                references = {str(value) for value in record.get("calculation_references") or []}
                roles = []
                if "angle:mc" in references or record.get("is_midheaven_contact"):
                    roles.append("natal Midheaven")
                if "ruler:10" in references or record.get("is_career_ruler_contact"):
                    roles.append("10th-house ruler")
                houses = record.get("relevant_houses") or record.get("houses") or []
                if houses:
                    roles.append("house " + ", ".join(str(value) for value in houses))
                closest = record.get("closest_date")
                orb = record.get("orb_degrees", record.get("orb"))
                precision = []
                if closest:
                    precision.append("closest " + str(closest))
                if orb is not None:
                    precision.append(str(orb) + " deg orb")
                parts = roles + precision
                return "; ".join(dict.fromkeys(parts)) or "Career-related chart factor"

            for item in monthly.get("evidence") or []:
                if item.get("theme") == "period_context":
                    continue
                transit_body = str(item.get("transit_body") or "Transit")
                relation = str(item.get("relation") or "contact")
                target = str(item.get("target") or "natal career factor")
                reference_rows.append([
                    p("Natal transit", "small"),
                    p(date_window(item), "small"),
                    p(f"Transiting {transit_body} {relation} natal {target}", "small"),
                    p(chart_links(item), "small"),
                ])

            event_evidence = {
                str(item.get("id")): item
                for collection in (event_forecast.get("contacts") or [], event_forecast.get("periods") or [])
                for item in collection if item.get("id")
            }
            for event in event_forecast.get("events") or []:
                topic = str(event.get("title") or "Career timing")
                for window in event.get("windows") or []:
                    calculation_record = window.get("calculation") or {}
                    if calculation_record.get("activation") not in {"converging", "partial_activation"}:
                        continue
                    evidence_records = [
                        event_evidence[identity]
                        for identity in calculation_record.get("evidence_ids") or []
                        if identity in event_evidence
                    ]
                    evidence_count = len(calculation_record.get("evidence_ids") or [])
                    evidence_names = []
                    for evidence in evidence_records:
                        if evidence.get("transit_body") and evidence.get("target") and evidence.get("relation"):
                            evidence_names.append(
                                f"Transiting {evidence['transit_body']} {evidence['relation']} natal {evidence['target']}"
                            )
                        elif evidence.get("lord"):
                            evidence_names.append(str(evidence["lord"]) + " timing period")
                    if calculation_record.get("activation") == "converging":
                        activation_text = "Combined criteria met"
                    else:
                        criteria = calculation_record.get("criteria") or {}
                        has_core = bool(criteria.get("transit_core"))
                        has_complement = bool(criteria.get("transit_complement"))
                        if has_core and not has_complement:
                            reason = "main topic link is present, but the supporting link is absent"
                        elif has_complement and not has_core:
                            reason = "supporting link is present, but the main topic link is absent"
                        else:
                            reason = "the full combination of distinct topic links is not present"
                        activation_text = "Partial: some criteria met; " + reason
                    contact_text = topic
                    if evidence_names:
                        contact_text += ": " + "; ".join(dict.fromkeys(evidence_names))
                    reference_rows.append([
                        p("Topic activation", "small"),
                        p(date_window(window), "small"),
                        p(contact_text, "small"),
                        p(f"{activation_text}; {evidence_count} calculated evidence item(s)", "small"),
                    ])

            methods = ((event_forecast.get("complementary_timing") or {}).get("methods") or {})
            for method_key, method_label in (
                ("secondary_progressions", "Progression"),
                ("solar_arcs", "Solar arc"),
            ):
                method = methods.get(method_key) or {}
                for item in method.get("contacts") or []:
                    moving = str(item.get("moving_point") or "Point")
                    if not moving.startswith("Progressed ") and method_key == "secondary_progressions":
                        moving = "Progressed " + moving
                    if not moving.startswith("Solar arc directed ") and method_key == "solar_arcs":
                        moving = "Solar arc directed " + moving
                    relation = str(item.get("aspect") or item.get("relation") or "contact")
                    target = str(item.get("natal_target") or "natal career factor")
                    reference_rows.append([
                        p(method_label, "small"), p(date_window(item), "small"),
                        p(f"{moving} {relation} natal {target}", "small"),
                        p(chart_links(item), "small"),
                    ])

            profections = methods.get("annual_profections") or {}
            for item in profections.get("periods") or []:
                if item.get("career_relevant") is False:
                    continue
                house_number = item.get("house")
                ruler = item.get("ruler")
                house_line = f"Whole-sign house {house_number} in {item.get('sign') or 'sign unavailable'}"
                if ruler:
                    house_line += f", ruled by {ruler}"
                    if item.get("ruler_natal_house"):
                        house_line += f" in natal house {item['ruler_natal_house']}"
                reference_rows.append([
                    p("Annual profection", "small"), p(date_window(item, exclusive_end=True), "small"),
                    p(house_line, "small"), p("Background year theme; not a transit event", "small"),
                ])

            if len(reference_rows) > 1:
                reference_table = Table(
                    reference_rows,
                    colWidths=[width * 0.15, width * 0.21, width * 0.34, width * 0.30],
                    repeatRows=1,
                    splitByRow=1,
                )
                reference_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                    ("GRID", (0, 0), (-1, -1), 0.3, line),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]))
                story.append(reference_table)
            story.append(p(
                "The saved monthly label diagnostics contain each period's data status, chart themes, evidence references and rule outcome.",
                "small",
            ))
        elif monthly and str(monthly.get("system") or "").casefold() == "vedic":
            label_reference = vedic_monthly_label_rows(report)
            calculation_reference = vedic_monthly_reference_rows(report)
            story.extend([
                Spacer(1, 8),
                p("VEDIC MONTHLY CALCULATION REFERENCE", "subheading"),
                p(
                    "Section 09 gives the short month-by-month reading. These tables retain the monthly transit-label inputs, Vimshottari periods, dated sidereal contacts and every calculated topic window with its rule outcome.",
                    "small",
                ),
            ])
            if label_reference:
                label_rows = [[
                    p("MONTH / DATES", "label"), p("TRANSIT LABEL", "label"),
                    p("DATA STATUS", "label"), p("DAILY TRANSIT COUNTS", "label"),
                    p("RULE NOTE", "label"),
                ]]
                label_rows.extend([
                    [p(item["month"], "small"), p(item["label"], "small"),
                     p(item["data_status"], "small"), p(item["daily_counts"], "small"),
                     p(item["reason"], "small")]
                    for item in label_reference
                ])
                label_table = Table(
                    label_rows,
                    colWidths=[width * 0.19, width * 0.12, width * 0.12, width * 0.23, width * 0.34],
                    repeatRows=1,
                    splitByRow=1,
                )
                label_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                    ("GRID", (0, 0), (-1, -1), 0.3, line),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]))
                story.append(label_table)
            if calculation_reference:
                story.extend([
                    Spacer(1, 8),
                    p("DETAILED MONTHLY PERIODS, TRANSITS AND TOPIC WINDOWS", "subheading"),
                ])
                calculation_rows = [[
                    p("METHOD", "label"), p("DATE WINDOW", "label"),
                    p("CALCULATED FACTOR", "label"), p("CHART LINK / RULE OUTCOME", "label"),
                ]]
                calculation_rows.extend([
                    [p(item["method"], "small"), p(item["date_window"], "small"),
                     p(item["contact"], "small"), p(item["chart_link"], "small")]
                    for item in calculation_reference
                ])
                calculation_table = Table(
                    calculation_rows,
                    colWidths=[width * 0.16, width * 0.23, width * 0.30, width * 0.31],
                    repeatRows=1,
                    splitByRow=1,
                )
                calculation_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
                    ("GRID", (0, 0), (-1, -1), 0.3, line),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]))
                story.append(calculation_table)
    elif summary_tail_start is not None:
        story[summary_tail_start:] = [KeepTogether([*story[summary_tail_start:], *note_blocks])]
    else:
        story.append(KeepTogether(note_blocks))
    if not reader and not story_bundle:
        story[closing_start:] = [KeepTogether(story[closing_start:])]

    return story
