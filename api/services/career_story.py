"""A connected Western career reading with complete, auditable input coverage.

The calculator and signature matcher own the facts and verdicts. This layer
connects their implications, including qualifications and secondary testimony;
it does not turn a collection of favorable factors into an outcome score.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from itertools import combinations
import hashlib
import json
from math import isfinite
from typing import Any, Callable, Dict, Iterable, List

from .career_inferences import _HOUSE_AREAS, _ROLES, _SIGN_STYLE
from .career_house_system import normalize_house_system
from .constants import sign_name_from_lon
from .dignities import RULERS
from .houses import house_of
from .aspects import DEFAULT_ORB, MAJOR, find_aspects


CAREER_STORY_VERSION = "career-story-1.2.7"
_PLANNING_HORIZON_BANDS = ((0, 6), (6, 12), (12, 24))
_SLOW_TRANSITING_BODIES = {"Saturn", "Uranus", "Neptune", "Pluto"}
_PERSONAL = {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"}
_ASPECTS = set(MAJOR)
_SIGN_TASK = {
    "Aries": "start decisively and leave room for feedback",
    "Taurus": "make progress tangible and sustainable",
    "Gemini": "connect different pieces of information without losing the question",
    "Cancer": "protect continuity while responding to people",
    "Leo": "take visible ownership without making every disagreement personal",
    "Virgo": "turn detail into a useful improvement",
    "Libra": "negotiate a decision without leaving responsibility unresolved",
    "Scorpio": "investigate the real issue and handle sensitive information carefully",
    "Sagittarius": "connect the larger idea with evidence that can withstand scrutiny",
    "Capricorn": "build a structure that can carry the commitment",
    "Aquarius": "improve a system while keeping people connected to it",
    "Pisces": "give an intuitive or imaginative idea clear boundaries",
}
_PAIR_THEMES = {
    frozenset(("Sun", "Saturn")): "Authority and accountability become one question: recognition has to rest on work that remains sound under scrutiny. The useful expression is responsible ownership; the strain is allowing duty or fear of criticism to crowd out initiative.",
    frozenset(("Mercury", "Uranus")): "Original thinking is tied to the way information is communicated. The working advantage is a fresh explanation or redesign; the necessary discipline is to show the reasoning so that colleagues can use an idea that arrived quickly.",
    frozenset(("Mercury", "Chiron")): "Public explanations and the willingness to remain a learner meet here. A useful career expression is to make difficult material understandable without presenting unfinished understanding as certainty.",
    frozenset(("Moon", "Mars")): "Immediate needs and decisive action pull on the same decision. In work this raises the question of how to act promptly without allowing urgency, financial pressure or another person's demands to set the entire agenda.",
    frozenset(("Moon", "Mercury")): "Responsiveness to people connects with analysis and explanation. Feedback can improve a proposal when the response is translated into a clear decision rather than another round of changing instructions.",
    frozenset(("Mercury", "Jupiter")): "The detail and the larger argument have a route into one another. This favors a style of contribution in which research is explained in terms of purpose, while broad claims are checked against their supporting detail.",
    frozenset(("Mercury", "Mars")): "Analysis has a route into action. The practical theme is to turn a diagnosis into a defined next step and make the reasoning available to the people who must execute it.",
    frozenset(("Moon", "Uranus")): "Sensitivity to changing needs meets experimentation. This can be used to revise an unhelpful routine without treating every change in mood or demand as a reason to rebuild the whole system.",
    frozenset(("Moon", "Jupiter")): "An understanding of immediate needs connects with wider judgment. Guidance is most useful when it remains proportionate to the resources and needs of the people receiving it.",
    frozenset(("Jupiter", "Chiron")): "Learning and mentoring connect with the willingness to work through an imperfect understanding. The constructive expression is bounded guidance based on what has actually been learned.",
    frozenset(("Moon", "Chiron")): "Responsiveness and the process of learning through difficulty are connected. Listening can inform a mentoring or service contribution without making another person's needs your sole responsibility.",
    frozenset(("Mars", "Chiron")): "Action and learning through difficulty are connected. A practical response is to test a method in a defined task, learn from the result and improve it before asking others to rely on it.",
    frozenset(("Uranus", "Chiron")): "The urge to change a system meets questions about what is still being learned. An effective revision needs a bridge for the people affected, rather than assuming that disruption itself solves the problem.",
    frozenset(("Venus", "Chiron")): "Cooperation and questions about imperfect understanding need adjustment. A useful boundary is to separate respectful collaboration from taking responsibility for another person's entire learning process.",
    frozenset(("Moon", "Venus")): "Immediate needs and the wish to preserve agreement do not necessarily ask for the same response. Clarify priorities and terms before accommodating a request that changes the practical arrangement.",
    frozenset(("Jupiter", "TrueNode")): "Wider ambitions need to be reconciled with the concrete developmental task of the node axis. A larger platform or more knowledge is useful only when it improves the actual contribution being practiced.",
    frozenset(("Pluto", "TrueNode")): "The node axis is tied to questions of depth, influence and major change. The career reflection is to use specialist understanding without making intensity or control the measure of professional value.",
    frozenset(("Mercury", "TrueNode")): "The way ideas are explained needs adjustment to the direction represented by the node axis. Translate the argument into a contribution that the intended audience can understand and use.",
    frozenset(("Neptune", "Pluto")): "Imagination and deeper systemic change are connected. This slow-planet relationship is shared by many people; its personal career relevance comes from the houses and individual planets that connect it to this chart.",
    frozenset(("Mars", "Uranus")): "Initiative connects with a willingness to change the method. The constructive expression is a controlled experiment with a clear decision point, rather than action taken simply to escape a restriction.",
}
_BODY_CHAPTER = {
    "Sun": "authority", "Saturn": "authority", "Mercury": "thinking", "Uranus": "thinking",
    "Moon": "livelihood", "Mars": "livelihood", "Venus": "knowledge", "Pluto": "knowledge",
    "Jupiter": "relationships", "Neptune": "relationships", "Chiron": "chiron", "TrueNode": "nodes", "MeanNode": "nodes",
}
_HOUSE_CHAPTER = {1: "identity", 2: "livelihood", 3: "thinking", 4: "chiron", 5: "thinking", 6: "livelihood",
                  7: "relationships", 8: "livelihood", 9: "knowledge", 10: "authority", 11: "relationships", 12: "knowledge"}
_CHAPTERS = [
    ("identity", "03", "Professional Identity and Work Style", "The central thread: connect personal direction with the actual career axis."),
    ("authority", "03A", "Taking Responsibility and Being Seen", "How the public role is supported and qualified by the rest of the chart."),
    ("thinking", "03B", "How Ideas Become Useful Work", "How ideas, learning and execution change one another in practice."),
    ("livelihood", "06", "Earnings, pressure and daily work", "Read resources, working conditions and shared obligations as one connected question."),
    ("relationships", "06B", "Clients, colleagues and professional networks", "The difference between access to people and a useful professional relationship."),
    ("knowledge", "06C", "Knowledge, change and the wider setting", "How specialist depth, perspective and the less visible work feed the career direction."),
    ("nodes", "04", "Your career themes and timing", "The north and south nodes describe one axis; neither is read in isolation."),
    ("chiron", "04B", "Chiron and modern symbolism", "Modern symbolic factors qualify the reading without changing the selected traditional verdicts."),
    ("integration", "04C", "Retrogrades and planetary dependencies", "The whole pattern explains why an isolated planet label is an incomplete reading."),
    ("pathways", "05", "Career Paths, Leadership and Professional Growth", "Compare specialist, management, executive leadership and independent-business paths against the chart's public-role themes and real work responsibilities."),
]


def _key(value: Any) -> str:
    return "".join(char for char in str(value).casefold() if char.isalnum())


def _unique(values: Iterable[Any]) -> List[str]:
    return list(dict.fromkeys(str(value) for value in values if value not in (None, "")))


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _source(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    """Only calculated inputs; optional prose rewrites never change the facts."""
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()
                    if not key.startswith("llm_") and key not in {
                        "narrative_model", "narrative_temperature",
                        # The report LLM adds this wording to calculated timing
                        # records after the story is built. It is prose, not a
                        # change to the timing inputs that ground the story.
                        "career_development_interpretation",
                    }}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value
    assessment = report.get("career_signature_assessment") or {}
    # Optional event LLM enrichment replaces the deterministic event reading
    # with validated prose after this story has been built. Recreate the
    # deterministic reading from the immutable event evidence so both the
    # story's source hash and stale-input checks use the same calculation
    # snapshot, while still hashing the contacts, methods and event intervals.
    event_forecast = report.get("event_forecast") or {}
    if event_forecast:
        from .career_event_forecast import _reading as event_reading

        event_forecast = dict(event_forecast)
        event_forecast.pop("editorial", None)
        event_forecast["reading"] = event_reading(
            event_forecast, forecast.get("career_profile") or {}
        )
    return clean({
        "chart": forecast.get("career_chart") or {}, "profile": forecast.get("career_profile") or {},
        "birth": report.get("birth_details") or {}, "calculation": report.get("calculation") or {},
        "contexts": assessment.get("career_planet_context") or [],
        "inferences": report.get("career_inferences") or {},
        "monthly": report.get("monthly_forecast") or {},
        "event_forecast": event_forecast,
        "timing": (report.get("executive_reading") or {}).get("timing_assessment") or {},
        "professional_context": report.get("professional_context") or [],
    })


def _aspect_id(aspect: Dict[str, Any]) -> str:
    return f"aspect:{_key(aspect.get('p1'))}:{_key(aspect.get('p2'))}:{aspect.get('type')}:{float(aspect['orb']):.2f}"


def _cycles(dispositors: Dict[str, str]) -> List[List[str]]:
    result, seen = [], set()
    for start in dispositors:
        path, current = [], start
        while current in dispositors and current not in path:
            path.append(current)
            current = dispositors[current]
        if current not in path:
            continue
        cycle = path[path.index(current):]
        identity = frozenset(cycle)
        if identity not in seen:
            seen.add(identity)
            result.append(cycle)
    return result


def _angle_contacts(forecast: Dict[str, Any], report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Reuse the natal orb policy for measured body-to-angle geometry.

    The core body list never included the angles. Do not invent an angle's
    speed in order to label the derived contact as applying or separating.
    """
    if not (forecast.get("career_profile") or {}).get("house_data_available") or not (report.get("birth_details") or {}).get("time_known", True):
        return []
    chart = forecast.get("career_chart") or {}
    positions = {item["name"]: {"lon": item["lon"], "speed_lon": item.get("speed", 0.0)}
                 for item in chart.get("bodies") or [] if item.get("calculation_status") != "unavailable"
                 and isinstance(item.get("lon"), (int, float)) and isfinite(item["lon"])}
    names = {"ascendant": "Ascendant", "mc": "Midheaven"}
    for key, name in names.items():
        value = (chart.get("angles") or {}).get(key)
        if isinstance(value, (int, float)) and isfinite(value):
            positions[name] = {"lon": value, "speed_lon": 0.0}
    result = []
    for item in find_aspects(positions):
        if sum(name in names.values() for name in (item["p1"], item["p2"])) != 1:
            continue
        body = item["p1"] if item["p1"] not in names.values() else item["p2"]
        angle = item["p2"] if item["p2"] in names.values() else item["p1"]
        result.append({**item, "p1": body, "p2": angle, "applying": None,
                       "orb_limit_degrees": DEFAULT_ORB.get(body, DEFAULT_ORB["default"]),
                       "phase_status": "not_classified_angle_speed_unavailable",
                       "method": "Shared natal aspect angles and default orb policy; body-to-angle geometry only."})
    return result


