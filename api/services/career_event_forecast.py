"""Calculate three goal-independent career activation timelines over the requested horizon.

This is a versioned interpretive model, not an empirical event predictor.
Positions, aspects, Graha Drishti and Vimshottari come from the shared engines.
The rules below combine simultaneous evidence, never contact counts or prose.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from math import isfinite
from typing import Any, Dict, List

from .career_event_reading import contact_tone, contact_reading, directive, period_reading
from .career_signatures import normalize_planning_horizon

from .career_timing import (
    _add_months, _house_section, _key, _select_vedic_period_chain,
    _utc_period_interval, _vedic_d10_crosscheck, _vedic_event_period_links,
    _vedic_graha_drishti_transits, calculate_western_career_timing,
)

CAREER_EVENT_VERSION = "career-events-1.5.1"
_EVENT_HORIZON_MONTHS = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}
EVENTS = {
    "promotion": {"title": "Promotion and greater responsibility", "houses": [1, 9, 10, 11],
                  "core": [10], "complement": [9, 11]},
    "job_change": {"title": "Job or career change", "houses": [3, 6, 8, 10, 12],
                   "core": [6, 10], "complement": [3, 8, 12]},
    "monetary_changes": {"title": "Income and monetary changes", "houses": [2, 8, 10, 11, 12],
                         "core": [2, 11], "complement": [10]},
}
_EVENT_HOUSE_THEMES = {
    1: "personal direction", 2: "income and resources", 3: "communication and self-directed effort",
    6: "employment and daily work", 8: "shared obligations and major change", 9: "learning and wider opportunity",
    10: "career responsibility", 11: "gains and professional networks", 12: "outgoings and work behind the scenes",
}
LABELS = {"converging": "Combined criteria met", "partial_activation": "Partial: some criteria met",
          "no_activation": "No topic criteria met", "insufficient_data": "Timing unavailable",
          "transit_only": "Transit context only"}
_CLASSICAL = {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "TrueNode", "MeanNode", "Ketu"}
_ALL_HOUSES = sorted({h for spec in EVENTS.values() for h in spec["houses"]})


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _dt(day):
    return datetime.combine(date.fromisoformat(day), time.min, tzinfo=timezone.utc)


def _iso(instant):
    return instant.isoformat()


def _horizon(value):
    normalized, label = normalize_planning_horizon(value)
    if normalized in _EVENT_HORIZON_MONTHS:
        return normalized, _EVENT_HORIZON_MONTHS[normalized], label
    # Keep the established default only when the user did not provide a horizon.
    if value is None or not str(value).strip():
        return "24_months", 24, "Two years"
    raise ValueError("Career event timing supports horizons of 6, 12, or 24 months, or three years.")


def _input_facts(chart_input, profile, chart, periods, include_dasha, start, planning_horizon):
    return {"system": chart_input.get("system"), "profile": profile, "chart": chart,
            "periods": periods if include_dasha else [], "include_dasha": include_dasha,
            "window_start": start, "planning_horizon": planning_horizon,
            "method": CAREER_EVENT_VERSION}


def _western_targets(profile, chart):
    bodies = {b["name"]: b for b in chart.get("bodies") or [] if b.get("name") in {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"}
              and isinstance(b.get("lon"), (int, float))
              and isfinite(b["lon"]) and b.get("calculation_status") != "unavailable"}
    targets = {}
    def add(name, house, ref):
        if name not in bodies and name != "Midheaven":
            return
        item = targets.setdefault(name, {"houses": [], "references": [], "rules": []})
        if house not in item["houses"]:
            item["houses"].append(house)
        if ref not in item["references"]:
            item["references"].append(ref)
        rule_id = "career.events.structural_target." + str(house) + "." + _key(name)
        if not any(r["rule_id"] == rule_id for r in item["rules"]):
            item["rules"].append({"rule_id": rule_id, "scope": "event_target", "archetype_id": "structural",
                                  "title": "Calculated house " + str(house) + " target", "polarity": "context",
                                  "source_reference_ids": ["library_method"]})
    for house in _ALL_HOUSES:
        ruler = (_house_section(profile, house).get("ruler") or {}).get("name")
        add(ruler, house, "ruler:" + str(house))
        for name, body in bodies.items():
            if body.get("house") == house:
                add(name, house, "planet:" + _key(name))
    angle = (chart.get("angles") or {}).get("mc")
    if isinstance(angle, (int, float)) and isfinite(angle):
        add("Midheaven", 10, "angle:mc")
    return targets


# Shared with the monthly Western timeline so both forecasts select the same
# broad, structurally calculated career factors.
western_career_event_targets = _western_targets


def _contacts(chart_input, profile, chart, start, end, tradition, planning_horizon):
    system = chart_input["system"].lower()
    if system == "vedic":
        classical_chart = {**chart, "bodies": [b for b in chart.get("bodies") or [] if b.get("name") in _CLASSICAL]}
        classical_profile = {**profile, "career_planet_positions": {name: value for name, value in (profile.get("career_planet_positions") or {}).items()
                                                                   if _key(name) in {_key(planet) for planet in _CLASSICAL}}}
        result = _vedic_graha_drishti_transits(chart_input, classical_profile, classical_chart, _ALL_HOUSES, start, end - timedelta(days=1))
        raw = result.get("windows") or []
        targets = {}
    else:
        targets = _western_targets(profile, chart)
        method = "western_tropical_modern" if tradition == "modern" else "western_tropical_traditional"
        result = calculate_western_career_timing(
            {"planning_horizon": planning_horizon}, chart_input, profile, chart,
            {"timing_method_id": method}, today=start, calculated_targets=targets, window_end_exclusive=end)
        raw = result.get("all_items") or []
    status = result.get("calculation_status") or result.get("status") or "unavailable"
    records = []
    for index, item in enumerate(raw, 1):
        left, right = max(start, date.fromisoformat(item["start_date"])), min(end, date.fromisoformat(item["end_date"]) + timedelta(days=1))
        if left >= right:
            continue
        target = item.get("natal_factor") if system == "western" else item.get("target")
        target_roles = targets.get(target) or {}
        houses = target_roles.get("houses") if system == "western" else [item["event_house"]]
        records.append({
            "id": "events:transit:" + str(index), "kind": "transit", "transit_body": item["transit_body"],
            "target": target, "target_id": item.get("target_id") or target,
            "houses": sorted(set(houses or [])), "relation": item.get("relation") or item.get("aspect"),
            "start_utc": _iso(_dt(left.isoformat())), "end_utc_exclusive": _iso(_dt(right.isoformat())),
            "start_date": left.isoformat(), "end_date": (right - timedelta(days=1)).isoformat(),
            "orb": item.get("orb"), "closest_date": item.get("closest_date") or item.get("exact_date") or
                ((item.get("id") or "").rsplit(":", 1)[-1] if system == "western" else None),
            "transit_sign": item.get("transit_sign"), "moon_relative_house": item.get("moon_relative_house"),
            "calculation_references": list(dict.fromkeys((item.get("calculation_references") or []) + (target_roles.get("references") or []))),
        })
    return status, records


def _period_records(periods, profile, chart, enabled):
    if not enabled:
        return []
    links = _vedic_event_period_links(periods, _ALL_HOUSES, profile, chart, include_unlinked=True)
    result = []
    for i, (source, link) in enumerate(zip(periods, links), 1):
        interval = _utc_period_interval(source)
        if not interval or source.get("level") not in {1, 2, 3}:
            continue
        result.append({**source, "id": "events:dasha:" + str(i), "kind": "dasha",
                       "houses": sorted(set(link["rules_event_houses"] + ([link["d1_placement_house"]] if link["d1_placement_relevant"] else []))),
                       "calculation_references": link["calculation_references"],
                       "d10_crosscheck": _vedic_d10_crosscheck(profile, source["lord"])})
    return result


def _event_house_roles():
    """Expose the event rule's actual core, complementary, and context houses."""
    result = []
    for event_id, spec in EVENTS.items():
        core = set(spec["core"])
        complementary = set(spec["complement"])
        context = set(spec["houses"]) - core - complementary
        result.append({
            "event_id": event_id,
            "title": spec["title"],
            "core_houses": [{"number": house, "theme": _EVENT_HOUSE_THEMES.get(house, "career theme")} for house in sorted(core)],
            "complementary_houses": [{"number": house, "theme": _EVENT_HOUSE_THEMES.get(house, "career theme")} for house in sorted(complementary)],
            "context_houses": [{"number": house, "theme": _EVENT_HOUSE_THEMES.get(house, "career theme")} for house in sorted(context)],
        })
    return result


