"""A deterministic monthly career timeline using the shared timing engines.

Months are rolling, half-open UTC intervals anchored to the report date.
Transit sample dates are inclusive; Vimshottari timestamps are exclusive at
the end. Neither contact counts nor Dasha links are success probabilities.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
import re
from typing import Any, Dict, List, Optional, Tuple

from .career_signatures import evaluate_career_signatures, normalize_planning_horizon, normalize_professional_context
from .career_timing import (
    VEDIC_TRANSIT_METHOD,
    _add_months,
    _utc_period_interval,
    _vedic_event_period_links,
    _vedic_graha_drishti_transits,
    calculate_western_career_timing,
)


MONTHLY_CAREER_VERSION = "career-monthly-1.7.3"
MONTHLY_LABEL_VERSION = "career-month-labels-1.2.0"
MONTHLY_LABEL_DIAGNOSTICS_VERSION = "career-month-label-diagnostics-1.0.1"
_HORIZON_MONTHS = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}
# A separate, explicitly limited transit-tone lens. D1 drishti selects the
# career contacts; it does not by itself establish a positive outcome.
VEDIC_MOON_TONE_METHOD = {
    "id": "vedic_moon_relative_transit_tone", "version": "1.0.0",
    "supportive_houses": {"Jupiter": [2, 5, 7, 9, 11], "Saturn": [3, 6, 11]},
    "source": "Brihat Samhita, chapter 104, verses 4, 25-31 and 39-46",
    "source_url": "https://www.wisdomlib.org/hinduism/book/brihat-samhita/d/doc229368.html",
    "scope": "Base sign positions of Jupiter and Saturn from the natal Moon, for calculated career contacts. Not a full Gochara or event verdict.",
    "not_calculated": ["Vedha", "Ashtakavarga", "transit dignity and strength modifiers"],
}
CAREER_HOUSES = [2, 6, 10, 11]
_CAREER_AREAS = {
    2: "Income and resources", 6: "Daily work and routines",
    10: "Career direction and responsibility", 11: "Networks and gains",
}
_PERIOD_THEMES = {
    "Sun": "ownership and visible contribution", "Moon": "team needs and responsiveness",
    "Mercury": "communication, analysis and coordination", "Venus": "collaboration and negotiation",
    "Mars": "initiative and execution", "Jupiter": "learning and mentoring",
    "Saturn": "accountability and sustained delivery", "Rahu": "unfamiliar work and experimentation",
    "Ketu": "reviewing priorities and specialist work",
}
_THEMES = {
    "growth": ("Growth and learning", "Explore learning, mentoring and visible work.",
               "Check capacity and role requirements before expanding commitments."),
    "responsibility": ("Responsibility and structure", "Strengthen delivery, routines and ownership.",
                       "Allow time for review and keep workload sustainable."),
    "review": ("Review and adjustment", "Resolve friction and revise plans using feedback.",
               "Check expectations and terms carefully before making a major commitment."),
    "integration": ("Concentrated career focus", "Clarify priorities where responsibilities overlap.",
                    "A conjunction combines themes and is not automatically favorable."),
    "change": ("Adaptation and change", "Test new approaches with small, reversible steps.",
               "Verify assumptions before changing an established arrangement."),
    "development": ("Development and cooperation", "Build skills and seek constructive collaboration.",
                    "Translate supportive symbolism into demonstrable work."),
    "emphasis": ("Career themes in focus", "Review the responsibilities highlighted by the contact.",
                 "This contact alone does not establish a helpful or difficult month."),
}
_OUTLOOKS = {
    "mixed": "Growth with adjustments",
    "review": "Review and adapt",
    "growth_and_responsibility": "Growth with responsibility",
    "growth": "Learning and development",
    "responsibility": "Consolidate and deliver",
    "integration": "Clarify career priorities",
    "change": "Adapt and explore",
    "period_context": "Period-led career themes",
    "no_specific_activation": "No specific career activation found",
    "unavailable": "Timing unavailable",
    "emphasis": "Career themes in focus",
}


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def _inclusive_end(end: datetime) -> str:
    return (end - timedelta(microseconds=1)).date().isoformat()


def _covers(intervals: List[Tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    cursor = start
    for left, right in sorted(intervals):
        if left > cursor:
            break
        cursor = max(cursor, right)
        if cursor >= end:
            return True
    return False


def _transit_theme(window: Dict[str, Any], system: str) -> str:
    if system == "vedic":
        number = window.get("moon_relative_house")
        favorable = VEDIC_MOON_TONE_METHOD["supportive_houses"].get(window.get("transit_body"))
        if type(number) is not int or not 1 <= number <= 12 or not favorable:
            return "emphasis"
        return "growth" if number in favorable else "review"
    aspect = str(window.get("aspect") or "").casefold()
    if aspect in {"square", "opposition"}:
        return "review"
    if aspect == "conjunction":
        return "integration"
    if window.get("transit_body") == "Saturn":
        return "responsibility"
    if window.get("transit_body") in {"Uranus", "Neptune", "Pluto"}:
        return "change"
    return "development"


def _ordinal(number: int) -> str:
    """Format a 1-based sign position without teen-suffix errors."""
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def monthly_career_label(status: str, themes: set[str]) -> Dict[str, str]:
    """Summarize the calculated themes without treating missing data as neutral.

    A mixed month stays neutral, with the conflict stated in its reason. A
    responsibility, change or conjunction theme alone has no signed verdict.
    Dasha lord names and contact counts never decide the label.
    """
    if status in {"unavailable", "partial"}:
        return {"label": "Unavailable", "reason": "There is not enough complete timing data to give this month a fair label."}
    supportive = bool(themes & {"growth", "development"})
    challenging = "review" in themes
    if supportive and challenging:
        return {"label": "Neutral", "reason": "Mixed themes: there is room to make progress, alongside pressure or changes to manage."}
    if challenging:
        return {"label": "Negative", "reason": "The calculated themes call for extra care, patience and adjustment."}
    if supportive:
        return {"label": "Positive", "reason": "The calculated themes support learning, cooperation or taking work forward."}
    if not themes:
        return {"label": "Neutral", "reason": "No clear positive or negative career theme was found by this timing method."}
    return {"label": "Neutral", "reason": "The emphasis is on duties, choices or change, with no clear positive or negative direction."}


def monthly_career_display_tone(
    month: Dict[str, Any], themes: Optional[set[str]] = None, transit_status: Optional[str] = None,
) -> Dict[str, str]:
    """Translate the internal monthly classification into plain transit-tone labels.

    The underlying Positive/Neutral/Negative values remain calculation codes for
    compatibility and validation. Reader-facing copy distinguishes actual
    supportive/demanding mixtures from months with no directional tone.
    """
    themes = set(themes or ())
    transit_incomplete = (
        not str(transit_status).startswith("calculated") if transit_status is not None
        else month.get("status") == "unavailable"
    )
    if transit_incomplete:
        return {"label": "Unavailable", "reason": "The available timing data is incomplete, so no monthly transit tone is assigned."}
    supportive = bool(themes & {"growth", "development"})
    demanding = "review" in themes
    if supportive and demanding:
        return {"label": "Mixed", "reason": "Both supportive and demanding contacts are selected in this period; one does not cancel the other."}
    if demanding:
        return {"label": "Demanding", "reason": "The selected transit contacts call for care with pressure, expectations or adjustment."}
    if supportive:
        return {"label": "Supportive", "reason": "Supportive contacts are selected without a demanding contact under this monthly check."}
    if themes:
        return {"label": "Emphasis only", "reason": "The selected contacts emphasize duties, choices or change without a clear supportive or demanding tone."}
    if transit_status is None and month.get("career_inference_label") == "Unavailable":
        return {"label": "Unavailable", "reason": "The available timing data is incomplete, so no monthly transit tone is assigned."}
    return {"label": "No clear signal", "reason": "No supportive or demanding contact was selected by this limited monthly method."}


def monthly_career_contact_sort_key(item: Dict[str, Any], tone_label: str = "") -> Tuple[Any, ...]:
    """Order contacts consistently for the month label, evidence list and prose."""
    theme = str(item.get("theme") or "")
    if tone_label in {"Demanding", "Mixed"}:
        tone_priority = 0 if theme == "review" else 1 if theme in {"growth", "development"} else 2
    elif tone_label == "Supportive":
        tone_priority = 0 if theme in {"growth", "development"} else 1 if theme == "review" else 2
    else:
        tone_priority = 0
    references = set(item.get("calculation_references") or item.get("target_references") or [])
    target = " ".join(str(item.get("target") or "").casefold().split())
    if "angle:mc" in references or target in {"mc", "midheaven", "natal midheaven"}:
        career_priority = 0
    elif "ruler:10" in references or item.get("is_career_ruler_contact"):
        career_priority = 1
    else:
        houses = set(item.get("relevant_houses") or item.get("houses") or [])
        try:
            house_numbers = {int(value) for value in houses}
        except (TypeError, ValueError):
            house_numbers = set()
        career_priority = next((rank for rank, number in enumerate((10, 6, 2, 11), start=2)
                                if number in house_numbers), 6)
    try:
        orb = float(item.get("orb_degrees", item.get("orb")))
    except (TypeError, ValueError, OverflowError):
        orb = 999.0
    return (
        tone_priority, career_priority, orb,
        str(item.get("start_date") or ""),
        str(item.get("transit_body") or ""), str(item.get("target") or ""),
        str(item.get("relation") or item.get("aspect") or ""), str(item.get("id") or ""),
    )


def _monthly_practical_focus(system: str, label: str, themes: set[str], opportunities: List[str]) -> List[str]:
    """Keep a month's practical instruction aligned with its calculated label."""
    if system != "western":
        return opportunities or ["Review actual work results, feedback and role requirements."]
    if label == "Negative" and "review" in themes:
        if "responsibility" in themes:
            return [
                "Review the demanding contact first: check workload, expectations and terms; use any steadier theme to plan follow-through."
            ]
        return ["Review expectations, workload and terms before adding commitments or making a major change."]
    if label == "Neutral" and "review" in themes and themes & {"growth", "development"}:
        return [
            "Use a constructive opening for one defined task while checking competing demands; agree capacity and scope before expanding commitments."
        ]
    return opportunities or ["Review actual work results, feedback and role requirements."]


