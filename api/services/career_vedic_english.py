"""Everyday-English presentation of calculated Jyotisha career evidence.

No external model is called. Examples are hypothetical work situations, not
new chart rules or assertions about the reader's experience.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Dict

from .career_plain_english import AREAS, ROLES, SIGN_TASKS, PAIR_MEANINGS


VEDIC_ENGLISH_VERSION = "career-vedic-english-1.0.1"
ROLES = {**ROLES, "Rahu": "trying new methods and unfamiliar work", "Ketu": "specialist knowledge and working independently"}
EXAMPLES = {
    "Sun": "For example, explain a decision and make clear which result you own.",
    "Moon": "For example, check what a team needs before changing its priorities.",
    "Mars": "For example, give an urgent project a clear owner, deadline and first step.",
    "Mercury": "For example, turn a long technical update into a clear recommendation.",
    "Jupiter": "For example, use what you know to compare two options and explain the trade-off.",
    "Venus": "For example, agree the scope, quality standard and approval process before work starts.",
    "Saturn": "For example, keep a record of decisions, deadlines and who must follow up.",
    "Rahu": "For example, test a new tool with one task before asking a whole team to use it.",
    "Ketu": "For example, explain how a specialist finding changes the team's next decision.",
    "Chiron": "For example, record the questions that arise while a team learns a new process.",
    "Uranus": "For example, test a new process with one team and check what improves.",
    "Neptune": "For example, turn an unclear request into a written brief before committing resources.",
    "Pluto": "For example, identify which research finding changes the plan and explain why.",
}
CAUTIONS = {
    "Sun": "Being noticed and having the authority to decide are different things.",
    "Moon": "Check priorities before accepting every new request.",
    "Mars": "Agree priorities before urgency sets the pace.",
    "Mercury": "A useful analysis needs a clear conclusion and a named decision-maker.",
    "Jupiter": "Check that the bigger plan fits the facts, time and resources.",
    "Venus": "An agreement still needs clear standards and limits.",
    "Saturn": "Duties need enough authority, time and support.",
    "Rahu": "A new idea still needs facts and a practical test.",
    "Ketu": "Show other people why the specialist work matters.",
}
PAIR_TEXT = {
    **PAIR_MEANINGS,
    frozenset(("Sun", "Mercury")): "A decision needs a clear explanation. Turn the analysis into a recommendation that others can understand and use.",
    frozenset(("Mercury", "Saturn")): "Careful thinking needs a repeatable process. Write down the checks, but set a point at which a decision can be made.",
    frozenset(("Moon", "Saturn")): "People's needs have to fit a dependable routine. Agree what is urgent and what can wait.",
    frozenset(("Jupiter", "Saturn")): "A bigger plan needs time, people and clear standards. Break the work into stages that can be maintained.",
    frozenset(("Venus", "Ketu")): "Cooperation and specialist work need room in the same role. Make the useful result clear even when the work itself is quiet or independent.",
    frozenset(("Venus", "Rahu")): "Trying a new approach still needs clear agreements. Check quality, responsibilities and approval before extending the work.",
    frozenset(("Rahu", "Ketu")): "New work and existing expertise need to support each other. Keep what is useful while testing what needs to change.",
    frozenset(("Mars", "Rahu")): "A new approach can encourage quick action. Test it on a small scale and check the risks before committing more resources.",
}
YOGA_TEXT = {
    "tenth_lord_own_sign": "The career ruler is in a sign it rules. This supports its theme in the selected rules. Use that theme through clear duties and decisions.",
    "eleventh_lord_in_tenth": "The ruler of professional contacts and gains is linked with the career house. Make the value of the work clear to people who can assess it.",
    "dharma_karmadhipati": "The rulers linked with learning and career are connected. Apply what you know to a real responsibility.",
    "raja_kendra_trikona": "The selected rule connects a ruler of a central house with a ruler of a trinal house. In this tradition, that links responsibility with direction and initiative. It does not establish rank.",
    "dhana_2_11": "The selected rule connects resources with gains from work. Read this as a money-related theme, rather than an estimate of earnings.",
    "tenth_eleventh_lord": "Career responsibility is linked with professional contacts or gains. Show what the work contributes and who can evaluate it.",
    "lagna_tenth_lord": "Personal direction is linked with the career house. Choose work in which your decisions and duties fit together.",
    "gajakesari": "The selected Moon-Jupiter relationship links responding to people with judgment and guidance. Listen to what is needed before offering an answer.",
    "amala": "The selected rule places a traditionally supportive planet in the career area. Read its actual work theme and conditions alongside this support.",
    "pancha_mahapurusha": "A classical planet meets the selected sign and house conditions. Its work theme becomes more noticeable in this method; this is not a measure of exceptional ability.",
    "neecha_bhanga": "The chart meets a selected rule that offsets part of a planet's difficult sign condition. The original condition still matters. This is a qualification, rather than a promise that every difficulty disappears.",
    "parivartana": "Two planets exchange the signs they rule. This is called mutual reception or sign exchange. Their work themes depend on each other, so read the duties together.",
}


def _name(value: Any) -> str:
    return "Rahu" if value in {"TrueNode", "MeanNode"} else str(value or "")


def prepare_vedic_report_copy(report: Dict[str, Any], forecast: Dict[str, Any]) -> None:
    """Supply simple executive copy without editing any matcher-owned rule."""
    reading = report.get("executive_reading") or {}
    bodies = {_name(i["name"]): i for i in (forecast.get("career_chart") or {}).get("bodies") or []}
    by_key = {name.casefold(): name for name in bodies}
    for factor in reading.get("career_factors") or []:
        names = []
        for evidence in factor.get("evidence") or factor.get("observed_evidence") or []:
            parts = str(evidence.get("id") or "").split(":")
            if len(parts) > 1 and parts[0] == "planet" and parts[1].casefold() in by_key:
                name = by_key[parts[1].casefold()]
                if name not in names:
                    names.append(name)
        if factor.get("group") == "obstruction":
            text = "The selected rule finds a demanding chart link. Read the evidence below alongside the supporting factors; it does not rule out this career."
        elif factor.get("status") == "partial":
            text = "Some required house links are present, so this is a partial match. The complete rule is not confirmed."
        elif names:
            text = "This rule links " + "; ".join(n + " for " + ROLES.get(n, "its calculated work theme") for n in names[:3]) + " with this career theme. It does not establish ability or guarantee advancement."
        else:
            text = "The chart meets this selected rule. Read its calculated house or planet link below as a career theme, rather than a promised result."
        factor["plain_interpretation"] = text
    timing = reading.get("timing_assessment") or {}
    for item in [*(timing.get("all_items") or []), *(timing.get("items") or [])]:
        name = item.get("planet_or_point")
        if name not in ROLES or not item.get("period_level"):
            continue
        text = "This " + name + " period highlights " + ROLES[name] + ". "
        if item.get("calculated_natal_placement"):
            text += "Your birth chart records " + item["calculated_natal_placement"] + ". "
        text += EXAMPLES.get(name, "Read this period alongside the career ruler's role.")
        text += " These are period themes, rather than dates for a promised promotion."
        item["plain_interpretation"] = text
    replacements = {
        "stakeholders": "the people involved", "competencies": "skills", "observable": "clear",
        "decision-maker": "person who makes the decision", "demonstrable": "clear",
    }
    for key, text in (report.get("plan") or {}).items():
        if isinstance(text, str):
            for old, new in replacements.items():
                text = text.replace(old, new)
            report["plan"][key] = text
    for stage in (report.get("visuals") or {}).get("roadmap") or []:
        for key in ("action", "title"):
            if isinstance(stage.get(key), str):
                for old, new in replacements.items():
                    stage[key] = stage[key].replace(old, new)
    def simple_note(note):
        if note.startswith("A clock time was supplied and is used for point-time"):
            return "Your supplied birth time was used for the chart. Its accuracy was not specified, so the calculation did not test a range of possible times."
        if note.startswith("D9 and D10 planet signs are transformed"):
            return "D9 and D10 are calculated from the same sidereal birth positions used for D1."
        if note.startswith("D9 and D10 houses use whole signs"):
            return "Each D9 and D10 house covers one full sign, starting from that chart's Ascendant (its rising point)."
        if note.startswith("D10 Ascendant and house conclusions are withheld"):
            return "If birth time is unknown, or its supplied uncertainty changes the D10 Ascendant, D10 house conclusions are left out. D1 houses have a separate reliability check."
        if note == "No complete classical yoga evaluation is inferred from these chart factors.":
            return "Only the selected named yogas listed in this report were checked."
        return note
    report["limitations"] = [simple_note(note) for note in report.get("limitations") or []]
    calculation = report.get("calculation") or {}
    calculation["method_notes"] = [simple_note(note) for note in calculation.get("method_notes") or []]


def rewrite_vedic_inferences(bundle: Dict[str, Any], forecast: Dict[str, Any], report: Dict[str, Any]) -> None:
    """Keep every record and evidence link, rewriting only its display text."""
    chart = forecast.get("career_chart") or {}
    contexts = {_name(i["planet"]): i for i in (report.get("career_signature_assessment") or {}).get("career_planet_context") or []}
    bodies = {_name(i["name"]): i for i in chart.get("bodies") or []}
    houses = bool((forecast.get("career_profile") or {}).get("house_data_available"))

    def area(name):
        pos = (contexts.get(name) or {}).get("calculated_position") or bodies.get(name) or {}
        return AREAS.get(pos.get("house"), "this planet's general work theme") if houses else "this planet's general work theme"

    def role(name):
        return ROLES.get(name, "the calculated work theme")

    def position(name):
        pos = (contexts.get(name) or {}).get("calculated_position") or bodies.get(name) or {}
        return name + (" in " + str(pos["sign"]) if pos.get("sign") else "") + (", house " + str(pos["house"]) if houses and pos.get("house") else "")

    for group, cards in bundle["groups"].items():
        for card in cards:
            names = card.get("subjects") or []
            name = names[0] if names else ""
            example = EXAMPLES.get(name, "For example, agree what a project needs before taking responsibility for its result.")
            if card["status"] == "unavailable":
                continue
            if group in {"planets", "nodes"} and card["id"] != "nodes:axis":
                context = contexts.get(name) or {}
                pos = context.get("calculated_position") or bodies.get(name) or {}
                text = position(name) + " puts " + role(name) + " in focus. "
                if houses:
                    text += "Here, that concerns " + area(name) + ". "
                text += SIGN_TASKS.get(pos.get("sign"), "Read this theme alongside the other calculated planets.")
                ruled = [i["house"] for i in context.get("house_rulerships") or [] if i.get("house") in AREAS]
                if houses and ruled:
                    text += " It also rules " + ("house " if len(ruled) == 1 else "houses ") + " and ".join(map(str, ruled)) + ". This brings in " + "; ".join(AREAS[i] for i in ruled) + "."
                card.update(interpretation=text, career_implication=example, watchpoint=CAUTIONS.get(name, card["watchpoint"]))
            elif card["id"] == "nodes:axis":
                card["interpretation"] = (("The North Node, called Rahu, concerns " + area("Rahu") + ". The South Node, called Ketu, concerns " + area("Ketu") + ". " ) if houses else "Without reliable houses, this reading cannot identify the work areas involved. ") + "These are opposite ends of one axis. Read new methods alongside the value of existing expertise. Neither end describes the whole career."
                card["career_implication"] = "For example, use an established skill to test a new way of solving a work problem."
            elif group == "combinations":
                other = names[1]
                text = PAIR_TEXT.get(frozenset(names), "The link brings " + role(name) + " together with " + role(other) + ". Give both a clear place in the decision.")
                if "same-sign association" in card["basis"]:
                    text += " Same-sign association; the measured degree gap is listed below. No separate degree-conjunction cutoff is applied."
                elif "full sign-counted aspect" in card["basis"]:
                    text += " The selected Vedic method connects them by counting signs. This is a full sign-counted aspect, rather than a Western degree aspect."
                if houses:
                    text += (" Both themes concern " + area(name) + "." if area(name) == area(other) else
                             " This links " + area(name) + " with " + area(other) + ".")
                card.update(title=name + " and " + other + " - the combined effect", interpretation=text,
                            career_implication=example, watchpoint="Read the two themes together. A link does not make every part of the relationship easy.")
            elif group == "conditions":
                if card["id"].startswith("retrograde:"):
                    text = name + " is retrograde: it appears to move backwards when viewed from Earth. In this reading, the theme is review and revision. Revisit how you use " + role(name) + ". " + example
                    caution = "Birth-chart retrograde motion does not tell us when a delay or setback will happen."
                elif card["id"].startswith("combustion:"):
                    text = name + " is close enough to the Sun to meet this method's combustion rule. Combustion is a traditional condition about a planet's closeness to the Sun. Here, read " + role(name) + " alongside ownership and authority. For example, agree where you can decide independently and where approval is needed."
                    caution = "This single condition does not prove failure, delay or a lack of ability."
                else:
                    ruler = names[1]
                    text = name + " is in a sign ruled by " + ruler + ". This planet is called its dispositor. Read " + role(name) + " together with " + role(ruler) + ". " + position(ruler) + " brings " + area(ruler) + " into the reading. " + EXAMPLES[ruler]
                    caution = CAUTIONS.get(ruler, card["watchpoint"])
                card.update(interpretation=text, career_implication="", watchpoint=caution)
            elif group == "nakshatras":
                ruler = names[1]
                text = ("Here, " + name + " is also its own nakshatra lord. This repeats the theme of " + role(name) + ", rather than adding a second planet's theme. " if ruler == name else
                         "Here, the lord is " + ruler + ". Read " + role(name) + " alongside " + role(ruler) + ". ")
                text += position(ruler) + " puts the lord's focus on " + area(ruler) + ". " + EXAMPLES[ruler]
                card.update(interpretation=text, career_implication="", watchpoint="A nakshatra does not, by itself, choose an occupation or date a promotion.")
            elif group == "supplementary":
                text = name + " is used here in a separate modern reading. Its theme is " + role(name) + ". "
                if houses:
                    text += position(name) + " connects this with " + area(name) + ". "
                if len(names) > 1:
                    other = names[1]
                    aspect = next((a for a in chart.get("aspects") or [] if {_name(a["p1"]), _name(a["p2"])} == {name, other}), {})
                    text += "The calculated " + name + " " + str(aspect.get("type") or "link with") + " " + other + " brings in " + role(other) + ". "
                    text += "The two needs may pull in different directions. " if aspect.get("type") in {"square", "opposition"} else "Look for a useful way to apply both themes. "
                text += example + " This does not change the classical Vedic assessment."
                if name == "Chiron":
                    text += " It does not establish trauma, illness or a personal history."
                card.update(interpretation=text, career_implication="")
            elif group == "divisional":
                factor = next(f for f in report["divisional_career_context"]["factors"] if f["rule_id"] == card["id"])
                chart_key = "d9" if card["id"].startswith("varga.d9.") else "d10"
                division = (report.get("divisional_charts") or {}).get("charts", {}).get(chart_key) or {}
                placement = next((i for i in division.get("placements") or [] if i["name"] == name), {})
                if chart_key == "d9" and placement.get("sign"):
                    text = "In D9, the natal 10th-house ruler " + name + " is in " + placement["sign"] + ". "
                    text += {"own_sign": "This is a sign it rules, which supports its theme in this check.",
                             "exaltation_sign": "This is its exaltation sign, a supportive condition in this check.",
                             "debilitation_sign": "This is its debilitation sign, a condition that calls for more care in this check."}.get(factor.get("sign_condition"), "Read its calculated sign condition alongside the birth-chart placement.")
                elif placement.get("sign"):
                    text = "In D10, " + name + " is in " + placement["sign"] + (", house " + str(placement["house"]) if placement.get("house") else "") + ". "
                    text += {"support": "This meets the selected supporting house rule.", "tension": "This meets the selected rule for a demanding house link."}.get(factor.get("group"), "This is descriptive context. This check does not add support or create a career obstacle.")
                else:
                    text = str(factor["interpretation"]).replace("D1 ", "natal ")
                text += " This adds detail to the birth chart; it does not replace its career result. " + example
                card.update(interpretation=text, career_implication="")
            elif group == "yogas":
                key = card["id"].removeprefix("yoga:")
                text = ("Only part of this combination is confirmed. The complete formation's theme cannot be attributed to this chart. Read the contributing planets individually and note the unmet conditions." if card["status"] == "partial" else YOGA_TEXT.get(key, card["interpretation"]))
                if card["status"] != "partial":
                    yoga = next(i for i in report["career_yoga_assessment"]["records"] if i["rule_id"] == key)
                    checks = yoga.get("checked_conditions") or []
                    if checks:
                        text += " Confirmed check: " + "; ".join(checks) + "."
                card.update(interpretation=text, career_implication="", watchpoint="A yoga is a named combination of chart conditions, not a guarantee of an outcome.")
            elif group == "topics":
                text = "The calculated house links bring these themes together: " + "; ".join(n + " for " + role(n) for n in names) + ". "
                text += "Read them as parts of one work decision. " + example
                card.update(interpretation=text, career_implication=card["career_implication"], watchpoint="Use the chart as context. The actual duties, resources and terms still need checking.")
            elif group == "pathways":
                assessment = next(i for scope in ("profession_assessments", "achievement_assessments", "career_growth_assessments") for i in (report["career_signature_assessment"].get(scope) or []) if card["id"].endswith(":" + i["archetype_id"]))
                text = {"strong_symbolic_alignment": "Several selected rules match this career theme.", "moderate_symbolic_alignment": "Some selected rules match this career theme.",
                        "mixed_indications": "The selected rules show both helpful and demanding themes.", "limited_conventional_support": "Few selected rules match this theme. This does not close the path."}.get(assessment["alignment_category"], "There is not enough reliable chart information for a clear comparison.")
                card.update(interpretation=text + " This describes chart themes; it does not measure management ability or predict a promotion.",
                            career_implication="For example, compare the next role's decision rights, workload and required experience with work you have already done.")
            elif group == "synthesis":
                ruler = ((forecast.get("career_profile") or {}).get("tenth_house", {}).get("ruler") or {}).get("name")
                text = ("The birth-chart career ruler is " + ruler + ". The main work theme is " + role(ruler) + ", with a focus on " + area(ruler) + ". " + EXAMPLES[ruler] + " Read the helpful sign conditions alongside the qualifications described earlier. The D9 and D10 checks add context; they do not guarantee advancement." if ruler in contexts and houses else
                        "The available planets describe work themes, but a reliable house-based career direction is unavailable. Compare those themes with real responsibilities and experience.")
                card.update(interpretation=text, career_implication="A promotion also depends on the actual role, decision process and work evidence.")
    bundle["writing"] = {"engine": "internal_plain_english", "version": VEDIC_ENGLISH_VERSION, "external_llm_used": False}


def _ordinal(number):
    return str(number) + ("th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th"))


def write_vedic_months(monthly: Dict[str, Any], profile: Dict[str, Any], chart: Dict[str, Any]) -> None:
    """Explain all period changes and distinct dated transit positions in each month."""
    evidence = {i["id"]: i for i in monthly["evidence"]}
    for month in monthly["months"]:
        paragraphs = []
        counts = month.get("transit_day_breakdown")
        if counts:
            parts = [str(counts[key]) + " " + label for key, label in (
                ("supportive_only", "supportive-only"), ("mixed", "mixed"), ("demanding_only", "demanding-only"))]
            if counts.get("unrated"):
                parts.append(str(counts["unrated"]) + " with unrated contacts")
            if counts.get("no_selected_contact"):
                parts.append(str(counts["no_selected_contact"]) + " with no selected contact")
            paragraphs.append("Days in this interval: " + "; ".join(parts) + ". Each day is counted once.")
        periods = month.get("dasha_periods") or []
        period_parts = []
        for level, title in ((1, "Main period"), (2, "Subperiod"), (3, "Shorter periods")):
            parts = []
            for period in periods:
                if period["level"] != level:
                    continue
                start = datetime.fromisoformat(period["start_utc"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(period["end_utc_exclusive"].replace("Z", "+00:00")) - timedelta(microseconds=1)
                full_month = start.date().isoformat() == month["start_date"] and end.date().isoformat() == month["end_date"]
                parts.append(period["lord"] + ("" if full_month else " (" + start.strftime("%d %b") + " to " + end.strftime("%d %b") + ")"))
            if parts:
                period_parts.append(title + ": " + "; ".join(parts))
        if period_parts:
            paragraphs.append(". ".join(period_parts) + ".")
        transits = [evidence[i] for i in month["evidence_ids"] if evidence[i]["theme"] != "period_context"]
        # One transit can contact several targets. Explain its tone once, while
        # preserving every original target and calculation reference in evidence.
        seen = set()
        for item in transits:
            start, end = max(month["start_date"], item["start_date"]), min(month["end_date"], item["end_date"])
            key = (item["transit_body"], item.get("moon_relative_house"), item.get("transit_sign"), start, end)
            if key in seen:
                continue
            seen.add(key)
            number = item.get("moon_relative_house")
            full_month = start == month["start_date"] and end == month["end_date"]
            dates = ("throughout this period" if full_month else
                     "on " + datetime.fromisoformat(start).strftime("%d %b") if start == end else
                     datetime.fromisoformat(start).strftime("%d %b") + " to " + datetime.fromisoformat(end).strftime("%d %b"))
            text = item["transit_body"] + ": "
            if number:
                text += _ordinal(number) + " sign from your birth Moon, " + dates + ". "
                text += "A supportive position in this check." if item["theme"] == "growth" else "A demanding position in this check."
            else:
                text += "A career contact is present, but its Moon-relative tone is not available."
            paragraphs.append(text)
        if not transits:
            paragraphs.append("No selected career transit was found in this interval." if month["status"] != "unavailable" else "Reliable transit timing is unavailable for this interval.")
        specific = max((i["level"] for i in periods if i.get("career_linked")), default=0)
        names = list(dict.fromkeys(i["lord"] for i in periods if i["level"] == specific and i.get("career_linked")))
        if names:
            paragraphs.append("Career-linked period focus: " + "; then ".join(ROLES.get(n, n) for n in names) + ". " + EXAMPLES.get(names[0], ""))
        if month["career_inference_label"] == "Neutral" and {i["theme"] for i in transits} >= {"growth", "review"}:
            paragraphs.append("Support and pressure both appear this month. One does not cancel the other.")
        month["interpretation_paragraphs"] = paragraphs


def validate_vedic_months(monthly: Dict[str, Any], profile: Dict[str, Any], chart: Dict[str, Any]) -> None:
    """Stored labels and prose must still match their calculated evidence."""
    if not monthly.get("label_basis") or not any("interpretation_paragraphs" in m for m in monthly.get("months") or []):
        return
    from .career_monthly_forecast import _transit_theme, monthly_career_label, VEDIC_MOON_TONE_METHOD, vedic_transit_day_breakdown, vedic_label_diagnostics
    from .constants import SIGN_NAMES

    if monthly["label_basis"] != VEDIC_MOON_TONE_METHOD:
        raise ValueError("Vedic monthly label method changed after calculation.")
    scoped = monthly.get("version") in {"career-monthly-1.3.1", "career-monthly-1.4.0"} or any(m.get("transit_day_breakdown") for m in monthly.get("months") or [])
    if scoped and (monthly.get("label_scope") != "moon_relative_jupiter_saturn_transits" or
                   monthly.get("overall_career_assessment_status") != "not_calculated"):
        raise ValueError("Vedic monthly label scope cannot be promoted to a combined career verdict.")
    evidence = {i["id"]: i for i in monthly["evidence"]}
    moon = next((i.get("sign") for i in chart.get("bodies") or [] if i.get("name") == "Moon"), None)
    for item in evidence.values():
        if item["theme"] == "period_context":
            continue
        number = item.get("moon_relative_house")
        if number is not None:
            sign = item.get("transit_sign")
            if moon not in SIGN_NAMES or sign not in SIGN_NAMES or item.get("natal_moon_sign") != moon or number != (SIGN_NAMES.index(sign) - SIGN_NAMES.index(moon)) % 12 + 1:
                raise ValueError("Vedic monthly Moon-relative position disagrees with its calculated signs.")
        if item["theme"] != _transit_theme(item, "vedic"):
            raise ValueError("Vedic monthly theme disagrees with its transit position.")
    for month in monthly["months"]:
        themes = {evidence[i]["theme"] for i in month["evidence_ids"] if evidence[i]["theme"] != "period_context"}
        expected = monthly_career_label(month["status"], themes)
        if month["career_inference_label"] != expected["label"] or month["career_inference_reason"] != expected["reason"]:
            raise ValueError("Vedic monthly label disagrees with its calculated themes.")
        if scoped:
            counts = vedic_transit_day_breakdown(month["start_date"], month["end_date_exclusive"], [evidence[i] for i in month["evidence_ids"]])
            if month.get("transit_day_breakdown") != counts or month.get("label_heading") != "Transit check":
                raise ValueError("Vedic monthly day counts or label scope disagree with the calculated evidence.")
    if scoped and monthly.get("label_diagnostics") != vedic_label_diagnostics(monthly["months"], monthly["evidence"], monthly["window_start"], monthly["window_end_exclusive"]):
        raise ValueError("Vedic monthly label diagnostics disagree with the calculated evidence.")
    expected = deepcopy(monthly)
    write_vedic_months(expected, profile, chart)
    if any(a.get("interpretation_paragraphs") != b["interpretation_paragraphs"] for a,b in zip(monthly["months"], expected["months"])):
        raise ValueError("Vedic monthly prose changed after calculation.")