def _tone(contacts, system):
    # Tone qualifies an activation; it never suppresses a calculated event.
    tones = {contact_tone(c, system) for c in contacts}
    supportive, demanding = "supportive" in tones, "demanding" in tones
    return "mixed" if supportive and demanding else "supportive" if supportive else "demanding" if demanding else "unrated"


def _evaluate(event_id, contacts, chain, system, dasha_enabled, transit_ok):
    spec = EVENTS[event_id]
    hits = [c for c in contacts if set(c["houses"]) & set(spec["houses"])]
    core = set(spec["core"])
    complement = set(spec["complement"])
    hit_houses = {h for c in hits for h in c["houses"]}
    criteria = {"transit_core": bool(hit_houses & core), "transit_complement": bool(hit_houses & complement)}
    physical = {(c["transit_body"], c["target_id"], c["relation"]) for c in hits}
    if system == "western":
        # Several house roles of one ruler do not become several contacts.
        targets = {c["target_id"] for c in hits}
        criteria["distinct_natal_targets"] = len(targets) >= 2
        criteria["distinct_contacts"] = len(physical) >= 2
        criteria["distinct_role_targets"] = any(a["target_id"] != b["target_id"] for a in hits if set(a["houses"]) & core
                                                for b in hits if set(b["houses"]) & complement)
        relevant_chain = []
        complete = transit_ok
    else:
        relevant_chain = [p for p in chain if set(p["houses"]) & set(spec["houses"])]
        core_periods = [p for p in chain if p["level"] in {2, 3} and set(p["houses"]) & core]
        other_periods = [p for p in chain if set(p["houses"]) & complement]
        criteria["subperiod_or_shorter_core"] = bool(core_periods)
        criteria["different_lord_complement"] = any(a["lord"] != b["lord"] for a in core_periods for b in other_periods)
        criteria["nested_three_level_chain"] = {p["level"] for p in chain} == {1, 2, 3}
        complete = transit_ok and criteria["nested_three_level_chain"]
    activation = ("insufficient_data" if not transit_ok else
                  "transit_only" if system == "vedic" and not dasha_enabled else
                  "insufficient_data" if system == "vedic" and not criteria.get("nested_three_level_chain") else
                  "insufficient_data" if not complete else
                  "converging" if all(criteria.values()) else
                  "partial_activation" if hits or relevant_chain else "no_activation")
    return {
        "activation": activation, "label": LABELS[activation], "tone": _tone(hits, system),
        "criteria": criteria, "evidence_ids": sorted(c["id"] for c in hits) + sorted(p["id"] for p in relevant_chain),
        "activated_houses": sorted(hit_houses & set(spec["houses"])),
        "period_lords": [{"level": p["level"], "lord": p["lord"], "houses": p["houses"],
                          "d10_status": p["d10_crosscheck"].get("status")} for p in relevant_chain],
        "money_focus": ("income_and_commitments" if hit_houses & {2, 11} and hit_houses & {8, 12} else
                        "income" if hit_houses & {2, 11} else "commitments" if hit_houses & {8, 12} else "not_determined")
                       if event_id == "monetary_changes" else None,
    }


