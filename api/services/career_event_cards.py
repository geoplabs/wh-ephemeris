"""Structured, chart-specific explanations shared by both career report renderers."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .career_event_reading import contact_tone, contact_reading
from .career_timing import _house_section, _select_vedic_period_chain, _utc_period_interval
from .dignities import RULERS, dignity_for

EVENT_CARD_VERSION = "career-event-cards-1.3.1"
TIMING_PALETTE = {
    "converging": {"label": "Combined criteria met", "foreground": "#1E3A5F", "background": "#E8EEF5"},
    "partial_activation": {"label": "Partial: some criteria met", "foreground": "#854D0E", "background": "#FEF3C7"},
    "no_activation": {"label": "No combined trigger", "foreground": "#475569", "background": "#F1F5F9"},
    "insufficient_data": {"label": "Timing unavailable", "foreground": "#475569", "background": "#F1F5F9"},
    "transit_only": {"label": "Transit context only", "foreground": "#475569", "background": "#F1F5F9"},
}
CONTACT_TONE_PALETTE = {
    "supportive": {"label": "Supportive contacts", "foreground": "#166534", "background": "#DCFCE7"},
    "demanding": {"label": "Demanding contacts", "foreground": "#854D0E", "background": "#FEF3C7"},
    "mixed": {"label": "Mixed contacts", "foreground": "#1D4ED8", "background": "#DBEAFE"},
    "unrated": {"label": "Tone not classified", "foreground": "#475569", "background": "#F1F5F9"},
}
AREAS = {1: "personal direction", 2: "income", 3: "self-directed moves and communication", 4: "the work base",
         5: "creative judgement", 6: "daily employment", 7: "partnerships", 8: "shared obligations and organisational change",
         9: "learning and wider opportunities", 10: "career standing", 11: "gains and professional networks",
         12: "outgoings and work behind the scenes"}
SYMBOLS = {"Sun": "recognition and authority", "Moon": "working conditions and financial security",
           "Mercury": "discussions and written terms", "Venus": "negotiation and professional value",
           "Mars": "initiative and the authority to act", "Jupiter": "growth and wider opportunity",
           "Saturn": "structure and accountability", "Ketu": "detachment and reassessment",
           "Rahu": "an unfamiliar direction"}
ORDINALS = ("", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth")


def _position(profile, name):
    return next((v for k, v in (profile.get("career_planet_positions") or {}).items() if k.casefold() == name.casefold()), {})


def _join(values):
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " and " + values[-1] if values else ""


def pretty_dates(start, end):
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if a == b:
        return {"dates": str(a.day) + a.strftime(" %b"), "year": str(a.year)}
    if a.year != b.year:
        return {"dates": f"{a.day} {a:%b %Y} to {b.day} {b:%b %Y}", "year": ""}
    left = str(a.day) if a.month == b.month else f"{a.day} {a:%b}"
    return {"dates": left + f"-{b.day} {b:%b}", "year": str(a.year)}


def _role(name, profile, houses):
    if name == "Midheaven":
        return "The Midheaven, or MC, is the career angle associated with public standing and professional reputation."
    position = _position(profile, name)
    ruled = [h for h in houses if (_house_section(profile, h).get("ruler") or {}).get("name") == name]
    parts = []
    if ruled:
        parts.append(name + " rules " + _join([AREAS[h] + " (" + ORDINALS[h] + " house)" for h in ruled]))
    if position.get("house"):
        placement = AREAS.get(position["house"], "this part of the chart")
        parts.append(("It" if parts else name) + " occupies the " + ORDINALS[position["house"]] + " house, linked to " + placement)
    if not ruled and name in SYMBOLS:
        parts.insert(0, name + " is associated with " + SYMBOLS[name])
    text = ". ".join(parts) + "."
    if RULERS.get(position.get("sign")) == name:
        text += " Natal " + name + " is in " + position["sign"] + ", its own sign."
    return text


def _factor(contact, system, *, qualifier=False, overlap=None):
    if system == "western":
        relation = {"conjunction": "conjunct", "opposition": "opposite"}.get(contact["relation"], contact["relation"])
        text = "Transiting " + contact["transit_body"] + " " + relation + " natal " + contact["target"] + "."
    elif contact["relation"] == "same sign":
        text = "Transiting " + contact["transit_body"] + " shares the sign of the " + contact["target"] + "."
    else:
        text = "Transiting " + contact["transit_body"] + " casts its " + contact["relation"] + " on the " + contact["target"] + "."
    if system == "vedic" and contact.get("start_date") and contact.get("end_date"):
        dates = pretty_dates(contact["start_date"], contact["end_date"])
        date_text = dates["dates"] + (" " + dates["year"] if dates["year"] else "")
        text += " Active " + date_text + "."
    if qualifier:
        text = "Also relevant to money or resources: " + text[0].lower() + text[1:]
    if overlap:
        dates = pretty_dates(*overlap)
        text += " Active " + dates["dates"] + " " + dates["year"] + "; this covers part of the window."
    return {"text": text, "evidence_ids": [contact["id"]], "qualifier": qualifier}


def _overlapping_context(source, window, primary):
    """Include separate money pressure without letting it change the topic's activation."""
    if source["system"] != "western":
        return []
    left, right = datetime.fromisoformat(window["start_utc"]), datetime.fromisoformat(window["end_utc_exclusive"])
    physical = {(c["transit_body"], c["target"], c["relation"]) for c in primary}
    result = []
    for c in source["contacts"]:
        key = c["transit_body"], c["target"], c["relation"]
        a, b = datetime.fromisoformat(c["start_utc"]), datetime.fromisoformat(c["end_utc_exclusive"])
        if key in physical or not set(c["houses"]) & {2, 8, 11, 12} or contact_tone(c, "western") != "demanding":
            continue
        if a < right and b > left:
            physical.add(key)
            overlap = None if a <= left and b >= right else (max(a, left).date().isoformat(), (min(b, right)-timedelta(microseconds=1)).date().isoformat())
            result.append((c, overlap))
    return result