def _rectangles(aspects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Two oppositions plus all four alternating sextile/trine links.

    Uses only existing configured contacts; no enlarged pattern orb or extra
    aspect is invented. Modern points are allowed but labeled in the reading.
    """
    graph = {frozenset((item["p1"], item["p2"])): item for item in aspects}
    oppositions = [item for item in aspects if item.get("type") == "opposition"]
    result, seen = [], set()
    for first, second in combinations(oppositions, 2):
        left, right = {first["p1"], first["p2"]}, {second["p1"], second["p2"]}
        if left & right:
            continue
        links = [graph.get(frozenset((a, b))) for a in sorted(left) for b in sorted(right)]
        if any(not link or link.get("type") not in {"sextile", "trine"} for link in links):
            continue
        if Counter(link["type"] for link in links) != {"sextile": 2, "trine": 2}:
            continue
        # Each vertex must have one link of each kind, not two of one kind.
        if any({graph[frozenset((a, b))]["type"] for b in right} != {"sextile", "trine"} for a in left):
            continue
        names = frozenset(left | right)
        if names not in seen:
            seen.add(names)
            result.append({"subjects": sorted(names), "aspects": [first, second, *links]})
    return result


def _expected_factor_ids(forecast: Dict[str, Any], report: Dict[str, Any]) -> set[str]:
    """An independent inventory check: counters alone cannot prove coverage."""
    chart, profile = forecast.get("career_chart") or {}, forecast.get("career_profile") or {}
    known = bool((report.get("birth_details") or {}).get("time_known", True))
    bodies = {item["name"]: item for item in chart.get("bodies") or []
              if item.get("name") and item.get("calculation_status") != "unavailable"
              and isinstance(item.get("lon"), (int, float)) and isfinite(item["lon"])}
    contexts = {item["planet"]: item for item in (report.get("career_signature_assessment") or {}).get("career_planet_context") or []}
    expected = {"body:" + _key(name) for name in bodies}
    expected.update({"method:inputs", "method:applicability", "method:career-context", "method:timing"})
    if profile.get("house_data_available") and known:
        expected.update("house:" + str(item["num"]) for item in chart.get("houses") or [])
        expected.update("angle:" + name for name, value in (chart.get("angles") or {}).items()
                        if isinstance(value, (int, float)) and isfinite(value))
    for name, body in bodies.items():
        if name == "Moon" and not known:
            continue
        context = contexts.get(name) or {}
        if context.get("dignity_assessment"):
            expected.add("dignity:" + _key(name))
        if context.get("solar_proximity"):
            expected.add("solar:" + _key(name))
        if RULERS.get(body.get("sign")) in bodies:
            expected.add("dispositor:" + _key(name))
    expected.update(_aspect_id(item) for item in chart.get("aspects") or [])
    expected.update(_aspect_id(item) for item in _angle_contacts(forecast, report))
    if not {"TrueNode", "MeanNode"} & set(bodies):
        expected.add("availability:nodes")
    if "Chiron" not in bodies:
        expected.add("availability:chiron")
    expected.update("assessment:" + card["id"] for card in ((report.get("career_inferences") or {}).get("groups") or {}).get("pathways") or [])
    monthly = report.get("monthly_forecast") or {}
    expected.update("month:" + str(item["index"]) for item in monthly.get("months") or [])
    expected.update("timing:" + item["id"] for item in monthly.get("evidence") or [])
    methods = (((report.get("event_forecast") or {}).get("complementary_timing") or {}).get("methods") or {})
    expected.update(
        "method:complementary:" + method
        for method in ("secondary_progressions", "solar_returns")
        if isinstance(methods.get(method), dict)
    )
    expected.update(f"planning-horizon:{start}-{end}" for start, end in _PLANNING_HORIZON_BANDS)
    timing = (report.get("executive_reading") or {}).get("timing_assessment") or {}
    expected.update("executive-timing:" + str(index) for index, _ in enumerate(timing.get("all_items") or timing.get("items") or []))
    return expected


def _narrative_payload(story: Dict[str, Any]) -> Dict[str, Any]:
    return {key: story.get(key) for key in ("chapters", "timing_paragraphs", "months", "development_arc", "work_implications", "planning_horizons", "conclusion", "angle_aspects", "writing")}


def _date_window(record: Dict[str, Any]):
    """Return an inclusive date window as a half-open interval."""
    try:
        start = date.fromisoformat(str(record.get("start_date")))
        if record.get("end_date_exclusive"):
            end = date.fromisoformat(str(record["end_date_exclusive"]))
        else:
            end = date.fromisoformat(str(record.get("end_date"))) + timedelta(days=1)
        return start, end
    except (TypeError, ValueError, OverflowError):
        return None


def _planning_horizon_entries(
    monthly: Dict[str, Any],
    event_forecast: Dict[str, Any],
    *,
    career_ruler: str,
    chart_ruler: str,
    bodies: Dict[str, Dict[str, Any]],
    area: Callable[[str], str],
    register_factor: Callable[..., str],
    anchor_factor_ids: List[str],
    evidence_factor_ids: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Group slow transits and complementary methods into practical time bands."""
    months = sorted(monthly.get("months") or [], key=lambda item: int(item.get("index") or 0))
    horizon_months = int(monthly.get("horizon_months") or len(months) or 0)
    horizon_label = f"the selected {horizon_months}-month forecast" if horizon_months else "the selected forecast"
    evidence = [item for item in monthly.get("evidence") or [] if isinstance(item, dict)]
    complementary = (event_forecast.get("complementary_timing") or {}) if isinstance(event_forecast, dict) else {}
    methods = complementary.get("methods") or {}
    transit_records = list(evidence)
    transit_signatures = {
        (item.get("transit_body"), item.get("target") or item.get("natal_factor"),
         item.get("relation") or item.get("aspect"), item.get("start_date"), item.get("end_date"))
        for item in transit_records
    }
    for item in event_forecast.get("contacts") or []:
        signature = (
            item.get("transit_body"), item.get("target") or item.get("natal_factor"),
            item.get("relation") or item.get("aspect"), item.get("start_date"), item.get("end_date"),
        )
        if signature not in transit_signatures:
            transit_records.append(item)
            transit_signatures.add(signature)

    method_factor_ids: Dict[str, str] = {}
    for method_name in ("secondary_progressions", "solar_returns"):
        method = methods.get(method_name)
        if isinstance(method, dict):
            method_factor_ids[method_name] = register_factor(
                "method:complementary:" + method_name,
                "timing_method",
                method,
                [],
                treatment="context_only",
                reason="Complementary timing context does not change the transit-based event assessment.",
            )

    def interval_dates(item: Dict[str, Any]):
        return _date_window(item)

    def overlaps(item: Dict[str, Any], left: date, right: date) -> bool:
        interval = interval_dates(item)
        return bool(interval and interval[0] < right and interval[1] > left)

    def overlap_text(item: Dict[str, Any], left: date, right: date) -> str:
        interval = interval_dates(item)
        if not interval:
            return "dates unavailable"
        active_left, active_right = max(left, interval[0]), min(right, interval[1])
        if active_left >= active_right:
            return "dates unavailable"
        active_end = active_right - timedelta(days=1)
        return active_left.isoformat() if active_left == active_end else f"{active_left.isoformat()} to {active_end.isoformat()}"

    def target_context(target: str) -> str:
        if target == "Midheaven":
            return "the public role and professional direction"
        if target == "Ascendant":
            return "personal direction and professional identity"
        if target == career_ruler and target in bodies:
            return f"the career ruler's natal work themes ({area(target)})"
        if target in bodies:
            return f"the natal {target} themes ({area(target)})"
        return "a natal career factor"

    practical_implications = {
        0: (
            "Use the natal work themes as a checklist for applications, interviews and role selection. "
            "Prepare examples that show how you explain a problem, carry a task through and work with others. "
            "Ask what decisions you own, what support is available and how success will be assessed."
        ),
        6: (
            "Use application and interview feedback to refine the roles you pursue. Before accepting a transition, "
            "compare the written duties, reporting line, workload, compensation, start date and handover conditions. "
            "A timing window is a review point, not evidence that an offer will arrive."
        ),
        12: (
            "Review what has actually become stable: responsibility, decision authority, workload, learning and pay. "
            "Choose the next skill or responsibility from observed results. If a search is still underway, adjust "
            "the target and application channels using real response and market evidence."
        ),
    }

    result: List[Dict[str, Any]] = []
    for low, high in _PLANNING_HORIZON_BANDS:
        label = f"{low}–{high} months"
        selected_months = [item for item in months if low < int(item.get("index") or 0) <= high]
        if selected_months:
            left = date.fromisoformat(str(selected_months[0]["start_date"]))
            right = date.fromisoformat(str(selected_months[-1]["end_date"])) + timedelta(days=1)
            actual_dates = f"{left.isoformat()} to {(right - timedelta(days=1)).isoformat()}"
            coverage = (
                f"Within {horizon_label}: {actual_dates}."
                if len(selected_months) == high - low else
                f"Partly covered by {horizon_label}: {actual_dates}; later months in this band are outside the selected forecast."
            )
        else:
            left = right = None
            actual_dates = ""
            coverage = (
                f"Beyond {horizon_label}. This band has practical planning prompts only; no transit, progression "
                "or solar-return dates are inferred beyond the selected forecast."
            )

        phase_evidence = [item for item in transit_records if left and right and overlaps(item, left, right)]
        slow_contacts = []
        for item in phase_evidence:
            planet = str(item.get("transit_body") or "")
            window = interval_dates(item)
            duration = (window[1] - window[0]).days if window else 0
            if planet not in _SLOW_TRANSITING_BODIES and not (planet == "Jupiter" and duration >= 30):
                continue
            target = str(item.get("target") or item.get("natal_factor") or "career factor")
            active_dates = overlap_text(item, left, right)
            full_dates = (
                window[0].isoformat() if window and window[1] - timedelta(days=1) == window[0]
                else f"{window[0].isoformat()} to {(window[1] - timedelta(days=1)).isoformat()}" if window
                else "dates unavailable"
            )
            relation = str(item.get("relation") or item.get("aspect") or "contact")
            sentence = (
                f"Transiting {planet} {relation} natal {target}: full window {full_dates}; "
                f"active in this band {active_dates}. It activates {target_context(target)}."
            )
            if relation in {"square", "opposition"}:
                sentence += " Recheck workload, authority, resources and terms attached to that responsibility."
            elif relation == "conjunction":
                sentence += " Clarify which responsibility or decision this emphasis belongs to."
            else:
                sentence += " Use the contact as a prompt to make a contribution visible and confirm the support needed to deliver it."
            refs = set(item.get("calculation_references") or [])
            priority = (
                0 if "angle:mc" in refs else
                1 if "ruler:10" in refs or target == career_ruler else
                2 if target == chart_ruler else 3
            )
            slow_contacts.append((priority, -duration, item.get("start_date") or "", sentence, item))
        slow_contacts.sort(key=lambda entry: entry[:3])
        shown_slow = [entry[3] for entry in slow_contacts[:3]]
        if len(slow_contacts) > 3:
            shown_slow.append(f"{len(slow_contacts) - 3} additional long-duration contact(s) overlap this band.")
        if not selected_months:
            shown_slow = ["No transit windows are assigned because this band is outside the selected forecast."]
        elif not shown_slow:
            shown_slow = ["No selected long-duration transit to a natal career factor overlaps this band."]

        progression_method = methods.get("secondary_progressions") or {}
        progression_records = [
            item for item in progression_method.get("contacts") or []
            if left and right and overlaps(item, left, right)
            and (
                item.get("is_midheaven_contact")
                or item.get("is_career_ruler_contact")
                or str(item.get("natal_target") or "") in {"Midheaven", career_ruler}
            )
        ]
        def progression_sort(item: Dict[str, Any]):
            moving = str(item.get("moving_point") or "")
            target = str(item.get("natal_target") or "")
            try:
                orb = float(item.get("orb_degrees"))
            except (TypeError, ValueError, OverflowError):
                orb = 999.0
            return (
                0 if moving == "Moon" else 1,
                0 if target == "Midheaven" else 1 if target == career_ruler else 2,
                orb,
            )
        progression_records.sort(key=progression_sort)
        progression_texts = []
        for item in progression_records[:2]:
            moving = str(item.get("moving_point") or "planet")
            moving = moving if moving.startswith("Progressed ") else "Progressed " + moving
            target = str(item.get("natal_target") or "career factor")
            progression_texts.append(
                f"{moving} forms a {item.get('aspect') or 'measured'} contact with natal {target} "
                f"(window {item.get('start_date') or 'dates unavailable'} to {item.get('end_date') or 'dates unavailable'}; "
                f"active in this band {overlap_text(item, left, right)})."
            )
        progression_status = str(progression_method.get("status") or "not_calculated")
        if not selected_months:
            progression_texts = ["Outside the selected forecast; no progressed contacts are assigned to this band."]
        elif progression_status == "unavailable":
            progression_texts = ["Unavailable: " + str(progression_method.get("unavailable_reason") or "the method could not be calculated from the supplied chart data.")]
        elif not progression_texts:
            progression_texts = ["No selected secondary-progressed career-factor contact overlaps this band."]

        solar_method = methods.get("solar_returns") or {}
        solar_returns = []
        if left and right:
            for annual in solar_method.get("returns") or []:
                date_value = annual.get("return_datetime_local") or annual.get("return_datetime_utc") or ""
                try:
                    return_date = date.fromisoformat(str(date_value)[:10])
                except (TypeError, ValueError):
                    continue
                if left <= return_date < right:
                    solar_returns.append(annual)
        solar_texts = []
        for annual in solar_returns[:2]:
            placement = annual.get("career_ruler_placement") or {}
            ruler = annual.get("career_ruler") or career_ruler or "the career ruler"
            return_date = str(annual.get("return_datetime_local") or annual.get("return_datetime_utc") or "")[:10]
            return_date = return_date or str(annual.get("return_datetime_display") or "date unavailable")
            return_theme = f"return MC sign {annual.get('mc_sign') or 'unavailable'}"
            if placement:
                return_theme += f"; natal 10th-house ruler {ruler}: return-chart placement, house {placement.get('house')} ({placement.get('sign') or 'sign unavailable'})"
            solar_texts.append(
                f"Solar return {return_date}: {return_theme}. Annual-chart context for the cycle beginning near this date; it does not date a job event."
            )
        solar_status = str(solar_method.get("status") or "not_calculated")
        if not selected_months:
            solar_texts = ["Outside the selected forecast; no solar-return context is assigned to this band."]
        elif solar_status == "unavailable":
            solar_texts = ["Unavailable: " + str(solar_method.get("unavailable_reason") or "the annual return chart could not be calculated from the supplied chart data.")]
        elif not solar_texts:
            solar_texts = ["No calculated solar-return date falls inside this band."]

        practical = practical_implications[low]
        phase_id = f"planning-horizon:{low}-{high}"
        phase_refs = ["month:" + str(item.get("index")) for item in selected_months]
        phase_refs += [evidence_factor_ids[item["id"]] for item in phase_evidence if item.get("id") in evidence_factor_ids]
        # Each planning band reports whether the complementary methods have
        # relevant contacts, dates, or unavailable results. Reference the
        # method records even when that band contains no active contact so the
        # story's source-coverage contract accounts for the negative result.
        phase_refs.extend(method_factor_ids.values())
        phase_data = {
            "band": [low, high], "selected_horizon_months": horizon_months,
            "dates": actual_dates, "coverage": coverage,
            "evidence_ids": [item.get("id") for item in phase_evidence],
            "event_contact_ids": [item.get("id") for item in phase_evidence if str(item.get("id") or "").startswith("events:")],
            "progression_contacts": [item.get("start_date") for item in progression_records],
            "solar_return_dates": [item.get("return_datetime_local") for item in solar_returns],
        }
        phase_factor = register_factor(
            phase_id, "planning_horizon", phase_data, phase_refs,
            treatment="context_only",
            reason="The horizon groups calculated context and practical review prompts; it does not predict a career outcome.",
        )
        text = " ".join([
            coverage,
            "Long-duration transits: " + " ".join(shown_slow),
            "Secondary progressions: " + " ".join(progression_texts),
            "Solar-return context: " + " ".join(solar_texts),
            "Practical implication: " + practical,
        ])
        result.append({
            "id": "story:" + phase_id,
            "title": label,
            "start_month": low,
            "end_month": high,
            "status": "outside_selected_horizon" if not selected_months else "covered" if len(selected_months) == high - low else "partial",
            "coverage_note": coverage,
            "dates": actual_dates,
            "long_duration_transits": shown_slow,
            "progression_contacts": progression_texts,
            "solar_return_context": solar_texts,
            "practical_implication": practical,
            "text": text,
            "factor_ids": list(dict.fromkeys([phase_factor, "method:timing", *anchor_factor_ids, *phase_refs])),
            "calculation_references": list(dict.fromkeys(phase_refs)),
        })
    return result


def career_story_entry_text(entry: Dict[str, Any]) -> str:
    """The full reader-facing claim, including a monthly label and its reason."""
    body = entry.get("text") or " ".join(entry.get("paragraphs") or [])
    if entry.get("career_inference_label"):
        return "Career inference: " + entry["career_inference_label"] + ". " + str(entry.get("career_inference_reason") or "") + " " + body
    return body


def build_career_story(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    """Build the Western reading from all supplied natal factors and contacts."""
    if str((forecast.get("header") or {}).get("system")).casefold() != "western":
        return {}
    chart, profile = forecast.get("career_chart") or {}, forecast.get("career_profile") or {}
    selected_house_system = (
        (report.get("calculation") or {}).get("house_system")
        or (forecast.get("header") or {}).get("house_system")
    )
    whole_sign = normalize_house_system(selected_house_system) == "whole_sign"
    time_known = bool((report.get("birth_details") or {}).get("time_known", True))
    house_data = bool(profile.get("house_data_available")) and time_known
    bodies = {item["name"]: item for item in chart.get("bodies") or []
              if item.get("name") and item.get("calculation_status") != "unavailable"
              and isinstance(item.get("lon"), (int, float)) and isfinite(item["lon"])}
    contexts = {item["planet"]: item for item in (report.get("career_signature_assessment") or {}).get("career_planet_context") or []}
    chapters = {key: {"id": key, "number": number, "title": title, "deck": deck, "paragraphs": []}
                for key, number, title, deck in _CHAPTERS}
    factors: Dict[str, Any] = {}

    def factor(identity: str, kind: str, value: Any, refs: Iterable[Any], *, treatment: str = "interpreted", reason: str = "") -> str:
        if identity in factors:
            raise ValueError("Duplicate career-story source factor: " + identity)
        factors[identity] = {"id": identity, "kind": kind, "source_hash": _digest(value),
                             "calculation_references": _unique(refs), "treatment": treatment, "reason": reason}
        return identity

    def paragraph(chapter: str, identity: str, text: str, ids: Iterable[str]) -> Dict[str, Any]:
        ids = _unique(ids)
        entry = {"id": "story:" + identity, "text": text, "factor_ids": ids,
                 "calculation_references": _unique(ref for identity in ids for ref in factors[identity]["calculation_references"])}
        chapters[chapter]["paragraphs"].append(entry)
        return entry

    def body_ref(name: str) -> str:
        return "body:" + _key(name)

    def area(name: str) -> str:
        return _HOUSE_AREAS.get(bodies.get(name, {}).get("house"), "the planet's general work function") if house_data else "the planet's general work function"

    def placed(name: str) -> str:
        body = bodies[name]
        return name + " in " + body["sign"] + (", house " + str(body["house"]) if house_data and body.get("house") else "")

    for name, body in bodies.items():
        unknown_moon = name == "Moon" and not time_known
        factor(body_ref(name), "body", body, ["planet:" + _key(name)],
               treatment="withheld" if unknown_moon else "interpreted",
               reason="Moon-dependent conclusions are withheld when birth time is unknown." if unknown_moon else "")
    house_ids = {}
    for item in chart.get("houses") or [] if house_data else []:
        number = int(item["num"])
        house_ids[number] = factor("house:" + str(number), "house", item, ["house:" + str(number), "ruler:" + str(number)])
    angle_ids = {}
    for name, value in (chart.get("angles") or {}).items() if house_data else []:
        if isinstance(value, (int, float)) and isfinite(value):
            angle_ids[name] = factor("angle:" + name, "angle", value, ["angle:" + name])
    method_id = factor("method:inputs", "method", {"birth": report.get("birth_details"), "calculation": report.get("calculation")}, [], treatment="context_only",
                       reason="Calculation conventions and birth-time reliability qualify the reading.")

    chart_ruler = (profile.get("chart_ruler") or {}).get("name") if house_data else None
    career_ruler = ((profile.get("tenth_house") or {}).get("ruler") or {}).get("name") if house_data else None
    mc_ruler = (profile.get("midheaven_ruler") or {}).get("name") if house_data else None
    anchor_ids = [method_id, *angle_ids.values(), *[house_ids[n] for n in (1, 10) if n in house_ids]]
    anchor_ids += [body_ref(name) for name in (chart_ruler, career_ruler) if name in bodies]
    if chart_ruler in bodies and career_ruler in bodies:
        opening = (
            f"The central career thread joins {area(chart_ruler)} with {area(career_ruler)}. "
            f"The {profile.get('ascendant_sign')} Ascendant is read through {placed(chart_ruler)}, "
            + (f"while the {profile.get('midheaven_sign')} Midheaven and the 10th-house career direction are read through {placed(career_ruler)}. " if mc_ruler == career_ruler else
               f"while the 10th-house career direction is read through {placed(career_ruler)}. ")
            +
            "Read together, these are two parts of the same task: how you take ownership of work, and what kind of responsibility the visible role asks you to carry."
        )
        if mc_ruler in bodies and mc_ruler != career_ruler:
            if whole_sign:
                opening += f" In Whole Sign houses, the Midheaven is an angle that can fall outside the 10th house; its public-direction ruler is {placed(mc_ruler)}. Read that emphasis alongside the 10th-house ruler."
            else:
                opening += f" The supplied chart data identifies the Midheaven ruler as {placed(mc_ruler)} and the 10th-house ruler as {placed(career_ruler)}; both calculated links are retained in the interpretation."
            anchor_ids.append(body_ref(mc_ruler))
        opening += " The Ascendant's sign emphasizes " + _SIGN_STYLE.get(profile.get("ascendant_sign"), "the stated personal-direction theme") + ", while the Midheaven's sign emphasizes " + _SIGN_STYLE.get(profile.get("midheaven_sign"), "the stated public-direction theme") + "."
        if bodies[chart_ruler].get("house") == 10:
            opening += " With the Ascendant ruler in the 10th, personal direction is closely tied to public responsibility: a title matters less than whether you can stand behind the decisions attached to it."
        opening += " The following relationships explain where that central thread has support, where its demands conflict, and what makes the interpretation specific to this chart."
    else:
        opening = "The available planets can be read as connected work functions, but reliable houses or career rulers are unavailable. A house-based vocation story is therefore withheld. The relationships below remain symbolic context rather than a guessed career axis."
    paragraph("identity", "opening", opening, anchor_ids)

    angle_aspects = _angle_contacts(forecast, report)
    for aspect in angle_aspects:
        name, angle, kind = aspect["p1"], aspect["p2"], aspect["type"]
        angle_key = "ascendant" if angle == "Ascendant" else "mc"
        identity = factor(_aspect_id(aspect), "angle_aspect", aspect,
                          [_aspect_id(aspect), "planet:" + _key(name), "angle:" + angle_key])
        role = _ROLES.get(name, _ROLES["Rahu"])[0]
        if angle == "Midheaven":
            if name == "Moon":
                role = "responsiveness and team needs"
            elif name == "Venus":
                role = "collaboration, quality and negotiation"
            text = f"{name} {kind} Midheaven connects {role} with public responsibility. "
            text += f"{placed(name)} places this function in {area(name)}. "
            if kind in {"square", "opposition", "quincunx"}:
                text += {
                    "square": "When weighing a role, clarify decision ownership, confidentiality and expectations before accepting responsibility.",
                    "opposition": "The opposition asks how these priorities can share responsibility and resources without one displacing the other.",
                    "quincunx": "The quincunx asks for adjustment: give this function a defined place without letting it obscure public responsibility.",
                }[kind]
            elif kind == "trine":
                text += "The trine offers a supportive connection: audience awareness can help the work land, while steady priorities keep changing feedback from pulling it off course."
            elif kind == "sextile":
                text += "The sextile describes a connection that can be developed through a deliberate choice. Name the task where this function supports public direction."
            else:
                text += "The conjunction concentrates this function with public direction; keep the role and its decision authority clear."
        else:
            text = f"{name} {kind} {angle} brings {role} directly into the way personal direction is presented and initiated. "
        if name == "Jupiter" and angle == "Ascendant" and kind == "conjunction":
            text += "Judgment, learning and a wider perspective are therefore part of the front-facing contribution, not just an abstract background theme. "
            ruled = {item.get("house") for item in contexts.get(name, {}).get("house_rulerships") or []}
            if {2, 11} <= ruled:
                text += "Because Jupiter rules both the 2nd and 11th houses, resources and professional networks are also tied to that personal contribution. "
            if RULERS.get(bodies[name]["sign"]) == chart_ruler:
                text += f"Its sign dependency on {chart_ruler} brings that wider perspective back to {area(chart_ruler)}, so personal initiative still needs a structure that can carry it. "
        elif name == "Sun" and angle == "Midheaven" and kind == "conjunction":
            text += "This contact belongs specifically to the Sun; nearby planets are not assigned a Midheaven contact without their own measured aspect. "
        elif angle != "Midheaven" and kind in {"square", "opposition", "quincunx"}:
            text += f"The task is to reconcile that angle's demands with {area(name)} instead of assuming that the two priorities automatically agree. "
        elif angle != "Midheaven":
            text += f"The contact gives {area(name)} a route into that angle's contribution when the work is made explicit and usable. "
        paragraph("authority" if angle == "Midheaven" else "identity", "angle-" + _key(identity), text,
                  [identity, body_ref(name), angle_ids[angle_key]])

    # Body premises are woven into thematic chapters; every position and its
    # motion is accounted for, including direct nodes and retrograde Chiron.
    for name, body in bodies.items():
        if name == "Moon" and not time_known:
            paragraph("identity", "moon-withheld", "The Moon was calculated at a reference time, but birth time is unknown. Its placement and Moon-dependent relationships are not used to construct this story.", [body_ref(name)])
            continue
        normalized = "Rahu" if name in {"TrueNode", "MeanNode"} else name
        if normalized not in _ROLES:
            factors[body_ref(name)].update(treatment="context_only", reason="No career interpretation is configured for this calculated body.")
            paragraph("integration", "unconfigured-" + _key(name), name + " is present in the calculation, but no career meaning is configured for it; it has no assigned effect in this story.", [body_ref(name)])
            continue
        role = _ROLES[normalized][0]
        text = f"{placed(name)} connects {role} with {area(name)}. "
        text += "The sign asks you to " + _SIGN_TASK.get(body["sign"], "examine how this function is expressed") + ". "
        if normalized == "Rahu" and body.get("retro"):
            text += "Retrograde node motion is normal for the selected node calculation and is not assigned a separate career-obstacle interpretation. "
        elif body.get("retro"):
            text += ("Its measured retrograde motion adds a revisiting emphasis: conclusions and methods benefit from explicit review before other people are asked to depend on them. " if name == "Mercury" else
                     "Its measured retrograde motion adds a reflective or revisiting emphasis to this function. ")
        elif normalized == "Rahu":
            text += "The selected node is moving directly at this birth moment; no retrograde interpretation is attached to it. "
        if name not in _PERSONAL:
            text += "This is supplementary modern symbolism within the selected career method."
        governed = [item.get("house") for item in contexts.get(name, {}).get("house_rulerships") or [] if item.get("house")]
        if governed and house_data:
            text += " It also carries the themes of " + " and ".join(_HOUSE_AREAS[number] for number in governed) + " into this setting through its house rulerships."
        paragraph(_BODY_CHAPTER.get(name, "integration"), "body-" + _key(name), text, [body_ref(name)])

    # House cusps, occupants and rulers are distinct: sharing the 10th house
    # does not establish a conjunction, and an empty house has a ruler.
    for item in chart.get("houses") or [] if house_data else []:
        number, sign = int(item["num"]), sign_name_from_lon(item["cusp_lon"])
        ruler = RULERS[sign]
        occupants = [name for name, body in bodies.items() if body.get("house") == number]
        ids = [house_ids[number]] + ([body_ref(ruler)] if ruler in bodies else []) + [body_ref(name) for name in occupants]
        text = f"For {_HOUSE_AREAS[number]}, house {number} begins in {sign}. "
        if ruler in bodies:
            text += f"Its ruler, {placed(ruler)}, links this part of work with {area(ruler)}. "
        else:
            text += "Its ruler is unavailable, so the dependency cannot be completed. "
        if occupants:
            text += "The occupants - " + ", ".join(occupants) + " - bring their different functions into this shared setting. "
            if len(occupants) > 1:
                text += "A shared house is a shared area of life; only the measured aspects below establish which functions are in close contact. "
        else:
            text += "There is no calculated occupant; the ruler still provides a reading, so an empty house is not a missing or blocked life area. "
        if ruler in bodies:
            text += "The practical link is to " + _ROLES.get(ruler, ("", "connect the relevant responsibilities", ""))[1] + " while keeping the original house's needs in view."
        paragraph(_HOUSE_CHAPTER[number], "house-" + str(number), text, ids)

    # Conditions and dependency chains qualify the same planets rather than
    # becoming another independent vote for success.
    dispositors = {}
    for name, body in bodies.items():
        if name == "Moon" and not time_known:
            continue
        ruler = RULERS.get(body.get("sign"))
        if ruler in bodies:
            dispositors[name] = ruler
        context = contexts.get(name) or {}
        dignity = context.get("dignity_assessment") or {}
        if dignity:
            value = dignity.get("value") or dignity.get("sign_status")
            identity = factor("dignity:" + _key(name), "dignity", dignity, ["planet:" + _key(name)],
                              treatment="context_only" if value == "neutral" else "interpreted",
                              reason="A neutral sign label adds no independent dignity qualification." if value == "neutral" else "")
            text = {
                "detriment": f"{name} is in detriment in {body['sign']}. Its function needs deliberate handling in this sign; this condition qualifies the reading without erasing the planet's house role or its actual relationships.",
                "fall": f"{name} is in fall in {body['sign']}. Give its function a clear support structure instead of assuming that the sign label settles the whole career question.",
                "domicile": f"{name} is in domicile in {body['sign']}. This gives its own function a coherent sign setting, while the house, motion and relationships still determine the practical context.",
                "exaltation": f"{name} is exalted in {body['sign']}. This is a sign-level testimony for expression of the function, not a measurement of ability or a promise of rank.",
            }.get(value, f"{name}'s configured sign-dignity label is {str(value or 'unclassified').replace('_', ' ')}. It supplies no independent dignity bonus or penalty; its placement and relationships carry the interpretation.")
            entry = next(entry for entry in chapters[_BODY_CHAPTER.get(name, "integration")]["paragraphs"] if entry["id"] == "story:body-" + _key(name))
            if value != "neutral":
                entry["text"] += " " + text
            entry["factor_ids"].append(identity)
        proximity = context.get("solar_proximity") or {}
        if proximity:
            identity = factor("solar:" + _key(name), "solar_proximity", proximity, ["planet:" + _key(name)], treatment="context_only",
                              reason="Western solar distance is not a classified combustion condition in this method.")
            # Explained together below, rather than repeating this limitation
            # after every planet and interrupting the narrative.
    solar_ids = [identity for identity in factors if identity.startswith("solar:")]
    if solar_ids:
        paragraph("integration", "solar-method", "Solar distances are retained in the source calculation. This Western method does not classify those distances as combustion, so no planet is assigned a combustion obstacle or cancellation. The measured Sun relationships are interpreted through their own aspects.", solar_ids)

    cycles = _cycles({name: ruler for name, ruler in dispositors.items() if name in _PERSONAL})
    for name, ruler in dispositors.items():
        factor("dispositor:" + _key(name), "dispositor", {"planet": name, "ruler": ruler}, ["planet:" + _key(name), "planet:" + _key(ruler)])
    assigned_dispositors = set()
    for index, cycle in enumerate(cycles):
        ids = ["dispositor:" + _key(name) for name in cycle] + [body_ref(name) for name in cycle]
        assigned_dispositors.update(cycle)
        if len(cycle) == 1:
            text = f"{cycle[0]} disposes itself in its own sign. Its function is a destination for any sign-rulership chains that reach it; that does not make it the sole ruler of every career question."
        elif len(cycle) == 2:
            first, second = cycle
            text = f"{first} and {second} are in mutual reception by sign rulership: each occupies a sign ruled by the other. "
            text += f"This makes {area(first)} and {area(second)} interdependent. "
            if {first, second} == {chart_ruler, career_ruler}:
                text += "The personal and career rulers therefore feed directly into one another. "
            if {bodies[first].get("house"), bodies[second].get("house")} == {1, 10}:
                text += "In the 1st/10th-house loop, personal judgment needs public accountability, and public responsibility needs a direction you can own. "
            dignities = [(contexts.get(name, {}).get("dignity_assessment") or {}).get("value") for name in cycle]
            if all(value == "detriment" for value in dignities):
                text += "Both are also in detriment. Their exchange supplies a connection, but it does not cancel either condition: the tasks still require negotiation, clear boundaries and deliberate execution. "
            text += "Neither planet is a sole final dispositor within this loop; interpret the two functions together."
        else:
            text = "The sign-rulership chain closes in a loop: " + " -> ".join([*cycle, cycle[0]]) + ". No single planet ends that chain. Career decisions need a working agreement between these functions, rather than giving one planet the final word."
        followers = []
        for name in dispositors:
            if name in cycle:
                continue
            current, visited = name, set()
            while current in dispositors and current not in visited and current not in cycle:
                visited.add(current)
                current = dispositors[current]
            if current in cycle:
                followers.append(name)
        if followers:
            text += " The chain also carries " + ", ".join(followers) + " into this loop. "
            text += "Their routes are " + "; ".join(name + " through " + dispositors[name] for name in followers) + ". "
            text += "These dependencies explain how the earlier themes are delivered; they are not additional independent votes for success."
            ids += ["dispositor:" + _key(name) for name in followers]
            assigned_dispositors.update(followers)
        paragraph("integration", "cycle-" + str(index), text, ids)
    for name in set(dispositors) - assigned_dispositors:
        ruler = dispositors[name]
        paragraph("integration", "dispositor-" + _key(name), f"{name}'s sign is ruled by {ruler}. Because {placed(ruler)}, the original theme is delivered through {area(ruler)}. The available chain does not establish a sole final dispositor.", ["dispositor:" + _key(name), body_ref(name), body_ref(ruler)])

    usable_aspects = []
    for aspect in chart.get("aspects") or []:
        if not isinstance(aspect.get("orb"), (int, float)) or not isfinite(aspect["orb"]) or aspect["orb"] < 0:
            raise ValueError("A career-story aspect needs a valid calculated orb.")
        identity = _aspect_id(aspect)
        first, second, kind = aspect.get("p1"), aspect.get("p2"), aspect.get("type")
        usable = first in bodies and second in bodies and kind in _ASPECTS and (time_known or "Moon" not in {first, second})
        factor(identity, "aspect", aspect, [identity], treatment="interpreted" if usable else "withheld",
               reason="The aspect lacks a reliable endpoint or a configured career meaning." if not usable else "")
        if not usable:
            paragraph("integration", "withheld-" + _key(identity), f"The source contact between {first} and {second} is retained in the audit but is withheld from interpretation because a reliable endpoint or configured aspect meaning is unavailable.", [identity])
            continue
        usable_aspects.append(aspect)
        names = {first, second}
        if names & {"TrueNode", "MeanNode"}:
            chapter = "nodes"
        elif "Chiron" in names:
            chapter = "chiron"
        elif names == {"Sun", "Saturn"}:
            chapter = "authority"
        elif names == {"Moon", "Mars"}:
            chapter = "livelihood"
        elif "Mercury" in names or "Uranus" in names:
            chapter = "thinking"
        elif "Moon" in names:
            chapter = "relationships"
        else:
            chapter = "knowledge"
        text = f"{first} {kind} {second} connects {area(first)} with {area(second)}. "
        theme_key = frozenset("TrueNode" if name == "MeanNode" else name for name in names)
        text += _PAIR_THEMES.get(theme_key, f"The relationship links {_ROLES.get(first, _ROLES['Rahu'])[0]} with {_ROLES.get(second, _ROLES['Rahu'])[0]}. Give both functions a defined role in the same work decision.")
        text += {
            "conjunction": " The conjunction concentrates the two functions; it does not make them interchangeable.",
            "opposition": " The opposition asks for a workable balance between the two sides rather than allowing one demand to displace the other.",
            "square": " The square makes adjustment part of the task: agreement between the functions needs to be worked out explicitly.",
            "trine": " The trine supplies a comparatively cooperative route, which still needs an actual task in which to be used.",
            "sextile": " The sextile describes a connection that can be developed through a deliberate choice or collaboration.",
            "quincunx": " The quincunx is treated as an adjustment contact in the configured modern aspect set, not as a classical major aspect or an automatic obstacle.",
        }[kind]
        text += f" The measured orb is {aspect['orb']:.2f} degrees"
        if isinstance(aspect.get("applying"), bool):
            text += "; the contact is " + ("applying" if aspect["applying"] else "separating") + " at the birth moment"
        text += "."
        paragraph(chapter, _key(identity), text, [identity, body_ref(first), body_ref(second)])

    for index, pattern in enumerate(_rectangles(usable_aspects)):
        names = pattern["subjects"]
        ids = [_aspect_id(item) for item in pattern["aspects"]]
        text = "The contacts among " + ", ".join(names) + " form a complete rectangle of two oppositions, two trines and two sextiles under the existing aspect orbs. "
        text += "This connects the tensions and the available routes for cooperation into one pattern: use the cooperative links to work with the opposing demands, rather than expecting them to disappear. "
        if any(name not in _PERSONAL for name in names):
            text += "Because the pattern includes a modern point or outer planet, it is supplementary modern symbolism, not a classical career yoga. "
        text += "The pattern summarizes these same six contacts; it is not a seventh independent testimony or a guarantee of an outcome."
        paragraph("integration", "rectangle-" + str(index), text, ids)

    node_name = next((name for name in ("TrueNode", "MeanNode") if name in bodies), None)
    if node_name:
        north = bodies[node_name]
        longitude = (north["lon"] + 180) % 360
        south_sign = sign_name_from_lon(longitude)
        cusps = [item["cusp_lon"] for item in chart.get("houses") or []] if house_data else []
        south_house = house_of(longitude, cusps) if len(cusps) == 12 else None
        text = f"The north node in {north['sign']}" + (f" in house {north['house']}" if house_data else "")
        text += f" and the derived south node in {south_sign}" + (f" in house {south_house}" if south_house else "") + " are the two ends of the same measured axis. "
        if house_data and south_house:
            text += f"The story connects {area(node_name)} with {_HOUSE_AREAS[south_house]}. "
        text += "The practical direction is to develop the north-node contribution without abandoning the discrimination and experience represented by the other end. "
        text += "Any contact with the north node already describes its geometry to the south node; the opposite end is not counted as independent evidence."
        paragraph("nodes", "node-axis", text, [body_ref(node_name)])
    else:
        identity = factor("availability:nodes", "availability", "unavailable", [], treatment="withheld", reason="No reliable node position was calculated.")
        paragraph("nodes", "node-unavailable", "A reliable north-node position is unavailable, so the south-node axis and node contacts are not inferred.", [identity])
    if "Chiron" not in bodies:
        identity = factor("availability:chiron", "availability", (forecast.get("calculation_metadata") or {}).get("unavailable_bodies"), [], treatment="withheld", reason="No reliable Chiron ephemeris value was calculated.")
        paragraph("chiron", "chiron-unavailable", "A reliable Chiron position is unavailable. No sign, house, motion, aspect or configuration is invented for it; the remaining story uses the measured bodies.", [identity])
    else:
        paragraph("chiron", "chiron-boundary", "Chiron is used here as a modern symbol for learning through difficult experience and for mentoring. It does not establish trauma, illness, a healing profession or a personal history. Its placement and every calculated contact above qualify that symbolic question within this chart.", [body_ref("Chiron")])

    # Connect the evidence into an argument when the relevant configurations
    # actually exist. These rules are chart conditions, never birth-fixture
    # branches. The detailed premises remain in the calculated factor ledger.
    aspect_by_pair = {frozenset((item["p1"], item["p2"])): item for item in usable_aspects}

    def contact(first: str, second: str, kind: str) -> bool:
        return (aspect_by_pair.get(frozenset((first, second))) or {}).get("type") == kind

    # Give the work-style chapter an explicit synthesis of the Sun, Moon and
    # Ascendant when the birth time supports an angle and house-based reading.
    # The individual positions remain in their thematic chapters; this ties
    # their distinct roles together without treating them as one factor.
    if house_data and all(name in bodies for name in ("Sun", "Moon", chart_ruler)) and "ascendant" in angle_ids:
        sun_rulerships = sorted({
            int(item["house"])
            for item in (contexts.get("Sun") or {}).get("house_rulerships") or []
            if item.get("house")
        })
        moon_rulerships = sorted({
            int(item["house"])
            for item in (contexts.get("Moon") or {}).get("house_rulerships") or []
            if item.get("house")
        })
        sun_moon_aspect = aspect_by_pair.get(frozenset(("Sun", "Moon")))
        ascendant_contacts = [
            item for item in angle_aspects
            if item.get("p2") == "Ascendant" and item.get("p1") in {"Sun", "Moon"}
        ]
        synthesis = (
            "Read the Sun, Moon and Ascendant as three connected but distinct parts of work style. "
            f"{placed('Sun')} brings {_ROLES['Sun'][0]} into {area('Sun')}; "
            f"{placed('Moon')} brings {_ROLES['Moon'][0]} into {area('Moon')}; "
            f"the {profile.get('ascendant_sign')} Ascendant's chart ruler is {placed(chart_ruler)}, "
            f"linking personal approach with {area(chart_ruler)}."
        )
        if sun_rulerships:
            synthesis += " The Sun also rules " + " and ".join(
                f"house {number} ({_HOUSE_AREAS[number]})" for number in sun_rulerships
            ) + "."
        if moon_rulerships:
            synthesis += " The Moon also rules " + " and ".join(
                f"house {number} ({_HOUSE_AREAS[number]})" for number in moon_rulerships
            ) + "."
        synthesis_ids = [
            body_ref("Sun"), body_ref("Moon"), body_ref(chart_ruler), angle_ids["ascendant"],
            *[house_ids[number] for number in sun_rulerships + moon_rulerships if number in house_ids],
        ]
        if sun_moon_aspect:
            synthesis_ids.append(_aspect_id(sun_moon_aspect))
            synthesis += (
                f" Their measured {sun_moon_aspect['type']} is an additional link between the two roles; "
                "it does not replace the Ascendant ruler's separate role."
            )
        else:
            synthesis += " Their placements are synthesized here without assuming a direct Sun-Moon aspect."
        for aspect in ascendant_contacts:
            synthesis_ids.append(_aspect_id(aspect))
            synthesis += (
                f" The measured {aspect['p1']} {aspect['type']} Ascendant also links "
                f"{_ROLES[aspect['p1']][0]} with personal direction."
            )
        paragraph("identity", "sun-moon-ascendant-synthesis", synthesis, synthesis_ids)

    def weave(chapter: str, identity: str, selected: Iterable[str], texts: List[str]) -> None:
        selected = set(selected)
        entries = chapters[chapter]["paragraphs"]
        old = [entry for entry in entries if entry["id"] in selected]
        if not old:
            return
        offset = min(entries.index(entry) for entry in old)
        chapters[chapter]["paragraphs"] = [entry for entry in entries if entry not in old]
        ids = _unique(factor_id for entry in old for factor_id in entry["factor_ids"])
        new_entries = [paragraph(chapter, identity + "-" + str(index), text, ids) for index, text in enumerate(texts)]
        chapters[chapter]["paragraphs"] = [entry for entry in chapters[chapter]["paragraphs"] if entry not in new_entries]
        chapters[chapter]["paragraphs"][offset:offset] = new_entries

    angular = {(item["p1"], item["type"], item["p2"]): item for item in angle_aspects}
    if (chart_ruler == "Saturn" and bodies.get("Saturn", {}).get("house") == 10 and bodies.get("Jupiter", {}).get("house") == 1
            and RULERS.get(bodies["Jupiter"]["sign"]) == "Saturn"
            and ("Jupiter", "conjunction", "Ascendant") in angular
            and {2, 11} <= {item.get("house") for item in contexts.get("Jupiter", {}).get("house_rulerships") or []}):
        selected = [entry["id"] for entry in chapters["identity"]["paragraphs"]
                    if entry["id"] == "story:house-1"
                    or (entry["id"] != "story:sun-moon-ascendant-synthesis"
                        and any(factors[identity]["kind"] == "angle_aspect" for identity in entry["factor_ids"]))]
        first = f"Jupiter's conjunction to the Ascendant makes the personal contribution more specific. {placed('Jupiter')} connects judgment, learning and a wider perspective with how work is initiated and presented. Because Jupiter rules both the 2nd and 11th houses, resources and professional networks are tied to that same contribution. "
        first += f"Its sign is ruled by {chart_ruler}, located in {area(chart_ruler)}, so the wider perspective still needs a structure that can carry it. This gives a connected route from personal initiative to resources, networks and public responsibility; it is more useful than reading Jupiter simply as a general promise of growth."
        second = "The other Ascendant contacts qualify how that route is used. "
        # The selected node name is available before the later axis chapter.
        angular_node = next((name for name in ("TrueNode", "MeanNode") if name in bodies), None)
        triangle = (angular_node and (angular_node, "square", "Ascendant") in angular and ("Pluto", "square", "Ascendant") in angular
                    and contact("Pluto", angular_node, "opposition"))
        if triangle:
            second += f"{angular_node} square Ascendant and Pluto square Ascendant place personal direction at the meeting point of the node-Pluto opposition. These three measured contacts form an angle-based T-square under the same orb rules. "
            second += "The career question is how to own a direction while turning depth, conviction and influence into a practical contribution. The developmental axis and the more intense specialist perspective both need a usable expression, rather than one being treated as the whole identity. This is supplementary modern geometry, not an extra classical career verdict. "
        else:
            for item in angle_aspects:
                if item["p2"] == "Ascendant" and item["type"] in {"square", "opposition", "quincunx"}:
                    second += f"{item['p1']} {item['type']} Ascendant asks for adjustment between {area(item['p1'])} and the direction you initiate. "
        third = "The cooperative angle contacts describe other ways into the same contribution. "
        for name, kind in (("Chiron", "trine"), ("Moon", "sextile"), ("Sun", "sextile")):
            if (name, kind, "Ascendant") in angular:
                third += f"{name} {kind} Ascendant connects {area(name)} with personal direction. "
        third += "Read those routes together with Jupiter and with the pressures above: useful guidance, responsiveness and visible ownership need to support one another in a real task. The exact orbs appear in the chart reference, including the wider Sun and Moon contacts admitted by their configured orb policy. Applying or separating is not classified for angle contacts because angle speeds were not supplied."
        weave("identity", "personal-public-network", selected, [first, second, third])
        if triangle:
            source_id = _aspect_id(aspect_by_pair[frozenset(("Pluto", angular_node))])
            for entry in chapters["identity"]["paragraphs"]:
                if entry["id"].startswith("story:personal-public-network-"):
                    entry["factor_ids"] = _unique([*entry["factor_ids"], source_id])
                    entry["calculation_references"] = _unique([*entry["calculation_references"], source_id])

    if contact("Sun", "Saturn", "conjunction") and house_data:
        sun, saturn = bodies["Sun"], bodies["Saturn"]
        if sun.get("house") == saturn.get("house") == 10 and chart_ruler == "Saturn":
            aspect = aspect_by_pair[frozenset(("Sun", "Saturn"))]
            entries = [entry for entry in chapters["authority"]["paragraphs"] if not any(factors[identity]["kind"] == "angle_aspect" for identity in entry["factor_ids"])]
            weave("authority", "public-responsibility", [entry["id"] for entry in entries], [
                f"The public story is concentrated in the 10th house, where {placed('Sun')} and {placed('Saturn')} meet in a conjunction only {aspect['orb']:.2f} degrees from exact. "
                "The Sun asks who owns the decision; Saturn asks what responsibility, standard and consequence go with it. Because Saturn also rules the Ascendant, this is more than a detached workplace theme: personal direction is tied to the way responsibility is carried in public. "
                + ("The shared Sagittarius setting gives the work a larger argument - knowledge, purpose or a principle - but asks that argument to survive practical scrutiny. " if sun["sign"] == saturn["sign"] == "Sagittarius" else "")
                + "The constructive expression is a role in which you can take ownership and make the reasoning accountable. The strain is accepting a demanding role whose authority is too narrow for its obligations.",
                f"This does not make the whole career a Saturn story. The 10th house begins in {profile['tenth_house']['sign']}, and its ruler is {placed(career_ruler)}, so the public role still has to work through {area(career_ruler)}. "
                + ("Mercury and Uranus also occupy the 10th: explanation and revision, as well as innovation, belong inside the same public contribution. Their measured contacts differ from the Sun-Saturn conjunction, so the four occupants are not treated as one undifferentiated conjunction. " if all(bodies.get(name, {}).get("house") == 10 for name in ("Mercury", "Uranus")) else "")
                + ("The Sun's house rulership links clients and contracts to this visible responsibility. " if 7 in {item.get('house') for item in contexts.get('Sun', {}).get('house_rulerships') or []} else "")
                + ("Saturn's rulership also links personal direction and the less visible commitments behind the work. " if 12 in {item.get('house') for item in contexts.get('Saturn', {}).get('house_rulerships') or []} else "")
                + "That combination asks for explicit terms: who decides, who delivers, and what support the commitment requires.",
            ])

    if contact("Mercury", "Uranus", "conjunction") and house_data:
        mercury, uranus = bodies["Mercury"], bodies["Uranus"]
        if mercury.get("house") == uranus.get("house") == 10:
            text = f"The next part of the story is how that public responsibility is expressed. {placed('Mercury')} is conjunct Uranus, linking explanation with a willingness to rethink the method. "
            if mercury.get("retro"):
                text += "Mercury is retrograde, so revision is part of the working method rather than a reason to discard the ideas. "
            if (contexts.get("Mercury", {}).get("dignity_assessment") or {}).get("value") == "detriment":
                text += "Mercury's detriment qualifies the same contribution: the larger idea needs careful wording, checked detail and a conclusion that another person can test. "
            text += "Taken together, these factors describe original thinking that becomes more useful when it is translated into a clear and reviewable explanation. Novelty and clarity have to develop together."
            second = "The connected aspects show how to make that translation. "
            if contact("Mercury", "Jupiter", "sextile"):
                second += f"Mercury sextile Jupiter links the public explanation with {area('Jupiter')}, giving the detail a route into a broader judgment. "
            if contact("Moon", "Mercury", "trine"):
                second += f"Moon trine Mercury brings feedback from {area('Moon')} into the same explanation. "
            if contact("Mercury", "Mars", "sextile"):
                # Preserve the stored p1/p2 order only in references; aspect
                # symmetry allows this natural phrasing in the narrative.
                second += f"Mercury sextile Mars then connects the explanation with {area('Mars')}: an analysis has to identify what can actually be done. "
            second += "The sequence is to understand the need, explain the decision and define the next action; none of those stages can substitute for the other two."
            third = "Uranus adds a second route through the same network. "
            if contact("Mars", "Uranus", "sextile"):
                third += "Mars sextile Uranus connects initiative with a controlled change in method. "
            if contact("Moon", "Uranus", "trine"):
                third += "Moon trine Uranus connects responsiveness with experimentation. "
            for name in ("Mercury", "Uranus"):
                ruled_houses = sorted({
                    int(item["house"])
                    for item in (contexts.get(name) or {}).get("house_rulerships") or []
                    if item.get("house")
                })
                if ruled_houses:
                    third += f"{name} also rules house" + ("s " if len(ruled_houses) > 1 else " ")
                    third += " and ".join(map(str, ruled_houses)) + ", linking this work with "
                    third += " and ".join(_HOUSE_AREAS[number] for number in ruled_houses) + ". "
            third += "Use those links to improve a real process in response to a real need. The Mercury-Uranus conjunction brings the idea into public work, but Mercury's other conditions still ask for review and a handover that colleagues can follow. The outer planet adds modern context without replacing the selected traditional Ascendant ruler."
            # Only collapse the complete network used by this paragraph;
            # unrelated aspects retain their own full interpretation.
            expected = {frozenset(pair) for pair in (("Mercury", "Uranus"), ("Mercury", "Jupiter"), ("Moon", "Mercury"), ("Mercury", "Mars"), ("Mars", "Uranus"), ("Moon", "Uranus"))}
            selected = [entry["id"] for entry in chapters["thinking"]["paragraphs"]
                        if entry["id"] in {"story:body-mercury", "story:body-uranus"} or any(
                            factor_id == _aspect_id(item) and frozenset((item["p1"], item["p2"])) in expected
                            for factor_id in entry["factor_ids"] for item in usable_aspects)]
            weave("thinking", "ideas-into-results", selected, [text, second, third])

    if (house_data and contact("Moon", "Mars", "opposition") and bodies["Moon"].get("house") == 2
            and bodies["Mars"].get("house") == 8 and career_ruler == "Mars"
            and ((profile.get("sixth_house") or {}).get("ruler") or {}).get("name") == "Moon"):
        selected = [entry["id"] for entry in chapters["livelihood"]["paragraphs"]]
        weave("livelihood", "resources-and-obligations", selected, [
            f"The public emphasis has to be reconciled with a different resource equation. The 6th-house working day is ruled by {placed('Moon')}, while the 10th-house career ruler is {placed('Mars')}. "
            "Daily effort therefore feeds the question of personal resources and compensation, while the visible career role involves shared resources, risk, research or complex change. The Moon-Mars opposition joins those questions in tension. A role can ask for urgent action on a shared problem while the individual still needs clear terms, adequate resources and a sustainable return for the work.",
            "The sign conditions explain why simply working harder is an incomplete response. "
            + ("The Aries Moon emphasizes an immediate, self-directed response to needs, while Mars in Libra has to act through negotiation and the interests of others. " if bodies["Moon"]["sign"] == "Aries" and bodies["Mars"]["sign"] == "Libra" else "")
            + ("Mars is in detriment, so decisive action needs an agreed mandate and workable cooperation. Its career rulership still matters; the condition qualifies how the function is exercised rather than removing it. " if (contexts.get('Mars', {}).get('dignity_assessment') or {}).get('value') == 'detriment' else
               "Mars's actual sign condition and relationships qualify the way initiative is exercised; the career rulership remains part of the same question. ")
            + ("The 8th-house cusp is Virgo and its ruler, Mercury, is in the 10th. There is therefore a reciprocal house link: the career ruler goes to the 8th, and the 8th-house ruler goes to the career house. Their measured sextile makes explanation and execution a practical route through the shared-resource question. " if RULERS.get(sign_name_from_lon(next(item['cusp_lon'] for item in chart['houses'] if item['num'] == 8))) == "Mercury" and bodies.get("Mercury", {}).get("house") == 10 and contact("Mercury", "Mars", "sextile") else "")
            + "The implication is to make scope, decision rights, resource ownership and compensation discussable before allowing urgency to define the arrangement.",
            "The 2nd-house ruler carries the livelihood question into " + area(((profile.get("second_house") or {}).get("ruler") or {}).get("name")) + ". "
            "Income, working conditions and public responsibility are consequently connected through their rulers, not separate forecasts. House occupancy and rulership answer different questions; the absence of an occupant does not remove a house's role. The useful career test is whether an opportunity lets you deliver something valuable without asking you to carry obligations that its authority and terms cannot support.",
        ])

    # Name the relationship between overlapping configurations rather than
    # repeating the same pattern description with one endpoint changed.
    rectangle_entries = [entry for entry in chapters["integration"]["paragraphs"] if entry["id"].startswith("story:rectangle-")]
    patterns = _rectangles(usable_aspects)
    if len(patterns) == 2 and len(set(patterns[0]["subjects"]) & set(patterns[1]["subjects"])) == 3:
        shared = sorted(set(patterns[0]["subjects"]) & set(patterns[1]["subjects"]))
        different = sorted(set(patterns[0]["subjects"]) ^ set(patterns[1]["subjects"]))
        weave("integration", "connected-rectangles", [entry["id"] for entry in rectangle_entries], [
            "The whole-chart geometry connects the earlier tensions. Two complete rectangles share " + ", ".join(shared) + ", with " + " and ".join(different) + " supplying the alternate fourth corner. Each rectangle contains two oppositions, two trines and two sextiles under the existing configured orbs. "
            "The point of the pattern is practical: the cooperative links provide routes for working with the oppositions. They do not cancel the pressure, and the two overlapping patterns are not independent votes for success. Because modern points participate, this remains supplementary modern symbolism, not a classical career yoga.",
        ])

    if (node_name and house_data and bodies[node_name]["sign"] == "Taurus" and bodies[node_name].get("house") == 3
            and contact("Jupiter", node_name, "square") and contact("Pluto", node_name, "opposition")
            and contact("Mercury", node_name, "quincunx")):
        selected = [entry["id"] for entry in chapters["nodes"]["paragraphs"] if entry["id"] in {"story:body-" + _key(node_name), "story:node-axis"}
                    or any(identity == _aspect_id(item) for identity in entry["factor_ids"] for item in usable_aspects
                           if node_name in {item["p1"], item["p2"]} and {item["p1"], item["p2"]} & {"Jupiter", "Pluto", "Mercury"})]
        weave("nodes", "developmental-axis", selected, [
            "The north node in Taurus in house 3 and the derived south node in Scorpio in house 9 join practical communication with depth of understanding and a wider professional perspective. The developmental question is how to make specialist or strongly held knowledge concrete enough to be used in ordinary work. Taurus adds patience and demonstrable value to the 3rd-house task; the Scorpio end contributes depth and discrimination. One end does not need to defeat the other. The axis is a reflection on contribution, not evidence of a past-life occupation or a promised foreign career. "
            + ("The selected node is moving directly at this birth moment, so a default retrograde story would be incorrect." if not bodies[node_name].get("retro") else "The node's measured retrograde motion is not treated as an additional career obstacle."),
            f"Jupiter square {node_name} connects this developmental task with {area('Jupiter')}. The wider ambition or argument still needs a concrete form that can be practiced, explained and checked. "
            + f"Mercury quincunx {node_name} makes the translation especially relevant to public communication: adjust the explanation to the audience and the task instead of assuming that a larger idea automatically gives clearer direction. The quincunx is a configured modern adjustment contact, not a classical major aspect.",
            f"Pluto opposition {node_name} adds depth and influence to the same axis through {area('Pluto')}. Read this alongside the earlier career ruler's connection with shared resources and complex change: deep understanding becomes useful when it improves a decision or a piece of work, rather than making intensity the measure of value. The geometry also places Pluto at the south-node end. That is one relationship seen from the two ends of the same axis, not separate evidence to count twice.",
        ])

    if (house_data and bodies.get("Chiron", {}).get("sign") == "Gemini" and bodies["Chiron"].get("house") == 4
            and contact("Mercury", "Chiron", "opposition") and contact("Uranus", "Chiron", "opposition")):
        selected = [entry["id"] for entry in chapters["chiron"]["paragraphs"] if entry["id"] in {"story:body-chiron", "story:house-4", "story:chiron-boundary"}
                    or any(identity == _aspect_id(item) for identity in entry["factor_ids"] for item in usable_aspects
                           if "Chiron" in {item["p1"], item["p2"]})]
        text = "The public thinking-and-innovation story has a counterpart in the foundations of the work. Chiron in Gemini, house 4 puts the modern question of learning through difficulty into the work base and the way understanding is developed. "
        if bodies["Chiron"].get("retro"):
            text += "Chiron is retrograde, adding a reflective or revisiting quality to that symbolic question. "
        text += "Mercury opposition Chiron and Uranus opposition Chiron connect that foundation with public explanation and changes in method. The interpretation is to allow room for learning behind the public contribution: being responsible for an explanation does not require pretending that nothing remains to be learned. Mercury's own retrograde condition, where present, reinforces the need for a process of revision."
        second = "The cooperative contacts describe ways to work with that tension. "
        if contact("Moon", "Chiron", "sextile"):
            second += f"Moon sextile Chiron brings {area('Moon')} into the learning process. "
        if contact("Jupiter", "Chiron", "trine"):
            second += f"Jupiter trine Chiron gives {area('Jupiter')} a route into bounded guidance or mentoring. "
        if contact("Mars", "Chiron", "trine"):
            second += f"Mars trine Chiron connects the same question with {area('Mars')}, so a defined task and a tested method can carry understanding forward. "
        second += "Together, these are routes for turning an incomplete understanding into a useful contribution, not reasons to ignore the opposing demands."
        third = "The 4th-house ruler connects the foundation with " + area(RULERS[sign_name_from_lon(next(item["cusp_lon"] for item in chart["houses"] if item["num"] == 4))]) + ". "
        if contact("Venus", "Chiron", "quincunx"):
            third += f"Venus quincunx Chiron requires an adjustment between that foundation and {area('Venus')}. Cooperation, the learning environment and the underlying working arrangement need terms that fit one another. "
        third += "Chiron is a modern symbol in this reading. It does not establish trauma, illness, a healing profession or a personal history. Its role here is to qualify the way learning and mentoring fit the existing career story, without changing the traditional alignment verdict."
        weave("chiron", "learning-foundation", selected, [text, second, third])

    # Bridge chapters so the reader follows the dependencies instead of
    # restarting the interpretation with every new planet or house.
    bridges = {
        "thinking": "Public responsibility becomes useful through the way a need is understood, explained and acted on. ",
        "relationships": "That work also needs people who can use, authorize or sustain it. ",
        "knowledge": "The professional relationships lead back to the knowledge and wider setting on which the contribution depends. ",
        "nodes": "The node axis adds a developmental question to the same career story. ",
        "chiron": "The remaining modern symbolism concerns how the work can leave room for learning and an adequate foundation. ",
        "integration": "The dependencies now explain why the earlier factors cannot be read as separate verdicts. ",
    }
    for key, bridge in bridges.items():
        if chapters[key]["paragraphs"]:
            chapters[key]["paragraphs"][0]["text"] = bridge + chapters[key]["paragraphs"][0]["text"]

    applicability = {name: context.get("advanced_assessments") or {} for name, context in contexts.items()}
    identity = factor("method:applicability", "method", applicability, [], treatment="context_only",
                      reason="Jyotisha-only diagnostics do not apply to this Western tropical reading.")
    paragraph("integration", "tradition", "The selected chart is Western tropical. D9, D10, nakshatras, Jyotisha yogas, Shadbala and Jyotisha combustion rules are not mixed into its verdict. Traditional sign rulership supplies the main dependency chain; outer planets, the nodes, Chiron and the configured quincunxes are identified as modern symbolic context. Applying and separating describe natal motion geometry, not the date of a future career event. Bodies not identified as retrograde have direct measured motion. Exact longitudes, speeds and latitudes remain calculation inputs; this method does not assign an extra career outcome to every decimal or to latitude alone.", [identity])

    for card in ((report.get("career_inferences") or {}).get("groups") or {}).get("pathways") or []:
        identity = factor("assessment:" + card["id"], "assessment", card, card.get("calculation_references") or [])
        paragraph("pathways", "assessment-" + _key(card["id"]), card["title"] + ". " + card["interpretation"] + " " + card["career_implication"], [identity])
    context_id = factor("method:career-context", "user_context", report.get("professional_context") or [], [], treatment="context_only",
                        reason="User-reported work context is separate from chart interpretation.")
    supplied_work_context = [item for item in report.get("professional_context") or [] if not item.casefold().startswith("planning horizon:")]
    if supplied_work_context:
        text = "Your supplied professional context and career question remain user-reported circumstances. Read the responsibilities described in the story against those circumstances and your work evidence. The chart does not supply missing experience, qualifications or market access. The separate practical plan retains your stated context."
    else:
        text = "No occupation, employment history or career goal was supplied. The reading therefore describes connected responsibilities and working tensions, without inventing your current job or choosing a profession for you. Compare real opportunities by the authority they provide, the decisions they require, the daily workload and the value you can demonstrate."
    paragraph("pathways", "career-context", text, [context_id, *anchor_ids])

    # Timing is narrated against the natal dependency rather than printing a
    # generic 'growth/review' label with the planet name changed.
    monthly = report.get("monthly_forecast") or {}
    horizon_months = int(monthly.get("horizon_months") or len(monthly.get("months") or []) or 0)
    horizon_text = ("three years" if horizon_months == 36 else f"{horizon_months} months") if horizon_months else "the selected planning horizon"
    evidence = {item["id"]: item for item in monthly.get("evidence") or []}
    evidence_factors = {}
    for identity, item in evidence.items():
        evidence_factors[identity] = factor("timing:" + identity, "timing", item, item.get("calculation_references") or [])
    monthly_stories = []
    for month in monthly.get("months") or []:
        identity = factor("month:" + str(month["index"]), "month", month, ["month:" + str(month["index"]), *(month.get("evidence_ids") or [])], treatment="context_only",
                          reason="A monthly interpretation preserves its calculated status and all overlapping contacts.")
        contacts = [evidence[ref] for ref in month.get("evidence_ids") or []]
        ids = [identity, *[evidence_factors[item["id"]] for item in contacts]]
        paragraphs = []
        for item in contacts:
            target = item.get("target")
            # Western transit records use body names; angles remain distinct
            # when they are present in the selected timing calculation.
            target_area = area(target) if target in bodies else {
                "Midheaven": "public direction and responsibility", "Ascendant": "personal initiative and professional identity",
            }.get(target, "the selected career factor")
            text = f"{item.get('transit_body')} {item.get('relation')} natal {target} is active from {item['start_date']} to {item['end_date']}. "
            text += f"It brings the transit theme into {target_area}, "
            text += ("which is already part of the natal career dependency. " if target in {chart_ruler, career_ruler} else "read alongside that factor's natal role. ")
            if item.get("relation") in {"square", "opposition"}:
                text += "The career task is to reconcile the opportunity or demand with the terms, capacity and authority available; a contact alone does not establish a setback."
            elif item.get("relation") == "conjunction":
                text += "The functions are concentrated in one question; define the responsibility before treating increased emphasis as progress."
            else:
                text += "Use the cooperative symbolism for a concrete contribution, proposal or working agreement whose value can be checked."
            if target in bodies:
                ids.append(body_ref(target))
                ruler = dispositors.get(target)
                if ruler:
                    text += f" Its natal sign dependency on {ruler} keeps {area(ruler)} relevant to the same decision."
                    ids.append("dispositor:" + _key(target))
                if target == "Mars" and contact("Moon", "Mars", "opposition"):
                    text += " Natal Mars already opposes the Moon, so personal resources and daily-work needs must be reconciled with the shared obligation being activated."
                    ids += [_aspect_id(aspect_by_pair[frozenset(("Moon", "Mars"))]), body_ref("Moon")]
                if target == "Saturn" and contact("Sun", "Saturn", "conjunction"):
                    text += " Saturn's natal conjunction with the Sun keeps ownership, visibility and accountability together in that review."
                    ids += [_aspect_id(aspect_by_pair[frozenset(("Sun", "Saturn"))]), body_ref("Sun")]
                if "dignity:" + _key(target) in factors:
                    ids.append("dignity:" + _key(target))
            paragraphs.append(text)
        if not contacts:
            paragraphs.append(
                "Timing data is unavailable for this monthly interval, so the presence or absence of a career activation cannot be established."
                if month.get("status") == "unavailable" else
                "The selected timing calculation contains no dated career contact in this monthly interval. The natal story continues to supply context, but this method supplies no basis for assigning a new promotion, loss or change to this month."
            )
        elif len(contacts) > 1:
            mars_contacts = {(item.get("transit_body"), item.get("relation")) for item in contacts if item.get("target") == "Mars"}
            paragraphs.append(
                "Saturn's opposition and Jupiter's sextile to Mars both occur in this interval. Read the demand for limits and the route for development together: a wider commitment needs a mandate, resources and a method that can carry it. The cooperative contact does not cancel the opposition."
                if {("Saturn", "opposition"), ("Jupiter", "sextile")} <= mars_contacts else
                "These contacts overlap this monthly interval and are read together. Their different demands need a shared plan; they are not votes that can be added into a success score."
            )
        if month.get("status") in {"unavailable", "partial"}:
            paragraphs.append("Timing coverage is " + month["status"] + ": " + " ".join(month.get("cautions") or []) + " No missing calculation is filled with a forecast.")
        monthly_stories.append({"id": "story:month-" + str(month["index"]), "index": month["index"], "label": month["label"],
                                "start_date": month["start_date"], "end_date": month["end_date"], "status": month["status"],
                                "paragraphs": paragraphs, "factor_ids": _unique(ids),
                                "calculation_references": _unique(ref for factor_id in ids for ref in factors[factor_id]["calculation_references"])})
    # Preserve all selected-goal contacts as well, including those the older
    # executive layout deliberately summarized down to two or three entries.
    timing = (report.get("executive_reading") or {}).get("timing_assessment") or {}
    timing_paragraphs = []
    for index, item in enumerate(timing.get("all_items") or timing.get("items") or []):
        identity = factor("executive-timing:" + str(index), "timing", item, item.get("calculation_references") or [])
        timing_paragraphs.append({"id": "story:selected-timing-" + str(index),
                                  "text": str(item.get("planet_or_point") or "Calculated selected-goal contact") + " | " + str(item.get("start_date")) + " to " + str(item.get("end_date")) + ". "
                                  + str(item.get("traditional_interpretation") or "Read the activated function alongside its natal conditions."),
                                  "factor_ids": [identity], "calculation_references": factors[identity]["calculation_references"]})
    timing_method = factor("method:timing", "method", {"method": monthly.get("transit_method"), "status": monthly.get("transit_status"), "limitations": monthly.get("limitations"), "selected": timing.get("unavailable_reason")}, [], treatment="context_only",
                           reason="The timing story is limited to the selected calculated techniques and targets.")
    timing_intro = {"id": "story:timing-scope", "text": f"Timing across {horizon_text} uses the selected career transit targets and the configured slow-planet contacts. Each dated contact is read through the natal function it activates. Secondary progressions, annual returns and optional annual profections are separate methods and are shown only where calculated; they do not change the transit event assessments. Daily samples give approximate contact boundaries. A month without a selected contact is not a verdict about everything that can happen in that month.", "factor_ids": [timing_method], "calculation_references": []}
    timing_paragraphs.insert(0, timing_intro)
    if timing.get("unavailable_reason"):
        timing_intro["text"] += " Selected-goal timing: " + str(timing["unavailable_reason"])

    development_arc = []
    targets = _unique(item.get("target") for item in sorted(evidence.values(), key=lambda item: item["start_date"]))
    for target in targets:
        linked = sorted([item for item in evidence.values() if item.get("target") == target], key=lambda item: item["start_date"])
        ids = [evidence_factors[item["id"]] for item in linked]
        text = f"Across {horizon_text}, {target} is activated through " + "; then ".join(
            f"{item['transit_body']} {item['relation']} from {item['start_date']} to {item['end_date']}" for item in linked
        ) + ". "
        if target in bodies:
            text += f"These are different moments in the same natal story: {placed(target)} connects the question with {area(target)}. "
            ids.append(body_ref(target))
            if target in dispositors:
                text += f"Its sign dependency on {dispositors[target]} keeps {area(dispositors[target])} involved throughout the sequence. "
                ids.append("dispositor:" + _key(target))
        if target == "Mars" and contact("Moon", "Mars", "opposition"):
            text += "The natal Moon-Mars opposition makes the terms of work, personal resources and shared obligations part of this phase. A cooperative transit can give that negotiation a route forward while a challenging contact asks that the commitment remain within its actual mandate. Neither reading removes the other."
            ids.append(_aspect_id(aspect_by_pair[frozenset(("Moon", "Mars"))]))
        elif target == "Saturn" and contact("Sun", "Saturn", "conjunction"):
            text += "Saturn's natal conjunction with the Sun keeps ownership, visibility and accountability together. "
            text += ("The square and sextile describe different modes of relating wider scope to existing responsibility. " if {"square", "sextile"} <= {item.get('relation') for item in linked} else
                     "The calculated contacts describe how wider scope relates to existing responsibility. ")
            text += "The public-role question continues through the different phases; a cooperative contact still needs a real responsibility through which to be expressed."
            ids.append(_aspect_id(aspect_by_pair[frozenset(("Sun", "Saturn"))]))
        else:
            text += "Compare the different contact types through the same natal function. The sequence changes emphasis; it does not supply a succession of guaranteed events."
        development_arc.append({"id": "story:arc-" + _key(target), "text": text, "factor_ids": _unique(ids),
                                "calculation_references": _unique(ref for identity in ids for ref in factors[identity]["calculation_references"])})
    if not development_arc:
        development_arc.append({"id": "story:arc-unavailable", "text": "No complete dated sequence can be inferred from the selected timing records. The natal story remains available, while its development cannot be assigned to particular months without a calculated timing basis.",
                                "factor_ids": [timing_method], "calculation_references": []})
    work_implications = [{
        "id": "story:work-conditions", "text": "The central working condition follows from the connected reading: responsibility needs an explicit decision scope and the resources required to carry it. "
        + (f"Here, the career ruler links the visible role with {area(career_ruler)}, while the personal ruler connects initiative with {area(chart_ruler)}. " if chart_ruler in bodies and career_ruler in bodies else
           "With reliable career houses unavailable, this remains a general comparison of the calculated planet functions. ")
        + "An opportunity expresses that theme more coherently when the work, authority, terms and people who depend on the result fit together.",
        "factor_ids": anchor_ids, "calculation_references": _unique(ref for identity in anchor_ids for ref in factors[identity]["calculation_references"]),
    }]
    expression_ids = [body_ref(name) for name in ("Mercury", "Mars", "Jupiter") if name in bodies]
    if expression_ids:
        text = "The contribution is also a sequence, rather than a single planet label: explain the problem, make a judgment and turn it into an action that can be evaluated. "
        if contact("Mercury", "Uranus", "conjunction"):
            text += "The Mercury-Uranus conjunction adds originality to the explanation, while Mercury's actual sign and motion conditions qualify how it needs to be checked and communicated. "
            expression_ids.append(_aspect_id(aspect_by_pair[frozenset(("Mercury", "Uranus"))]))
        text += "Together, these factors emphasize turning an explanation into a decision and a decision into a usable method. The same contribution can take different occupational forms; experience, qualifications and demonstrated work distinguish those forms."
        work_implications.append({"id": "story:work-expression", "text": text, "factor_ids": expression_ids,
                                  "calculation_references": _unique(ref for identity in expression_ids for ref in factors[identity]["calculation_references"])})

    planning_horizons = _planning_horizon_entries(
        monthly,
        report.get("event_forecast") or {},
        career_ruler=career_ruler,
        chart_ruler=chart_ruler,
        bodies=bodies,
        area=area,
        register_factor=factor,
        anchor_factor_ids=anchor_ids,
        evidence_factor_ids=evidence_factors,
    )

    # A closing paragraph returns to the starting argument and its main
    # qualifications. It does not replace contradictions with a positive label.
    summary = opening.split(" The following relationships")[0]
    if chart_ruler in bodies and career_ruler in bodies:
        summary = f"The connected career argument is to bring {_ROLES[chart_ruler][0]} into work involving {area(career_ruler)}. "
        if contact("Sun", "Saturn", "conjunction"):
            summary += "The Sun-Saturn relationship makes responsible ownership more central than visibility by itself. "
        if contact("Mercury", "Uranus", "conjunction"):
            summary += "The Mercury-Uranus relationship asks that a useful new idea become a clear explanation and a workable method. "
        if contact("Moon", "Mars", "opposition"):
            summary += "The Moon-Mars opposition keeps the terms of the work, personal resources and shared obligations inside that decision. "
        if any(set(cycle) == {"Jupiter", "Saturn"} for cycle in cycles):
            summary += "Jupiter and Saturn's reciprocal sign dependency connects wider judgment with a structure that can carry it. "
        if any(set(cycle) == {"Mars", "Venus"} for cycle in cycles):
            summary += "Mars and Venus's reciprocal dependency ties execution to cooperation and value; their actual sign conditions remain part of that negotiation. "
        qualifications = [name for name, context in contexts.items() if (context.get("dignity_assessment") or {}).get("value") in {"detriment", "fall"}]
        if qualifications:
            summary += " The sign conditions of " + ", ".join(qualifications) + " require deliberate handling of their functions, so visibility alone is not a complete measure of progress."
        if any(body.get("retro") for name, body in bodies.items() if name in _PERSONAL):
            summary += " Review and revision belong inside the working method wherever the personal-planet retrograde conditions apply."
        summary += " The direction to explore is a contribution that turns complex material into decisions other people can understand and act on, with authority and terms proportionate to the responsibility. That theme can be expressed in different real occupations. The dated contacts describe changes in emphasis within this story; they do not determine an employer's decision or replace evidence from actual work."
    conclusion_ids = _unique(anchor_ids + [identity for identity, item in factors.items() if item["kind"] in {"aspect", "dignity", "dispositor", "angle_aspect"}])
    conclusion = {"id": "story:conclusion", "text": summary, "factor_ids": conclusion_ids,
                  "calculation_references": _unique(ref for identity in conclusion_ids for ref in factors[identity]["calculation_references"])}
    sections = [chapter for chapter in chapters.values() if chapter["paragraphs"]]
    all_paragraphs = [entry for chapter in sections for entry in chapter["paragraphs"]] + timing_paragraphs + monthly_stories + development_arc + work_implications + planning_horizons + [conclusion]
    # A broad closing reference list cannot conceal a missing body chapter.
    used = {identity for entry in all_paragraphs[:-1] for identity in entry["factor_ids"]}
    missing = set(factors) - used
    if missing:
        raise ValueError("Career story omitted calculated factors: " + ", ".join(sorted(missing)))
    result = {"version": CAREER_STORY_VERSION, "system": "western", "source_fact_hash": _digest(_source(forecast, report)),
              "chapters": sections, "timing_paragraphs": timing_paragraphs, "months": monthly_stories, "conclusion": conclusion,
              "angle_aspects": angle_aspects,
              "development_arc": development_arc, "work_implications": work_implications,
              "planning_horizons": planning_horizons,
              "coverage": {"status": "complete", "scope": "All supplied natal bodies, houses, angles, body aspects, derived angle contacts, sign conditions, dispositors, applicability records, pathway assessments, selected timing contacts, monthly intervals, and the complementary progression and solar-return evidence used in the planning horizons.",
                           "factor_count": len(factors), "covered_count": len(used), "omitted_factor_ids": [],
                           "factors": list(factors.values())},
              "limitations": ["Complete coverage refers to the supplied calculations and configured interpretation rules, not every possible astrological technique.",
                              "The story is a traditional symbolic interpretation, not a calibrated prediction of career events."]}
    from .career_plain_english import rewrite_career_story

    rewrite_career_story(result, forecast, report)
    # The inventory hash is separate from the narrative hash: dropping or
    # changing a source factor cannot be hidden by editing a coverage counter.
    result["inventory_hash"] = _digest(result["coverage"]["factors"])
    result["narrative_hash"] = _digest(_narrative_payload(result))
    validate_career_story(result, forecast, report)
    return result


def validate_career_story(story: Dict[str, Any], forecast: Dict[str, Any], report: Dict[str, Any]) -> None:
    """Reject stale stories, missing factors and unreferenced narrative claims."""
    if story.get("source_fact_hash") != _digest(_source(forecast, report)):
        raise ValueError("Career story is stale relative to its calculated inputs.")
    coverage = story.get("coverage") or {}
    factors = coverage.get("factors") or []
    ids = [item.get("id") for item in factors]
    if not all(ids) or len(set(ids)) != len(ids) or story.get("inventory_hash") != _digest(factors):
        raise ValueError("Career-story factor inventory is missing, duplicated or modified.")
    if set(ids) != _expected_factor_ids(forecast, report):
        raise ValueError("Career-story inventory does not include every calculated source factor.")
    if story.get("narrative_hash") != _digest(_narrative_payload(story)):
        raise ValueError("Career-story prose changed after its evidence and coverage were validated.")
    if story.get("angle_aspects") != _angle_contacts(forecast, report):
        raise ValueError("Career-story angle contacts disagree with the measured positions and shared orb policy.")
    entries = [entry for chapter in story.get("chapters") or [] for entry in chapter.get("paragraphs") or []]
    entries += story.get("timing_paragraphs") or []
    entries += story.get("months") or []
    entries += story.get("development_arc") or []
    entries += story.get("work_implications") or []
    entries += story.get("planning_horizons") or []
    entries += [story.get("conclusion") or {}]
    entry_ids = [entry.get("id") for entry in entries]
    if not all(entry_ids) or len(set(entry_ids)) != len(entry_ids):
        raise ValueError("Career-story paragraph IDs must be unique.")
    used = set()
    from .career_report_integrity import _validate_claim_text
    for entry in entries:
        if not entry.get("factor_ids"):
            raise ValueError("Every career-story paragraph needs calculated or explicitly qualified source factors.")
        if entry["id"] != (story.get("conclusion") or {}).get("id"):
            used.update(entry["factor_ids"])
        text = career_story_entry_text(entry)
        if not text.strip():
            raise ValueError("Career-story paragraphs cannot be empty.")
        _validate_claim_text(text, str(entry["id"]))
    if used != set(ids) or coverage.get("omitted_factor_ids") or coverage.get("status") != "complete":
        raise ValueError("Career-story narrative does not account for its complete factor inventory.")
    if coverage.get("factor_count") != len(ids) or coverage.get("covered_count") != len(used):
        raise ValueError("Career-story coverage counts disagree with the actual narrative.")
    if len(story.get("months") or []) != len((report.get("monthly_forecast") or {}).get("months") or []):
        raise ValueError("Career story does not preserve every monthly interval.")
    monthly_source = report.get("monthly_forecast") or {}
    if monthly_source.get("label_method_version"):
        from .career_monthly_forecast import monthly_career_label

        evidence = {item["id"]: item for item in monthly_source.get("evidence") or []}
        for source, entry in zip(monthly_source.get("months") or [], story.get("months") or []):
            themes = {evidence[identity]["theme"] for identity in source.get("evidence_ids") or []
                      if evidence[identity]["theme"] != "period_context"}
            expected = monthly_career_label(source["status"], themes)
            if any(record.get("career_inference_label") != expected["label"] or record.get("career_inference_reason") != expected["reason"]
                   for record in (source, entry)):
                raise ValueError("Monthly career label disagrees with its calculated themes or data availability.")
    # Independently validate explicit placements, aspects, dates and degrees
    # against source facts, including after restoring a stored report.
    from .career_report_integrity import _chart_facts, _validate_specific_chart_mentions

    chart_facts, _ = _chart_facts(forecast, {**report, "career_story": story})
    timing = (report.get("executive_reading") or {}).get("timing_assessment") or {}
    contacts = list(timing.get("all_items") or timing.get("items") or [])
    contacts += list((report.get("monthly_forecast") or {}).get("evidence") or [])
    contacts += list((report.get("monthly_forecast") or {}).get("months") or [])
    contacts += list((report.get("event_forecast") or {}).get("contacts") or [])
    for item in contacts:
        chart_facts.append({"chart": "transit", "kind": "calculated_transit_window", "subject": item.get("summary") or "timing source",
                            "value": {**item, "natal_factor": item.get("natal_factor") or item.get("target"),
                                      "aspect": item.get("aspect") or item.get("relation")}})
    complementary = ((report.get("event_forecast") or {}).get("complementary_timing") or {})
    complementary_methods = complementary.get("methods") or {}
    for method_key in ("secondary_progressions", "solar_returns"):
        method = complementary_methods.get(method_key) or {}
        records = method.get("contacts") or [] if method_key == "secondary_progressions" else method.get("returns") or []
        for item in records:
            chart_facts.append({"chart": "transit", "kind": "complementary_timing_context",
                                "subject": method_key, "value": item})
    _validate_specific_chart_mentions({
        "chart_facts": chart_facts, "chart_metadata": {"generated_on": (report.get("monthly_forecast") or {}).get("generated_on") or "1970-01-01"},
        "executive_summary": {"main_finding": ""}, "self_reported_facts": [], "claims": [],
        "sections": [{"body": career_story_entry_text(entry)} for entry in entries],
    })