def _explanation(event_id, value, contacts, system):
    text = directive(event_id, value, contacts, system)["text"]
    if value["activation"] in {"converging", "partial_activation"}:
        distinct = {}
        for c in contacts:
            distinct.setdefault((c["transit_body"], c["target"], c["relation"]), c)
        text += " " + " ".join(contact_reading(c, system, {}) for c in list(distinct.values())[:2])
    return text


def _analyse(source):
    start, end = _dt(source["window_start"]), _dt(source["window_end_exclusive"])
    contacts, periods = source["contacts"], source["periods"]
    boundaries = {start, end}
    for c in contacts:
        boundaries.update((max(start, datetime.fromisoformat(c["start_utc"])), min(end, datetime.fromisoformat(c["end_utc_exclusive"]))))
    for p in periods:
        interval = _utc_period_interval(p)
        if interval and interval[0] < end and interval[1] > start:
            boundaries.update((max(start, interval[0]), min(end, interval[1])))
    points = sorted(p for p in boundaries if start <= p <= end)
    events = []
    for event_id, spec in EVENTS.items():
        windows = []
        for left, right in zip(points, points[1:]):
            active = [c for c in contacts if datetime.fromisoformat(c["start_utc"]) <= left < datetime.fromisoformat(c["end_utc_exclusive"])]
            chain = _select_vedic_period_chain(periods, left) if source["system"] == "vedic" else []
            value = _evaluate(event_id, active, chain, source["system"], source["include_dasha"], source["transit_status"].startswith("calculated") and event_id not in source.get("unavailable_events", []))
            relevant_contacts = [c for c in active if c["id"] in value["evidence_ids"]]
            value["reason"] = _explanation(event_id, value, relevant_contacts, source["system"])
            if windows and windows[-1]["end_utc_exclusive"] == _iso(left) and windows[-1]["calculation"] == value:
                windows[-1]["end_utc_exclusive"] = _iso(right)
            else:
                windows.append({"start_utc": _iso(left), "end_utc_exclusive": _iso(right), "calculation": value})
        for i, w in enumerate(windows, 1):
            w.update(id="events:" + event_id + ":window:" + str(i),
                     start_date=w["start_utc"][:10],
                     end_date=(datetime.fromisoformat(w["end_utc_exclusive"]) - timedelta(microseconds=1)).date().isoformat())
        months = []
        for index in range(int(source.get("horizon_months") or 24)):
            left = _dt(_add_months(start.date(), index).isoformat())
            right = _dt(_add_months(start.date(), index + 1).isoformat())
            counts = {key: 0.0 for key in LABELS}
            tones = {key: 0.0 for key in ("supportive", "demanding", "mixed", "unrated")}
            ids = []
            for w in windows:
                overlap = (min(right, datetime.fromisoformat(w["end_utc_exclusive"])) - max(left, datetime.fromisoformat(w["start_utc"]))).total_seconds()
                if overlap > 0:
                    counts[w["calculation"]["activation"]] += overlap / 86400
                    if w["calculation"]["activation"] == "converging":
                        tones[w["calculation"]["tone"]] += overlap / 86400
                    ids.append(w["id"])
            months.append({"index": index + 1, "start_date": left.date().isoformat(), "end_date": (right - timedelta(microseconds=1)).date().isoformat(),
                           "days_by_activation": {key: round(value, 4) for key, value in counts.items()},
                           "converging_days_by_tone": {key: round(value, 4) for key, value in tones.items()}, "window_ids": ids})
        # Bounded preview is disclosed. Full windows and month coverage stay in
        # the typed API and evidence envelope for the requested horizon.
        converging = [w for w in windows if w["calculation"]["activation"] == "converging"]
        candidates = converging or [w for w in windows if w["calculation"]["activation"] == "partial_activation"]
        full_day = [w for w in candidates if (datetime.fromisoformat(w["end_utc_exclusive"]) - datetime.fromisoformat(w["start_utc"])).total_seconds() >= 86400]
        selected = sorted(full_day or candidates,
                          key=lambda w: (-((datetime.fromisoformat(w["end_utc_exclusive"]) - datetime.fromisoformat(w["start_utc"])).total_seconds()), w["start_utc"]))[:3]
        selected.sort(key=lambda w: w["start_utc"])
        events.append({"event_id": event_id, "title": spec["title"], "windows": windows, "months": months,
                       "converging_window_count": len(converging), "highlight_window_ids": [w["id"] for w in selected],
                       "direction": "not_determined", "amount": None})
    return events


