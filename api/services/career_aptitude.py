"""Synthesize the existing deterministic career assessments for report use.

This module does not calculate chart positions or assign new alignment scores.
It groups the signature matcher, D1/D10 context, named yoga checks, and timing
records into a traceable career-aptitude view.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


CAREER_APTITUDE_VERSION = "career-aptitude-synthesis-1.0.0"

_STATUS_TEXT = {
    "strong_symbolic_alignment": "Several traditional signs match this theme.",
    "moderate_symbolic_alignment": "Some traditional signs match this theme.",
    "mixed_indications": "The chart has both supportive and challenging signs for this theme.",
    "limited_conventional_support": "Few traditional signs match this theme. This does not rule out the path.",
    "insufficient_data": "There is not enough reliable chart information to assess this theme.",
}
_VERDICT_LABELS = {
    "strong_symbolic_alignment": "strong symbolic alignment",
    "moderate_symbolic_alignment": "moderate symbolic alignment",
    "mixed_indications": "mixed support and tension",
    "limited_conventional_support": "limited traditional support",
    "insufficient_data": "not enough reliable chart data to assess",
}

_YOGA_RULES_BY_DIMENSION = {
    "authority_and_advancement": [
        "dharma_karmadhipati", "raja_kendra_trikona", "pancha_mahapurusha",
        "gajakesari", "amala", "tenth_eleventh_lord", "lagna_tenth_lord",
    ],
    "financial_potential": ["dhana_2_11", "tenth_eleventh_lord"],
    "stability_vs_transformation": [],
    "archetype_comparison": [],
}

_D10_AUTHORITY_RULES = {
    "varga.d10.tenth_lord_kendra_trikona",
    "varga.d10.d1_tenth_lord_kendra_trikona",
    "varga.d10.ascendant_lord_in_tenth",
}


def _unique(values: Iterable[Any]) -> List[str]:
    result: List[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _indicators(assessment: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(assessment, dict):
        return []
    values = assessment.get("evaluated_indicators") or []
    return [item for item in values if isinstance(item, dict)]


def _evidence(indicator: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        item for item in (
            list(indicator.get("evidence") or [])
            + list(indicator.get("observed_evidence") or [])
        )
        if isinstance(item, dict) and (item.get("label") or item.get("id"))
    ]


def _assessment_view(
    assessment: Dict[str, Any], *, scope: str, label: Optional[str] = None,
    divisional_context: Optional[Dict[str, Any]] = None,
    yoga_records: Optional[List[Dict[str, Any]]] = None,
    dimension_id: str = "",
) -> Dict[str, Any]:
    indicators = _indicators(assessment)
    support = [
        item for item in indicators
        if item.get("polarity") == "support" and item.get("status") in {"matched", "partial"}
    ]
    limiting = [
        item for item in indicators
        if item.get("polarity") == "tension" and item.get("status") in {"matched", "partial"}
    ]
    less_prominent = [item for item in indicators if item.get("status") == "non_prominent"]
    rules = []
    for item in indicators:
        rules.append({
            "rule_id": item.get("rule_id"),
            "title": item.get("title"),
            "status": item.get("status"),
            "decision": item.get("decision"),
            "rule_enabled": item.get("rule_enabled"),
            "polarity": item.get("polarity"),
            "traditional_rationale": item.get("traditional_rationale"),
            "reference_criteria": item.get("reference_criteria") or {},
            "source_reference_ids": item.get("source_reference_ids") or [],
            "fact_ids_used": item.get("fact_ids_used") or [],
            "disqualifying_conditions": item.get("disqualifying_conditions") or [],
            "tradition_source_or_rule_ref": item.get("tradition_source_or_rule_ref") or {},
            "evidence": _evidence(item),
            "calculation_references": item.get("calculation_references") or [
                evidence.get("calculation_reference") or evidence.get("id")
                for evidence in _evidence(item)
            ],
        })

    divisional_context = divisional_context or {}
    category = str(assessment.get("alignment_category") or "insufficient_data")
    all_d10_factors = [
        item for item in divisional_context.get("factors") or []
        if isinstance(item, dict) and str(item.get("rule_id") or "").startswith("varga.d10.")
    ]
    if dimension_id == "authority_and_advancement":
        d10_factors = [item for item in all_d10_factors if item.get("rule_id") in _D10_AUTHORITY_RULES]
        reliable_d10_factors = [
            item for item in d10_factors
            if item.get("status") not in {"unavailable", "division_boundary_sensitive"}
        ]
        if divisional_context.get("status") == "not_applicable":
            d10_status = "not_applicable"
            d10_note = "D10 is a Jyotisha divisional chart and is not used for this chart system."
        elif divisional_context.get("status") != "calculated_context_only" or not reliable_d10_factors:
            d10_status = "unavailable"
            d10_note = (
                "The configured D10 authority factors are unavailable or sensitive to a divisional boundary, so they are not used to compare with D1."
                if d10_factors else "No configured D10 authority comparison is available from this chart data."
            )
        elif (
            any(item.get("group") == "support" for item in reliable_d10_factors)
            and any(item.get("group") == "tension" for item in reliable_d10_factors)
        ):
            d10_status = "mixed_context"
            d10_note = "The D10 contains both supportive and contrasting configured factors. Keep both visible; they do not change or override the D1 result."
        elif any(item.get("group") == "support" for item in reliable_d10_factors):
            d10_status = "supportive_context_present"
            if category in {"strong_symbolic_alignment", "moderate_symbolic_alignment"}:
                d10_note = "A configured D10 career-axis factor adds supportive context in the same general direction as the D1 result. It does not strengthen or change the D1 category."
            elif category == "mixed_indications":
                d10_note = "A configured D10 career-axis factor adds supportive context, but it does not resolve the mixed D1 result or change its category."
            else:
                d10_note = "A configured D10 career-axis factor adds supportive context, while the D1 result remains unchanged. D10 does not override the limited or unavailable D1 assessment."
        elif any(item.get("group") == "tension" for item in reliable_d10_factors):
            d10_status = "contrasting_context_present"
            d10_note = "A configured D10 factor is marked as contrasting context. It is not a career disqualification and does not override the D1 result."
        else:
            d10_status = "no_supporting_factor_found"
            d10_note = "The configured D10 checks add no supportive career-axis factor. They do not contradict or overturn the D1 result."
    elif divisional_context.get("status") == "not_applicable":
        d10_factors = []
        d10_status = "not_applicable"
        d10_note = "D10 is a Jyotisha divisional chart and is not used for this chart system."
    else:
        d10_factors = all_d10_factors
        reliable_d10_factors = [
            item for item in d10_factors
            if item.get("status") not in {"unavailable", "division_boundary_sensitive"}
        ]
        d10_status = "general_context_only" if reliable_d10_factors else "unavailable"
        d10_note = (
            "D10 factors describe general career structure. No rule compares D10 with this specific profession or achievement, so agreement or disagreement cannot be assessed."
            if reliable_d10_factors else
            "D10 career context is unavailable or too sensitive to a divisional boundary to compare reliably."
        )

    yoga_ids = set(_YOGA_RULES_BY_DIMENSION.get(dimension_id) or [])
    applicable_yogas = [
        item for item in yoga_records or []
        if isinstance(item, dict) and item.get("rule_id") in yoga_ids
    ]
    if not yoga_ids:
        yoga_status = "no_dimension_specific_rules"
        yoga_note = "No dimension-specific named-yoga rules are configured for this comparison."
    elif applicable_yogas:
        yoga_status = "assessed"
        yoga_note = "Configured yoga conditions are reported individually; partial or unformed checks are not negative predictions."
    else:
        yoga_status = "unavailable"
        yoga_note = "Applicable yoga checks are unavailable for this chart or tradition."

    if d10_status == "not_applicable":
        crosscheck_relation = "not_applicable"
        crosscheck_label = "D10 not used"
    elif d10_status == "unavailable":
        crosscheck_relation = "unavailable"
        crosscheck_label = "D10 comparison unavailable"
    elif d10_status == "supportive_context_present":
        crosscheck_relation = (
            "supportive_context_with_supportive_d1"
            if category in {"strong_symbolic_alignment", "moderate_symbolic_alignment"}
            else "supportive_context_d1_category_unchanged"
        )
        crosscheck_label = "D10 adds supportive context; D1 verdict remains"
    elif d10_status == "mixed_context":
        crosscheck_relation = "mixed_d10_context_d1_category_unchanged"
        crosscheck_label = "D10 has supportive and contrasting context; D1 verdict remains"
    elif d10_status == "contrasting_context_present":
        crosscheck_relation = "contrasting_d10_context_d1_category_unchanged"
        crosscheck_label = "D10 adds contrasting context; D1 verdict remains"
    elif d10_status == "no_supporting_factor_found":
        crosscheck_relation = "no_d10_confirmation"
        crosscheck_label = "D10 does not add confirmation; no contradiction inferred"
    else:
        crosscheck_relation = "specific_comparison_not_configured"
        crosscheck_label = "D1/D10 agreement not assessed for this theme"
    support_titles = _unique(item.get("title") for item in support)
    limiting_titles = _unique(item.get("title") for item in limiting)
    summary = _STATUS_TEXT.get(category, _STATUS_TEXT["insufficient_data"])
    if support_titles:
        summary += " Supporting chart factors include " + ", ".join(support_titles[:2]) + "."
    if limiting_titles:
        summary += " Tensions to weigh include " + ", ".join(limiting_titles[:2]) + "."
    if not support_titles and not limiting_titles:
        summary += " No prominent supporting or challenging factor was identified under these rules."

    return {
        "assessment_key": f"{scope}:{assessment.get('archetype_id') or label or 'career'}",
        "archetype_id": assessment.get("archetype_id"),
        "title": label or assessment.get("title") or assessment.get("archetype_id"),
        "scope": scope,
        "alignment_category": category,
        "required_plain_verdict": _VERDICT_LABELS.get(category, _VERDICT_LABELS["insufficient_data"]),
        "alignment_rationale": assessment.get("alignment_rationale") or _STATUS_TEXT.get(category),
        "summary": summary,
        "supporting_indicators": support,
        "limiting_indicators": limiting,
        "non_prominent_indicators": less_prominent,
        "d1_calculation_references": assessment.get("calculation_references") or [],
        "d1_d10_crosscheck": {
            "d1_alignment_category": category,
            "d10_status": d10_status,
            "relationship": crosscheck_relation,
            "label": crosscheck_label,
            "interpretation": d10_note,
            "factors": d10_factors,
            "method_limit": "D1 remains the primary assessment; D10 context never changes this alignment category.",
        },
        "yoga_assessment": {
            "status": yoga_status,
            "note": yoga_note,
            "records": applicable_yogas,
        },
        "calculation_rules": rules,
        "signature_version": assessment.get("signature_version"),
        "matcher_version": assessment.get("matcher_version"),
        "tradition": assessment.get("tradition"),
        "interpretation_limit": "Traditional symbolic correspondence only; not a measure of aptitude, feasibility, or real-world outcome.",
    }


def build_career_aptitude(
    *, normalized_context: Dict[str, Any], comparison_assessments: List[Dict[str, Any]],
    pathway_assessments: List[Dict[str, Any]], achievement_assessments: List[Dict[str, Any]],
    divisional_context: Dict[str, Any], yoga_assessment: Dict[str, Any],
    timing_assessment: Dict[str, Any], chart_method: Dict[str, Any],
    signature_assessment: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Group verified existing calculation records into report-ready dimensions."""
    yoga_records = list(yoga_assessment.get("records") or [])
    comparison_views = []
    seen = set()
    explicit_labels = {
        tuple(item.get("archetype_ids") or []): item.get("label")
        for item in normalized_context.get("career_option_records") or []
        if isinstance(item, dict)
    }
    current_ids = set(normalized_context.get("current_career_archetypes") or [])
    target_ids = set(normalized_context.get("target_career_archetypes") or [])
    for assessment in comparison_assessments:
        archetype_id = str(assessment.get("archetype_id") or "")
        if archetype_id in seen:
            continue
        seen.add(archetype_id)
        scope = "stated_target" if archetype_id in target_ids else "current_profession" if archetype_id in current_ids else "user_selected_comparison"
        view = _assessment_view(
            assessment, scope=scope, label=explicit_labels.get((archetype_id,)),
            divisional_context=divisional_context, yoga_records=yoga_records,
            dimension_id="archetype_comparison",
        )
        comparison_views.append(view)
    pathway_views = []
    for assessment in pathway_assessments:
        archetype_id = str(assessment.get("archetype_id") or "")
        view = _assessment_view(
            assessment, scope="pathway_comparison",
            label=assessment.get("pathway_label") or assessment.get("title"),
            divisional_context=divisional_context, yoga_records=yoga_records,
            dimension_id="archetype_comparison",
        )
        pathway_views.append(view)
    # If the reader supplied no profession candidates, retain the existing
    # employment-versus-independent-business comparison as the available pair.
    if not comparison_views:
        comparison_views = pathway_views

    achievements = {str(item.get("archetype_id") or ""): item for item in achievement_assessments if isinstance(item, dict)}
    authority_sources = [
        achievements[key] for key in ("leadership_authority", "professional_advancement", "public_recognition")
        if key in achievements
    ]
    finance_source = achievements.get("financial_growth") or {}
    stability_source = achievements.get("career_stability") or {}
    transition_source = achievements.get("major_professional_transition") or {}
    independent_source = achievements.get("independent_career_development") or achievements.get("business_expansion") or {}

    authority_views = [
        _assessment_view(
            item, scope="achievement", divisional_context=divisional_context,
            yoga_records=yoga_records, dimension_id="authority_and_advancement",
        ) for item in authority_sources
    ]
    authority = authority_views[0] if authority_views else None
    finance = _assessment_view(
        finance_source, scope="achievement", divisional_context=divisional_context,
        yoga_records=yoga_records, dimension_id="financial_potential",
    ) if finance_source else None
    stability = _assessment_view(
        stability_source, scope="achievement", divisional_context=divisional_context,
        yoga_records=yoga_records, dimension_id="stability_vs_transformation",
    ) if stability_source else None
    transition = _assessment_view(
        transition_source, scope="achievement", divisional_context=divisional_context,
        yoga_records=yoga_records, dimension_id="stability_vs_transformation",
    ) if transition_source else None
    independent = _assessment_view(
        independent_source, scope="achievement", divisional_context=divisional_context,
        yoga_records=yoga_records, dimension_id="stability_vs_transformation",
    ) if independent_source else None

    event_records = [item for item in timing_assessment.get("event_assessments") or [] if isinstance(item, dict)]
    timing_items = [item for item in timing_assessment.get("items") or [] if isinstance(item, dict)]
    convergence_records = [
        {
            "event_id": event.get("event_id"),
            "title": event.get("title"),
            **(event.get("dasha_transit_convergence") or {}),
        }
        for event in event_records
    ]
    timing_status = str(timing_assessment.get("status") or "unavailable")
    timing_summary = (
        "Calculated timing contacts are available for the selected career question."
        if timing_status == "available" else
        str(timing_assessment.get("unavailable_reason") or "No applicable calculated timing is available for this question and horizon.")
    )
    if timing_assessment.get("technique"):
        timing_summary += " Technique: " + str(timing_assessment["technique"]) + "."

    dimensions = {
        "archetype_comparison": {
            "id": "archetype_comparison",
            "title": "Professional archetype comparison",
            "status": "assessed" if comparison_views else "insufficient_data",
            "summary": (
                "Each listed path is compared independently against the same calculated chart. The symbolic categories do not rank real-world suitability."
                if comparison_views else "No recognizable current, target, or comparison archetype was supplied."
            ),
            "assessments": comparison_views,
            "general_d1_career_yogas": yoga_records,
            "yoga_note": "These are general D1 Jyotisha career combinations, not profession-specific indicators. Each status and its checked conditions are shown separately.",
        },
        "authority_and_advancement": {
            "id": "authority_and_advancement",
            "title": "Authority and advancement",
            "status": "assessed" if authority_views else "insufficient_data",
            "summary": " ".join(item.get("summary", "") for item in authority_views) if authority_views else "No authority or advancement assessment is available.",
            "assessments": authority_views,
        },
        "financial_potential": {
            "id": "financial_potential",
            "title": "Financial potential through career",
            "status": finance.get("alignment_category") if finance else "insufficient_data",
            "summary": finance.get("summary") if finance else "No financial career-signature assessment is available.",
            "assessment": finance,
        },
        "stability_vs_transformation": {
            "id": "stability_vs_transformation",
            "title": "Stability versus transformation",
            "status": "assessed" if stability or transition or independent else "insufficient_data",
            "summary": "Continuity and transition are assessed as separate symbolic themes; neither predicts a career change or guarantees stability.",
            "stability_assessment": stability,
            "transition_assessment": transition,
            "independent_path_assessment": independent,
            "pathway_comparison": pathway_views,
        },
        "timing_and_opportunities": {
            "id": "timing_and_opportunities",
            "title": "Timing and opportunities",
            "status": timing_status,
            "summary": timing_summary,
            "technique": timing_assessment.get("technique"),
            "selected_horizon": timing_assessment.get("selected_horizon"),
            "generated_on": timing_assessment.get("generated_on"),
            "calculated_contacts": timing_items,
            "event_assessments": event_records,
            "dasha_transit_convergence": convergence_records,
            "calculation_methods": {
                "dasha": timing_assessment.get("dasha_method"),
                "transit": timing_assessment.get("transit_method"),
                "event_timing_version": timing_assessment.get("event_timing_version"),
                "timing_method_id": timing_assessment.get("timing_method_id"),
            },
        },
    }
    return {
        "version": CAREER_APTITUDE_VERSION,
        "status": "calculated" if any(value.get("status") not in {"unavailable", "insufficient_data"} for value in dimensions.values()) else "partial",
        "dimensions": dimensions,
        "context_free_archetype_ranking": list((signature_assessment or {}).get("chart_archetype_ranking") or []),
        "context_free_archetype_ranking_status": (signature_assessment or {}).get("chart_archetype_ranking_status"),
        "context_free_archetype_ranking_version": (signature_assessment or {}).get("chart_archetype_ranking_version"),
        "chart_only_planet_facts": list((signature_assessment or {}).get("chart_planet_facts") or []),
        "chart_method": dict(chart_method or {}),
        "calculation_rule_versions": {
            "career_signature": (signature_assessment or {}).get("signature_version"),
            "career_house_framework": (signature_assessment or {}).get("career_house_framework_version"),
            "career_planet_framework": (signature_assessment or {}).get("career_planet_framework_version"),
            "divisional_context": divisional_context.get("rule_version"),
            "career_yoga": yoga_assessment.get("version"),
            "event_house_rules": timing_assessment.get("event_timing_version"),
        },
        "fact_boundary": {
            "chart_facts": "Planetary positions, houses, aspects, D1/D10 placements, yoga conditions, and timing contacts are sourced from the configured calculation records.",
            "professional_context": "Current role, target, and comparison options are user-supplied and are not independently verified.",
            "real_world_assessment": "Skills, market demand, employer decisions, earnings, and practical feasibility are not calculated by this astrological layer.",
            "interpretation": "Traditional symbolic interpretation; not an evidence-based prediction of career aptitude or success.",
        },
        "limitations": [
            "D1 signature categories remain authoritative; D9/D10 context does not change them.",
            "Only the configured and applicable yoga conditions are evaluated; no yoga is used as a guaranteed result.",
            "Dasha and transit convergence is shown only where calculated date intervals overlap for the same selected event profile.",
            "Western transit timing does not use Vimshottari; unsupported combinations are marked unavailable.",
        ],
    }