def _western_synthesis(event_id, primary, qualifiers, profile):
    helpful = any(contact_tone(c, "western") == "supportive" for c in primary)
    pressure = any(contact_tone(c, "western") == "demanding" for c in primary)
    meanings = " ".join(
        contact_reading(c, "western", profile).split('. ', 1)[-1].split(' For your chart,', 1)[0]
        for c in primary[:3]
    )
    meanings = meanings or "The selected contacts draw attention to the responsibilities and conditions involved in this decision."
    if event_id == "promotion":
        headline = "Prepare a case for greater responsibility" if helpful and not pressure else "Clarify authority before taking on more" if pressure else "Review readiness and role scope"
        interpretation = (
            "For a promotion discussion, connect the chart contacts to demonstrated results, decision authority and the resources attached to a larger remit. "
            + meanings + " The timing describes a review point, not an employer decision."
        )
        practical = (
            "If you are already employed, document results and ask for the proposed duties, decision rights, reporting line, resources and compensation in writing. "
            "If you are job-seeking, compare offers on those same conditions and look for a credible path to greater responsibility; a senior-sounding title alone is not evidence of advancement."
        )
        return headline, interpretation, practical, None
    if event_id == "job_change":
        headline = "Plan applications and interviews" if helpful and not pressure else "Explore a move with clear conditions" if helpful else "Protect your options before changing roles"
        interpretation = (
            "For a career change, use these contacts to organize an active search: target suitable roles, prepare examples for interviews, contact relevant networks and follow up on applications. "
            + meanings + " The contacts do not show whether an employer will respond or make an offer."
        )
        if pressure:
            practical = (
                "While job-seeking, keep applications and interviews moving while protecting your options. Before accepting, verify the written offer, duties, manager, workload or probation, pay, benefits, start date and income continuity. "
                "If you are currently employed, confirm notice and handover before resigning; do not rely on verbal assurances. This timing window does not promise an offer."
            )
        else:
            practical = (
                "While job-seeking, submit targeted applications, prepare concise interview examples and follow up with employers or referrals. Before accepting an offer, verify the written duties, manager, workload or probation, pay, benefits, start date and income continuity. "
                "If you are currently employed, confirm notice and handover before resigning. A timing window does not promise an offer."
            )
        return headline, interpretation, practical, None
    if event_id == "monetary_changes":
        headline = "Review or discuss pay terms"
        interpretation = (
            "Treat this as a period to review or discuss compensation and financial commitments. "
            + meanings + " These contacts do not determine the direction of any pay or income change."
        )
        practical = (
            "Compare base pay, variable pay, benefits, payment timing, workload and work-related costs with your budget. "
            "If you raise compensation, tie the discussion to documented duties and agreed terms; do not assume a change until it is confirmed in writing."
        )
        return headline, interpretation, practical, None
    return "Review the role and its conditions", meanings, "Check responsibilities, written terms and available support before making a work decision.", None