def _reading(source, profile):
    contacts = {c["id"]: c for c in source["contacts"]}
    paragraphs = []
    house_names = {1: "personal direction", 2: "income and resources", 3: "self-directed effort", 6: "employment and daily work",
                   8: "shared obligations and major change", 9: "learning and guidance", 10: "career responsibility",
                   11: "gains and professional networks", 12: "outgoings and work behind the scenes"}
    for event in source["events"]:
        spec = EVENTS[event["event_id"]]
        basis = []
        if profile.get("house_data_available"):
            for number in spec["houses"]:
                ruler = (_house_section(profile, number).get("ruler") or {})
                if ruler.get("name"):
                    basis.append("The ruler of " + house_names[number] + " is " + ruler["name"] + " in " + str(ruler.get("sign")) +
                                 (", house " + str(ruler["house"]) if ruler.get("house") else "") + ".")
        selected = [w for w in event["windows"] if w["id"] in event["highlight_window_ids"]]
        highlights = []
        for w in selected:
            value = w["calculation"]
            evidence = [contacts[ref] for ref in value["evidence_ids"] if ref in contacts]
            advice = directive(event["event_id"], value, evidence, source["system"])
            lines = [advice["text"]]
            chain = value["period_lords"]
            if chain:
                lines.append(period_reading(chain, profile))
                d10 = [p for p in source["periods"] if p["id"] in value["evidence_ids"] and p["d10_crosscheck"]["status"] == "symbolic_career_structure_link"]
                if d10:
                    # State the actual D10 role instead of a generic cross-check sentence.
                    lines.append("D10 career context: " + "; ".join(p["lord"] + " " + ", ".join(p["d10_crosscheck"]["roles"]) for p in d10) + ".")
            distinct = {}
            for c in evidence:
                distinct.setdefault((c["transit_body"], c["target"], c["relation"]), c)
            candidates = list(distinct.values())
            pairs = [(a, b) for a in candidates if set(a["houses"]) & set(spec["core"])
                     for b in candidates if set(b["houses"]) & set(spec["complement"]) and a["target_id"] != b["target_id"]]
            examples = list(pairs[0]) if pairs else candidates[:2]
            if value["tone"] == "mixed" and _tone(examples, source["system"]) != "mixed":
                qualifier = next((c for c in candidates if c not in examples and _tone(examples + [c], source["system"]) == "mixed"), None)
                if qualifier:
                    examples.append(qualifier)
            lines.extend(contact_reading(c, source["system"], profile) for c in examples)
            highlights.append({"window_id": w["id"], "start_date": w["start_date"], "end_date": w["end_date"],
                               "start_utc": w["start_utc"], "end_utc_exclusive": w["end_utc_exclusive"],
                               "display_start": w["start_date"], "display_end": w["end_date"],
                               "action_key": advice["key"], "action_label": advice["label"],
                               "label": advice["label"], "activation_label": value["label"], "paragraphs": lines,
                               "calculation_basis": ("Timing periods: " + "; ".join(p["lord"] + " " + {1: "main period", 2: "subperiod", 3: "shorter period"}[p["level"]] for p in chain) + ". " if chain else "") +
                                   " ".join(contact_reading(c, source["system"], profile).split(". ", 1)[0] + "." for c in examples),
                               "evidence_ids": value["evidence_ids"]})
            item = highlights[-1]
            item["display_range"] = item["display_start"] if w["start_date"] == w["end_date"] else item["display_start"] + " to " + item["display_end"]
            from .career_event_cards import build_event_card, event_card_texts
            item["card"] = build_event_card(source, profile, event["event_id"], w, evidence, examples, advice, spec["houses"])
            item["paragraphs"] = event_card_texts(item["card"])
        days = sum(m["days_by_activation"]["converging"] for m in event["months"])
        horizon = int(source.get("horizon_months") or 24)
        summary = ({
            "promotion": "Use these periods to prepare an advancement case and clarify the authority, scope and terms attached to greater responsibility. A timing window does not establish that an employer will approve a promotion.",
            "job_change": "Use these periods to plan targeted applications, interviews and follow-up, then compare written offers and transition conditions. The timing does not indicate whether an employer will respond or make an offer.",
            "monetary_changes": "Use these periods as checkpoints to review or discuss pay, benefits, costs and financial obligations. The chart does not determine the direction of any pay or income change.",
        }[event["event_id"]] if days else
            f"Some partial windows are listed for preparation; the complete combined timing criteria were not met for this topic in the selected {horizon}-month period."
            if event["highlight_window_ids"] else
            f"No selected combined timing trigger was identified for this topic in the selected {horizon}-month period.")
        if all(w["calculation"]["activation"] == "insufficient_data" for w in event["windows"]):
            summary = "Reliable event-specific timing is unavailable for the supplied chart information."
        elif source["system"] == "vedic" and not source["include_dasha"]:
            summary = "This view contains transit context only. A combined Dasha/transit activation was not assessed."
        if days:
            highlight_note = (
                "Up to three of the longest complete windows meeting all topic-specific criteria are shown here. "
                "The monthly breakdown labels partial activations separately; the technical reference retains their full records. It covers the selected "
                + str(horizon) + "-month period."
            )
        elif event["highlight_window_ids"]:
            highlight_note = (
                "No window met all topic-specific criteria. Up to three of the longest partial activations are shown "
                "for context; they do not qualify as a combined topic window. The monthly breakdown labels them as partial "
                "and covers the selected "
                + str(horizon) + "-month period."
            )
        else:
            highlight_note = "No topic-specific window was selected. The monthly breakdown covers the selected " + str(horizon) + "-month period."
        paragraphs.append({"event_id": event["event_id"], "title": event["title"], "summary": summary,
                           "natal_basis": basis or ["Reliable house-based natal factors are unavailable."],
                           "highlight_note": highlight_note,
                           "highlights": highlights})
    if source.get("editorial"):
        from .career_event_narrative import apply_editorial_reading
        return apply_editorial_reading(source, paragraphs)
    return paragraphs