def _contextual_monthly_focus(
    professional_context: Optional[Dict[str, Any]], label: str, month_number: int,
) -> Optional[str]:
    """Turn a supplied career goal into a practical monthly prompt, not a timing score."""
    context = normalize_professional_context(professional_context)
    if not context.get("goal_supplied"):
        return None
    raw = context.get("raw_context") or {}
    direction = " ".join(str(raw.get(key) or "") for key in (
        "primary_aspiration", "target_profession", "desired_profession", "desired_role", "target_role", "preferred_path",
    ))
    is_promotion = bool(
        "professional_advancement" in (context.get("achievement_archetype") or [])
        or re.search(r"\b(promot\w*|advanc\w*|career growth|leadership)\b", direction, re.I)
    )
    is_job_search = bool(
        context.get("goal_supplied") and not is_promotion
        and (
            context.get("preferred_path_category") == "employment"
            or re.search(r"\b(search\w*|look\w* for|apply\w*|job|employment|translator|interpreter|locali[sz]\w*)\b", direction, re.I)
        )
    )
    phase = max(0, min(7, (max(1, int(month_number)) - 1) // 3))
    if is_job_search:
        actions = (
            "compare current vacancies with your stated direction and list required skills, credentials and access conditions",
            "prepare role-specific application materials and work samples that demonstrate relevant experience",
            "submit targeted applications and ask informed contacts about realistic openings",
            "prepare interview examples and use employer feedback to identify any gap to address",
            "review response patterns and refine role criteria or search channels using actual evidence",
            "pursue the best-matched openings and verify language, credential and location requirements",
            "compare written offers, compensation, benefits, responsibilities and transition costs",
            "plan a transition only after terms and work authorization are confirmed; keep alternatives open",
        )
        action = actions[phase]
        if label == "Unavailable":
            lead = "The timing label is unavailable, so use this only as a general planning step: "
        elif label == "Negative":
            lead = "Use this month to review requirements and protect your current position before acting: "
        elif label == "Positive":
            lead = "A practical use of this planning period is to "
        else:
            lead = "Continue the search in a measured way: "
        result = lead + action + "."
        overseas = bool(re.search(r"\b(overseas|abroad|international|foreign|global|relocat\w*)\b", direction, re.I))
        if overseas and phase in {0, 2, 4, 6, 7}:
            result += " Verify work authorization, sponsorship and relocation costs before committing."
        return result
    if is_promotion:
        actions = (
            "compare promotion criteria with documented results and feedback",
            "agree one stretch responsibility with clear authority and a review measure",
            "record decisions, stakeholder input and outcomes from a contained initiative",
            "ask for feedback on delegation, judgment and delivery beyond your own tasks",
            "review progress against the role criteria and address any evidence gap",
            "clarify decision rights, resources and accountability before taking on broader scope",
            "prepare a concise case linking results to the responsibilities you are seeking",
            "review written scope, compensation and support before accepting expanded duties",
        )
        action = actions[phase]
        if label == "Unavailable":
            return "The timing label is unavailable; as a general planning step, " + action + "."
        if label == "Negative":
            return "Prioritize clarity and safeguards: " + action + "."
        if label == "Positive":
            return "A practical use of this planning period is to " + action + "."
        return "Use this period for a measured review: " + action + "."
    return None


def vedic_transit_day_breakdown(start_date: str, end_date_exclusive: str, contacts: List[Dict[str, Any]]) -> Dict[str, int]:
    """Count each UTC sample day once, regardless of how many targets it hits.

    These counts expose duration; they are not an outcome score or weights
    for combining Dasha, natal strength and transits.
    """
    counts = dict.fromkeys(("supportive_only", "mixed", "demanding_only", "unrated", "no_selected_contact"), 0)
    day, end = date.fromisoformat(start_date), date.fromisoformat(end_date_exclusive)
    transits = [item for item in contacts if item.get("theme") != "period_context"]
    while day < end:
        stamp = day.isoformat()
        themes = {item["theme"] for item in transits if item["start_date"] <= stamp <= item["end_date"]}
        supportive, demanding = bool(themes & {"growth", "development"}), "review" in themes
        category = ("unrated" if "emphasis" in themes else "mixed" if supportive and demanding else
                    "supportive_only" if supportive else "demanding_only" if demanding else
                    "unrated" if themes else "no_selected_contact")
        counts[category] += 1
        day += timedelta(days=1)
    return counts


def vedic_label_diagnostics(months: List[Dict[str, Any]], evidence: List[Dict[str, Any]], start_date: str, end_date_exclusive: str) -> Dict[str, Any]:
    start, end = _midnight(date.fromisoformat(start_date)), _midnight(date.fromisoformat(end_date_exclusive))
    return {
        "month_counts": {label: sum(month["career_inference_label"] == label for month in months)
                         for label in ("Positive", "Neutral", "Negative", "Unavailable")},
        "persistent_demanding_bodies": [body for body in VEDIC_TRANSIT_METHOD["bodies"] if _covers(
            [(datetime.fromisoformat(item["start_utc"].replace("Z", "+00:00")),
              datetime.fromisoformat(item["end_utc_exclusive"].replace("Z", "+00:00")))
             for item in evidence if item.get("transit_body") == body and item["theme"] == "review"], start, end)],
    }


def western_label_diagnostics(
    months: List[Dict[str, Any]], evidence: List[Dict[str, Any]], house_system: Optional[str],
) -> Dict[str, Any]:
    """Expose the factors and deterministic decision behind every Western month label."""
    by_id = {item.get("id"): item for item in evidence if item.get("id")}
    records = []
    for month in months:
        active = [by_id[identity] for identity in month.get("evidence_ids") or [] if identity in by_id]
        transit_factors = [
            {
                "evidence_id": item.get("id"),
                "transit_body": item.get("transit_body"),
                "target": item.get("target"),
                "relation": item.get("relation"),
                "start_date": item.get("start_date"),
                "end_date": item.get("end_date"),
                "closest_date": item.get("closest_date"),
                "orb_degrees": item.get("orb_degrees"),
                "theme": item.get("theme"),
                "house_roles": list(item.get("relevant_houses") or []),
                "calculation_references": list(item.get("calculation_references") or []),
            }
            for item in active if item.get("theme") != "period_context"
        ]
        themes = sorted({item.get("theme") for item in transit_factors if item.get("theme")})
        supportive = sorted(set(themes) & {"growth", "development"})
        demanding = sorted(set(themes) & {"review"})
        other = sorted(set(themes) - set(supportive) - set(demanding))
        if month.get("status") in {"unavailable", "partial"}:
            rule = "incomplete_timing_data"
        elif supportive and demanding:
            rule = "support_and_pressure_means_neutral"
        elif demanding:
            rule = "pressure_only_means_negative"
        elif supportive:
            rule = "support_only_means_positive"
        elif not themes:
            rule = "no_clear_theme_means_neutral"
        else:
            rule = "unrated_emphasis_means_neutral"
        records.append({
            "month_index": month.get("index"),
            "period": {"start_date": month.get("start_date"), "end_date": month.get("end_date")},
            "input_status": month.get("status"),
            "input_themes": themes,
            "supportive_themes": supportive,
            "demanding_themes": demanding,
            "other_themes": other,
            "transit_factors": transit_factors,
            "evidence_ids": list(month.get("evidence_ids") or []),
            "rule_id": rule,
            "outcome": month.get("career_inference_label"),
            "reason": month.get("career_inference_reason"),
        })
    return {
        "version": MONTHLY_LABEL_DIAGNOSTICS_VERSION,
        "system": "western",
        "house_system": house_system,
        "label_method_version": MONTHLY_LABEL_VERSION,
        "decision_basis": "Per-month status and the distinct calculated transit themes shown below; house roles are references from the selected house system.",
        "months": records,
    }


def build_monthly_career_forecast(
    chart_input: Dict[str, Any], profile: Dict[str, Any], career_chart: Dict[str, Any],
    periods: List[Dict[str, Any]], include_dasha: bool = True,
    professional_context: Optional[Dict[str, Any]] = None,
    options: Optional[Dict[str, Any]] = None, *, as_of_date: Optional[date] = None,
    include_remedies: bool = False, event_forecast: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calculate across the requested horizon, retaining every overlapping contact.

    General career houses are selected even without a stated aspiration. This
    timeline does not infer a promotion, job-change or other event category.
    """
    as_of = as_of_date or datetime.now(timezone.utc).date()
    supplied_horizon = (professional_context or {}).get("planning_horizon")
    horizon_key, _ = normalize_planning_horizon(supplied_horizon)
    if not supplied_horizon:
        horizon_key = "24_months"
    if horizon_key not in _HORIZON_MONTHS:
        raise ValueError("Monthly career timing supports horizons of 6, 12, or 24 months, or three years.")
    horizon_months = _HORIZON_MONTHS[horizon_key]
    horizon_label = {"6_months": "Six months", "12_months": "12 months",
                     "24_months": "Two years", "3_years": "Three years"}[horizon_key]
    horizon_title = "Your next 3 years" if horizon_months == 36 else f"Your next {horizon_months} months"
    end_date = _add_months(as_of, horizon_months)
    start, end = _midnight(as_of), _midnight(end_date)
    system = str(chart_input.get("system") or "").casefold()
    if event_forecast is not None and (
        event_forecast.get("system") != system
        or event_forecast.get("window_start") != as_of.isoformat()
        or event_forecast.get("window_end_exclusive") != end_date.isoformat()
        or int(event_forecast.get("horizon_months") or 0) != horizon_months
    ):
        raise ValueError("Monthly career forecast inputs do not match the selected career event horizon.")
    time_known = bool(chart_input.get("time_known", True))
    sensitivity = profile.get("birth_time_sensitivity") or {}
    d1_sensitivity = (sensitivity.get("charts") or {}).get("d1") or {}
    d1_sensitive = (
        d1_sensitivity.get("ascendant_stable") is False
        or d1_sensitivity.get("house_placements_stable") is False
    )
    evidence: List[Dict[str, Any]] = []
    period_records: List[Dict[str, Any]] = []
    intervals: Dict[str, Tuple[datetime, datetime]] = {}
    limitations = [
        "These are symbolic career themes, not predictions of employment, promotion or earnings.",
        f"{horizon_months} consecutive monthly periods start on the report date; the final boundary is exclusive. Dates use UTC.",
        "Transit boundaries use daily samples. A contact active for part of a month does not describe every day.",
        "Contact counts are not scores, probabilities or a ranking of good and bad months.",
    ]
    transit_result: Dict[str, Any] = {"status": "unavailable", "reason": "Unsupported chart system."}
    dasha_status = "not_applicable"
    if system == "vedic":
        dasha_status = (
            "not_requested" if not include_dasha else
            "unavailable_birth_time_unknown" if not time_known else
            "unavailable_birth_time_sensitive" if d1_sensitive else
            "unavailable_house_data" if not profile.get("house_data_available") else
            "unavailable_no_periods"
        )
        if include_dasha and time_known and not d1_sensitive and profile.get("house_data_available"):
            valid_periods = []
            for period in periods:
                interval = _utc_period_interval(period)
                if (interval and interval[0] < end and interval[1] > start
                        and period.get("level") in {1, 2, 3} and period.get("lord")):
                    valid_periods.append(period)
            links = _vedic_event_period_links(
                valid_periods, CAREER_HOUSES, profile, career_chart, include_unlinked=True,
            )
            for link in links:
                interval = _utc_period_interval(link)
                if interval is None:
                    continue
                left, right = interval
                identity = f"monthly:dasha:{link['level']}:{link['lord']}:{left.isoformat()}"
                if identity in intervals:
                    continue
                intervals[identity] = (left, right)
                linked = bool(
                    link.get("event_house_link") or link.get("d1_placement_general_career_relevant")
                    or link.get("rules_general_career_houses")
                )
                record = {
                    "id": identity, "technique": "Vimshottari dasha", "theme": "period_context",
                    "start_date": left.date().isoformat(), "end_date": _inclusive_end(right),
                    "start_utc": left.isoformat(), "end_utc_exclusive": right.isoformat(),
                    "level": link["level"], "lord": link["lord"],
                    "career_linked": linked,
                    "summary": (
                        f"{link['lord']} level {link['level']} period: "
                        + ("a calculated natal career link is present." if linked else
                           "no direct career link was found under the selected rules.")
                    ),
                    "calculation_references": list(dict.fromkeys(
                        [link["period_calculation_reference"]] + link["calculation_references"]
                    )),
                    "relevant_houses": sorted(set(
                        link["rules_event_houses"] + link["rules_general_career_houses"]
                        + ([link["d1_placement_house"]] if link.get("d1_placement_relevant")
                           or link.get("d1_placement_general_career_relevant") else [])
                    )),
                    "d10_crosscheck": link["d10_crosscheck"],
                }
                period_records.append(record)
                evidence.append(record)
            if period_records:
                dasha_status = "calculated"
        if d1_sensitive:
            transit_result = {
                "status": "unavailable", "windows": [],
                "reason": "D1 houses change within the supplied birth-time uncertainty interval; house-dependent monthly timing is withheld.",
            }
        else:
            transit_result = _vedic_graha_drishti_transits(
                chart_input, profile, career_chart, CAREER_HOUSES, as_of, end_date - timedelta(days=1),
            )
        windows = transit_result.get("windows") or []
    elif system == "western":
        if event_forecast is not None:
            event_method = event_forecast.get("method") or {}
            transit_status = str(event_forecast.get("transit_status") or "unavailable")
            transit_result = {
                "calculation_status": transit_status,
                "status": transit_status,
                "timing_method_id": "western_tropical_modern" if event_method.get("tradition") == "modern" else "western_tropical_traditional",
                "sampling_step_days": 1,
                "orb_policy_degrees": event_method.get("western_orb_degrees"),
            }
            windows = [{
                "technique": "Western career transit",
                "transit_body": item.get("transit_body"),
                "target": item.get("target"),
                "natal_factor": item.get("target"),
                "target_id": item.get("target_id"),
                "relation": item.get("relation"),
                "aspect": item.get("relation"),
                "start_date": item.get("start_date"),
                "end_date": item.get("end_date"),
                "orb": item.get("orb"),
                "closest_date": item.get("closest_date"),
                "houses": list(item.get("houses") or []),
                "calculation_references": list(item.get("calculation_references") or []),
                "exact_calculation": f"Transiting {item.get('transit_body')} {item.get('relation')} natal {item.get('target')}",
            } for item in event_forecast.get("contacts") or []]
        else:
            context = normalize_professional_context(professional_context)
            context["planning_horizon"] = horizon_key
            context["planning_horizon_label"] = horizon_label
            # Always assess broad advancement/livelihood factors, including when
            # the reader has not supplied a profession or aspiration.
            context["achievement_archetype"] = list(dict.fromkeys(
                list(context.get("achievement_archetype") or [])
                + ["professional_advancement", "financial_growth"]
            ))
            assessment = evaluate_career_signatures(
                context, profile, career_chart, career_chart.get("aspects") or [], system,
                str((options or {}).get("career_interpretive_tradition") or "traditional"),
            )
            from .career_event_forecast import western_career_event_targets

            calculated_targets = western_career_event_targets(profile, career_chart)
            transit_result = calculate_western_career_timing(
                context, chart_input, profile, career_chart, assessment, today=as_of,
                calculated_targets=calculated_targets,
            )
            windows = transit_result.get("all_items") or []
    else:
        windows = []

    for window in windows:
        try:
            left = _midnight(date.fromisoformat(window["start_date"]))
            right = _midnight(date.fromisoformat(window["end_date"]) + timedelta(days=1))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if left >= right or left >= end or right <= start:
            continue
        left, right = max(left, start), min(right, end)
        references = window.get("calculation_references") or []
        identity = "monthly:transit:" + ":".join([
            str(window.get("transit_body")), str(window.get("target_id") or window.get("natal_factor")),
            str(window.get("relation") or window.get("aspect")), left.date().isoformat(),
        ])
        if identity in intervals:
            continue
        intervals[identity] = (left, right)
        evidence.append({
            "id": identity, "technique": window["technique"],
            "theme": _transit_theme(window, system),
            "start_date": left.date().isoformat(), "end_date": _inclusive_end(right),
            "start_utc": left.isoformat(), "end_utc_exclusive": right.isoformat(),
            "transit_body": window.get("transit_body"),
            "target": window.get("target") or window.get("natal_factor"),
            "target_id": window.get("target_id") or window.get("target") or window.get("natal_factor"),
            "relation": window.get("relation") or window.get("aspect"),
            "summary": window.get("exact_calculation") or window.get("traditional_interpretation") or "Calculated transit contact.",
            "calculation_references": references,
            "relevant_houses": ([window["event_house"]] if window.get("event_house") else
                                list(window.get("houses") or [])),
            "orb_degrees": window.get("orb"),
            "closest_date": window.get("closest_date"),
            "career_themes": list(window.get("linked_theme_titles") or []),
            **({key: window.get(key) for key in ("transit_sign", "natal_moon_sign", "moon_relative_house")}
               if system == "vedic" else {}),
        })

    transit_status = str(transit_result.get("calculation_status") or transit_result.get("status") or "unavailable")
    transit_ok = transit_status.startswith("calculated")
    if not time_known:
        limitations.append(
            "Birth time is unknown: Vedic house timing and Dasha are withheld; Western angles and Moon targets are excluded."
        )
    if system == "vedic" and d1_sensitive:
        limitations.append(str(transit_result["reason"]))
    if time_known and sensitivity.get("status") == "not_evaluated" and sensitivity.get("reason"):
        limitations.append(str(sensitivity["reason"]))
    months = []
    for index in range(horizon_months):
        left, right = _midnight(_add_months(as_of, index)), _midnight(_add_months(as_of, index + 1))
        contacts = [item for item in evidence if intervals[item["id"]][0] < right and intervals[item["id"]][1] > left]
        active_periods = [item for item in contacts if item["theme"] == "period_context"]
        transits = [item for item in contacts if item["theme"] != "period_context"]
        linked_periods = [item for item in active_periods if item.get("career_linked")]
        career_areas = sorted({
            _CAREER_AREAS[number] for item in transits + linked_periods
            for number in item.get("relevant_houses") or [] if number in _CAREER_AREAS
        } | {theme for item in transits for theme in item.get("career_themes") or []})
        # Read the most specific career-linked level present in the month;
        # retain every period change rather than choosing only a midpoint.
        specific_level = max((item["level"] for item in linked_periods), default=0)
        period_themes = list(dict.fromkeys(
            f"{item['lord']}: {_PERIOD_THEMES.get(item['lord'], 'review the natal period-lord factors')}"
            for item in sorted(linked_periods, key=lambda item: item["start_utc"])
            if item["level"] == specific_level
        ))
        themes = {item["theme"] for item in transits}
        notes = []
        if not transit_ok:
            notes.append(str(transit_result.get("unavailable_reason") or transit_result.get("reason") or "Transit calculation unavailable."))
        if system == "vedic" and any(item["theme"] == "emphasis" for item in transits):
            notes.append("A reliable Moon-relative transit position is missing, so a signed monthly label is unavailable.")
        if system == "vedic" and include_dasha:
            complete = all(_covers([
                intervals[item["id"]] for item in active_periods if item["level"] == level
            ], left, right) for level in (1, 2, 3))
            if not complete:
                notes.append("Complete three-level Dasha coverage is unavailable for this monthly period.")
        has_data = transit_ok or bool(active_periods)
        if not has_data:
            outlook = "unavailable"
        elif "review" in themes:
            outlook = "mixed" if themes & {"growth", "development"} else "review"
        elif themes & {"growth", "development"}:
            outlook = "growth_and_responsibility" if "responsibility" in themes else "growth"
        else:
            outlook = next((key for key in ("responsibility", "integration", "change", "emphasis") if key in themes),
                           "period_context" if linked_periods else "no_specific_activation")
        status = (
            "unavailable" if not has_data else "partial" if notes else
            "no_specific_activation" if outlook == "no_specific_activation" else "available"
        )
        inference = monthly_career_label(status, themes)
        from .career_inferences import planet_career_guidance

        period_guidance = [planet_career_guidance(item["lord"]) for item in sorted(linked_periods, key=lambda item: item["start_utc"])
                           if item["level"] == specific_level]
        opportunities = list(dict.fromkeys(
            [item["action"] for item in period_guidance if item] + [_THEMES[key][1] for key in sorted(themes)]
        ))
        cautions = list(dict.fromkeys(
            [item["watchpoint"] for item in period_guidance if item] + [_THEMES[key][2] for key in sorted(themes)] + notes
        ))
        if linked_periods:
            cautions.append("Dasha career links indicate emphasis; they do not establish whether outcomes are favorable.")
        if not has_data:
            summary = "Timing data is unavailable for this period; no monthly career outlook can be calculated."
        elif outlook == "no_specific_activation":
            summary = "No specific career activation was found under this method; this is not a negative career verdict."
        elif themes:
            summary = _OUTLOOKS[outlook] + ". " + "; ".join(_THEMES[key][0] for key in sorted(themes)) + "."
        else:
            summary = "Calculated Dasha lords connect to natal career factors; review the dated period changes below."
        if period_themes:
            summary += " Period focus - " + "; ".join(period_themes) + "."
        practical_focus = _monthly_practical_focus(system, inference["label"], themes, opportunities)
        contextual_focus = _contextual_monthly_focus(professional_context, inference["label"], index + 1)
        if contextual_focus:
            practical_focus = [contextual_focus, *practical_focus]
        overlap = any(
            max(intervals[period["id"]][0], intervals[transit["id"]][0], left)
            < min(intervals[period["id"]][1], intervals[transit["id"]][1], right)
            for period in linked_periods for transit in transits
        )
        months.append({
            "index": index + 1, "label": left.strftime("%B %Y"),
            "start_date": left.date().isoformat(), "end_date": _inclusive_end(right),
            "end_date_exclusive": right.date().isoformat(),
            "status": status, "outlook": outlook, "outlook_label": _OUTLOOKS[outlook],
            "career_inference_label": inference["label"], "career_inference_reason": inference["reason"],
            "summary": summary, "themes": [_THEMES[key][0] for key in sorted(themes)],
            "career_areas": career_areas, "period_themes": period_themes,
            "opportunities": opportunities, "cautions": cautions,
            "practical_focus": practical_focus,
            "evidence_ids": [item["id"] for item in contacts],
            "dasha_periods": [{
                "evidence_id": item["id"], "level": item["level"], "lord": item["lord"],
                "career_linked": item["career_linked"],
                "start_utc": max(intervals[item["id"]][0], left).isoformat(),
                "end_utc_exclusive": min(intervals[item["id"]][1], right).isoformat(),
            } for item in sorted(active_periods, key=lambda item: (item["level"], item["start_utc"]))],
            "dasha_transit_overlap": overlap,
            **({"label_heading": "Transit check",
                "transit_day_breakdown": vedic_transit_day_breakdown(left.date().isoformat(), right.date().isoformat(), contacts)}
               if system == "vedic" else {}),
        })
    statuses = {item["status"] for item in months}
    result = {
        "version": MONTHLY_CAREER_VERSION, "generated_on": as_of.isoformat(),
        "label_method_version": MONTHLY_LABEL_VERSION,
        "window_start": as_of.isoformat(), "window_end_exclusive": end_date.isoformat(),
        "planning_horizon": horizon_key, "planning_horizon_label": horizon_label,
        "horizon_months": horizon_months, "horizon_title": horizon_title,
        "month_basis": "rolling_months", "timezone": "UTC",
        "status": "unavailable" if statuses == {"unavailable"} else
                  "partial" if statuses & {"partial", "unavailable"} else "calculated",
        "system": system, "career_houses": list(CAREER_HOUSES) if system == "vedic" else [],
        "dasha_status": dasha_status, "transit_status": transit_status,
        "transit_method": dict(VEDIC_TRANSIT_METHOD) if system == "vedic" else {
            "id": transit_result.get("timing_method_id"),
            "sampling_step_days": transit_result.get("sampling_step_days"),
            "orb_policy_degrees": transit_result.get("orb_policy_degrees"),
        },
        "months": months, "evidence": evidence, "limitations": limitations,
    }
    if system == "vedic":
        result["label_basis"] = deepcopy(VEDIC_MOON_TONE_METHOD)
        result["label_scope"] = "moon_relative_jupiter_saturn_transits"
        result["overall_career_assessment_status"] = "not_calculated"
        result["label_policy_notes"] = [
            "Supportive requires a selected supportive contact and no demanding contact anywhere in the monthly interval.",
            "Mixed applies when supportive and demanding contacts both occur in the interval, even if one lasts only briefly. Read the day counts for duration.",
            "Demanding applies when a demanding contact is selected without a supportive contact.",
            "Dasha periods, natal strengths, yogas, D9 and D10 are not combined into this label. A complete monthly career assessment is not calculated.",
        ]
        result["label_diagnostics"] = vedic_label_diagnostics(months, evidence, as_of.isoformat(), end_date.isoformat())
        from .career_vedic_english import write_vedic_months
        write_vedic_months(result, profile, career_chart)
    elif system == "western":
        result["label_diagnostics"] = western_label_diagnostics(
            months, evidence, str((chart_input.get("options") or {}).get("house_system") or "placidus"),
        )
    from .career_monthly_remedies import add_monthly_remedies
    add_monthly_remedies(result, include_remedies)
    return result


def monthly_career_display_rows(monthly_forecast: Dict[str, Any], event_forecast: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Separate each month's dated contacts from broader period and monthly context."""
    evidence = {item.get("id"): item for item in monthly_forecast.get("evidence") or [] if item.get("id")}
    complementary = (event_forecast or {}).get("complementary_timing") or {}
    methods = complementary.get("methods") or {}
    secondary = (methods.get("secondary_progressions") or {}).get("contacts") or []
    solar_arcs = (methods.get("solar_arcs") or {}).get("contacts") or []
    profections = [
        item for item in (methods.get("annual_profections") or {}).get("periods") or []
        if item.get("career_relevant") is not False
    ]
    event_assessments_by_month = {}
    if str((event_forecast or {}).get("system") or "").casefold() == "vedic":
        from .career_event_forecast import monthly_event_rows

        event_assessments_by_month = {
            (item.get("start_date"), item.get("end_date")): item.get("topics") or []
            for item in monthly_event_rows(event_forecast)
        }

    def interval(record: Dict[str, Any]):
        try:
            if record.get("start_utc") and record.get("end_utc_exclusive"):
                left = datetime.fromisoformat(str(record["start_utc"]).replace("Z", "+00:00"))
                right = datetime.fromisoformat(str(record["end_utc_exclusive"]).replace("Z", "+00:00"))
                if left.tzinfo is None:
                    left = left.replace(tzinfo=timezone.utc)
                else:
                    left = left.astimezone(timezone.utc)
                if right.tzinfo is None:
                    right = right.replace(tzinfo=timezone.utc)
                else:
                    right = right.astimezone(timezone.utc)
                return left, right
            left_date = date.fromisoformat(str(record["start_date"]))
            right_date = date.fromisoformat(str(record.get("end_date_exclusive") or (date.fromisoformat(str(record["end_date"])) + timedelta(days=1))))
            return _midnight(left_date), _midnight(right_date)
        except (KeyError, TypeError, ValueError):
            return None

    def month_bounds(month: Dict[str, Any]):
        left = _midnight(date.fromisoformat(str(month["start_date"])))
        right = _midnight(date.fromisoformat(str(month["end_date"])) + timedelta(days=1))
        return left, right

    def clipped_dates(record: Dict[str, Any], left: datetime, right: datetime):
        source = interval(record)
        if source is None:
            return None
        active_left, active_right = max(left, source[0]), min(right, source[1])
        if active_left >= active_right:
            return None
        return active_left.date().isoformat(), (active_right - timedelta(microseconds=1)).date().isoformat()

    def display_range(record: Dict[str, Any]):
        if record.get("end_date_exclusive") and record.get("start_date"):
            return str(record["start_date"]) + " to " + str(record["end_date_exclusive"])
        source = interval(record)
        if source is None:
            return "dates unavailable"
        start_date = source[0].date().isoformat()
        end_date = (source[1] - timedelta(microseconds=1)).date().isoformat()
        return start_date if start_date == end_date else start_date + " to " + end_date

    def contact_line(item: Dict[str, Any], active_dates, *, method: str = "") -> str:
        body = str(item.get("transit_body") or "Transit")
        relation = str(item.get("relation") or item.get("aspect") or "contact")
        target = str(item.get("target") or item.get("natal_target") or "career factor")
        transit = f"Transiting {body} {relation} natal {target}"
        if method == "secondary_progressions":
            moving = str(item.get("moving_point") or "planet")
            moving = moving if moving.startswith("Progressed ") else "Progressed " + moving
            transit = f"{moving} {relation} natal {target}"
        elif method == "solar_arcs":
            moving = str(item.get("moving_point") or "point")
            moving = moving if moving.startswith("Directed ") else "Solar arc directed " + moving
            transit = f"{moving} {relation} natal {target}"
        full_range = display_range(item)
        in_month = active_dates[0] if active_dates[0] == active_dates[1] else active_dates[0] + " to " + active_dates[1]
        details = [f"window {full_range}; active in this period {in_month}"]
        if item.get("orb_degrees") is not None:
            details.append(f"closest orb {item['orb_degrees']} degrees")
        if item.get("career_themes"):
            details.append("career links: " + ", ".join(str(value) for value in item["career_themes"][:2]))
        references = set(item.get("calculation_references") or item.get("target_references") or [])
        if "angle:mc" in references:
            details.append("natal Midheaven")
        if "ruler:10" in references or item.get("is_career_ruler_contact"):
            details.append("natal 10th-house ruler")
        return transit + " (" + "; ".join(details) + ")."

    def compact_contact_line(item: Dict[str, Any], active_dates) -> str:
        left = date.fromisoformat(active_dates[0])
        right = date.fromisoformat(active_dates[1])
        if left == right:
            active_range = left.strftime("%d %b %Y")
        elif left.month == right.month and left.year == right.year:
            active_range = f"{left.day:02d}-{right.day:02d} {right.strftime('%b %Y')}"
        elif left.year == right.year:
            active_range = left.strftime("%d %b") + " to " + right.strftime("%d %b %Y")
        else:
            active_range = left.strftime("%d %b %Y") + " to " + right.strftime("%d %b %Y")
        body = str(item.get("transit_body") or "Transit")
        relation = str(item.get("relation") or item.get("aspect") or "contact")
        target = str(item.get("target") or item.get("natal_target") or "career factor")
        references = set(item.get("calculation_references") or item.get("target_references") or [])
        normalized_target = " ".join(target.casefold().split())
        roles = []
        if "angle:mc" in references and normalized_target not in {"mc", "midheaven", "natal midheaven"}:
            roles.append("Midheaven")
        if "ruler:10" in references or item.get("is_career_ruler_contact"):
            roles.append("10th-house ruler")
        role_note = " (" + ", ".join(roles) + ")" if roles else ""
        theme = str(item.get("theme") or "")
        signal = " (supportive)" if theme in {"growth", "development"} else " (demanding)" if theme == "review" else ""
        return f"{active_range} - {body} {relation} natal {target}{role_note}{signal}"

    def vedic_interpretation(month: Dict[str, Any], transit_records: List[Dict[str, Any]], tone: Dict[str, str]) -> str:
        """Lead with the month's highest-priority dated contact, then add context."""
        if transit_records:
            try:
                left, right = month_bounds(month)
            except (KeyError, TypeError, ValueError):
                left = right = None

            def explain_contact(item: Dict[str, Any]) -> str:
                active_dates = clipped_dates(item, left, right) if left and right else None
                date_text = ""
                if active_dates:
                    start = date.fromisoformat(active_dates[0]).strftime("%d %b %Y")
                    end = date.fromisoformat(active_dates[1]).strftime("%d %b %Y")
                    date_text = ", active " + (start if start == end else start + " to " + end)
                body = str(item.get("transit_body") or "Transit")
                relation = str(item.get("relation") or "contact")
                target = str(item.get("target") or "a selected D1 career factor")
                text = (f"Transiting {body} shares a sign with {target}"
                        if relation == "same sign" else
                        f"Transiting {body} makes its {relation} to {target}")
                houses = []
                for value in item.get("relevant_houses") or []:
                    try:
                        number = int(value)
                    except (TypeError, ValueError):
                        continue
                    role = _CAREER_AREAS.get(number)
                    if role and role not in houses:
                        houses.append(role)
                if houses:
                    text += ", linking it with " + " and ".join(houses[:2])
                text += date_text + ". "
                relative = item.get("moon_relative_house")
                if isinstance(relative, int) and 1 <= relative <= 12:
                    relative_tone = ("supportive" if item.get("theme") in {"growth", "development"}
                                     else "demanding" if item.get("theme") == "review" else "unrated")
                    text += (
                        f"In this limited check, {body} is in the {_ordinal(relative)} sign from your birth Moon, "
                        f"a {relative_tone} position."
                    )
                else:
                    text += "Its tone from the birth Moon is not available in this report."
                return text

            leading = transit_records[0]
            lead_label = "Leading available contact: " if tone["label"] == "Unavailable" else "Leading contact: "
            text = lead_label + explain_contact(leading)
            if tone["label"] == "Mixed":
                leading_supportive = leading.get("theme") in {"growth", "development"}
                contrasting = next((
                    item for item in transit_records
                    if (item.get("theme") in {"growth", "development"}) != leading_supportive
                    and item.get("theme") in {"growth", "development", "review"}
                ), None)
                if contrasting:
                    text += " A contrasting contact is also selected: " + explain_contact(contrasting)
            if month.get("period_themes"):
                period_focus = "; then ".join(str(item).split(": ", 1)[-1] for item in month["period_themes"])
                text += " Vimshottari context: " + period_focus + "."
            return text

        transit_status = str(monthly_forecast.get("transit_status") or "unavailable")
        if not transit_status.startswith("calculated"):
            text = "Transit timing data is unavailable for this month, so no leading career contact or monthly tone can be assigned."
        else:
            text = (
                "No selected career-relevant transit contact is active in this month. "
                "The monthly tone comes from the limited Jupiter/Saturn check counted from your birth Moon; it is not a separate career-event trigger."
            )
        if month.get("period_themes"):
            period_focus = "; then ".join(str(item).split(": ", 1)[-1] for item in month["period_themes"])
            text += " Vimshottari background context: " + period_focus + "."
        return text

    def event_status_summary(assessments: List[Dict[str, Any]], month: Dict[str, Any]) -> List[str]:
        labels_by_key = {
            "converging": "Combined criteria met",
            "partial_activation": "Partial: some criteria met",
            "no_activation": "no activation",
            "transit_only": "transit context only",
            "insufficient_data": "unavailable",
        }
        event_records = {
            str(item.get("event_id") or ""): item
            for item in (event_forecast or {}).get("events") or []
            if isinstance(item, dict)
        }
        try:
            month_index = int(month.get("index") or 0) - 1
            month_left, month_right = month_bounds(month)
        except (TypeError, ValueError):
            month_index, month_left, month_right = -1, None, None

        def event_dates(assessment: Dict[str, Any], key: str) -> str:
            if key != "converging":
                return ""
            record = event_records.get(str(assessment.get("event_id") or ""))
            if not record or month_index < 0 or month_left is None or month_right is None:
                return ""
            event_months = record.get("months") or []
            if month_index >= len(event_months):
                return ""
            month_record = event_months[month_index]
            window_ids = set(month_record.get("window_ids") or [])
            ranges: List[Tuple[date, date]] = []
            for window in record.get("windows") or []:
                calculation = window.get("calculation") or {}
                if window.get("id") not in window_ids or calculation.get("activation") != key:
                    continue
                active = clipped_dates(window, month_left, month_right)
                if not active:
                    continue
                if active[0] == month.get("start_date") and active[1] == month.get("end_date"):
                    continue
                try:
                    left_date = date.fromisoformat(active[0])
                    right_date = date.fromisoformat(active[1])
                except ValueError:
                    continue
                ranges.append((left_date, right_date))
            if not ranges:
                return ""
            merged_ranges: List[Tuple[date, date]] = []
            for start_date, end_date in sorted(set(ranges)):
                if merged_ranges and start_date <= merged_ranges[-1][1] + timedelta(days=1):
                    merged_ranges[-1] = (merged_ranges[-1][0], max(merged_ranges[-1][1], end_date))
                else:
                    merged_ranges.append((start_date, end_date))
            if (
                len(merged_ranges) == 1
                and merged_ranges[0][0].isoformat() == str(month.get("start_date"))
                and merged_ranges[0][1].isoformat() == str(month.get("end_date"))
            ):
                return ""

            def short_date(value: date) -> str:
                return str(value.day) + " " + value.strftime("%b")

            return "; ".join(
                short_date(start_date) + (" to " + short_date(end_date) if end_date != start_date else "")
                + (" " + str(end_date.year) if start_date.year != end_date.year else "")
                for start_date, end_date in merged_ranges
            )

        result = []
        for assessment in assessments:
            title = str(assessment.get("title") or "Career timing")
            statuses = assessment.get("timing_statuses") or []
            labels = []
            seen = set()
            for item in statuses:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("key") or "")
                label = labels_by_key.get(key)
                if not label:
                    continue
                duration = str(item.get("duration") or "").strip()
                detail = label + (" (" + duration + ")" if duration else "")
                active_dates = event_dates(assessment, key)
                if active_dates:
                    detail += "; " + active_dates
                if detail not in seen:
                    labels.append(detail)
                    seen.add(detail)
            if not labels:
                details = assessment.get("details") or []
                first = str(details[0] if details else "")
                label = (
                    "no combined window" if "No combined timing window" in first else
                    "transit context only" if "Transit context only" in first else
                    "unavailable" if "unavailable" in first.casefold() else
                    "no timing status available"
                )
                labels = [label]
            else:
                label = "; ".join(labels)
            result.append(title + ": " + (label if labels else "no timing status available"))
        return result

    rows = []
    first_remedy_period: Dict[Tuple[str, str], int] = {}
    for month in monthly_forecast.get("months") or []:
        left, right = month_bounds(month)
        active_ids = set(month.get("evidence_ids") or [])
        active_records = [evidence[identity] for identity in active_ids if identity in evidence and evidence[identity].get("theme") != "period_context"]
        month_themes = {str(item.get("theme") or "") for item in active_records}
        display_tone = monthly_career_display_tone(
            month, month_themes, str(monthly_forecast.get("transit_status") or "unavailable"),
        )
        active_records.sort(key=lambda item: monthly_career_contact_sort_key(item, display_tone["label"]))
        supportive_records = [item for item in active_records if item.get("theme") in {"growth", "development"}]
        demanding_records = [item for item in active_records if item.get("theme") == "review"]
        primary_records = []
        if supportive_records and demanding_records:
            primary_records = [demanding_records[0], supportive_records[0]]
        elif supportive_records:
            primary_records = [supportive_records[0]]
        elif demanding_records:
            primary_records = [demanding_records[0]]
        if primary_records:
            selected_records = primary_records
            selected_ids = {item.get("id") for item in selected_records}
            active_records = selected_records + [item for item in active_records if item.get("id") not in selected_ids]
        active_contacts = []
        active_contact_briefs = []
        for item in active_records:
            active_dates = clipped_dates(item, left, right)
            if active_dates:
                active_contacts.append(contact_line(item, active_dates))
                active_contact_briefs.append(compact_contact_line(item, active_dates))

        def orb_rank(item: Dict[str, Any]) -> float:
            try:
                return float(item.get("orb_degrees"))
            except (TypeError, ValueError, OverflowError):
                return 999.0

        progressed_contacts = []
        progressed_contact_count = 0
        for item in secondary:
            active_dates = clipped_dates(item, left, right)
            if active_dates:
                progressed_contact_count += 1
                progressed_contacts.append((0 if item.get("moving_point") == "Moon" else 1,
                                            orb_rank(item),
                                            contact_line(item, active_dates, method="secondary_progressions")))
        progressed_contacts = [item[2] for item in sorted(progressed_contacts)[:3]]

        arc_contacts = []
        for item in solar_arcs:
            active_dates = clipped_dates(item, left, right)
            if active_dates:
                arc_contacts.append((orb_rank(item), contact_line(item, active_dates, method="solar_arcs")))
        solar_arc_contact_count = len(arc_contacts)
        arc_contacts = [item[1] for item in sorted(arc_contacts)[:2]]

        profection_context = []
        house_themes = {
            2: "income and resources", 6: "daily work and service",
            7: "clients and agreements", 8: "shared resources and change",
            9: "learning and wider reach", 10: "career and public role",
            11: "teams, networks and rewards", 12: "work behind the scenes",
        }
        for item in profections:
            active_dates = clipped_dates(item, left, right)
            if not active_dates:
                continue
            ruler_placement = (f"; {item['ruler']} is natal in house {item['ruler_natal_house']}"
                               if item.get("ruler_natal_house") else "")
            active_range = active_dates[0] if active_dates[0] == active_dates[1] else active_dates[0] + " to " + active_dates[1]
            birthday_year = (
                f"local birthday-year interval {item.get('start_date')} to before {item.get('end_date_exclusive')}"
                if item.get("start_date") and item.get("end_date_exclusive") else
                "local birthday-year interval " + display_range(item)
            )
            profection_context.append(
                f"Annual profection: whole-sign house {item['house']} ({house_themes.get(item['house'], 'work theme')}) "
                f"in {item['sign']}, ruled by {item['ruler']}{ruler_placement}; "
                f"{birthday_year}; overlaps this period {active_range}. Optional background context, not a transit event."
            )
        background_periods = []
        levels = {1: "Mahadasha", 2: "Antardasha", 3: "Pratyantardasha"}
        for item in month.get("dasha_periods") or []:
            active_dates = clipped_dates(item, left, right)
            if active_dates:
                date_range = active_dates[0] if active_dates[0] == active_dates[1] else active_dates[0] + " to " + active_dates[1]
                background_periods.append(
                    f"{levels.get(item.get('level'), 'Dasha')} {item.get('lord')} ({date_range}); "
                    + ("career-linked period context." if item.get("career_linked") else "no direct career link under the selected rules.")
                )
        practical_focus = month.get("practical_focus") or []
        if isinstance(practical_focus, str):
            practical_focus = [practical_focus]
        day_labels = {
            "supportive_only": "supportive-only",
            "mixed": "mixed",
            "demanding_only": "demanding-only",
            "unrated": "unrated",
            "no_selected_contact": "no selected contact",
        }
        day_breakdown = month.get("transit_day_breakdown") or {}
        transit_day_summary = "; ".join(
            f"{day_labels[key]}: {int(value)} days"
            for key, value in day_breakdown.items()
            if key in day_labels and value
        )
        remedies = []
        for remedy in month.get("remedies") or []:
            item = dict(remedy)
            practice_key = (
                str(remedy.get("planet") or "").casefold(),
                " ".join(str(remedy.get("practice") or "").casefold().split()),
            )
            first_period = first_remedy_period.setdefault(
                practice_key, int(month.get("index") or len(rows) + 1)
            )
            item["repeat_of_period"] = (
                first_period if first_period != month.get("index") else None
            )
            remedies.append(item)
        event_assessments = event_assessments_by_month.get(
            (month.get("start_date"), month.get("end_date")), []
        )
        rows.append({
            **month,
            "career_inference_display_label": display_tone["label"],
            "career_inference_display_reason": display_tone["reason"],
            "active_natal_contacts": active_contacts[:5],
            "active_natal_contact_count": len(active_contacts),
            "active_natal_contact_briefs": active_contact_briefs[:2],
            "display_remedies": remedies,
            "progressed_contacts": progressed_contacts,
            "progressed_contact_count": progressed_contact_count,
            "solar_arc_contacts": arc_contacts,
            "solar_arc_contact_count": solar_arc_contact_count,
            "annual_profection_context": profection_context,
            "background_period_context": background_periods,
            "event_assessments": event_assessments,
            "transit_day_summary": transit_day_summary,
            **({
                "monthly_interpretation": vedic_interpretation(month, active_records, display_tone),
                "event_timing_summary": event_status_summary(event_assessments, month),
            } if str(monthly_forecast.get("system") or "").casefold() == "vedic" else {}),
        })
    return rows


def monthly_career_method_summary(
    monthly_forecast: Dict[str, Any], event_forecast: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Describe the timing streams shown in monthly career sections."""
    if str(monthly_forecast.get("system") or "").casefold() != "western":
        dasha_status = str(monthly_forecast.get("dasha_status") or "unavailable_no_periods")
        if dasha_status == "calculated":
            dasha_note = (
                "Vimshottari periods were calculated and are shown as broader background context. "
                "They do not set the monthly Jupiter/Saturn transit labels."
            )
        elif dasha_status == "not_requested":
            dasha_note = (
                "Vimshottari periods were not requested. The monthly Jupiter/Saturn transit themes "
                "remain available; Dasha-based event assessments are unavailable in this report."
            )
        else:
            unavailable_reasons = {
                "unavailable_birth_time_unknown": "the birth time is unknown",
                "unavailable_birth_time_sensitive": "house placements are sensitive to the supplied birth-time uncertainty",
                "unavailable_house_data": "required house data is unavailable",
                "unavailable_no_periods": "no valid periods overlap the selected horizon",
            }
            reason = unavailable_reasons.get(dasha_status, "required period data is unavailable")
            dasha_note = (
                f"Vimshottari periods were requested but could not be calculated because {reason}. "
                "The monthly Jupiter/Saturn transit themes are separate; Dasha-based event assessments "
                "are unavailable in this report."
            )
        return [
            "Monthly Vedic themes use the selected Jupiter/Saturn transit method. "
            + dasha_note
            + " Monthly labels are symbolic context, not event predictions."
        ]
    lines = [
        "Rolling transit contacts are daily-sampled aspects to natal career factors; their displayed boundaries are approximate and a contact may cover only part of a month."
    ]

    methods = (((event_forecast or {}).get("complementary_timing") or {}).get("methods") or {})
    definitions = (
        ("secondary_progressions", "Secondary progressions", "One mean solar day after birth maps to one tropical year; progressed angles, when available, use the progressed date at the natal birthplace and selected house system. Candidates are sampled weekly and refined daily to a 1-degree orb."),
        ("solar_arcs", "Solar arcs", "Directed contacts are checked against natal career factors using weekly candidate sampling, daily refinement and a 1-degree orb."),
        ("annual_profections", "Optional annual profections", "Whole-sign houses advance at each birthday; relevant years are shown as background context, not dated transit events."),
    )
    for key, label, description in definitions:
        method = methods.get(key) or {}
        status = str(method.get("status") or "unavailable")
        if not method:
            state = "Not calculated in this saved report; regenerate to include this method."
        elif status == "unavailable":
            state = "Unavailable: " + str(method.get("unavailable_reason") or "required chart data is unavailable.")
        elif key == "annual_profections":
            relevant = [item for item in method.get("periods") or [] if item.get("career_relevant") is not False]
            state = (f"{len(relevant)} career-relevant birthday-year period(s) overlap this horizon."
                     if relevant else "No career-relevant profection period overlaps this horizon.")
        elif status == "calculated_no_contacts":
            state = "No career-factor contact met the configured orb during this horizon."
        else:
            count = int(method.get("evidence_count") or len(method.get("contacts") or []))
            state = f"{count} contact window(s) calculated across this horizon."
        lines.append(f"{label}: {description} {state}")
    return lines
