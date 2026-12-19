"""Reviewed editorial vocabulary for the Pythagorean report.

These are symbolic prompts, not observations about a person or predictions.
The calculations live separately in :mod:`calculator`.
"""

from __future__ import annotations

from typing import Any


NUMBER_PROFILES: dict[int, dict[str, str]] = {
    1: {
        "keyword": "Initiative",
        "theme": "self-direction, starting and taking responsibility",
        "strength": "Turn a clear intention into a first practical step, then take ownership of what follows.",
        "growth": "Independent action can become isolation or impatience. Make room for useful input and shared decisions.",
        "practice": "Choose one goal, define its first measurable step and ask who should be included.",
        "prompt": "Where would a clear first step help, and where would collaboration improve it?",
    },
    2: {
        "keyword": "Cooperation",
        "theme": "listening, partnership, patience and responsive dialogue",
        "strength": "Notice different needs and help people reach a workable understanding.",
        "growth": "Keeping the peace can obscure your own preferences. State your needs clearly and allow disagreement.",
        "practice": "In one conversation, name your preference, ask what matters to the other person and agree on a voluntary next step.",
        "prompt": "How can you listen carefully while keeping your own boundaries visible?",
    },
    3: {
        "keyword": "Expression",
        "theme": "communication, creativity, learning and social connection",
        "strength": "Make ideas easier to share through clear language, curiosity and creative approaches.",
        "growth": "Too many competing ideas can make follow-through difficult. Choose a manageable commitment and finish it.",
        "practice": "Share one idea in a short, clear form and ask what was useful or still unclear.",
        "prompt": "Where could clearer expression create value, and what deserves completion?",
    },
    4: {
        "keyword": "Structure",
        "theme": "reliable systems, steady effort and practical foundations",
        "strength": "Break a complex goal into dependable routines, responsibilities and checkable milestones.",
        "growth": "A preference for certainty can make change feel disruptive. Test a small adjustment before rejecting it.",
        "practice": "Write down one repeatable process and identify the smallest improvement worth trying.",
        "prompt": "Which structure supports your goals, and which one has become unnecessary?",
    },
    5: {
        "keyword": "Exploration",
        "theme": "adaptability, curiosity, movement and choice",
        "strength": "Respond to changing circumstances and learn from carefully chosen experiments.",
        "growth": "Novelty can scatter attention or create avoidable disruption. Set limits before expanding a commitment.",
        "practice": "Try one reversible experiment with a time, cost or effort limit, then review what happened.",
        "prompt": "Where would flexibility help, and what boundary would keep it sustainable?",
    },
    6: {
        "keyword": "Responsibility",
        "theme": "care, relationships, contribution and shared commitments",
        "strength": "Notice where practical support and dependable follow-through can improve daily life.",
        "growth": "Care can turn into over-responsibility. Check that help is welcome and duties are shared fairly.",
        "practice": "Review one commitment and agree what support is realistic for everyone involved.",
        "prompt": "Which responsibilities are yours, and which need a clearer shared agreement?",
    },
    7: {
        "keyword": "Reflection",
        "theme": "study, verification, privacy and thoughtful review",
        "strength": "Look beneath a first impression, compare evidence and make space for focused learning.",
        "growth": "Reflection can become delay or withdrawal. Set a point at which you will decide or ask for help.",
        "practice": "Choose one question to investigate, compare dependable sources and record what would change your view.",
        "prompt": "What needs closer examination, and when will you have enough information to act?",
    },
    8: {
        "keyword": "Stewardship",
        "theme": "accountability, resources, organization and meaningful outcomes",
        "strength": "Coordinate resources and responsibility toward goals that create tangible value.",
        "growth": "Achievement can become the only measure of worth. Define what is sufficient and include the costs of a goal.",
        "practice": "Set one realistic milestone, one measure of progress and a regular review of its wider effects.",
        "prompt": "What does enough look like, and who shares responsibility for the outcome?",
    },
    9: {
        "keyword": "Completion",
        "theme": "perspective, contribution, simplification and bringing work to a close",
        "strength": "Connect individual effort to a wider purpose and recognize when a chapter is complete.",
        "growth": "Taking on too much for others can make boundaries unclear. Decide what help you can genuinely sustain.",
        "practice": "Complete or responsibly close one outstanding task and capture what you learned from it.",
        "prompt": "What is ready to be completed, and what boundary would protect your capacity?",
    },
}

MASTER_CONTEXT: dict[int, str] = {
    11: "The 11 theme is presented with its base 2: inspiration and sensitivity alongside cooperation, patience and clear dialogue.",
    22: "The 22 theme is presented with its base 4: large ideas alongside practical structure, shared responsibility and realistic steps.",
    33: "The 33 theme is presented with its base 6: care and teaching alongside consent, sustainable service and fair boundaries.",
}