def _assessment_status(result):
    states = {w["calculation"]["activation"] for e in result["events"] for w in e["windows"]}
    if states == {"insufficient_data"}:
        return "unavailable"
    if states & {"insufficient_data", "transit_only"}:
        return "partial"
    return "calculated"


def build_career_event_forecast(chart_input, profile, career_chart, periods, include_dasha=True, *, as_of_date=None, options=None, planning_horizon=None):
    start = as_of_date or datetime.now(timezone.utc).date()
    horizon_key, horizon_months, _ = _horizon(planning_horizon)
    end = _add_months(start, horizon_months)
    system = str(chart_input.get("system") or "").lower()
    include_dasha = bool(include_dasha and system == "vedic")
    sensitivity = ((profile.get("birth_time_sensitivity") or {}).get("charts") or {}).get("d1") or {}
    reliable = bool(chart_input.get("time_known", True) and profile.get("house_data_available")
                    and sensitivity.get("ascendant_stable") is not False and sensitivity.get("house_placements_stable") is not False)
    tradition = str((options or {}).get("career_interpretive_tradition") or "traditional")
    supported = system in {"vedic", "western"} and not (system == "vedic" and tradition != "traditional")
    transit_status, contacts = _contacts(chart_input, profile, career_chart, start, end, tradition, horizon_key) if reliable and supported else ("unavailable", [])
    if system == "western":
        from .career_complementary_timing import build_career_complementary_timing
        try:
            complementary_timing = build_career_complementary_timing(
                chart_input, profile, career_chart, start, end,
                _western_targets(profile, career_chart), EVENTS,
            )
        except (KeyError, RuntimeError, TypeError, ValueError, OverflowError) as exc:
            complementary_timing = {
                "version": "career-complementary-timing-1.1.2",
                "window_start": start.isoformat(),
                "window_end_exclusive": end.isoformat(),
                "methods": {
                    key: {"status": "unavailable", "method": label, "contacts": [], "evidence_count": 0,
                          "unavailable_reason": "The calculation could not be completed from the supplied chart data: " + str(exc)}
                    for key, label in (("secondary_progressions", "Secondary progressions"),
                                       ("solar_arcs", "Solar arcs"), ("solar_returns", "Solar returns"),
                                       ("annual_profections", "Annual profections"))
                },
                "interpretation_note": "These supplementary methods do not change the transit-based event labels and do not predict outcomes.",
            }
    else:
        complementary_timing = {"methods": {}}
    valid_periods = [p for p in periods if p.get("lord") and p.get("level") in {1, 2, 3} and _utc_period_interval(p)]
    period_records = _period_records(valid_periods, profile, career_chart, system == "vedic" and include_dasha and reliable and supported)
    available_bodies = {b.get("name") for b in career_chart.get("bodies") or [] if isinstance(b.get("lon"), (int, float)) and isfinite(b["lon"]) and b.get("calculation_status") != "unavailable"}
    unavailable_events = [key for key, spec in EVENTS.items() if not all(
        _house_section(profile, h).get("sign") and (_house_section(profile, h).get("ruler") or {}).get("name") in available_bodies
        for h in set(spec["core"] + spec["complement"]))]
    result = {"version": CAREER_EVENT_VERSION, "system": system, "window_start": start.isoformat(),
              "window_end_exclusive": end.isoformat(), "planning_horizon": horizon_key,
              "horizon_months": horizon_months, "timezone": "UTC",
              "include_dasha": bool(include_dasha), "transit_status": transit_status,
              "status": "unavailable" if not transit_status.startswith("calculated") else "partial" if unavailable_events else "calculated",
              "unavailable_events": unavailable_events,
              "contacts": contacts, "periods": period_records,
              "complementary_timing": complementary_timing,
              "method": {"id": CAREER_EVENT_VERSION, "tradition": tradition,
                         "scope": "Simultaneous house-role and timing activations; no empirical event probability.",
                         "transit_resolution": "daily", "dasha_resolution": "calculated UTC timestamps",
                         "event_house_roles": _event_house_roles(),
                         "western_orb_degrees": 1.0 if system == "western" else None,
                         "not_calculated": ["empirical outcome probability", "salary amount", "employer decision"],
                         "supplementary_method_status": {key: value.get("status") for key, value in complementary_timing.get("methods", {}).items()}},
              "unavailable_reason": ("Reliable birth-time-based house data and a compatible chart method are required for these event calculations." if not reliable or not supported else
                                     "The transit calculation was unavailable for the requested window." if not transit_status.startswith("calculated") else None)}
    result["events"] = _analyse(result)
    result["status"] = _assessment_status(result)
    if result["status"] == "unavailable" and not result["unavailable_reason"]:
        result["unavailable_reason"] = "Complete event-specific timing data is unavailable for this window."
    result["reading"] = _reading(result, profile)
    result["input_hash"] = _hash(_input_facts(chart_input, profile, career_chart, periods, include_dasha, start.isoformat(), horizon_key))
    result["evidence_hash"] = _hash({"contacts": contacts, "periods": period_records,
                                     "complementary_timing": complementary_timing,
                                     "transit_status": transit_status, "method": result["method"],
                                     "unavailable_events": unavailable_events})
    return result


