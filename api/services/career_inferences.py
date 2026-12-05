"""Turn calculated career factors into traceable, deterministic inferences.

This is an interpretation layer, not a second calculator or a scoring system.
It preserves formation statuses, chart traditions and unavailable inputs.
"""

from __future__ import annotations

import hashlib
import json
from math import isfinite
from typing import Any, Dict, Iterable, List

from .career_signatures import _name


CAREER_INFERENCE_VERSION = "career-inferences-2.5.2"
_ROLES = {
    "Sun": ("ownership, authority and visible contribution", "take responsibility for decisions and make your contribution visible", "Confusing recognition with decision-making authority can create friction."),
    "Moon": ("public connection, responsiveness and team needs", "notice stakeholder needs and build reliable working relationships", "Responding to every changing request can weaken consistency."),
    "Mars": ("initiative, execution and competitive effort", "turn a defined objective into a concrete delivery milestone", "Speed needs agreed priorities and room for other people's input."),
    "Mercury": ("analysis, communication and coordination", "explain complex work clearly and connect information with decisions", "Analysis loses value when conclusions or ownership remain unclear."),
    "Jupiter": ("judgment, learning and mentoring", "develop expertise and use it to guide a wider decision", "A broad vision still needs evidence and realistic limits."),
    "Venus": ("collaboration, design and negotiation", "improve the quality of an offer, relationship or shared result", "Maintaining agreement should not replace clear standards and boundaries."),
    "Saturn": ("structure, accountability and sustained delivery", "build a repeatable process and demonstrate reliable follow-through", "Taking on responsibility without sufficient authority can become burdensome."),
    "Rahu": ("unconventional ambition and unfamiliar environments", "test an unfamiliar market, technology or way of reaching an audience", "Novelty and visibility need independent checks on quality and credibility."),
    "Ketu": ("specialization, investigation and independence from recognition", "deepen a specialist contribution and explain why it matters", "Expertise can become isolated if its practical value is left unexplained."),
    "Uranus": ("innovation, independence and systems change", "test a useful improvement before replacing an established process", "Independence works better with a clear handover and shared expectations."),
    "Neptune": ("imagination, image and work with ambiguity", "turn a creative idea into a brief that other people can evaluate", "An inspiring image needs explicit scope, evidence and delivery criteria."),
    "Pluto": ("research, influence and major change", "clarify the underlying problem and who can authorize change", "Influence is more sustainable when decision rights and boundaries are explicit."),
    "Chiron": ("learning through difficult experience and mentoring", "turn a relevant lesson into a bounded mentoring or training contribution", "This symbol does not establish trauma, illness, a healing profession or a personal history."),
}
_HOUSE_AREAS = {
    1: "personal initiative and professional identity", 2: "resources, compensation and professional communication",
    3: "communication, practical learning and self-directed projects", 4: "foundations, institutional support and the work base",
    5: "creative output, strategy and teaching", 6: "daily work, service and operational delivery",
    7: "clients, contracts and partnerships", 8: "research, shared resources and complex change",
    9: "advanced learning, mentors and a wider professional perspective", 10: "career direction, authority and reputation",
    11: "professional networks, collective goals and the return from work", 12: "international or behind-the-scenes work and resource commitments",
}
_SIGN_STYLE = {
    "Aries": "direct initiative", "Taurus": "steady, tangible progress", "Gemini": "information exchange and adaptability",
    "Cancer": "stewardship and responsiveness", "Leo": "visible ownership and creative expression",
    "Virgo": "precision and useful improvement", "Libra": "negotiation and balanced agreements",
    "Scorpio": "depth, discretion and investigation", "Sagittarius": "learning and a wider perspective",
    "Capricorn": "structure and long-range accountability", "Aquarius": "systems, networks and independent thinking",
    "Pisces": "imagination and sensitivity to context",
}
_PAIR_READINGS = {
    frozenset(("Sun", "Mercury")): ("Authority and communication work together: the career contribution is to turn analysis into decisions that others can understand and act on.", "Check whether you are explaining a decision, recommending it, or actually authorized to make it."),
    frozenset(("Sun", "Saturn")): ("Visible responsibility is tied to standards and sustained execution. Credibility is built by making commitments that the working structure can support.", "Separate the wish for recognition from the obligations and authority attached to the role."),
    frozenset(("Moon", "Saturn")): ("Responsiveness to people needs a dependable structure. This combination brings team or public needs into contact with boundaries, continuity and accountability.", "Do not let every immediate request displace the routines that make delivery reliable."),
    frozenset(("Mercury", "Saturn")): ("Analytical work gains a practical outlet through documentation, quality control and repeatable decisions. Precision matters most when another person must use the result.", "Avoid allowing caution or repeated checking to postpone a decision after the evidence is sufficient."),
    frozenset(("Mercury", "Mars")): ("Thinking and execution are linked. The useful expression is to translate a clear diagnosis into prompt action while keeping the reasoning visible to colleagues.", "Check assumptions before speed or a forceful explanation closes down useful feedback."),
    frozenset(("Mercury", "Jupiter")): ("Detailed analysis and wider judgment need to inform each other. This supports a career emphasis on explaining why the evidence matters, rather than producing information alone.", "Test whether the broader conclusion follows from the detail, especially when advising others."),
    frozenset(("Jupiter", "Saturn")): ("Expansion and consolidation need a shared plan. Learning, strategy or mentoring has the clearest practical value when it is connected with capacity, standards and delivery.", "Avoid treating ambition and restraint as mutually exclusive choices; set stages that make both useful."),
    frozenset(("Venus", "Mars")): ("Taste, relationships or design are connected with execution. The career emphasis is on making a collaborative or creative idea workable under real constraints.", "Negotiate priorities before urgency undermines quality or cooperation."),
    frozenset(("Venus", "Mercury")): ("Communication and relationship-building can reinforce the same contribution. Explaining value, shaping an offer and negotiating a shared understanding belong together here.", "Persuasion needs accurate claims and clear agreement about what will be delivered."),
    frozenset(("Rahu", "Mercury")): ("Communication or analytical work is linked with unfamiliar platforms, markets or methods. A useful expression is informed experimentation with a clear way to test the result.", "Reach and novelty do not establish credibility; verify information before amplifying it."),
    frozenset(("Ketu", "Jupiter")): ("Specialist investigation and wider learning are linked. The career emphasis is to turn depth of understanding into guidance that another person can use.", "Do not let independence from recognition become withdrawal from useful feedback or professional relationships."),
}
_YOGA_MEANINGS = {
    "neecha_bhanga": ("A configured cancellation condition qualifies the reading of a debilitated planet. Its original sign condition and other relationships remain relevant; the career inference is to examine the compensating support rather than treat the strain as either permanent or completely erased.", "Use the participating ruler or placement as a practical support for the planet's function; do not assume that cancellation alone creates a Raja yoga."),
    "parivartana": ("The configured sign exchange links the participating planetary functions and their house domains. Work in one area feeds into the other, so the career theme is interdependence rather than two isolated strengths.", "Clarify the handover between the two responsibilities and strengthen the weaker part of that dependency."),
    "tenth_lord_own_sign": ("Career direction is anchored in the career ruler's own sign. Read this as an emphasis on exercising the ruler's function consistently, rather than waiting for a title to supply direction.", "Choose responsibilities in which your contribution and decision rights are explicit."),
    "eleventh_lord_in_tenth": ("Professional networks and the return from work are connected with visible career activity. Contribution needs to be legible to the people who allocate projects, recognition or access.", "Make relevant results visible to informed colleagues without assuming that visibility guarantees a reward."),
    "dharma_karmadhipati": ("Learning, mentors and professional responsibility are connected. The useful career expression is to apply a guiding principle or area of knowledge to consequential work.", "Look for work that requires judgment as well as execution."),
    "raja_kendra_trikona": ("A configured link between a central house ruler and a trinal ruler connects practical responsibility with direction or initiative.", "Assess the actual role scope; this formation does not establish rank or executive authority."),
    "dhana_2_11": ("Resources and gains are connected in the selected formation. The career inference concerns how professional value is communicated and sustained, rather than an amount of wealth.", "Connect evidence of useful work with a concrete compensation or resource discussion."),
    "tenth_eleventh_lord": ("Career responsibility and professional gains are linked by the configured rule. Recognition or access is best discussed alongside the contribution that makes it credible.", "Identify who can evaluate the result and what evidence they need."),
    "lagna_tenth_lord": ("Personal initiative and the career domain are connected. The emphasis is on taking ownership of a direction and aligning the public role with the way you work.", "Choose a responsibility whose outcome you can explain and evaluate."),
    "gajakesari": ("Responsiveness and judgment are connected under the selected formation. The useful expression is to combine an understanding of people with informed guidance.", "Check the actual decision and audience before moving into an advisory position."),
    "amala": ("The selected formation brings a benefic testimony into the career domain. Its career theme concerns constructive contribution and how that contribution is seen.", "Make standards, conduct and the quality of the work visible in practice."),
    "pancha_mahapurusha": ("A qualifying classical planet is placed in its configured sign and angular relationship. Its own function becomes a prominent theme to examine in the working role.", "Read the qualifying planet's role and condition; this formation does not establish exceptional ability."),
}


