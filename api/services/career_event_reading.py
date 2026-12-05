"""Evidence-specific career interpretations; recommendations are not event probabilities."""
from __future__ import annotations


def contact_tone(contact, system):
    body, relation = contact["transit_body"], contact["relation"]
    if system == "vedic":
        relative = contact.get("moon_relative_house")
        if relative is None:
            return "unrated"
        helpful = {2, 5, 7, 9, 11} if body == "Jupiter" else {3, 6, 11}
        return "supportive" if relative in helpful else "demanding"
    if relation in {"square", "opposition"} or relation == "conjunction" and body == "Saturn":
        return "demanding"
    if relation in {"trine", "sextile"} or relation == "conjunction" and body == "Jupiter":
        return "supportive"
    return "unrated"


_WESTERN = {
    ("Saturn", "Moon"): (
        "Work routines and financial security need firmer boundaries; increased responsibility can feel personally draining.",
        "Steady routines and clearer financial commitments support a more sustainable working arrangement."),
    ("Saturn", "Mars"): (
        "The push to advance meets resistance from authority, workload or shared resources. Negotiate decision rights before accepting more responsibility.",
        "Disciplined effort supports a defined leadership remit. Seek responsibility with clear authority and resources."),
    ("Saturn", "Jupiter"): (
        "Expansion meets a practical limit. Narrow the scope, check the budget and favour dependable terms over ambitious promises.",
        "Growth benefits from structure. Put a realistic budget and a clear remit behind the next step."),
    ("Saturn", "Mercury"): (
        "Terms, reporting lines and written agreements need close review. Resolve unclear duties before committing.",
        "Careful discussion and written agreements support a durable change of responsibilities."),
    ("Saturn", "Venus"): (
        "Pay, professional relationships and recognition face a reality check. Set a minimum acceptable package and clarify expectations.",
        "Professional relationships and pay terms benefit from a formal, lasting agreement."),
    ("Saturn", "Sun"): (
        "Authority and recognition come with a heavier test of accountability. Define the limits of the role before taking on more.",
        "Consistent delivery supports recognition through a more established role."),
    ("Saturn", "Saturn"): (
        "Existing structures need revision. Reduce unsustainable duties before taking on a larger commitment.",
        "Experience and stable structures support a carefully planned professional step."),
    ("Saturn", "Midheaven"): (
        "Public responsibility and career direction face scrutiny. Seek a clearly defined remit rather than an open-ended increase in duties.",
        "A formal career step is best built around proven responsibility and a clear remit."),
    ("Jupiter", "Sun"): (
        "Ambition and visibility expand faster than capacity. Avoid accepting a larger title with an unrealistic delivery promise.",
        "Visibility and confidence support presenting yourself for a larger role. Put your leadership contribution in front of decision makers."),
    ("Jupiter", "Saturn"): (
        "A desire for growth clashes with existing limits or rules. Negotiate what changes in the structure before accepting the offer.",
        "Growth can be built on experience and an established track record. Favour a role with room to expand inside a stable structure."),
    ("Jupiter", "Mars"): (
        "Initiative is strong but can turn into overreach or a contest over resources. Keep the proposed remit realistic.",
        "Initiative and direct negotiation receive support. Put forward a concrete proposal for greater responsibility."),
    ("Jupiter", "Venus"): (
        "Recognition, sponsorship or attractive terms can encourage inflated expectations. Compare the actual package with the promised benefits.",
        "Professional goodwill and sponsorship support a discussion about recognition and terms."),
    ("Jupiter", "Mercury"): (
        "More conversations and options can create promises that are hard to fulfil. Check the details before agreeing.",
        "Applications, interviews and discussions benefit from a clear presentation of your ideas and terms."),
    ("Jupiter", "Moon"): (
        "Work preferences and spending expectations can expand together. Check what the arrangement requires from your time and income.",
        "Work preferences and financial security can be discussed together. Seek an arrangement that fits both."),
    ("Jupiter", "Jupiter"): (
        "Growth plans need a reality check. Choose a manageable opportunity rather than taking on every opening.",
        "Development, wider contacts and professional reach receive support. Pursue an opening with a clear purpose."),
    ("Jupiter", "Midheaven"): (
        "Career visibility expands alongside competing expectations. Keep the public promise proportionate to the role.",
        "Career visibility and access to a wider platform receive support. Seek a more visible role or present a case for advancement."),
}
_HOUSE = {
    1: "personal direction and how you present yourself", 2: "earned income and financial security",
    3: "applications, communication and self-directed moves", 6: "employment terms and daily duties",
    8: "shared budgets, dependencies and substantial change", 9: "specialist knowledge, mentors and wider reach",
    10: "career standing and responsibility", 11: "professional networks, recognition and gains",
    12: "outgoings, closure and work behind the scenes",
}
_VEDIC_JUPITER = {
    1: "Presenting yourself for a new direction receives emphasis.",
    2: "The direct focus is earned income: use the period to discuss salary, regular pay or the value of your work.",
    3: "Applications, communication and a self-initiated move receive emphasis.",
    6: "Employment duties and service arrangements receive emphasis; use this to discuss how the role is organised.",
    8: "Shared budgets and major changes receive emphasis; clarify who controls resources and bears the obligations.",
    9: "Mentors, specialist learning and wider professional reach receive emphasis; seek sponsorship for advancement.",
    10: "Career visibility and responsibility receive emphasis; present a case for a defined step up.",
    11: "Professional networks, recognition and gains receive emphasis; ask sponsors to support the value of your contribution.",
    12: "Outgoings and work behind the scenes receive emphasis; compare the costs attached to any opportunity.",
}
_VEDIC_SATURN = {
    1: "Progress calls for patience and a disciplined choice of direction.",
    2: "Income needs structure and cost control; seek dependable pay terms rather than relying on an informal promise.",
    3: "A move requires sustained applications and clear communication rather than one decisive conversation.",
    6: "Daily duties require discipline; negotiate workload and reporting expectations.",
    8: "Shared obligations need careful scrutiny; resolve dependencies before a substantial change.",
    9: "Advancement through qualifications or senior guidance requires persistence and practical proof.",
    10: "Greater accountability is the main career test; match any increase in responsibility with authority and resources.",
    11: "Recognition and gains depend on durable professional relationships and consistent delivery.",
    12: "Closure, overheads or work behind the scenes add a burden; check notice terms, handover duties and transition costs.",
}
_PERIOD = {
    "Sun": "authority, visibility and the value placed on your contribution",
    "Moon": "working conditions, security and the fit between work and personal needs",
    "Mercury": "discussions, applications, contracts and the details of the role",
    "Venus": "professional relationships, recognition and negotiated value",
    "Mars": "initiative, competition and the authority to act",
    "Jupiter": "development, guidance and the scope of a new direction",
    "Saturn": "formal responsibility, sustained effort and firm limits",
    "Ketu": "detachment from an established role and a reassessment of status",
    "Rahu": "an unfamiliar direction and the need to test attractive promises",
    "TrueNode": "an unfamiliar direction and the need to test attractive promises",
    "MeanNode": "an unfamiliar direction and the need to test attractive promises",
}