def validate_career_event_forecast(result, chart_input, profile, chart, periods, include_dasha, planning_horizon=None):
    include_dasha = bool(include_dasha and chart_input.get("system") == "vedic")
    if planning_horizon is None:
        planning_horizon = result.get("planning_horizon")
    expected_key, expected_months, _ = _horizon(planning_horizon)
    if (result.get("system") != chart_input.get("system") or result.get("timezone") != "UTC"
            or result.get("planning_horizon") != expected_key or result.get("horizon_months") != expected_months):
        raise ValueError("Career event chart system or timeline settings changed after calculation.")
    if result.get("window_end_exclusive") != _add_months(date.fromisoformat(result["window_start"]), expected_months).isoformat():
        raise ValueError("Career event horizon does not match the selected planning horizon.")
    if any(len(event.get("months") or []) != expected_months for event in result.get("events") or []):
        raise ValueError("Career event month coverage does not match the selected planning horizon.")
    if result.get("version") != CAREER_EVENT_VERSION:
        raise ValueError("Career event calculation method is stale.")
    if result.get("input_hash") != _hash(_input_facts(chart_input, profile, chart, periods, include_dasha, result["window_start"], expected_key)):
        raise ValueError("Career event calculations are stale relative to the chart or periods.")
    if result.get("evidence_hash") != _hash({key: result[key] for key in ("contacts", "periods", "complementary_timing", "transit_status", "method", "unavailable_events")}):
        raise ValueError("Career event calculation evidence changed after calculation.")
    if result.get("events") != _analyse(result):
        raise ValueError("Career event interpretations disagree with calculated timing evidence.")
    if result.get("status") != _assessment_status(result):
        raise ValueError("Career event availability disagrees with its interval data.")
    # _reading validates and applies optional editorial copy against its
    # deterministic baseline when the event forecast carries an editorial.
    if result.get("reading") != _reading(result, profile):
        raise ValueError("Career event reading disagrees with calculated timing evidence.")


def monthly_event_rows(result):
    from .career_event_cards import TIMING_PALETTE

    def number(days):
        return "less than 0.1" if days < 0.1 else str(round(days, 1)).removesuffix(".0")
    def duration(days):
        value = number(days)
        return value + (" day" if value == "1" else " days")
    def active_dates(record, left, right):
        try:
            if record.get("start_utc") and record.get("end_utc_exclusive"):
                record_left = datetime.fromisoformat(record["start_utc"].replace("Z", "+00:00"))
                record_right = datetime.fromisoformat(record["end_utc_exclusive"].replace("Z", "+00:00"))
            else:
                record_left = _dt(record["start_date"])
                record_right = _dt((date.fromisoformat(record["end_date"]) + timedelta(days=1)).isoformat())
            if record_left.tzinfo is None:
                record_left = record_left.replace(tzinfo=timezone.utc)
            else:
                record_left = record_left.astimezone(timezone.utc)
            if record_right.tzinfo is None:
                record_right = record_right.replace(tzinfo=timezone.utc)
            else:
                record_right = record_right.astimezone(timezone.utc)
            clipped_left, clipped_right = max(left, record_left), min(right, record_right)
            if clipped_left >= clipped_right:
                return None
            return clipped_left.date().isoformat(), (clipped_right - timedelta(microseconds=1)).date().isoformat()
        except (KeyError, TypeError, ValueError):
            return None

    rows = []
    event_records = result.get("events") or []
    if not event_records:
        return rows
    covered_horizon = min((len(item.get("months") or []) for item in event_records), default=0)
    inferred_horizon = max((len(item.get("months") or []) for item in event_records), default=0)
    horizon_months = int(result.get("horizon_months") or inferred_horizon)
    contacts_by_id = {item.get("id"): item for item in result.get("contacts") or [] if item.get("id")}
    periods_by_id = {item.get("id"): item for item in result.get("periods") or [] if item.get("id")}
    activation_order = ("converging", "partial_activation", "no_activation", "transit_only", "insufficient_data")
    period_level = {1: "Mahadasha", 2: "Antardasha", 3: "Pratyantardasha"}
    for index in range(min(horizon_months, covered_horizon)):
        reference = event_records[0]["months"][index]
        left, right = _dt(reference["start_date"]), _dt((date.fromisoformat(reference["end_date"]) + timedelta(days=1)).isoformat())
        cells = []
        for event in event_records:
            month = event["months"][index]
            coverage = [LABELS[state] + " " + duration(month["days_by_activation"][state])
                        for state in activation_order if month["days_by_activation"].get(state, 0) > 0]
            lines = ["Timing criteria: " + ("; ".join(coverage) if coverage else "no calculated interval") + "."]
            active = [w for w in event["windows"] if w["id"] in month["window_ids"]
                      and w["calculation"]["activation"] in {"converging", "partial_activation"}]
            active.sort(key=lambda window: (
                0 if window["calculation"]["activation"] == "converging" else 1,
                str(window.get("start_date") or ""),
            ))
            contact_lines, period_lines = [], []
            seen_contacts, seen_periods = set(), set()
            for window in active:
                window_dates = active_dates(window, left, right)
                if not window_dates:
                    continue
                for identity in window["calculation"].get("evidence_ids") or []:
                    contact = contacts_by_id.get(identity)
                    if contact:
                        dates = active_dates(contact, left, right)
                        if not dates:
                            dates = window_dates
                        key = (identity, dates)
                        if key in seen_contacts:
                            continue
                        seen_contacts.add(key)
                        target = str(contact.get("target") or "career factor")
                        relation = str(contact.get("relation") or "contact")
                        body = str(contact.get("transit_body") or "Transit")
                        contact_lines.append((contact, dates, window["calculation"]["activation"]))
                    period = periods_by_id.get(identity)
                    if period:
                        dates = active_dates(period, left, right) or window_dates
                        key = (identity, dates)
                        if key not in seen_periods:
                            seen_periods.add(key)
                            range_label = dates[0] if dates[0] == dates[1] else dates[0] + " to " + dates[1]
                            period_lines.append(f"{period_level.get(period.get('level'), 'Dasha')} {period.get('lord')} background ({range_label}).")
            if contact_lines:
                spec = EVENTS.get(event.get("event_id"), {})
                core, complement = set(spec.get("core") or []), set(spec.get("complement") or [])

                def contact_priority(entry):
                    contact, _, activation = entry
                    references = set(contact.get("calculation_references") or [])
                    houses = set(contact.get("houses") or [])
                    rank = (0 if "angle:mc" in references else
                            1 if "ruler:10" in references else
                            2 if houses & core else
                            3 if houses & complement else 4)
                    try:
                        orb = float(contact.get("orb"))
                    except (TypeError, ValueError, OverflowError):
                        orb = 999.0
                    activation_rank = 0 if activation == "converging" else 1
                    return (activation_rank, rank, orb, str(contact.get("start_date") or ""),
                            str(contact.get("transit_body") or ""), str(contact.get("target") or ""),
                            str(contact.get("relation") or ""), str(contact.get("id") or ""))

                contact_lines.sort(key=contact_priority)
                lead, lead_dates, _ = contact_lines[0]
                range_label = lead_dates[0] if lead_dates[0] == lead_dates[1] else lead_dates[0] + " to " + lead_dates[1]
                lines.append("Leading contact: " + contact_reading(lead, str(result.get("system") or "western"), {})
                             + " Active " + range_label + ".")
                if len(contact_lines) > 1:
                    other_lines = []
                    for contact, dates, _ in contact_lines[1:3]:
                        target = str(contact.get("target") or "career factor")
                        relation = str(contact.get("relation") or "contact")
                        body = str(contact.get("transit_body") or "Transit")
                        active_range = dates[0] if dates[0] == dates[1] else dates[0] + " to " + dates[1]
                        other_lines.append(f"{body} {relation} {target} (active {active_range}).")
                    lines.append("Other selected contacts: " + " ".join(other_lines)
                                 + (f" Plus {len(contact_lines) - 3} more." if len(contact_lines) > 3 else ""))
            else:
                lines.append("Active natal contacts: none selected under the combined timing criteria in this period.")
            if period_lines:
                lines.append("Background period context: " + " ".join(period_lines[:2])
                             + (f" Plus {len(period_lines) - 2} other period(s)." if len(period_lines) > 2 else ""))
            tones = [tone + " " + duration(days)
                     for tone, days in (month.get("converging_days_by_tone") or {}).items() if days > 0]
            if tones:
                lines.append("Contact tone during combined windows: " + "; ".join(tones) + ".")
            cells.append(lines)
        topics = [
            {
                "event_id": event.get("event_id"),
                "title": event.get("title"),
                "details": cells[event_index],
                "timing_statuses": [
                    {
                        "key": state,
                        "label": TIMING_PALETTE.get(state, TIMING_PALETTE["insufficient_data"])["label"],
                        "duration": duration(event["months"][index]["days_by_activation"].get(state, 0)),
                    }
                    for state in activation_order
                    if event["months"][index]["days_by_activation"].get(state, 0) > 0
                ],
            }
            for event_index, event in enumerate(event_records)
            if event_index < len(cells)
        ]
        rows.append({"index": index + 1, "start_date": reference["start_date"], "end_date": reference["end_date"],
                     "cells": cells, "topics": topics})
    return rows


