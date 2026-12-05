"""Plain-English copy for the validated career story.

This writer changes words, not calculations or verdicts. Paragraph IDs and
evidence links stay with their original records. Examples describe possible
work situations; they are not claims about the reader's job or history.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from .constants import sign_name_from_lon
from .career_house_system import midheaven_house_relationship
from .dignities import RULERS
from .houses import house_of


PLAIN_ENGLISH_VERSION = "career-plain-english-1.1.0"
AREAS = {
    1: "how you start work and make decisions", 2: "pay, savings and the value of your work",
    3: "communication, everyday learning and your own projects", 4: "your workplace, support and sense of security",
    5: "ideas, creative work and teaching", 6: "daily tasks, service and working routines",
    7: "clients, partners and agreements", 8: "shared money, research and difficult changes",
    9: "training, mentors and wider experience", 10: "career choices, responsibility and reputation",
    11: "professional contacts, team goals and rewards from work", 12: "work behind the scenes, overseas links and time or money committed to others",
}
ROLES = {
    "Sun": "taking ownership and being seen", "Moon": "responding to needs and working with people",
    "Mercury": "thinking, explaining and organising information", "Venus": "cooperation, quality and fair agreements",
    "Mars": "taking action and getting work done", "Jupiter": "learning, judgment and sharing knowledge",
    "Saturn": "duties, standards and steady effort", "Uranus": "new ideas and changing the way work is done",
    "Neptune": "imagination and dealing with unclear situations", "Pluto": "deep research, influence and major change",
    "Chiron": "learning from difficulty and helping others learn", "TrueNode": "trying a less familiar way of contributing",
    "MeanNode": "trying a less familiar way of contributing",
}
SIGN_TASKS = {
    "Aries": "Take a clear first step, then listen to feedback.",
    "Taurus": "Make progress steady, useful and easy to see.",
    "Gemini": "Connect ideas and explain them in a way people can follow.",
    "Cancer": "Respond to people while keeping work stable.",
    "Leo": "Take ownership and make the purpose of the work clear.",
    "Virgo": "Check the details and turn them into a useful improvement.",
    "Libra": "Hear the different needs, then agree who makes the decision.",
    "Scorpio": "Look below the surface and handle private information with care.",
    "Sagittarius": "Explain the bigger idea, then check the facts behind it.",
    "Capricorn": "Build a plan that time, people and money can support.",
    "Aquarius": "Improve the system and help people understand the change.",
    "Pisces": "Give an imaginative idea a clear purpose and clear limits.",
}
PAIR_MEANINGS = {
    frozenset(("Sun", "Saturn")): "Being in charge comes with duties. Recognition means more when the work can stand up to careful checks.",
    frozenset(("Mercury", "Uranus")): "A fresh idea needs a clear explanation. Show the steps so other people can use it.",
    frozenset(("Mercury", "Chiron")): "Leave room to learn while explaining things to others. Check what you know before presenting an answer as settled.",
    frozenset(("Moon", "Mars")): "An urgent need can push for quick action. Agree priorities before money worries or changing requests take over the work.",
    frozenset(("Moon", "Mercury")): "Feedback can improve an idea. Turn what people need into a clear decision and a clear explanation.",
    frozenset(("Mercury", "Jupiter")): "Link the facts to the bigger purpose. A useful explanation shows both what the evidence says and why it matters.",
    frozenset(("Mercury", "Mars")): "Turn an analysis into a next step. Explain what needs doing and why.",
    frozenset(("Moon", "Uranus")): "Use feedback to improve a routine. Test the change before replacing the whole process.",
    frozenset(("Moon", "Jupiter")): "Good guidance starts with what people actually need. Match the advice to their time, money and support.",
    frozenset(("Jupiter", "Chiron")): "Share what you have learned, while being clear about the limits of your knowledge.",
    frozenset(("Moon", "Chiron")): "Listening can help you teach or support others. Keep clear limits on what you take responsibility for.",
    frozenset(("Mars", "Chiron")): "Learn through a clear task. Try a method, check the result and improve it before others rely on it.",
    frozenset(("Uranus", "Chiron")): "A new method needs a learning plan. Help the people affected understand how to work with the change.",
    frozenset(("Venus", "Chiron")): "Cooperation works better when learning needs are clear. Helping someone does not mean taking over every difficulty they face.",
    frozenset(("Moon", "Venus")): "A request may meet one person's need while making an agreement harder to keep. Check priorities before saying yes.",
    frozenset(("Jupiter", "TrueNode")): "A bigger ambition still needs a useful daily task. Turn the wider idea into something you can practise and explain.",
    frozenset(("Pluto", "TrueNode")): "Use deep knowledge to improve a decision. Being intense or having control is not the same as doing useful work.",
    frozenset(("Mercury", "TrueNode")): "Adapt the explanation to the audience. A good idea needs to be clear enough for someone else to use.",
    frozenset(("Neptune", "Pluto")): "Ideas about change need facts and a workable plan. This slow-planet link is shared by many people; its houses give it a more personal setting.",
    frozenset(("Mars", "Uranus")): "Try a new way of doing a real task. Set a review point before making a bigger change.",
}
RELATIONS = {
    "conjunction": "The planets are close together in the chart, so their themes are closely linked.",
    "opposition": "The two sides can pull in different directions. Both need a place in the decision.",
    "square": "The link calls for effort and adjustment. Work out where the demands do not yet fit.",
    "trine": "This is a more cooperative link in astrology. It still needs a real task in which to be used.",
    "sextile": "This is a link that can be developed through practice or cooperation.",
    "quincunx": "A quincunx is a modern astrology term for a link that needs adjustment. Check how the two needs can work together.",
}


def rewrite_career_story(story: Dict[str, Any], forecast: Dict[str, Any], report: Dict[str, Any]) -> None:
    """Write every supported paragraph family in everyday English, in place."""
    from .career_story import _aspect_id, _cycles, _key, _rectangles

    chart = forecast.get("career_chart") or {}
    profile = forecast.get("career_profile") or {}
    system = str((report.get("calculation") or {}).get("system") or (forecast.get("header") or {}).get("system") or "").casefold()
    is_western = system == "western"
    bodies = {body["name"]: body for body in chart.get("bodies") or [] if body.get("name")}
    contexts = {item["planet"]: item for item in (report.get("career_signature_assessment") or {}).get("career_planet_context") or []}
    houses = {int(item["num"]): item for item in chart.get("houses") or []}
    known = bool((report.get("birth_details") or {}).get("time_known", True))
    house_data = known and bool(profile.get("house_data_available"))
    selected_house_system = ((report.get("calculation") or {}).get("house_system")
                             or (forecast.get("header") or {}).get("house_system"))
    mc_house_context = midheaven_house_relationship(selected_house_system)
    chart_ruler = (profile.get("chart_ruler") or {}).get("name") if house_data else None
    career_ruler = ((profile.get("tenth_house") or {}).get("ruler") or {}).get("name") if house_data else None
    mc_ruler = (profile.get("midheaven_ruler") or {}).get("name") if house_data else None
    node = next((name for name in ("TrueNode", "MeanNode") if name in bodies), None)
    aspects = {_aspect_id(item): item for item in [*(chart.get("aspects") or []), *story.get("angle_aspects", [])]}
    by_pair = {frozenset((item["p1"], item["p2"])): item for item in chart.get("aspects") or []}
    dispositors = {name: RULERS[body["sign"]] for name, body in bodies.items()
                   if RULERS.get(body.get("sign")) in bodies and (known or name != "Moon")}
    cycles = _cycles({name: ruler for name, ruler in dispositors.items() if name in {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"}})

    def display(name: str) -> str:
        return "North Node" if name in {"TrueNode", "MeanNode", "Rahu"} else name

    def role(name: str) -> str:
        if str(name).casefold() in {"midheaven", "mc"}:
            return "career direction and public responsibility"
        if str(name).casefold() in {"ascendant", "asc"}:
            return "personal approach and initiative"
        return ROLES.get(name, "the theme of this chart point")

    def area(name: str) -> str:
        return AREAS.get(bodies.get(name, {}).get("house"), "the planet's general work theme") if house_data else "the planet's general work theme"

    def position(name: str) -> str:
        body = bodies[name]
        return display(name) + " in " + str(body["sign"]) + (", house " + str(body["house"]) if house_data and body.get("house") else "")

    def contact(a: str, b: str, kind: str) -> bool:
        return (by_pair.get(frozenset((a, b))) or {}).get("type") == kind

    def contacts_for(entry: Dict[str, Any]) -> list[Dict[str, Any]]:
        return [aspects[identity] for identity in entry["factor_ids"] if identity in aspects]

    def cycle_text(index: int) -> str:
        cycle = cycles[index]
        if len(cycle) == 1:
            name = cycle[0]
            return f"{name} is in a sign it rules. This gives its theme a clear place in the chart. Other planets whose sign links lead to {name} need to be read alongside it. One planet still does not explain the whole career."
        text = " and ".join(cycle) + " are in mutual reception. This means each is in a sign ruled by the other. " if len(cycle) == 2 else "The sign links form a closed chain: " + " -> ".join([*cycle, cycle[0]]) + ". "
        text += "Read their work themes together. This connects " + " with ".join(role(name) for name in cycle) + ". "
        if {bodies[name].get("house") for name in cycle} == {1, 10} and house_data:
            text += "This links the 1st and 10th houses: personal choices need to fit the duties of the public role. For example, a bigger plan needs time, people and clear responsibility before it can work. "
        if len(cycle) == 2 and all((contexts.get(name, {}).get("dignity_assessment") or {}).get("value") == "detriment" for name in cycle):
            text += "Both are also in detriment. In astrology, this means their themes need more care in these signs. The exchange does not remove that need. Action, cooperation and clear terms still have to fit together. "
        followers = []
        for name in dispositors:
            current, visited = name, set()
            while current in dispositors and current not in visited and current not in cycle:
                visited.add(current)
                current = dispositors[current]
            if current in cycle and name not in cycle:
                followers.append(name)
        if followers:
            text += "Other themes feed into this link: " + "; ".join(display(name) + " through " + dispositors[name] for name in followers) + ". "
        return text + "This is one connected pattern. It is not extra proof of success each time the same planets appear."

    def body_text(name: str) -> str:
        body = bodies[name]
        text = position(name) + " brings " + role(name) + " into " + area(name) + ". " + SIGN_TASKS.get(body["sign"], "Read this theme alongside the other calculated planets.")
        ruled = [item["house"] for item in contexts.get(name, {}).get("house_rulerships") or [] if item.get("house") in AREAS]
        if ruled and house_data:
            text += " It also rules houses " + " and ".join(map(str, ruled)) + ". These connect it with " + "; and ".join(AREAS[number] for number in ruled) + "."
        if name in {"TrueNode", "MeanNode"}:
            text += " The node is moving " + ("backwards" if body.get("retro") else "forwards") + " in this calculation. This motion does not, by itself, add a career obstacle."
        elif body.get("retro"):
            text += f" {name} is retrograde: it appears to move backwards when viewed from Earth. Here, that adds a theme of review and revision."
        dignity = (contexts.get(name, {}).get("dignity_assessment") or {}).get("value")
        if dignity in {"detriment", "fall"}:
            text += f" {name} is in {dignity}, an astrology term for a less comfortable sign placement. Give this part of work clear support and realistic limits."
        elif dignity in {"domicile", "exaltation"}:
            text += f" Its sign condition, called {dignity}, supports this planet's theme. Its other links still matter."
        if name not in {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"}:
            text += " This is an extra modern astrology reading. It does not change the main career assessment."
        return text

    def house_text(number: int) -> str:
        sign = sign_name_from_lon(houses[number]["cusp_lon"])
        ruler = RULERS[sign]
        occupants = [display(name) for name, body in bodies.items() if body.get("house") == number]
        ruler_name = "the " + ruler if ruler in {"Sun", "Moon"} else ruler
        text = f"House {number} covers {AREAS[number]}. Its starting sign is {sign}, ruled by {ruler_name}. "
        if ruler in bodies:
            text += position(ruler) + " links this area with " + area(ruler) + ". "
        text += ("This house contains " + ", ".join(occupants) + ". " if occupants else
                 "There is no planet listed in this house. Its ruler still gives us a way to read it. ")
        if len(occupants) > 1:
            text += "They share an area of life. The aspect table shows which ones also have a close link. "
        examples = {
            3: "For example, explain a difficult task in a short guide, then check whether someone else can follow it.",
            5: "For example, test an idea with a small piece of work before asking a team to use it.",
            7: "For example, agree who approves the work, what is included and when a change needs a new agreement.",
            9: "For example, use a course or a mentor to solve a real work problem, then show what changed.",
            11: "For example, a professional contact is more useful when there is a clear reason to work together.",
            12: "For example, research or preparation done out of view can support a visible result later.",
        }
        return text + examples.get(number, "Keep the needs of this area in view when judging a role or a working arrangement.")

    def aspect_text(aspect: Dict[str, Any]) -> str:
        a, b, kind = aspect["p1"], aspect["p2"], aspect["type"]
        label = f"{display(a)} {kind} {display(b)}"
        theme = PAIR_MEANINGS.get(frozenset("TrueNode" if name == "MeanNode" else name for name in (a, b)))
        if not theme:
            theme = "The work needs both " + role(a) + " and " + role(b) + ". Give each a clear place in the decision."
        text = label + ". " + theme + " " + RELATIONS.get(kind, "Read this link alongside the rest of the chart.")
        if a in bodies and b in bodies and house_data:
            text += " In this chart, that links " + area(a) + " with " + area(b) + "."
        return text

    fixed: Dict[str, str] = {
        "story:moon-withheld": "Birth time is unknown, so the Moon's exact placement is not used in this story. Moon-based house and aspect conclusions are left out.",
        "story:solar-method": "The calculation records each planet's distance from the Sun. Combustion is an astrology condition based on a planet's closeness to the Sun. This Western method does not classify it. No planet is therefore treated as weakened by combustion. The measured Sun aspects are still included.",
        "story:tradition": "This is a Western tropical reading. It uses the sign rulers and aspects described in the chart reference. The nodes, Chiron, outer planets and quincunxes add modern interpretations. Vedic methods such as D9, D10 and nakshatras are not used here. Exact positions and motion remain in the calculation data. A planet moving forwards is called direct; one appearing to move backwards is called retrograde. These birth-chart motions do not date a future job event.",
        "story:chiron-unavailable": "Chiron's position could not be calculated reliably. Its sign, house and aspects are therefore left out. The rest of the reading uses the positions that are available.",
        "story:node-unavailable": "A reliable North Node position is unavailable. The South Node and node aspects are therefore not guessed.",
        "story:chiron-boundary": "Chiron is used here as a modern symbol for learning from difficulty and helping others learn. It does not establish trauma, illness or a personal history. Its calculated placement and aspects show where that learning theme fits the career story.",
    }

    if chart_ruler in bodies and career_ruler in bodies:
        fixed["story:opening"] = (
            "Your career story brings two needs together: taking responsibility and working with " + area(career_ruler) + ". "
            + "The Ascendant is the chart's starting point for personal direction. Its ruler is " + position(chart_ruler) + ". "
            + "The 10th house describes career and responsibility. Its ruler is " + position(career_ruler) + ". "
            + "Together, these placements ask how your decisions fit the work you are expected to carry. "
            + ("The Ascendant ruler is in the career house, so personal direction and public duties are closely linked. " if bodies[chart_ruler].get("house") == 10 else "")
            + (f"The Midheaven in {profile.get('midheaven_sign')} marks public direction. {mc_house_context} "
               + (f"Its ruler is {position(mc_ruler)}. " if mc_ruler in bodies else "")
               if profile.get("midheaven_sign") else "")
            + "The Ascendant sign is " + str(profile.get("ascendant_sign")) + "; the Midheaven sign is " + str(profile.get("midheaven_sign")) + ". "
            + SIGN_TASKS.get(profile.get("ascendant_sign"), "") + " " + SIGN_TASKS.get(profile.get("midheaven_sign"), "") + " "
            + "The rest of the story explains what supports these needs and where they can clash."
        )
    else:
        fixed["story:opening"] = "The available planets can still describe work themes and their links. Reliable houses and career rulers are missing, so a house-based vocation story is therefore withheld. The reading does not guess a career direction from an unknown birth time."

    if house_data and all(name in bodies for name in ("Sun", "Moon", chart_ruler)):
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
        sun_moon = by_pair.get(frozenset(("Sun", "Moon")))
        ascendant_contacts = [
            item for item in story.get("angle_aspects") or []
            if item.get("p2") == "Ascendant" and item.get("p1") in {"Sun", "Moon"}
        ]
        synthesis = (
            f"The Sun, Moon and Ascendant describe three connected parts of work style. {position('Sun')} "
            f"brings {role('Sun')} into {area('Sun')}; {position('Moon')} brings {role('Moon')} into "
            f"{area('Moon')}. The {profile.get('ascendant_sign')} Ascendant's chart ruler is {position(chart_ruler)}, "
            f"linking personal direction with {area(chart_ruler)}."
        )
        if sun_rulerships:
            synthesis += " The Sun also rules houses " + " and ".join(map(str, sun_rulerships)) + "."
        if moon_rulerships:
            synthesis += " The Moon also rules houses " + " and ".join(map(str, moon_rulerships)) + "."
        if sun_moon:
            synthesis += f" Their measured {sun_moon['type']} links the two planetary themes."
        else:
            synthesis += " Their placements are brought together without assuming a direct Sun-Moon aspect."
        for aspect in ascendant_contacts:
            synthesis += f" {aspect['p1']} {aspect['type']} Ascendant connects {role(aspect['p1'])} with personal direction."
        fixed["story:sun-moon-ascendant-synthesis"] = synthesis

    fixed.update({
        "story:personal-public-network-0": f"Jupiter's conjunction to the Ascendant means Jupiter is close to the chart's starting point. {position('Jupiter')} brings learning, judgment and a wider view into how work is started. Jupiter also rules the 2nd and 11th houses. This links personal choices with pay, professional contacts and rewards from work. Its sign is ruled by Saturn. That brings the bigger plan back to {area('Saturn')}. For example, a promising project still needs a budget, a clear owner and enough time to deliver it." if "Jupiter" in bodies and "Saturn" in bodies else "",
        "story:personal-public-network-1": "The other Ascendant links add a harder question: how do personal choices fit deep beliefs and a less familiar direction? The North Node and Pluto each square the Ascendant, while Pluto opposes the North Node. These three links form an angle-based T-square. In simple terms, three needs must be worked out together. Use detailed knowledge to make a clear choice, then explain that choice in everyday terms. This is an extra modern pattern, not a separate promise about career success.",
        "story:personal-public-network-2": "There are also more cooperative links to the Ascendant. Chiron trine Ascendant connects learning and support with personal direction. Moon sextile Ascendant brings practical needs into the same question. Sun sextile Ascendant adds ownership and visibility. Read these alongside the pressure described above. For example, a change is easier to use when its purpose is clear, people can ask questions and someone owns the next step. The reference table keeps the exact distances, including the wider Sun and Moon contacts. Applying or separating is not assigned to these contacts because angle speeds were not supplied.",
        "story:public-responsibility-0": f"The career house contains a close Sun-Saturn link. {position('Sun')} and {position('Saturn')} form a conjunction, only {by_pair.get(frozenset(('Sun','Saturn')), {}).get('orb', 0):.2f} degrees from exact. The Sun concerns ownership and visibility. Saturn concerns duties, standards and steady effort. Together, they put the focus on being answerable for the work. Saturn also rules the Ascendant, so this affects the way personal direction connects with the public role. In a shared Sagittarius setting, a larger idea needs facts that can stand up to questions. For example, leading a project means explaining the choice, checking the plan and staying responsible for the result." if {"Sun", "Saturn"} <= set(bodies) else "",
        "story:public-responsibility-1": f"The 10th house begins in {profile.get('tenth_house', {}).get('sign')}. Its ruler, {position(career_ruler)}, brings {area(career_ruler)} into the public role. Mercury and Uranus also occupy the 10th house where this pattern is present. They add explanation, review and new ways of working. Sharing a house does not mean all four planets are conjunct. The aspect table shows their different links. House rulerships also connect the role with clients and with work done behind the scenes. The useful question is simple: who decides, who does the work and what support is available?" if career_ruler in bodies else "",
        "story:ideas-into-results-0": f"{position('Mercury')} is conjunct Uranus. This links explaining ideas with trying a new method. " + ("Mercury is retrograde: it appears to move backwards from Earth. In this reading, that adds a need to review and revise. " if bodies.get('Mercury', {}).get('retro') else "") + ("Mercury's detriment means this sign is less comfortable for its usual style. A broad idea needs careful words and checked facts. " if (contexts.get('Mercury', {}).get('dignity_assessment') or {}).get('value') == 'detriment' else "") + "The combined message is to make a new idea clear enough for others to test. For example, write a short proposal, ask someone to challenge it, then improve it before the team depends on it." if "Mercury" in bodies else "",
        "story:ideas-into-results-1": "The other Mercury links show how to use that idea. " + ("Mercury sextile Jupiter connects the details with the bigger purpose. " if contact('Mercury','Jupiter','sextile') else "") + ("Moon trine Mercury brings people's needs and feedback into the explanation. " if contact('Moon','Mercury','trine') else "") + ("Mercury sextile Mars gives the analysis a route into action. " if contact('Mercury','Mars','sextile') else "") + "Think of three steps: understand the need, explain the choice and agree the next action. A detailed report is useful when someone can see what to do with it.",
        "story:ideas-into-results-2": "Uranus adds the wish to change the method. " + ("Mars sextile Uranus links a new approach with action. " if contact('Mars','Uranus','sextile') else "") + ("Moon trine Uranus links change with the needs people are showing. " if contact('Moon','Uranus','trine') else "") + "A small trial is a useful way to bring these themes together. For example, test a new work process with one task, gather feedback and decide what to keep. Mercury's review needs still matter. An original idea also needs instructions that colleagues can follow.",
        "story:resources-and-obligations-0": f"Daily work and career duties meet in the question of money and resources. The 6th-house ruler is {position('Moon')}. The 10th-house ruler is {position('Mars')}. The Moon links daily effort with personal pay and security. Mars links the visible role with shared money, research and difficult changes. Their opposition means these needs can pull in different directions. For example, a project may need urgent extra work while the people doing it need clear hours, pay and support. Both sides belong in the agreement." if {"Moon", "Mars"} <= set(bodies) else "",
        "story:resources-and-obligations-1": "The signs add detail to that tension. " + ("The Aries Moon favours a quick, self-directed response. Mars in Libra has to work through other people's needs and an agreed decision. " if bodies.get('Moon', {}).get('sign') == 'Aries' and bodies.get('Mars', {}).get('sign') == 'Libra' else "") + ("Mars is in detriment, so action needs extra care and clear support. This does not remove its role as the career ruler. " if (contexts.get('Mars', {}).get('dignity_assessment') or {}).get('value') == 'detriment' else "") + "Where the 8th-house ruler is Mercury in the 10th, there is a reciprocal house link. The career ruler goes to the shared-resource house, and that house's ruler goes to the career house. Their sextile links a clear explanation with a workable action. Agree the scope, budget and decision rights before urgency sets the terms.",
        "story:resources-and-obligations-2": "The 2nd-house ruler also links the money question with " + area(((profile.get('second_house') or {}).get('ruler') or {}).get('name')) + ". Pay, daily duties and career responsibility are therefore connected. An empty house does not remove an area of life; its ruler is still read. A useful way to assess an opportunity is to ask whether the work, authority and reward fit one another. Taking on more duties without the means to carry them is a different arrangement from genuine responsibility.",
        "story:developmental-axis-0": "The North Node in Taurus in house 3 and the South Node in Scorpio in house 9 describe two ends of one axis. One end concerns clear, useful communication and everyday learning. The other concerns deep knowledge, mentors and a wider view. Read them together: make specialist knowledge useful in an ordinary task. For example, turn a complex idea into a short guide that someone can use. Keep the depth, but explain it simply. " + ("The selected node is moving directly at this birth moment; it is not retrograde." if node and not bodies[node].get('retro') else "The node's retrograde motion is normal and is not an extra career obstacle."),
        "story:developmental-axis-1": "Jupiter square North Node links a bigger ambition with this practical learning task. A wider plan still needs something that can be tried and checked. Mercury quincunx North Node adds a need to adjust the explanation. A quincunx is a modern term for a link whose two needs do not fit easily at first. For example, a specialist presentation may need a simpler version for the people who must make the decision. A bigger idea is not automatically a clearer message.",
        "story:developmental-axis-2": "Pluto opposition North Node connects deep knowledge and influence with the same axis. Use that depth to improve a decision or a piece of work. For example, explain which finding changes the plan and why. The geometry also places Pluto at the South Node end. These are two views of one relationship, not separate evidence to count twice. The node reading does not establish a past-life job or a future move abroad.",
        "story:learning-foundation-0": "Chiron in Gemini, house 4 connects learning from difficulty with the base that supports work. " + ("Chiron is retrograde, adding a theme of reflection and review. " if bodies.get('Chiron', {}).get('retro') else "") + "Mercury opposition Chiron and Uranus opposition Chiron link that base with public explanations and new methods. The useful message is to leave room for learning while taking responsibility. For example, a team can use a new process while keeping a place to record questions and correct mistakes. Mercury's retrograde condition, when present, adds to this need for review.",
        "story:learning-foundation-1": "The more cooperative Chiron links show ways to support that learning. " + ("Moon sextile Chiron brings everyday needs and resources into the process. " if contact('Moon','Chiron','sextile') else "") + ("Jupiter trine Chiron connects a wider view with sharing what has been learned. " if contact('Jupiter','Chiron','trine') else "") + ("Mars trine Chiron makes a clear task a way to test and improve understanding. " if contact('Mars','Chiron','trine') else "") + "For example, teach one part of a process, let someone try it and use their questions to improve the instructions. These links help work with the harder aspects; they do not erase them.",
        "story:learning-foundation-2": "The 4th-house ruler links the work base with " + (area(RULERS[sign_name_from_lon(houses[4]['cusp_lon'])]) if 4 in houses else "the available ruler's theme") + ". " + ("Venus quincunx Chiron adds a need to adjust cooperation and the learning setting. Agree what support is needed and where each person's responsibility ends. " if contact('Venus','Chiron','quincunx') else "") + "Chiron is an extra modern symbol here. It does not establish trauma, illness or a personal history. It also does not select a teaching or healing profession. It adds a learning theme to the career pattern already described.",
        "story:connected-rectangles-0": "Two complete rectangles share Chiron, Mars and Moon. Mercury and Uranus take turns as the fourth corner. Each rectangle has two oppositions, two trines and two sextiles. In everyday terms, there are both competing needs and more cooperative ways to deal with them. Use the helpful links to work on the difficult ones. For example, clear feedback and a small trial can help a team handle a disagreement about a new process. The patterns overlap, so they are not independent votes for success. They are modern patterns, not a classical career yoga.",
        "story:career-context": ("You supplied work context and a career question. Use that information alongside the chart story. Your experience, qualifications and real opportunities still matter. The chart does not provide missing facts about your work." if any(not item.casefold().startswith('planning horizon:') for item in report.get('professional_context') or []) else
                                  "No occupation, work history or career goal was supplied. This report therefore describes work themes without choosing a job for you. When comparing roles, look at the decisions, daily tasks, support and reward each one offers. Match these with work you have actually done."),
    })

    # These paragraphs exist only for the builder's checked configurations.
    # Keep optional details conditional when another chart has fewer links.
    angle_links = {(item["p1"], item["type"], item["p2"]) for item in story.get("angle_aspects") or []}
    triangle = bool(node and (node, "square", "Ascendant") in angle_links and ("Pluto", "square", "Ascendant") in angle_links and contact("Pluto", node, "opposition"))
    if not triangle:
        fixed["story:personal-public-network-1"] = "The other Ascendant links show where personal direction needs adjustment. " + " ".join(
            f"{display(a)} {kind} {b} asks that {area(a)} fit the way work is started." for a, kind, b in sorted(angle_links)
            if b == "Ascendant" and kind in {"square", "opposition", "quincunx"}
        ) + " Check the demands together before choosing the next step."
    if house_data:
        for name in ("Mercury", "Uranus"):
            ruled = sorted({
                int(item["house"])
                for item in (contexts.get(name) or {}).get("house_rulerships") or []
                if item.get("house")
            })
            if ruled:
                fixed["story:ideas-into-results-2"] += (
                    f" {name} also rules house" + ("s " if len(ruled) > 1 else " ")
                    + " and ".join(map(str, ruled)) + ", linking this work with "
                    + " and ".join(AREAS[number] for number in ruled) + "."
                )
    cooperative = [(name, kind) for name, kind in (("Chiron", "trine"), ("Moon", "sextile"), ("Sun", "sextile")) if (name, kind, "Ascendant") in angle_links]
    fixed["story:personal-public-network-2"] = ("The more cooperative Ascendant links give other ways to use the same career themes. " if cooperative else "Read the Ascendant contacts as parts of the same career story. ") + " ".join(
        f"{display(name)} {kind} Ascendant connects {area(name)} with personal direction." for name, kind in cooperative
    ) + " Read these alongside Jupiter and the demands described above. For example, a change is easier to use when its purpose is clear, people can ask questions and someone owns the next step. The chart reference keeps every exact distance and the separate Sun and Moon orb limits. Applying or separating is not assigned because angle speeds were not supplied."
    if {"Sun", "Saturn"} <= set(bodies) and not (bodies["Sun"]["sign"] == bodies["Saturn"]["sign"] == "Sagittarius"):
        fixed["story:public-responsibility-0"] = fixed["story:public-responsibility-0"].replace(
            "In a shared Sagittarius setting, a larger idea needs facts that can stand up to questions. ",
            SIGN_TASKS.get(bodies["Sun"]["sign"], "") + " " + SIGN_TASKS.get(bodies["Saturn"]["sign"], "") + " ",
        )
    if career_ruler in bodies:
        occupants = [name for name, body in bodies.items() if body.get("house") == 10]
        fixed["story:public-responsibility-1"] = f"The 10th house begins in {profile.get('tenth_house', {}).get('sign')}. Its ruler, {position(career_ruler)}, brings {area(career_ruler)} into the public role. "
        if all(name in occupants for name in ("Mercury", "Uranus")):
            fixed["story:public-responsibility-1"] += "Mercury and Uranus also occupy this house. They add explanation, review and new ways of working. "
        fixed["story:public-responsibility-1"] += "Sharing a house does not mean all its planets are conjunct. The aspect table shows their different links. "
        if 7 in {item.get("house") for item in contexts.get("Sun", {}).get("house_rulerships") or []}:
            fixed["story:public-responsibility-1"] += "The Sun's rulership also brings clients and agreements into this role. "
        if 12 in {item.get("house") for item in contexts.get("Saturn", {}).get("house_rulerships") or []}:
            fixed["story:public-responsibility-1"] += "Saturn's rulership links the visible duties with work behind the scenes. "
        fixed["story:public-responsibility-1"] += "The useful question is simple: who decides, who does the work and what support is available?"
    if not (8 in houses and RULERS[sign_name_from_lon(houses[8]["cusp_lon"])] == "Mercury" and bodies.get("Mercury", {}).get("house") == 10 and contact("Mercury", "Mars", "sextile")):
        fixed["story:resources-and-obligations-1"] = fixed["story:resources-and-obligations-1"].replace(
            "Where the 8th-house ruler is Mercury in the 10th, there is a reciprocal house link. The career ruler goes to the shared-resource house, and that house's ruler goes to the career house. Their sextile links a clear explanation with a workable action. ",
            "Read the career ruler's actual sign and aspects alongside the resources the role needs. ",
        )
    patterns = _rectangles(list(by_pair.values()))
    if len(patterns) == 2:
        shared = sorted(set(patterns[0]["subjects"]) & set(patterns[1]["subjects"]))
        different = sorted(set(patterns[0]["subjects"]) ^ set(patterns[1]["subjects"]))
        fixed["story:connected-rectangles-0"] = fixed["story:connected-rectangles-0"].replace(
            "Two complete rectangles share Chiron, Mars and Moon. Mercury and Uranus take turns as the fourth corner.",
            "Two complete rectangles share " + ", ".join(map(display, shared)) + ". " + " and ".join(map(display, different)) + " take turns as the fourth corner.",
        )

    def rewrite(entry: Dict[str, Any]) -> str:
        identity = entry["id"]
        if identity in fixed and fixed[identity]:
            return fixed[identity]
        if identity.startswith("story:body-"):
            name = next(name for name in bodies if _key(name) == identity.removeprefix("story:body-"))
            return body_text(name)
        if identity.startswith("story:house-"):
            return house_text(int(identity.rsplit("-", 1)[1]))
        if identity.startswith("story:cycle-"):
            return cycle_text(int(identity.rsplit("-", 1)[1]))
        if identity.startswith("story:dispositor-"):
            name = next(name for name in dispositors if _key(name) == identity.removeprefix("story:dispositor-"))
            ruler = dispositors[name]
            return f"{display(name)} is in a sign ruled by {ruler}. This links {role(name)} with {role(ruler)}. {position(ruler)} brings {area(ruler)} into the way this part of work is carried out. Read the two themes together."
        if identity.startswith("story:angle-"):
            item = next(item for item in contacts_for(entry) if item["p2"] in {"Ascendant", "Midheaven"})
            a, b, kind = item["p1"], item["p2"], item["type"]
            if b == "Midheaven":
                public_role = {
                    "Moon": "responsiveness and team needs",
                    "Venus": "collaboration, quality and negotiation",
                }.get(a, role(a))
                text = f"{display(a)} {kind} Midheaven connects {public_role} with public responsibility. "
                text += position(a) + " places this function in " + area(a) + ". "
                text += {
                    "square": "When weighing a role, clarify decision ownership, confidentiality and expectations before accepting responsibility.",
                    "opposition": "The opposition asks how these priorities can share responsibility and resources without one displacing the other.",
                    "quincunx": "The quincunx asks for adjustment: give this function a defined place without letting it obscure public responsibility.",
                    "trine": "The trine offers a supportive connection: audience awareness can help the work land, while steady priorities keep changing feedback from pulling it off course.",
                    "sextile": "The sextile describes a connection that can be developed through a deliberate choice. Name the task where this function supports public direction.",
                    "conjunction": "The conjunction concentrates this function with public direction; keep the role and its decision authority clear.",
                }.get(kind, "Read this contact alongside the rest of the chart.")
                if a == "Sun" and kind == "conjunction":
                    text += " This contact belongs specifically to the Sun; nearby planets are not assigned a Midheaven contact without their own measured aspect."
                return text
            return f"{display(a)} {kind} {b} connects {role(a)} with " + ("the public role" if b == "Midheaven" else "personal direction") + f". The measured gap from an exact aspect is {item['orb']:.2f} degrees. " + ("For the Sun and Midheaven, this adds a focus on taking ownership and being seen. Nearby planets do not automatically share that same aspect. " if a == "Sun" and b == "Midheaven" else "Read this alongside the planet's house and its other links. ") + "Applying or separating is not assigned because angle speeds were not supplied."
        if identity.startswith("story:aspect"):
            return aspect_text(contacts_for(entry)[0])
        if identity.startswith("story:assessment-"):
            card = next(card for card in report["career_inferences"]["groups"]["pathways"] if "story:assessment-" + _key(card["id"]) == identity)
            source = next((item for field in ("profession_assessments", "achievement_assessments", "career_growth_assessments") for item in (report.get("career_signature_assessment") or {}).get(field) or [] if card["id"].endswith(":" + str(item.get("archetype_id")))), {})
            category = source.get("alignment_category")
            text = str(card["title"]) + ". " + {
                "strong_symbolic_alignment": "Several calculated signs match this theme.",
                "moderate_symbolic_alignment": "Some calculated signs match this theme.",
                "mixed_indications": "The calculated signs include both support and pressure.",
                "limited_conventional_support": "The selected rules give limited traditional support for this theme. That means few signs matched, not that the path is closed.",
            }.get(category, "There is not enough reliable chart information for a clear comparison.")
            if "professional_advancement" in card["id"] and bodies.get("Saturn", {}).get("house") == 10:
                text += " Saturn in the 10th house brings duties and responsibility into the career story. This describes a theme to consider; it does not predict a promotion."
            elif "financial_growth" in card["id"] and career_ruler in bodies:
                text += " The career ruler links the work with " + area(career_ruler) + ". This concerns how work and resources connect. It cannot tell us the amount you earn."
            return text + " Compare the duties of a real role with this reading and with your experience."
        if identity == "story:node-axis":
            longitude = (bodies[node]["lon"] + 180) % 360
            south_house = house_of(longitude, [houses[number]["cusp_lon"] for number in sorted(houses)]) if house_data and len(houses) == 12 else None
            return position(node) + " and the South Node in " + sign_name_from_lon(longitude) + (", house " + str(south_house) if south_house else "") + " are opposite ends of the same measured axis. Read the need to try something less familiar alongside the value of existing knowledge. Neither end describes the whole career. The opposite point is not extra independent evidence."
        if identity.startswith("story:rectangle-"):
            names = sorted({name for item in contacts_for(entry) for name in (item["p1"], item["p2"])})
            return "The contacts among " + ", ".join(map(display, names)) + " form a complete rectangle: two oppositions, two trines and two sextiles. There are competing needs, alongside ways to cooperate. Use the cooperative links to address the tension. This repeats the same contacts in one pattern; it is not extra evidence of success. Modern points make this an extra modern reading, not a classical career yoga."
        if identity.startswith(("story:withheld-", "story:unconfigured-")):
            return "This calculated point or relationship has no reliable career interpretation under the selected rules. It is recorded in the source data, but no positive or negative effect is assigned to it."
        raise ValueError("No plain-English writer is registered for " + identity)

    titles = {
        "identity": ("Professional Identity and Work Style", "How personal choices connect with career duties."),
        "authority": ("Taking Responsibility and Being Seen", "What supports the public role, and what needs care."),
        "thinking": ("How Ideas Become Useful Work", "How chart themes link ideas, communication and action at work."),
        "livelihood": ("Pay, pressure and daily work", "How personal needs fit shared duties and resources."),
        "relationships": ("Clients, colleagues and useful contacts", "What makes a working relationship useful and clear."),
        "knowledge": ("Learning, change and work behind the scenes", "How deeper knowledge supports the visible work."),
        "nodes": ("The North and South Nodes: a direction to develop", "Keep useful experience while trying a less familiar approach."),
        "chiron": ("Chiron: learning and support", "How learning from difficulty fits the wider career story."),
        "integration": ("How the whole chart fits together", "Why the links matter as much as the individual planets."),
        "pathways": ("What this suggests about career choices", "Compare the chart themes with real responsibilities and experience."),
    }
    for chapter in story["chapters"]:
        chapter["title"], chapter["deck"] = titles[chapter["id"]]
        for entry in chapter["paragraphs"]:
            entry["text"] = rewrite(entry)

    timing = (report.get("executive_reading") or {}).get("timing_assessment") or {}
    records = list(timing.get("all_items") or timing.get("items") or [])
    report_header = report.get("header") or (report.get("visuals") or {}).get("header") or forecast.get("header") or {}
    house_system_key = re.sub(
        r"[^a-z0-9]+", "", str(report_header.get("house_system") or "").casefold()
    )
    western_whole_sign = (
        str(report_header.get("system") or "").casefold() == "western"
        and house_system_key == "wholesign"
    )
    summary_timing = report.get("executive_summary_timing_windows") or {}
    has_general_career_windows = (
        summary_timing.get("status") == "available" and bool(summary_timing.get("windows"))
    )
    for index, entry in enumerate(story["timing_paragraphs"]):
        if not index:
            if western_whole_sign and not records:
                if timing.get("unavailable_reason"):
                    intro = "Goal-specific timing could not be calculated: " + str(timing["unavailable_reason"])
                elif str(timing.get("calculation_status") or "").startswith("calculated"):
                    intro = "The selected method found no goal-specific transit contacts for this horizon."
                else:
                    intro = "No goal-specific dates are available from this timing assessment."
                if has_general_career_windows:
                    intro += (
                        " General career forecast windows are shown separately as planning context; they are not dates for your stated goal."
                    )
                entry["text"] = intro
                continue
            entry["text"] = "A transit is a moving planet making an aspect to a point in your birth chart. The dates below show the contacts selected by this career method. They suggest when to pay attention to a work theme; they do not promise an event. The method checks positions once a day, so boundaries are approximate. A month with no listed contact is not a statement that nothing happens."
            if timing.get("unavailable_reason"):
                if western_whole_sign and has_general_career_windows:
                    entry["text"] += (
                        " Dates specific to your stated goal could not be calculated: "
                        + str(timing["unavailable_reason"])
                        + " The report's separate general career windows are planning context, not goal-specific dates or promises."
                    )
                else:
                    entry["text"] += " Timing for the stated goal is unavailable: " + str(timing["unavailable_reason"])
            continue
        item = records[index - 1]
        target = item.get("natal_factor")
        entry["text"] = str(item.get("planet_or_point")) + " | " + item["start_date"] + " to " + item["end_date"] + ". " + _transit_meaning(item.get("transit_body"), item.get("aspect")) + " In this chart, the focus is " + area(target) + ". Read the dated contact alongside that planet's birth-chart role."

    monthly = report.get("monthly_forecast") or {}
    evidence = {item["id"]: item for item in monthly.get("evidence") or []}
    from .career_monthly_forecast import monthly_career_contact_sort_key, monthly_career_display_tone

    for month, entry in zip(monthly.get("months") or [], story["months"]):
        contacts = [
            evidence[identity] for identity in month.get("evidence_ids") or []
            if identity in evidence and evidence[identity].get("theme") != "period_context"
        ]
        entry["career_inference_label"] = month["career_inference_label"]
        entry["career_inference_reason"] = month["career_inference_reason"]
        themes = {str(item.get("theme") or "") for item in contacts}
        tone = monthly_career_display_tone(
            month, themes, str(monthly.get("transit_status") or "unavailable"),
        )
        contacts.sort(key=lambda item: monthly_career_contact_sort_key(item, tone["label"]))

        paragraphs = []
        for contact_index, item in enumerate(contacts):
            target = item.get("target")
            transit_body = str(item.get("transit_body") or "The transit")
            relation = str(item.get("relation") or "contact")
            transit_target = str(target or "the selected career factor")
            lead = (
                ("Leading available contact: " if tone["label"] == "Unavailable" else "Leading contact: ")
                if contact_index == 0 else "Additional selected contact: "
            )
            text = lead + f"Transiting {transit_body} {relation} natal {transit_target} activates {role(transit_target)}. "
            if target in bodies and house_data:
                chart_context = "In this chart, natal " + position(target) + " places the contact in " + area(target)
                ruled_houses = [
                    int(value["house"]) for value in (contexts.get(target, {}).get("house_rulerships") or [])
                    if str(value.get("house") or "").isdigit() and int(value["house"]) in AREAS
                ]
                if ruled_houses:
                    chart_context += "; it also rules house" + ("s " if len(ruled_houses) > 1 else " ") + " and ".join(map(str, ruled_houses)) + ", linking the contact with " + "; and ".join(AREAS[number] for number in ruled_houses)
            else:
                chart_context = (
                    "The contact reaches the Midheaven, the public-role angle; the 10th house remains a separate career house"
                    if str(target).casefold() in {"midheaven", "mc"} else
                    "The contact reaches " + str(target or "a selected career factor") + "; no house placement is available for this chart point"
                )
            meaning = _transit_meaning(transit_body, relation).split(". ", 1)[0].rstrip(".")
            text += chart_context + ". " + meaning
            text += "."
            if target in dispositors:
                text += f" {target}'s sign is ruled by {dispositors[target]}, also bringing {area(dispositors[target])} into the reading."
            if target == "Mars" and contact("Moon", "Mars", "opposition"):
                text += " The natal Moon-Mars opposition keeps personal needs and daily responsibilities in the same decision; agree workload, hours and support before taking on extra work."
            elif target == "Saturn" and contact("Sun", "Saturn", "conjunction"):
                text += " The natal Sun-Saturn conjunction keeps ownership and responsibility linked; a wider role needs clear decisions, support and standards."
            paragraphs.append(text)
        if not contacts:
            if house_data and career_ruler in bodies:
                no_contact = (
                    "No selected transit contact falls in this interval; the natal career ruler is "
                    + position(career_ruler) + ", connecting the continuing work theme with " + area(career_ruler)
                    + ", but it is not a dated event trigger."
                )
            else:
                no_contact = "No selected career contact falls in this interval; no new house-based timing interpretation is assigned."
            if month["status"] in {"unavailable", "partial"}:
                no_contact = "Timing data is incomplete, so a fair monthly label cannot be given. " + no_contact
            if month["status"] not in {"unavailable", "partial"}:
                no_contact += " No separate transit interpretation is assigned to this interval."
            paragraphs.append(no_contact)
        entry["paragraphs"] = paragraphs

    for entry in story["development_arc"]:
        target = next((name for name in bodies if entry["id"] == "story:arc-" + _key(name)), None)
        if not target:
            event_forecast = report.get("event_forecast") or {}
            event_contacts = event_forecast.get("contacts") or []
            methods = (event_forecast.get("complementary_timing") or {}).get("methods") or {}
            has_complementary_dates = any(
                any(method.get(key) for key in ("contacts", "returns", "periods"))
                for method in methods.values()
                if isinstance(method, dict)
            )
            has_calculated_timing = bool(evidence or records or event_contacts or has_complementary_dates)
            target_key = entry["id"].removeprefix("story:arc-")
            point_target = next((
                str(item.get("target")) for item in evidence.values()
                if _key(item.get("target")) == target_key
            ), None)
            point_contacts = sorted(
                [item for item in evidence.values() if point_target and item.get("target") == point_target],
                key=lambda item: item["start_date"],
            )
            if point_target and point_contacts:
                dated = "; ".join(
                    str(item["transit_body"]) + " " + str(item["relation"]) + " from " + str(item["start_date"]) + " to " + str(item["end_date"])
                    for item in point_contacts
                )
                point_key = _key(point_target)
                if point_key in {"midheaven", "mc"}:
                    meaning = "Together, these contacts repeatedly emphasize the public-role angle and professional reputation; their aspects change the emphasis, not whether a career event occurs."
                elif point_key in {"ascendant", "asc"}:
                    meaning = "Together, these contacts emphasize personal approach and initiative; their aspects change the emphasis, not whether a career event occurs."
                elif point_key in {"truenode", "meannode", "northnode", "southnode"}:
                    meaning = "Together, these contacts activate the developmental direction represented by the node axis; they do not establish a career outcome."
                else:
                    meaning = "Together, these contacts emphasize this chart point; they do not establish a career outcome."
                entry["text"] = (
                    "The dated sequence is available: " + dated + ". " + meaning +
                    " These dates mark transit contacts, not career events."
                )
            elif has_calculated_timing:
                entry["text"] = "Dated career contacts are available elsewhere in this section. No separate sequence was formed for this point, so no additional timing claim is assigned."
            else:
                entry["text"] = "No dated career contacts were calculated for the selected horizon. The birth-chart story remains available, but changes cannot be assigned to particular months."
            continue
        contacts = sorted([item for item in evidence.values() if item.get("target") == target], key=lambda item: item["start_date"])
        text = "The dated contacts to " + target + " are " + "; ".join(
            str(item["transit_body"]) + " " + str(item["relation"]) + " from " + item["start_date"] + " to " + item["end_date"] for item in contacts
        ) + ". " + position(target) + " brings the focus back to " + area(target) + ". "
        if target == "Mars" and contact("Moon", "Mars", "opposition"):
            text += "The Moon-Mars opposition in the birth chart keeps personal needs and shared duties in the same decision. Progress needs terms that people can actually meet. For example, agree what a larger project needs before committing to its deadline. A helpful contact does not remove a demanding one."
        elif target == "Saturn" and contact("Sun", "Saturn", "conjunction"):
            text += "The Sun-Saturn conjunction in the birth chart keeps ownership and duties linked. A square asks for adjustment; a sextile offers a more cooperative way to develop the work. The role still needs a clear purpose and enough support. The change in aspect is not a promise of promotion."
        else:
            text += "The contacts change how the theme is emphasised. They do not describe a fixed sequence of career events."
        entry["text"] = text

    for entry in story["work_implications"]:
        if entry["id"] == "story:work-conditions":
            entry["text"] = "The main work condition is clear: duties need to fit decision rights, time and resources. " + ("Your career ruler links the visible role with " + area(career_ruler) + ". Your personal ruler links choices with " + area(chart_ruler) + ". " if career_ruler in bodies and chart_ruler in bodies else
                "With reliable houses missing, compare the available planet themes rather than a guessed career role. ") + "For example, being responsible for a result works better when you can approve the needed steps and obtain the support to carry them out."
        else:
            entry["text"] = "A useful contribution follows a clear sequence: understand the problem, explain the choice and turn it into an action. " + ("The Mercury-Uranus conjunction adds fresh thinking. Mercury's actual sign and motion conditions still call for clear words and careful checks. " if contact('Mercury','Uranus','conjunction') else "") + "For example, test a proposal with one task before asking others to use it widely. Experience, qualifications and actual results help decide which roles fit this pattern."
    text = "The main message is to make complex work clear, useful and well supported. " if career_ruler in bodies else "The available chart themes can help frame work questions, but they do not provide a reliable house-based career direction. "
    if contact("Sun", "Saturn", "conjunction"):
        text += "The Sun-Saturn link joins ownership with steady responsibility. "
    if contact("Mercury", "Uranus", "conjunction"):
        text += "The Mercury-Uranus link joins a new idea with the need to explain it. "
    if contact("Moon", "Mars", "opposition"):
        text += "The Moon-Mars opposition asks that personal needs and shared duties be agreed together. "
    if any(set(cycle) == {"Jupiter", "Saturn"} for cycle in cycles):
        text += "Jupiter and Saturn link a wider plan with the structure needed to carry it. "
    if any(set(cycle) == {"Mars", "Venus"} for cycle in cycles):
        text += "Mars and Venus link action with cooperation and fair terms. Their less comfortable sign conditions still need care. "
    text += "Read the helpful and demanding parts together. For example, a bigger role is useful when the purpose, authority, workload and reward make sense as one arrangement. The monthly labels show the tone of the calculated timing themes. They do not decide what an employer does or replace evidence from actual work."
    story["conclusion"]["text"] = text
    story["writing"] = {"engine": "internal_plain_english", "version": PLAIN_ENGLISH_VERSION, "external_llm_used": False}


def _transit_meaning(body: str, relation: str) -> str:
    if relation in {"square", "opposition"}:
        return ("Saturn puts the focus on limits, duties and patient effort. Check what can be done with the time and support available." if body == "Saturn" else
                "Jupiter brings a bigger plan or wider scope into focus. Check that the commitment fits your time, resources and current duties." if body == "Jupiter" else
                "The themes need adjustment. Check where the demands do not yet fit before making a bigger commitment.")
    if relation == "conjunction":
        return "The themes come together strongly. Clarify the main task before adding more commitments."
    return ("Jupiter offers a more cooperative theme for learning, sharing ideas or developing the work. Give it a clear practical use." if body == "Jupiter" else
            "Saturn supports steady work, useful routines and clear duties. Build on what can be maintained." if body == "Saturn" else
            "This is a more cooperative theme. Put it to use through a clear task, a small trial or a working agreement.")