def _unique(values: Iterable[Any]) -> List[str]:
    return list(dict.fromkeys(str(value) for value in values if value not in (None, "")))


def _canonical_name(value: Any) -> str:
    key = _name(value)
    return next((name for name in _ROLES if _name(name) == key), str(value or ""))


def planet_career_guidance(value: Any) -> Dict[str, str]:
    """The same editorial planet functions used by natal and monthly prose."""
    name = _canonical_name(value)
    if name not in _ROLES:
        return {}
    role, action, caution = _ROLES[name]
    return {"role": role, "action": "Use this period to " + action + ".", "watchpoint": caution}


def _snapshot(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    assessment = report.get("career_signature_assessment") or {}
    snapshot = {
        "chart": forecast.get("career_chart") or {},
        "profile": forecast.get("career_profile") or {},
        "planet_context": assessment.get("career_planet_context") or [],
        "divisional_context": report.get("divisional_career_context") or {},
        "yogas": report.get("career_yoga_assessment") or {},
        "archetypes": {key: assessment.get(key) for key in (
            "profession_assessments", "achievement_assessments", "career_growth_assessments",
        )},
        "time_known": (report.get("birth_details") or {}).get("time_known", True),
    }
    def without_generated_copy(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: without_generated_copy(item) for key, item in value.items() if not key.startswith("llm_")}
        if isinstance(value, list):
            return [without_generated_copy(item) for item in value]
        return value
    return without_generated_copy(snapshot)


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def build_career_inferences(forecast: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    """Infer career implications from the already-calculated chart and rules."""
    chart = forecast.get("career_chart") or {}
    profile = forecast.get("career_profile") or {}
    assessment = report.get("career_signature_assessment") or {}
    system = str((report.get("calculation") or {}).get("system") or (forecast.get("header") or {}).get("system") or "").casefold()
    time_known = bool((report.get("birth_details") or {}).get("time_known", True))
    house_data = bool(profile.get("house_data_available"))
    raw_bodies = {
        _canonical_name(body.get("name")): body for body in chart.get("bodies") or []
        if isinstance(body, dict) and body.get("name") and body.get("calculation_status") != "unavailable"
        and isinstance(body.get("lon"), (int, float)) and isfinite(body["lon"])
    }
    contexts = {_canonical_name(item.get("planet")): item for item in assessment.get("career_planet_context") or []
                if item.get("position_status") == "calculated" and item.get("planet")}
    method = "Jyotisha / Vedic sidereal" if system == "vedic" else "Western tropical"
    records: List[Dict[str, Any]] = []
    groups: Dict[str, List[Dict[str, Any]]] = {key: [] for key in (
        "planets", "combinations", "nodes", "supplementary", "conditions", "nakshatras", "divisional", "yogas", "topics", "pathways", "synthesis",
    )}

    def add(group: str, identity: str, title: str, interpretation: str, implication: str,
            caution: str, refs: Iterable[Any], *, basis: str = "", subjects: Iterable[str] = (),
            status: str = "available", tradition: str = method, rule_ids: Iterable[Any] = ()) -> Dict[str, Any]:
        record = {
            "id": identity, "title": title, "status": status, "interpretation": interpretation,
            "career_implication": implication, "watchpoint": caution, "basis": basis,
            "subjects": list(subjects), "calculation_references": _unique(refs),
            "rule_ids": _unique(rule_ids), "tradition": tradition,
            "used_for_alignment_score": False,
        }
        groups[group].append(record)
        records.append(record)
        return record

    def position(name: str) -> Dict[str, Any]:
        source = (contexts.get(name) or {}).get("calculated_position") or {}
        raw = raw_bodies.get(name) or {}
        return {"sign": source.get("sign") or raw.get("sign"),
                "house": (source.get("house") if source else raw.get("house")) if house_data else None,
                "retrograde": source.get("retrograde", raw.get("retro")), "nakshatra": source.get("nakshatra")}

    def basis_for(name: str) -> str:
        pos = position(name)
        return name + (" in " + str(pos["sign"]) if pos.get("sign") else "") + (
            ", house " + str(pos["house"]) if pos.get("house") else ""
        )

    def refs_for(name: str) -> List[str]:
        return _unique([f"planet:{_name(name)}", *(contexts.get(name, {}).get("calculation_references") or [])])

    def area_for(name: str) -> str:
        return _HOUSE_AREAS.get(position(name).get("house"), "the career theme of this planet")

    planet_names = list(contexts)
    # Nodes and Chiron are supplemental symbolic context in Western reports;
    # they do not silently become traditional profession-signature rules.
    for name in planet_names:
        if name not in _ROLES or (name == "Moon" and not time_known):
            continue
        role, action, caution = _ROLES[name]
        pos = position(name)
        style = _SIGN_STYLE.get(pos.get("sign"))
        interpretation = (f"{name} brings {role} into {area_for(name)}." if house_data else f"{name} emphasizes {role}.")
        if style:
            interpretation += f" Its sign emphasizes {style}."
        governed = [item.get("house") for item in contexts[name].get("house_rulerships") or [] if item.get("house")]
        if governed:
            areas = _unique(_HOUSE_AREAS[number] for number in governed if number in _HOUSE_AREAS)
            distinct = [area for area in areas if area != area_for(name)]
            if distinct:
                interpretation += " Its house rulership also links this contribution with " + " and ".join(distinct[:2]) + "."
        avastha_refs = []
        # Keep Vedic dignity and Baladi conditions together in Section 05B;
        # Section 04 describes the planet's work theme without repeating a
        # condition that is explained alongside its calculated evidence.
        if system != "vedic":
            dignity = contexts[name].get("dignity_assessment") or {}
            sign_status = dignity.get("sign_status") or dignity.get("value")
            if sign_status in {"own_sign", "moolatrikona", "exaltation_sign", "domicile", "exaltation"}:
                interpretation += " Its sign condition supports the expression of this function."
            elif sign_status in {"debilitation_sign", "enemy_sign", "detriment", "fall"}:
                interpretation += " Its sign condition calls for more deliberate handling of this function."
        group = "nodes" if name in {"Rahu", "Ketu"} else "planets"
        add(group, "planet:" + _name(name), name + " - " + role.split(",")[0], interpretation,
            "A useful professional emphasis is to " + action + ".", caution, refs_for(name) + avastha_refs,
            basis=basis_for(name) + ("; Baladi " + baladi["state"] if avastha_refs else ""), subjects=[name])

    # Use the actual relationship records, not every possible planet pairing.
    seen_pairs = set()
    candidates = []
    for name, context in contexts.items():
        for connection in context.get("connections") or []:
            other = _canonical_name(connection.get("planet"))
            kind = connection.get("type")
            if other not in contexts or name == other or (not time_known and "Moon" in {name, other}):
                continue
            if kind not in {"same_sign_conjunction", "parashari_graha_drishti", "calculated_major_aspect"}:
                continue
            fraction = connection.get("strength_fraction", 1.0)
            if kind == "parashari_graha_drishti" and fraction < 1.0:
                continue
            rank = (0 if kind == "same_sign_conjunction" else 1,
                    0 if 10 in {position(name).get("house"), position(other).get("house")} else 1,
                    connection.get("orb_degrees", connection.get("separation_degrees", 360.0)) or 0)
            candidates.append((rank, name, other, connection))
    for _, name, other, connection in sorted(candidates, key=lambda item: item[0]):
        pair = frozenset((name, other))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        kind = connection["type"]
        relation = connection.get("aspect") if kind == "calculated_major_aspect" else (
            "same-sign association" if kind == "same_sign_conjunction" else "full sign-counted aspect"
        )
        reading, caution = _PAIR_READINGS.get(pair, (
            f"{name}'s {_ROLES[name][0]} is connected with {other}'s {_ROLES[other][0]}. "
            + (("Read this as a combined emphasis within " + area_for(name) + "." if area_for(name) == area_for(other) else
                f"The career task is to make these functions work together across {area_for(name)} and {area_for(other)}.") if house_data else
               "With houses unavailable, this is a relationship between functions rather than a specific workplace domain."),
            "Check which responsibility belongs to each function instead of treating one planetary theme as the whole career.",
        ))
        aspect = str(connection.get("aspect") or "").casefold()
        if aspect in {"square", "opposition"}:
            reading += " The calculated relationship is traditionally read as a tension to negotiate, rather than automatic cooperation."
        elif aspect in {"trine", "sextile"}:
            reading += " The calculated relationship is traditionally cooperative; it still needs a useful task or opportunity to express it."
        elif kind == "same_sign_conjunction":
            separation = connection.get("separation_degrees")
            reading += (
                " This is a same-sign association; the measured degree gap is listed in the basis. "
                "No separate degree-conjunction cutoff is applied."
            )
            if isinstance(separation, (float, int)):
                relation += f" ({separation:.2f} degrees apart)"
        refs = refs_for(name) + refs_for(other) + [connection.get("calculation_reference")]
        add("combinations", "pair:" + ":".join(sorted(_name(value) for value in pair)),
            name + " and " + other + " - working together", reading,
            "Bring both functions into the same work decision: " + _ROLES[name][1] + ", and " + _ROLES[other][1] + ".",
            caution, refs, basis=basis_for(name) + "; " + basis_for(other) + "; " + str(relation), subjects=[name, other])
        if system != "western" and len(groups["combinations"]) >= 8:
            break

    # Derive the south node from the very same measured north-node point.
    north = raw_bodies.get("Rahu")
    if north and "Ketu" not in raw_bodies:
        from .constants import sign_name_from_lon
        from .houses import house_of
        longitude = (north["lon"] + 180.0) % 360.0
        cusps = [item["cusp_lon"] for item in chart.get("houses") or []]
        raw_bodies["Ketu"] = {"name": "Ketu", "lon": longitude, "sign": sign_name_from_lon(longitude),
                              "house": house_of(longitude, cusps) if house_data and len(cusps) == 12 else None}
    if north and raw_bodies.get("Ketu"):
        tradition = method if system == "vedic" else "Supplementary modern node symbolism"
        if system != "vedic":
            for name, label in (("Rahu", "North node"), ("Ketu", "South node")):
                role, action, caution = _ROLES[name]
                add("nodes", "node:" + _name(name), label + " - professional emphasis",
                    f"In supplementary modern symbolism, the {label.lower()} is read through {role}. "
                    f"The calculated placement directs that reflection toward {area_for(name)}.",
                    "Use this as a prompt to " + action + ".", caution, [f"planet:{_name('TrueNode')}"],
                    basis=basis_for(name), subjects=[name], tradition=tradition)
        add("nodes", "nodes:axis", "North and south nodes - ambition and depth",
            (f"The node axis connects {area_for('Rahu')} with {area_for('Ketu')}. " if house_data else
             "Without reliable houses, the node axis cannot identify which professional domain is involved. ")
            +
            "Read the two ends together: unfamiliar opportunities need the depth and discernment of specialist work, while expertise needs a route into meaningful participation.",
            "Choose one experiment that broadens your reach and one established competence that will keep it grounded.",
            "The axis does not establish a foreign job, sudden rise, past-life occupation or inevitable professional loss.",
            refs_for("Rahu") + (refs_for("Ketu") if "Ketu" in contexts else []),
            basis=basis_for("Rahu") + "; " + basis_for("Ketu"), subjects=["Rahu", "Ketu"], tradition=tradition)

    # Chiron and nonclassical planets stay explicitly separate from Jyotisha.
    for name in ("Chiron", "Uranus", "Neptune", "Pluto"):
        if name not in raw_bodies:
            if name == "Chiron":
                add("supplementary", "supplementary:chiron", "Chiron - interpretation unavailable",
                    "A reliable Chiron position is unavailable in this calculation, so no sign, house, aspect or career inference is assigned to it.",
                    "The rest of the career interpretation uses the bodies that were calculated successfully.",
                    "A missing ephemeris value must not be read as a zero-degree placement.", [], status="unavailable",
                    tradition="Supplementary modern symbolism")
            continue
        if name in contexts:
            continue
        role, action, caution = _ROLES[name]
        reading = f"In a separate modern symbolic reading, {name} concerns {role}. "
        reading += (f"Its calculated placement connects that perspective with {area_for(name)}." if house_data else
                    "Without reliable houses, this remains a general planetary perspective.")
        aspect_candidates = []
        for aspect in chart.get("aspects") or []:
            first, second = _canonical_name(aspect.get("p1")), _canonical_name(aspect.get("p2"))
            if name not in {first, second}:
                continue
            other = second if first == name else first
            orb = aspect.get("orb")
            if (other in _ROLES and other in raw_bodies and (time_known or other != "Moon")
                    and str(aspect.get("type")) in {"conjunction", "trine", "sextile", "square", "opposition"}
                    and isinstance(orb, (float, int)) and isfinite(orb) and orb >= 0):
                aspect_candidates.append((orb, other, aspect))
        refs = [f"planet:{_name(name)}"]
        subjects = [name]
        if aspect_candidates:
            _, other, aspect = min(aspect_candidates, key=lambda value: value[0])
            reading += f" The calculated {name} {aspect['type']} {other} relationship connects this perspective with {_ROLES[other][0]}."
            if aspect["type"] in {"square", "opposition"}:
                reading += " The practical task is to negotiate the competing demands of those functions."
            else:
                reading += " Look for a practical role in which those functions can be used together."
            refs.extend([f"planet:{_name(other)}", f"aspect:{_name(aspect['p1'])}:{_name(aspect['p2'])}:{aspect['type']}:{aspect['orb']:.2f}"])
            subjects.append(other)
        add("supplementary", "supplementary:" + _name(name), name + " - supplementary perspective",
            reading, "A useful question is how to " + action + ".", caution, refs,
            basis=basis_for(name), subjects=subjects, tradition="Supplementary modern symbolism")

    for name, context in contexts.items():
        if name in {"Rahu", "Ketu"} or (name == "Moon" and not time_known):
            continue
        pos = position(name)
        if pos.get("retrograde") is True:
            add("conditions", "retrograde:" + _name(name), name + " retrograde - revisiting the function",
                f"The calculated retrograde motion adds a reflective or revisiting emphasis to {_ROLES[name][0]}. "
                f"In {area_for(name)}, a useful interpretation is to revise how this function is exercised rather than assume a permanently blocked result.",
                "Build an explicit review step into work that requires you to " + _ROLES[name][1] + ".",
                "Natal retrograde motion does not date a setback, prove delay, or reverse a supportive sign condition.", refs_for(name),
                basis=basis_for(name), subjects=[name], tradition=method + "; editorial motion-based reflection")
        combustion = (context.get("advanced_assessments") or {}).get("combustion") or {}
        if combustion.get("classification") == "combust":
            add("conditions", "combustion:" + _name(name), name + " near the Sun - independence of expression",
                f"The configured combustion rule places {name} within its solar threshold. "
                f"Traditionally this qualifies how independently {_ROLES[name][0]} is expressed alongside authority or visibility themes.",
                "Clarify where your own judgment is needed and where an authority figure sets the direction.",
                "Combustion is one condition and does not by itself establish professional failure or incapacity.", refs_for(name) + refs_for("Sun"), basis=basis_for(name), subjects=[name, "Sun"])
        dispositor = context.get("dispositor_condition") or {}
        ruler = _canonical_name(dispositor.get("planet"))
        if dispositor.get("status") == "calculated" and ruler in contexts and ruler != name:
            add("conditions", "dispositor:" + _name(name), name + " through " + ruler + " - how the theme is delivered",
                f"The sign of {name} is ruled by {ruler}. This connects {_ROLES[name][0]} with {_ROLES[ruler][0]}. "
                f"The dispositor's calculated placement brings {area_for(ruler)} into the way the original theme is carried out.",
                "Support the original contribution by making room to " + _ROLES[ruler][1] + ".",
                _ROLES[ruler][2],
                refs_for(name) + refs_for(ruler), basis=basis_for(name) + "; " + basis_for(ruler), subjects=[name, ruler])

    if system == "vedic" and time_known and house_data:
        career_lord = _canonical_name((profile.get("tenth_house") or {}).get("ruler", {}).get("name"))
        ordered = _unique(["Moon", career_lord, "Sun", "Mercury", "Saturn", "Rahu", "Ketu"])
        for name in ordered:
            context = contexts.get(name) or {}
            nakshatra = (context.get("calculated_position") or {}).get("nakshatra") or {}
            ruler = _canonical_name(nakshatra.get("ruler"))
            if not nakshatra.get("name") or ruler not in contexts or name not in _ROLES:
                continue
            add("nakshatras", "nakshatra:" + _name(name), name + " in " + nakshatra["name"] + " - the lord's contribution",
                f"{ruler}, the nakshatra lord, connects {_ROLES[name][0]} with {_ROLES[ruler][0]}. "
                f"The lord's natal placement channels this link through {area_for(ruler)}.",
                "Connect the planet's contribution with a practical step to " + _ROLES[ruler][1] + ".",
                "The nakshatra name and pada do not independently identify a profession, rank or event date.",
                refs_for(name) + refs_for(ruler) + [nakshatra.get("calculation_reference")],
                basis=basis_for(name) + f"; {nakshatra['name']}, pada {nakshatra.get('pada')}; lord {ruler}", subjects=[name, ruler])

    for factor in (report.get("divisional_career_context") or {}).get("factors") or []:
        status = str(factor.get("status") or "unavailable")
        if status in {"unavailable", "division_boundary_sensitive"} or factor.get("division_boundary_sensitive"):
            continue
        group = factor.get("group")
        planet = _canonical_name(factor.get("planet"))
        is_d9 = str(factor.get("rule_id") or "").startswith("varga.d9.")
        # Say "natal career ruler" inside a D9/D10 statement: a second D1
        # marker would make a cross-chart sentence ambiguous to fact readers.
        reading = str(factor.get("interpretation") or "").replace("D1 ", "natal ")
        if not reading:
            continue
        if is_d9:
            inference = "Read this as a qualification of the career ruler's capacity for consistent expression. It does not create a second occupation verdict."
        elif group == "support":
            inference = "This adds a second-chart emphasis on career responsibility or professional visibility. Develop it through the same function identified in the natal chart."
        elif group == "tension":
            inference = "This adds a point of strain to the way the natal career theme is expressed. Clarify the role's demands rather than treating the cross-check as a disqualification."
        else:
            inference = "This check does not add a supporting factor under its configured rule. It does not negate the natal career reading."
        add("divisional", str(factor.get("rule_id")), str(factor.get("title")), reading + " " + inference,
            "Compare the actual responsibility with the natal career ruler's function" + (
                ": " + _ROLES[planet][1] if planet in _ROLES else ""
            ) + ".", "D9 and D10 qualify the natal reading; they do not override it or determine salary.",
            [item.get("id") or item.get("calculation_reference") for item in factor.get("evidence") or []],
            subjects=[planet] if planet else [], rule_ids=[factor.get("rule_id")])

    for yoga in (report.get("career_yoga_assessment") or {}).get("records") or []:
        status = yoga.get("status")
        if status not in {"formed", "partial"}:
            continue
        meaning, action = _YOGA_MEANINGS.get(yoga.get("rule_id"), (
            str(yoga.get("traditional_significance") or yoga.get("summary")),
            "Read the participating planet functions together with the natal career ruler.",
        ))
        if status == "partial":
            meaning = (
                "Only part of the selected formation is present or verifiable. "
                "The contributing planets can still be read individually and through their calculated relationships, "
                "but the complete formation's theme cannot be attributed to this chart."
            )
            action = "Use the contributing planet readings and resolve the unmet conditions before calling this a fully formed combination."
        add("yogas", "yoga:" + str(yoga.get("rule_id")), str(yoga.get("title")), meaning, action,
            ("Unmet conditions: " + "; ".join(yoga.get("unmet_conditions") or [])) if status == "partial" else
            "A formed yoga does not guarantee status, wealth or a particular professional outcome.",
            yoga.get("calculation_references") or [item.get("id") for item in yoga.get("evidence") or []],
            basis=str(yoga.get("status_label")), status="partial" if status == "partial" else "available", rule_ids=[yoga.get("rule_id")])

    topic_definitions = [
        ("direction", "Career direction and authority", [1, 9, 10], "Choose work with a clear contribution and decision scope.", "A visible role is not the same as having authority to make its decisions."),
        ("employment", "Work environment and daily delivery", [3, 6, 10], "Compare the role's actual daily tasks with the functions emphasized here.", "A preferred work style still needs the systems and support required by the role."),
        ("earnings", "Earnings and professional value", [2, 10, 11], "Explain the value of completed work before discussing compensation or resource needs.", "These links concern livelihood themes and cannot estimate salary or wealth."),
        ("relationships", "Clients, colleagues and professional networks", [7, 10, 11], "Agree expectations, handovers and decision rights with the people who depend on the work.", "Access to people is useful only when the contribution and agreement are clear."),
        ("change", "Career change and wider opportunities", [3, 8, 9, 12], "Test an opportunity against the skills, access and conditions it actually requires.", "A change-related house connection does not establish a job change, visa or relocation."),
    ]
    for identity, title, numbers, action, caution in topic_definitions:
        selected = []
        for name, context in contexts.items():
            if name not in _ROLES or (not time_known and name == "Moon"):
                continue
            ruled = {item.get("house") for item in context.get("house_rulerships") or []}
            if house_data and (position(name).get("house") in numbers or ruled.intersection(numbers)):
                selected.append(name)
        if not selected:
            continue
        selected.sort(key=lambda name: (0 if position(name).get("house") == 10 else 1, planet_names.index(name)))
        names = selected[:3]
        reading = "The calculated house links bring " + "; ".join(f"{name}'s {_ROLES[name][0]}" for name in names) + " into the same career question. "
        reading += "The practical inference is to " + "; then ".join(_ROLES[name][1] for name in names[:2]) + "."
        add("topics", "topic:" + identity, title, reading, action, caution,
            [ref for name in names for ref in refs_for(name)], subjects=names,
            basis="Read together: " + "; ".join(basis_for(name) for name in names))

    seen_vedic_pathway_archetypes = set()
    for scope in ("profession_assessments", "achievement_assessments", "career_growth_assessments"):
        for item in assessment.get(scope) or []:
            archetype_id = str(item.get("archetype_id") or "")
            if system == "vedic" and archetype_id in seen_vedic_pathway_archetypes:
                # The same advancement assessment is exposed in both the
                # achievement and growth collections. Render one chart card.
                continue
            supports = [indicator for indicator in item.get("evaluated_indicators") or []
                        if indicator.get("status") in {"matched", "partial"} and indicator.get("polarity") != "tension"]
            tensions = [indicator for indicator in item.get("evaluated_indicators") or []
                        if indicator.get("status") in {"matched", "partial"} and indicator.get("polarity") == "tension"]
            evidence = [record for indicator in supports + tensions for record in indicator.get("evidence") or indicator.get("observed_evidence") or []]
            refs = [record.get("id") or record.get("calculation_reference") for record in evidence]
            if not refs:
                continue
            category = item.get("alignment_category")
            reading = {
                "strong_symbolic_alignment": "Several independent calculated factors support this traditional career theme.",
                "moderate_symbolic_alignment": "Some calculated factors support this traditional career theme.",
                "mixed_indications": "Support and tension both appear in the calculated factors for this theme.",
                "limited_conventional_support": "The configured rules give limited support for this theme; the path remains open to practical assessment.",
            }.get(category, "The available factors do not establish a clear traditional alignment for this theme.")
            if supports:
                reading += " The strongest usable theme is " + str(supports[0].get("traditional_rationale") or supports[0].get("title"))
            if tensions:
                reading += " Weigh this alongside " + str(tensions[0].get("traditional_rationale") or tensions[0].get("title"))
            add("pathways", "pathway:" + scope + ":" + archetype_id, str(item.get("title")), reading,
                "Compare the responsibilities of a real opportunity with the functions described here and your demonstrated experience.",
                "The calculated alignment category is unchanged; this interpretation does not measure ability or probability of success.",
                refs, rule_ids=[indicator.get("rule_id") for indicator in supports + tensions])
            if system == "vedic":
                seen_vedic_pathway_archetypes.add(archetype_id)

    career_lord = _canonical_name(((profile.get("tenth_house") or {}).get("ruler") or {}).get("name"))
    if career_lord in contexts and house_data:
        reinforcement = [factor for factor in (report.get("divisional_career_context") or {}).get("factors") or []
                         if factor.get("group") == "support" and factor.get("status") != "unavailable"
                         and not factor.get("division_boundary_sensitive")]
        qualifier = [card for card in groups["conditions"] if career_lord in card["subjects"]]
        reading = f"The natal career ruler is {career_lord}, so {_ROLES[career_lord][0]} is the organizing function of the reading. "
        reading += f"Its actual placement directs that function toward {area_for(career_lord)}. "
        if reinforcement:
            reading += "An available divisional cross-check adds supporting context to this natal emphasis; it does not create a separate profession verdict. "
        if qualifier:
            reading += "The motion or dispositor qualifications described earlier remain part of the same reading, so the supportive factors should not be read in isolation."
        refs = refs_for(career_lord) + [value.get("id") for factor in reinforcement for value in factor.get("evidence") or []]
        add("synthesis", "synthesis:career_ruler", "What the factors add up to", reading,
            "Prioritize work in which you can " + _ROLES[career_lord][1] + ", then assess the actual scope, support and standards of the opportunity.",
            "The synthesis integrates the chart; it does not convert symbolism into a success score.", refs, subjects=[career_lord])
    elif groups["planets"]:
        available = [card for card in groups["planets"] if card["status"] == "available"][:2]
        add("synthesis", "synthesis:available_planets", "What can be concluded from the available factors",
            "The available planet readings describe " + "; ".join(_ROLES[card["subjects"][0]][0] for card in available) + ". "
            "Without a reliable career-house ruler, they cannot be organized into a house-based vocational conclusion.",
            "Compare these functions with responsibilities you have actually performed and the conditions in which you work well.",
            "No missing house or angle is substituted with a guessed placement.",
            [ref for card in available for ref in card["calculation_references"]])

    result = {
        "version": CAREER_INFERENCE_VERSION, "system": system, "groups": groups,
        "record_count": len(records), "source_fact_hash": _fingerprint(_snapshot(forecast, report)),
        "limitations": _unique([
            "Inferences are traditional symbolic interpretations of calculated factors; they do not establish career outcomes.",
            "Classical Jyotisha and supplementary modern symbolism are labeled separately.",
            "Unknown birth time: house, angle and nakshatra-dependent inferences are withheld." if not time_known else None,
            "Uncalculated conditions and partial strength components are not converted into a total planetary-strength judgment.",
            "Dispositor links and repeated cross-checks are not counted as independent measures of career success.",
        ]),
    }
    if system == "vedic":
        from .career_vedic_english import rewrite_vedic_inferences
        rewrite_vedic_inferences(result, forecast, report)
    validate_career_inferences(result, forecast, report)
    return result


def validate_career_inferences(result: Dict[str, Any], forecast: Dict[str, Any], report: Dict[str, Any]) -> None:
    """Reject stale calculations, duplicate records and unsupported certainty."""
    from .career_monthly_remedies import validate_monthly_remedies
    if report.get("event_forecast"):
        from .career_event_forecast import validate_career_event_forecast
        validate_career_event_forecast(
            report["event_forecast"], {"system": (forecast.get("header") or {}).get("system")},
            forecast.get("career_profile") or {}, forecast.get("career_chart") or {},
            forecast.get("dasha_timing") or [], report["event_forecast"]["include_dasha"],
            (report.get("career_normalization") or {}).get("planning_horizon") or "24_months",
        )
    validate_monthly_remedies(report.get("monthly_forecast") or {})
    if report.get("reader_content"):
        from .career_reader_content import validate_career_reader_content
        validate_career_reader_content(report["reader_content"], forecast, report)
    if (report.get("monthly_forecast") or {}).get("system") == "vedic":
        from .career_vedic_english import validate_vedic_months
        validate_vedic_months(report["monthly_forecast"], forecast.get("career_profile") or {}, forecast.get("career_chart") or {})
    if result.get("source_fact_hash") != _fingerprint(_snapshot(forecast, report)):
        raise ValueError("Career inferences are stale relative to their calculated source facts.")
    seen = set()
    allowed_refs = set()
    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"calculation_references", "calculation_reference", "id", "fact_ids_used", "evidence_ids"}:
                    allowed_refs.update(str(ref) for ref in (item if isinstance(item, list) else [item]) if isinstance(ref, str))
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    collect(_snapshot(forecast, report))
    for body in (forecast.get("career_chart") or {}).get("bodies") or []:
        if body.get("calculation_status") != "unavailable":
            allowed_refs.add(f"planet:{_name(body.get('name'))}")
    for aspect in (forecast.get("career_chart") or {}).get("aspects") or []:
        if isinstance(aspect.get("orb"), (float, int)) and isfinite(aspect["orb"]) and aspect["orb"] >= 0:
            allowed_refs.add(f"aspect:{_name(aspect.get('p1'))}:{_name(aspect.get('p2'))}:{aspect.get('type')}:{aspect['orb']:.2f}")
    from .career_report_integrity import _FORBIDDEN_ASSERTIONS, _FATALISTIC_ASSERTION
    for group in (result.get("groups") or {}).values():
        for item in group:
            identity = item.get("id")
            if not identity or identity in seen:
                raise ValueError("Career inference identifiers must be present and unique.")
            seen.add(identity)
            if item.get("status") != "unavailable" and not item.get("calculation_references"):
                raise ValueError("A career inference needs calculated evidence references.")
            if set(item.get("calculation_references") or []) - allowed_refs:
                raise ValueError(f"Career inference {identity} cites a fact outside its calculated source records.")
            text = " ".join(str(item.get(key) or "") for key in ("interpretation", "career_implication", "watchpoint"))
            if _FORBIDDEN_ASSERTIONS.search(text) or _FATALISTIC_ASSERTION.search(text):
                raise ValueError(f"Career inference {identity} contains an unsupported outcome claim.")
    if result.get("record_count") != len(seen):
        raise ValueError("Career inference count does not match its records.")