def monthly_event_summary_rows(result):
    """Return per-month event windows with their dates and leading evidence."""
    from .career_event_cards import TIMING_PALETTE

    activation_order = ("converging", "partial_activation", "no_activation", "transit_only", "insufficient_data")
    event_records = result.get("events") or []
    if not event_records:
        return []
    covered_horizon = min((len(item.get("months") or []) for item in event_records), default=0)
    horizon_months = int(result.get("horizon_months") or covered_horizon)

    def clip_to_month(window, left, right):
        try:
            if window.get("start_utc") and window.get("end_utc_exclusive"):
                start = datetime.fromisoformat(str(window["start_utc"]).replace("Z", "+00:00"))
                end = datetime.fromisoformat(str(window["end_utc_exclusive"]).replace("Z", "+00:00"))
                start = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start.astimezone(timezone.utc)
                end = end.replace(tzinfo=timezone.utc) if end.tzinfo is None else end.astimezone(timezone.utc)
                month_start, month_end = _dt(left), _dt((date.fromisoformat(right) + timedelta(days=1)).isoformat())
                start, end = max(start, month_start), min(end, month_end)
                if start >= end:
                    return None
                return start.date().isoformat(), (end - timedelta(microseconds=1)).date().isoformat()
            start = max(date.fromisoformat(str(window["start_date"])), date.fromisoformat(left))
            end = min(date.fromisoformat(str(window["end_date"])), date.fromisoformat(right))
            return (start.isoformat(), end.isoformat()) if start <= end else None
        except (KeyError, TypeError, ValueError):
            return None

    def display_range(dates):
        start, end = dates
        start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
        if start == end:
            return start_date.strftime("%d %b %Y")
        if start_date.year == end_date.year and start_date.month == end_date.month:
            return f"{start_date.day:02d}-{end_date.day:02d} {end_date.strftime('%b %Y')}"
        return start_date.strftime("%d %b") + " - " + end_date.strftime("%d %b %Y")

    house_context = {
        1: "direction", 2: "income", 3: "applications/communication",
        4: "institutional support", 6: "daily work", 7: "clients/agreements",
        8: "shared resources/change", 9: "learning/reach", 10: "career role",
        11: "networks/gains", 12: "behind-the-scenes work/costs",
    }
    rows = []
    contacts_by_id = {item.get("id"): item for item in result.get("contacts") or [] if item.get("id")}
    for index in range(min(horizon_months, covered_horizon)):
        reference = event_records[0]["months"][index]
        left, right = reference["start_date"], reference["end_date"]
        cells = []
        timing_statuses_by_event = []
        for event in event_records:
            month = event["months"][index]
            selected_ids = set(month.get("window_ids") or [])
            active_windows = [
                window for window in event.get("windows") or []
                if window.get("id") in selected_ids
                and (window.get("calculation") or {}).get("activation") in {"converging", "partial_activation"}
            ]
            active_states = {
                str((window.get("calculation") or {}).get("activation") or "")
                for window in active_windows
            }
            status_states = [state for state in activation_order if state in active_states]
            if not status_states:
                days_by_activation = month.get("days_by_activation") or {}
                status_states = [
                    state for state in activation_order
                    if days_by_activation.get(state, 0) > 0
                ][:1]
            timing_statuses_by_event.append([
                {
                    "key": state,
                    "label": TIMING_PALETTE.get(state, TIMING_PALETTE["insufficient_data"])["label"],
                }
                for state in status_states
            ])
            selected = False
            contact_entries = []
            window_ranges = []
            seen_contacts = set()
            active_windows.sort(key=lambda window: (
                0 if (window.get("calculation") or {}).get("activation") == "converging" else 1,
                str(window.get("start_date") or ""),
            ))
            for window in active_windows:
                overlap = clip_to_month(window, left, right)
                if not overlap:
                    continue
                selected = True
                window_ranges.append(overlap)
                calculation = window.get("calculation") or {}
                for identity in calculation.get("evidence_ids") or []:
                    contact = contacts_by_id.get(identity)
                    if not contact:
                        continue
                    contact_dates = clip_to_month(contact, left, right) or overlap
                    contact_dates = (max(contact_dates[0], overlap[0]), min(contact_dates[1], overlap[1]))
                    if contact_dates[0] > contact_dates[1]:
                        continue
                    key = (identity, contact_dates)
                    if key in seen_contacts:
                        continue
                    seen_contacts.add(key)
                    contact_entries.append((contact, contact_dates, calculation.get("activation")))
            if selected:
                event_spec = EVENTS.get(event.get("event_id"), {})
                core_houses = set(event_spec.get("core") or [])
                complement_houses = set(event_spec.get("complement") or [])

                def event_contact_order(entry):
                    contact, _, activation = entry
                    references = set(contact.get("calculation_references") or [])
                    houses = set(contact.get("houses") or [])
                    if "angle:mc" in references:
                        career_rank = 0
                    elif "ruler:10" in references:
                        career_rank = 1
                    elif houses & core_houses:
                        career_rank = 2
                    elif houses & complement_houses:
                        career_rank = 3
                    else:
                        career_rank = 4
                    try:
                        orb = float(contact.get("orb"))
                    except (TypeError, ValueError, OverflowError):
                        orb = 999.0
                    activation_rank = 0 if activation == "converging" else 1
                    return (activation_rank, career_rank, orb, str(contact.get("start_date") or ""),
                            str(contact.get("transit_body") or ""), str(contact.get("target") or ""),
                            str(contact.get("relation") or ""), str(contact.get("id") or ""))

                contact_entries.sort(key=event_contact_order)
                evidence_lines = []
                for contact_index, (contact, contact_dates, _) in enumerate(contact_entries):
                    target = str(contact.get("target") or "career factor")
                    body = str(contact.get("transit_body") or "Transit")
                    relation = str(contact.get("relation") or "contact")
                    linked_numbers = [
                        number for number in contact.get("houses") or []
                        if number in house_context and number in event_spec.get("houses", [])
                    ]
                    house_note = " (" + ", ".join(
                        "H" + str(number) + " " + house_context[number] for number in linked_numbers[:2]
                    ) + ")" if linked_numbers else ""
                    date_label = display_range(contact_dates)
                    if contact_index == 0:
                        interpretation = contact_reading(contact, str(result.get("system") or "western"), {})
                        evidence_lines.append("Leading contact (" + date_label + "): " + interpretation)
                    else:
                        evidence_lines.append(date_label + ": " + body + " " + relation + " natal " + target + house_note)
                cell = evidence_lines[:2]
                if len(evidence_lines) > 2:
                    cell.append(f"+ {len(evidence_lines) - 2} other contact(s).")
                if not evidence_lines:
                    active_range = display_range(window_ranges[0]) if window_ranges else "Dates unavailable"
                    activation_label = ", ".join(
                        TIMING_PALETTE.get(state, TIMING_PALETTE["insufficient_data"])["label"].lower()
                        for state in status_states
                    ) or "timing status unavailable"
                    cell.append(active_range + ": " + activation_label + ", but this saved record has no contact breakdown.")
            else:
                inactive_key = status_states[0] if status_states else "no_activation"
                inactive_message = {
                    "no_activation": "No combined timing window this month.",
                    "transit_only": "Transit context only; combined event criteria were not assessed this month.",
                    "insufficient_data": "Event timing is unavailable for this month.",
                }.get(inactive_key, "No combined timing window this month.")
                cell = [inactive_message]
            cells.append(cell)
        rows.append({
            "index": index + 1, "start_date": left, "end_date": right,
            "cells": cells, "timing_statuses": timing_statuses_by_event,
        })
    return rows