def contact_reading(c, system, profile):
    body, target = c["transit_body"], c["target"]
    if system == "vedic":
        prefix = ("Transiting " + body + " shares the sign of the " + target if c["relation"] == "same sign" else
                  "Transiting " + body + " casts its " + c["relation"] + " on the " + target)
        table = _VEDIC_JUPITER if body == "Jupiter" else _VEDIC_SATURN
        meaning = table.get(c["houses"][0], "Review the working arrangement and its commitments.")
        return prefix + ". " + meaning
    prefix = "Transiting " + body + " forms " + ("an " if c["relation"] == "opposition" else "a ") + c["relation"] + " to natal " + target
    pair = _WESTERN.get((body, target))
    if pair:
        meaning = pair[0 if contact_tone(c, system) == "demanding" else 1]
    else:
        meaning = {
            "Uranus": "Changing conditions favour flexibility; test a new arrangement before committing to it.",
            "Neptune": "Ambiguous expectations need written clarification before a professional commitment.",
            "Pluto": "Control and decision rights deserve close attention when responsibilities change.",
        }.get(body, "Review how the proposed role changes your responsibilities and terms.")
    roles = ", ".join(_HOUSE[h] for h in c["houses"] if h in _HOUSE)
    condition = ""
    position = next((v for k, v in (profile.get("career_planet_positions") or {}).items() if k.casefold() == target.casefold()), {})
    if target == "Mercury" and position.get("retro"):
        condition = " Natal Mercury is retrograde; revisit the brief and written terms before agreeing."
    if target == "Mars" and position.get("sign") in {"Libra", "Taurus"}:
        condition = " Natal Mars is in its detriment sign; clarify how to act decisively without turning negotiation into a contest."
    if target == "Venus" and position.get("sign") in {"Scorpio", "Aries"}:
        condition = " Natal Venus is in its detriment sign; make the value exchange explicit rather than relying on goodwill."
    return prefix + ". " + meaning + (" For your chart, this connects " + roles + "." if roles else "") + condition


