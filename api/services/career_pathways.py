"""Shared Western career-path comparison inputs for the PDF and LLM."""

from __future__ import annotations

from math import isfinite
from typing import Any, Dict, List


WESTERN_CAREER_PATH_SPECS = (
    {
        "id": "specialist",
        "title": "SPECIALIST",
        "focus": ("Mercury", "Jupiter", "Saturn"),
        "houses": (2, 6, 9, 10),
        "work": "Depth of expertise, independent judgment, accurate communication and responsibility for quality; people management can remain optional.",
        "test": "Check whether real openings value the skill, give clear ownership of quality and offer a credible progression route.",
    },
    {
        "id": "management",
        "title": "MANAGEMENT",
        "focus": ("Moon", "Mars", "Saturn"),
        "houses": (6, 7, 10, 11),
        "work": "Setting priorities, coordinating daily delivery, developing people and resolving client or team needs.",
        "test": "Confirm that decision authority, staffing and resources match the results for which the manager is accountable.",
    },
    {
        "id": "executive_leadership",
        "title": "EXECUTIVE LEADERSHIP",
        "focus": ("Sun", "Saturn", "Jupiter", "Mars"),
        "houses": (10, 11, 2),
        "include_midheaven": True,
        "work": "Setting direction across teams, allocating resources and being accountable for organization-wide priorities and outcomes.",
        "test": "Compare the scope of authority with the budget, governance, support and outcome responsibility attached to a real role.",
    },
    {
        "id": "independent_business",
        "title": "INDEPENDENT BUSINESS",
        "focus": ("Mars", "Mercury", "Venus", "Saturn", "Sun", "Jupiter"),
        "houses": (2, 6, 7, 10, 11),
        "work": "Owning an offer, finding and serving customers, setting terms, delivering consistently and managing cash flow.",
        "test": "Validate customer demand, costs, available runway and repeat business before taking on financial risk.",
    },
)


_ORDINALS = {
    1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", 6: "6th",
    7: "7th", 8: "8th", 9: "9th", 10: "10th", 11: "11th", 12: "12th",
}
_COOPERATIVE_ASPECTS = {"trine", "sextile"}
_ADJUSTMENT_ASPECTS = {"square", "opposition", "quincunx", "inconjunct"}