def _natal_qualifications(names, profile, system):
    result = []
    sun = _position(profile, "Sun")
    for name in names:
        position = _position(profile, name)
        dignity = dignity_for(name, position["sign"]) if position.get("sign") else "unavailable"
        if dignity == "fall":
            result.append("Natal " + name + " is in " + position["sign"] + ", its " + ("debilitation" if system == "vedic" else "fall") + " sign. Keep the scope of growth measured and check the resources behind any expansion.")
        elif dignity == "exaltation":
            result.append("Natal " + name + " is exalted in " + position["sign"] + ". This supports its natal role, while the other conditions and transit pressures still qualify the reading.")
        if name == "Mercury" and position.get("retro"):
            result.append("Natal Mercury is retrograde: review applications, responsibilities and written terms before finalising them.")
        if system == "vedic":
            from .jyotisha_assessments import _combustion
            condition = _combustion(name, position, sun.get("longitude"))
            if condition.get("classification") == "combust":
                result.append("Natal " + name + " is combust because it is close to the Sun. Its responsibility theme needs to be read alongside authority and independence; this qualifies the support from the timing combination.")
        elif dignity == "detriment":
            result.append("Natal " + name + " is in its detriment sign. Make the balance of authority, effort and professional value explicit instead of relying on the helpful transit alone.")
    return result


def _vedic_period_line(chain, event_houses):
    """Describe the active Vimshottari hierarchy with its calculated UTC dates."""
    labels = {1: "Mahadasha", 2: "Antardasha", 3: "Pratyantardasha"}
    parts = []
    for period in sorted(chain, key=lambda item: item["level"]):
        label = labels.get(period.get("level"), "Dasha")
        interval = _utc_period_interval(period)
        date_text = ""
        if interval:
            start, end = interval
            inclusive_end = end - timedelta(microseconds=1)
            date_text = f" ({start.day} {start:%b %Y} to {inclusive_end.day} {inclusive_end:%b %Y}, UTC)"
        linked_houses = sorted(set(period.get("houses") or []) & set(event_houses or []))
        link_text = ("; linked D1 house" if len(linked_houses) == 1 else "; linked D1 houses") + ": " + ", ".join(map(str, linked_houses)) if linked_houses else "; no direct link to the selected event houses"
        parts.append(f"{period['lord']} {label}{date_text}{link_text}")
    return "Vimshottari periods: " + "; ".join(parts) + "." if parts else ""