def period_reading(chain, profile):
    lines = []
    positions = profile.get("career_planet_positions") or {}
    for p in sorted(chain, key=lambda p: p["level"]):
        name = p["lord"]
        position = next((v for k, v in positions.items() if k.casefold() == name.casefold()), {})
        roles = ", ".join(_HOUSE[h] for h in p["houses"] if h in _HOUSE)
        label = {1: "main period", 2: "subperiod", 3: "shorter period"}[p["level"]]
        meaning = _PERIOD.get(name, "a review of professional direction")
        text = "The " + name + " " + label + " emphasises " + meaning + (", tied in your birth chart to " + roles if roles else "") + "."
        if position.get("retro") and name == "Mercury":
            text += " Natal Mercury is retrograde, so build in a second review of applications, scope and written terms."
        if name == "Venus" and position.get("sign") in {"Libra", "Taurus"}:
            text += " Natal Venus is in its own sign, which adds a stronger base for relationship-led negotiation."
        if name == "Jupiter" and position.get("sign") == "Capricorn":
            text += " Natal Jupiter is in its debilitation sign; keep expansion measured and check the resources behind it."
        lines.append(text)
    return " ".join(lines)


def directive(event_id, value, contacts, system):
    """Choose an action from actual supporting/pressuring topic contacts and periods."""
    state = value["activation"]
    if state in {"insufficient_data", "transit_only", "no_activation", "partial_activation"}:
        return {"key": state, "label": {
            "insufficient_data": "Timing unavailable", "transit_only": "Transit context",
            "no_activation": "Maintain course", "partial_activation": "Prepare and test"}[state],
            "text": {"insufficient_data": "Reliable event timing is unavailable for this interval.",
                     "transit_only": "Use these transit themes as background; the combined period assessment is unavailable.",
                     "no_activation": "Maintain your current course; this interval has no selected combined trigger for this topic.",
                     "partial_activation": "Prepare and test the opportunity. The topic has some timing support, with an incomplete combined trigger."}[state]}
    supportive = [c for c in contacts if contact_tone(c, system) == "supportive"]
    demanding = [c for c in contacts if contact_tone(c, system) == "demanding"]
    ketu = any(p["lord"] == "Ketu" and p["level"] == 3 for p in value["period_lords"])
    if event_id == "promotion":
        if ketu:
            key, label, text = "redefine_status", "Reassess the role", "Clarify whether the next role gives useful authority or only a title. The short Ketu period favours reassessing status; negotiate a better remit before pursuing the label."
        elif supportive and demanding:
            key, label, text = "promotion_negotiate", "Seek advancement; negotiate scope", "Put forward your promotion case, with clear limits on workload and accountability. Support for advancement is present alongside pressure, so ask for decision rights and resources as part of the step up."
        elif supportive:
            key, label, text = "promotion_pursue", "Pursue advancement", "Seek a promotion or a more visible role. Present a specific responsibility you are ready to own and ask for the title, authority and terms to match."
        else:
            key, label, text = "promotion_structure", "Secure authority before more duties", "Concentrate on formalising your authority. Negotiate the remit and support before accepting additional duties; this is a demanding advancement window."
    elif event_id == "job_change":
        if supportive and not demanding:
            key, label, text = "move_explore", "Explore a planned move", "Prioritise applications, interviews or a planned transfer. Use the supporting contacts to compare clear offers and choose a better working arrangement."
        elif supportive:
            key, label, text = "move_negotiate", "Explore change; check conditions", "Explore a change of role, while negotiating the conditions that make it workable. Check reporting lines, workload, notice terms and continuity of income before committing."
        else:
            key, label, text = "move_protect", "Resolve pressure before moving", "Treat change as a response to an unsustainable arrangement rather than an invitation to rush. Seek alternatives, but settle duties, transition costs and written terms before leaving."
    else:
        income_help = any(set(c["houses"]) & {2, 11} for c in supportive)
        income_pressure = any(set(c["houses"]) & {2, 11} for c in demanding)
        if income_help and not income_pressure:
            key, label, text = "pay_review", "Review or discuss pay terms", "Use this period to prepare or open a discussion about regular pay, fees or the value attached to your role. The contacts describe a review point; they do not determine the discussion's result."
        elif income_help:
            key, label, text = "pay_balance", "Review pay alongside commitments", "Review or discuss pay terms alongside the obligations attached to them. Compare dependable income with workload, shared commitments and costs before agreeing to a package; the timing does not determine whether terms change."
        else:
            key, label, text = "pay_protect", "Review income and control costs", "Use this period to check dependable income, payment terms and costs. Do not rely on an unconfirmed bonus, raise or resource commitment; the contacts do not establish whether income changes."
        if value["money_focus"] in {"commitments", "income_and_commitments"}:
            text += " Include shared obligations and transition costs in the comparison."
    return {"key": key, "label": label, "text": text}