LIFE_AREA_ACTIONS: dict[str, dict[int, str]] = {
    "career": {
        1: "Choose a meaningful deliverable and define the first step you can own.",
        2: "Clarify shared expectations and invite a useful second perspective.",
        3: "Explain one idea clearly and select a skill to develop through practice.",
        4: "Improve a repeatable process and track one realistic milestone.",
        5: "Test a small change in approach before taking on a larger commitment.",
        6: "Review how tasks are distributed and where support is needed.",
        7: "Deepen one skill and verify assumptions before making a decision.",
        8: "Review responsibility, measurable outcomes and the resources they require.",
        9: "Complete or document an outstanding project and capture its lessons.",
    },
    "money": {
        1: "Set one financial priority using confirmed figures and a practical time frame.",
        2: "Clarify shared expenses and agreements before relying on assumptions.",
        3: "Organize records and explain one financial goal in simple terms.",
        4: "Review recurring commitments and update a reliable budget or checklist.",
        5: "Try a low-risk adjustment and review its actual effect on spending.",
        6: "Check that shared household or care expenses are understood by everyone involved.",
        7: "Review records and seek qualified help for questions that need expertise.",
        8: "Compare goals, obligations and risks using current financial information.",
        9: "Close an outstanding administrative task and document remaining obligations.",
    },
    "relationships": {
        1: "State a preference clearly while making room for the other person's choice.",
        2: "Ask what support is welcome and make a specific, voluntary agreement.",
        3: "Offer specific appreciation and check that your meaning was understood.",
        4: "Create a dependable check-in for responsibilities that affect both people.",
        5: "Discuss one small change while respecting each person's comfort and pace.",
        6: "Review shared responsibilities and agree what each person can realistically offer.",
        7: "Name a need for space without withdrawing from agreed responsibilities.",
        8: "Make expectations and boundaries explicit before coordinating a shared goal.",
        9: "Address one manageable unresolved issue with consent and care.",
    },
    "wellbeing": {
        1: "Choose one routine that supports your current priorities and make it manageable.",
        2: "Notice what support helps and ask for it in a clear, practical way.",
        3: "Make room for an enjoyable activity without overloading the schedule.",
        4: "Build a realistic routine with recovery time and a simple progress check.",
        5: "Try a small routine adjustment that can be changed if it does not suit you.",
        6: "Balance care for others with rest and appropriate support for yourself.",
        7: "Set aside quiet time while keeping ordinary care and support in place.",
        8: "Choose a sustainable pace and review whether current demands are manageable.",
        9: "Simplify one routine and keep the practical supports that are working.",
    },
}

MONTH_MICRO_ACTIONS = {
    1: "Choose one 90-day goal and name its first manageable step.",
    2: "Have one clear conversation about a shared preference or responsibility.",
    3: "Share or record one useful idea and ask for specific feedback.",
    4: "Organize one repeatable routine and make it easier to maintain.",
    5: "Try one small experiment with a clear time or effort limit.",
    6: "Ask what support would help, then agree what you can realistically offer.",
    7: "Reserve focused time to learn, review evidence and write down what changed.",
    8: "Review a measurable goal alongside the resources and responsibilities it requires.",
    9: "Complete one old task, capture its lesson and decide what can be released.",
}

MONTH_HEADLINES = {
    1: "Begin with a practical first step",
    2: "Make cooperation intentional",
    3: "Express what you are learning",
    4: "Build a steadier foundation",
    5: "Explore with useful boundaries",
    6: "Care without overcommitting",
    7: "Go deeper rather than wider",
    8: "Apply effort with accountability",
    9: "Make space for what comes next",
}


def profile_for(value: int) -> dict[str, Any]:
    """Return the editorial profile for a reduced number or master number."""
    if value == 0:
        return {
            "keyword": "Open space",
            "theme": "an area with no fixed challenge number in this calculation",
            "strength": "Use real experience to decide which approach is useful.",
            "growth": "Do not interpret zero as a deficiency, guarantee or absence of difficulty.",
            "practice": "Name the practical question you want to address and choose a grounded next step.",
            "prompt": "What would be useful to understand before choosing an approach?",
            "value": 0,
            "display": "0",
            "base": 0,
            "master_context": None,
        }
    base = value if value in NUMBER_PROFILES else value % 9 or 9
    profile = dict(NUMBER_PROFILES[base])
    profile["value"] = value
    profile["display"] = f"{value}/{base}" if value in MASTER_CONTEXT else str(value)
    profile["base"] = base
    profile["master_context"] = MASTER_CONTEXT.get(value)
    return profile


def number_label(value: int) -> str:
    return profile_for(value)["keyword"]


def number_sentence(value: int) -> str:
    profile = profile_for(value)
    sentence = f"{profile['keyword']} is a symbolic prompt about {profile['theme']}."
    if profile["master_context"]:
        sentence += " " + profile["master_context"]
    return sentence


def month_headline(value: int) -> str:
    return MONTH_HEADLINES.get(value, MONTH_HEADLINES[1])


def monthly_area_guidance(personal_month: int) -> dict[str, str]:
    return {
        area: actions[personal_month]
        for area, actions in LIFE_AREA_ACTIONS.items()
    }