def build_event_card(source, profile, event_id, window, primary, examples, advice, houses):
    system, value = source["system"], window["calculation"]
    # Western: retain every distinct topic contact, not only the first pair.
    physical = {}
    for c in primary if system == "western" else examples:
        physical.setdefault((c["transit_body"], c["target"], c["relation"]), c)
    main = list(physical.values())
    context = _overlapping_context(source, window, main)
    chain = _select_vedic_period_chain(source["periods"], datetime.fromisoformat(window["start_utc"])) if system == "vedic" and source["include_dasha"] else []
    why, period_line = [], ""
    if system == "western":
        headline, interpretation, practical, example = _western_synthesis(event_id, main, context, profile)
        names = list(dict.fromkeys([c["target"] for c in main] + [c["target"] for c, _ in context]))
        why = [_role(name, profile, sorted(set(houses) | {2, 11})) for name in names]
    else:
        names = list(dict.fromkeys(p["lord"] for p in chain))
        period_line = _vedic_period_line(chain, houses)
        why = [_role(p["lord"], profile, sorted(set(houses) | {1, 2, 3, 6, 8, 9, 10, 11, 12})) for p in chain]
        why += [{"Jupiter": "Jupiter adds an opportunity theme through ", "Saturn": "Saturn introduces responsibility and limits through "}.get(c["transit_body"], "The transit emphasises ") + _join([AREAS[h] for h in c["houses"] if h in AREAS]) + "." for c in main]
        if advice["key"] == "redefine_status":
            headline = "Role reassessment"
            interpretation = "The shorter Ketu period changes the emphasis toward examining whether the role and designation still fit the desired direction. Read this alongside the actual house roles of the active period lords and the responsibility tests shown by the transits below."
            practical = "Review responsibilities, reporting relationships, career progression and the value of the existing designation. Reassessment does not itself indicate resignation, job loss or demotion."
        elif event_id == "promotion":
            headline = "Advancement discussion"
            interpretation = "The active periods and transits combine career responsibility with income, opportunity or recognition themes. For someone pursuing promotion, the useful focus is a defined advancement discussion rather than simply accepting extra work."
            practical = "If already employed, define the role scope, decision rights and compensation before taking on expanded duties. If job-seeking, compare offers on these terms and the support attached to the role."
        elif event_id == "job_change":
            headline = "Review transition conditions" if value["tone"] == "demanding" else "Explore a change with clear conditions"
            interpretation = "Employment and career factors meet the chart's change themes. The period lords distinguish discussions and negotiated value from self-directed exploration; the transit pressure makes working conditions and transition obligations central."
            practical = "For a job search, compare role scope, reporting lines, workload, pay and support before accepting. If moving from a current job, confirm the offer, notice, handover and income continuity before resigning."
        else:
            headline = "Review or discuss pay terms" if advice["key"] in {"pay_review", "pay_balance"} else "Review income and commitments"
            interpretation = "Career responsibility and financial value are linked in the active periods. Read Jupiter's gains or income emphasis alongside Saturn's accountability demands; recognition and agreed compensation are separate parts of the discussion."
            practical = "Review dependable pay and the written link between responsibility and compensation, including any additional costs."
        example = None
    if value["activation"] not in {"converging"}:
        if value["activation"] in {"insufficient_data", "transit_only"}:
            headline, interpretation, practical, example = advice["label"], advice["text"], "Use practical judgment and verified work terms for any decision.", None
        elif system == "western":
            qualification = (
                "Some topic-related contacts are present, but the full combined timing criteria are not met. "
                "Use this as a planning checkpoint, not as evidence that the event will occur."
            )
            interpretation = qualification + " " + interpretation
        else:
            headline, interpretation, practical, example = advice["label"], advice["text"], "Use the available factors for preparation; the complete combined timing test is not present.", None
    qualifications = _natal_qualifications(names, profile, system)
    d10 = [p for p in chain if (p.get("d10_crosscheck") or {}).get("status") == "symbolic_career_structure_link"]
    if d10:
        qualifications.append("D10 career context: " + "; ".join(p["lord"] + " " + ", ".join(p["d10_crosscheck"]["roles"]) for p in d10) + ".")
    if context:
        qualifications.insert(0, "Read the career factors alongside the financial or resource pressure shown by the additional contact. Visibility and compensation are separate questions; these contacts do not show whether pay will change.")
    if system == "vedic" and value["activation"] == "converging":
        qualifications.append("The combination describes an astrological emphasis, not a guaranteed promotion, job move or pay decision.")
    dates = pretty_dates(window["start_date"], window["end_date"])
    activation = value.get("activation", "insufficient_data")
    tone = value.get("tone", "unrated")
    timing_evidence = {"key": activation, **TIMING_PALETTE.get(activation, TIMING_PALETTE["insufficient_data"])}
    contact_tone_badge = {"key": tone, **CONTACT_TONE_PALETTE.get(tone, CONTACT_TONE_PALETTE["unrated"])}
    return {"version": EVENT_CARD_VERSION, "dates": dates["dates"], "year": dates["year"],
            "status": timing_evidence, "timing_evidence": timing_evidence, "contact_tone": contact_tone_badge,
            "headline": headline, "period_line": period_line,
            "factors": [_factor(c, system) for c in main] + [_factor(c, system, qualifier=True, overlap=overlap) for c, overlap in context],
            "why": why, "interpretation": interpretation, "example": example, "practical_reading": practical,
            "qualifications": qualifications, "difference": None,
            "context_evidence_ids": list(dict.fromkeys([c["id"] for c, _ in context] + [p["id"] for p in chain])),
            "source_evidence_ids": list(dict.fromkeys(value["evidence_ids"] + [c["id"] for c, _ in context] + [p["id"] for p in chain]))}


def event_card_texts(card):
    """Every visible field belongs to the evidence contract as well as the PDF."""
    timing = card.get("timing_evidence") or card["status"]
    tone = card.get("contact_tone") or CONTACT_TONE_PALETTE["unrated"]
    return ["Timing evidence: " + timing["label"], "Contact tone: " + tone["label"],
            card["headline"], *([card["period_line"]] if card["period_line"] else []),
            *[f["text"] for f in card["factors"]], *card["why"], card["interpretation"],
            *(["Example: " + card["example"]] if card.get("example") else []),
            "Practical reading: " + card["practical_reading"], *card["qualifications"],
            *([card["difference"]] if card.get("difference") else [])]