def western_career_path_context(
    forecast: Dict[str, Any], report: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Return the shared, calculated chart excerpts shown in each path card."""
    system = str(
        (report.get("header") or {}).get("system")
        or (forecast.get("header") or {}).get("system")
        or ""
    ).casefold()
    if system != "western":
        return []

    chart = forecast.get("career_chart") or {}
    profile = forecast.get("career_profile") or {}
    story = report.get("career_story") or {}
    bodies = {
        str(item.get("name")): item
        for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
        and item.get("calculation_status") != "unavailable"
    }
    houses = profile.get("career_houses") or {}

    def house_record(number: int) -> Dict[str, Any]:
        value = houses.get(str(number)) or houses.get(number)
        return value if isinstance(value, dict) else {}

    def placement(name: str) -> str:
        body = bodies.get(name) or {}
        sign = body.get("sign")
        if not sign:
            return f"{name} placement unavailable"
        value = f"{name} in {sign}"
        if profile.get("house_data_available") and body.get("house") is not None:
            value += f", house {body['house']}"
        return value

    def house_link(number: int) -> str:
        record = house_record(number)
        sign = str(record.get("sign") or "")
        ruler = record.get("ruler") or {}
        ruler_name = str(ruler.get("name") or "") if isinstance(ruler, dict) else str(ruler or "")
        prefix = f"{_ORDINALS[number]} house"
        if sign:
            prefix += f" starts in {sign}"
        else:
            prefix += " cusp unavailable"
        if ruler_name:
            prefix += f"; ruler {placement(ruler_name)}"
        else:
            prefix += "; ruler unavailable"
        return prefix + "."

    def ruled_houses(name: str) -> str:
        ruled = []
        for raw_number, definition in houses.items():
            try:
                number = int(raw_number)
            except (TypeError, ValueError, OverflowError):
                continue
            ruler = definition.get("ruler") if isinstance(definition, dict) else None
            if isinstance(ruler, dict) and str(ruler.get("name") or "") == name:
                ruled.append(number)
        ruled.sort()
        if not ruled:
            return ""
        labels = [_ORDINALS.get(number, str(number)) for number in ruled]
        joined = ", ".join(labels[:-1]) + " and " + labels[-1] if len(labels) > 1 else labels[0]
        return f"; rules the {joined} {'house' if len(labels) == 1 else 'houses'}"

    shared_context = []
    midheaven_ruler = profile.get("midheaven_ruler") or {}
    midheaven_ruler_name = str(midheaven_ruler.get("name") or "") if isinstance(midheaven_ruler, dict) else ""
    if profile.get("midheaven_sign"):
        shared_context.append(
            f"Midheaven in {profile['midheaven_sign']}; sign ruler "
            + (placement(midheaven_ruler_name) if midheaven_ruler_name else "unavailable") + "."
        )
    else:
        shared_context.append("Midheaven sign unavailable.")

    tenth = profile.get("tenth_house") or {}
    tenth_ruler = tenth.get("ruler") or {} if isinstance(tenth, dict) else {}
    tenth_ruler_name = str(tenth_ruler.get("name") or "") if isinstance(tenth_ruler, dict) else ""
    if profile.get("house_data_available") and isinstance(tenth, dict) and tenth.get("sign"):
        shared_context.append(
            f"10th house starts in {tenth['sign']}; its ruler "
            + (placement(tenth_ruler_name) if tenth_ruler_name else "unavailable") + "."
        )
    else:
        shared_context.append("10th-house sign and ruler unavailable from reliable house data.")

    for name in ("Sun", "Saturn", "Jupiter", "Mars"):
        if name in bodies:
            shared_context.append(placement(name) + ruled_houses(name) + ".")

    angular_planets = [
        name for name in ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto")
        if name in bodies
        and str(bodies[name].get("house") or "").isdigit()
        and int(bodies[name]["house"]) in {1, 4, 7, 10}
    ]
    if not profile.get("house_data_available"):
        shared_context.append("Angular planets not assessed because reliable house data is unavailable.")
    elif angular_planets:
        shared_context.append("Angular planets (houses 1, 4, 7 or 10): " + "; ".join(placement(name) for name in angular_planets) + ".")
    else:
        shared_context.append("No listed planet occupies angular houses 1, 4, 7 or 10.")

    raw_contacts = [*(chart.get("aspects") or []), *(story.get("angle_aspects") or [])]
    contacts: List[Dict[str, Any]] = []
    seen = set()
    for item in raw_contacts:
        if not isinstance(item, dict):
            continue
        first, second = str(item.get("p1") or ""), str(item.get("p2") or "")
        aspect_type = str(item.get("type") or "").casefold()
        try:
            orb = float(item.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not first or not second or not aspect_type or not isfinite(orb) or orb < 0:
            continue
        key = (frozenset((first, second)), aspect_type)
        if key in seen:
            continue
        seen.add(key)
        contacts.append({
            "p1": first,
            "p2": second,
            "type": aspect_type,
            "orb": orb,
            "label": f"{first} {aspect_type} {second}",
            "display": f"{first} {aspect_type.title()} {second}, orb {orb:.2f} degrees",
        })

    results = []
    for spec in WESTERN_CAREER_PATH_SPECS:
        focus_names = set(spec["focus"])
        relevant_names = set(focus_names)
        if spec.get("include_midheaven"):
            relevant_names.add("Midheaven")
        house_links = [house_link(number) for number in spec["houses"]]
        for number in spec["houses"]:
            ruler = house_record(number).get("ruler") or {}
            if isinstance(ruler, dict) and ruler.get("name"):
                relevant_names.add(str(ruler["name"]))

        route_contacts = []
        for item in contacts:
            endpoints = {item["p1"], item["p2"]}
            if endpoints.issubset(focus_names):
                priority = 0
            elif spec.get("include_midheaven") and "Midheaven" in endpoints:
                priority = 0
            elif endpoints.issubset(relevant_names):
                priority = 1
            elif endpoints & focus_names:
                priority = 2
            else:
                continue
            route_contacts.append((priority, item))
        route_contacts.sort(key=lambda value: (value[0], value[1]["orb"]))
        examples = []
        for group in (_COOPERATIVE_ASPECTS, _ADJUSTMENT_ASPECTS):
            selected = next((item for _priority, item in route_contacts if item["type"] in group), None)
            if selected:
                examples.append(selected)
        if not examples and route_contacts:
            examples.append(route_contacts[0][1])

        placements = [placement(name) for name in spec["focus"]]
        if spec.get("include_midheaven"):
            midheaven_sign = profile.get("midheaven_sign")
            placements.append(
                f"Midheaven in {midheaven_sign}" if midheaven_sign
                else "Midheaven sign unavailable"
            )
        results.append({
            **spec,
            "shared_context": shared_context,
            "placements": placements,
            "house_links": house_links,
            "contacts": examples,
            "contact_note": (
                "Examples are selected because they touch a listed planet or the relevant angle. "
                "A repeated contact is shared chart context, not a route score."
            ),
        })
    return results


def western_career_path_overview_context(
    forecast: Dict[str, Any], report: Dict[str, Any]
) -> Dict[str, Any]:
    """Return chart evidence for a balanced support/qualification summary."""
    paths = western_career_path_context(forecast, report)
    if not paths:
        return {}

    contacts_by_key: Dict[tuple, Dict[str, Any]] = {}
    for path in paths:
        for item in path.get("contacts") or []:
            key = (frozenset((item["p1"], item["p2"])), item["type"])
            contacts_by_key[key] = item

    story = report.get("career_story") or {}
    for item in story.get("angle_aspects") or []:
        if not isinstance(item, dict):
            continue
        first, second = str(item.get("p1") or ""), str(item.get("p2") or "")
        aspect_type = str(item.get("type") or "").casefold()
        try:
            orb = float(item.get("orb"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not first or not second or not aspect_type or not isfinite(orb) or orb < 0:
            continue
        key = (frozenset((first, second)), aspect_type)
        contacts_by_key[key] = {
            "p1": first, "p2": second, "type": aspect_type, "orb": orb,
            "label": f"{first} {aspect_type} {second}",
            "display": f"{first} {aspect_type.title()} {second}, orb {orb:.2f} degrees",
        }

    cooperative = sorted(
        (item for item in contacts_by_key.values() if item["type"] in _COOPERATIVE_ASPECTS),
        key=lambda item: item["orb"],
    )[:4]
    qualifying = sorted(
        (item for item in contacts_by_key.values() if item["type"] in _ADJUSTMENT_ASPECTS),
        key=lambda item: item["orb"],
    )[:4]
    house_links = list(dict.fromkeys(
        text for path in paths for text in path.get("house_links") or []
    ))
    shared_context = list(dict.fromkeys(paths[0].get("shared_context") or []))
    evidence_labels = [
        *shared_context,
        *house_links,
        *(item["label"] for item in cooperative),
        *(item["label"] for item in qualifying),
    ]
    return {
        "source": {
            "shared_career_context": shared_context,
            "career_house_links": house_links,
            "supportive_contacts": [item["label"] for item in cooperative],
            "qualifying_contacts": [item["label"] for item in qualifying],
            "interpretive_limits": (
                "Trines and sextiles are presented as more cooperative links; squares, oppositions and quincunxes as themes needing adjustment. "
                "These are symbolic connections, not a rating of career aptitude or a prediction."
            ),
        },
        "supportive_contacts": cooperative,
        "qualifying_contacts": qualifying,
        "evidence_labels": evidence_labels,
    }
