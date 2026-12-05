"""Optional, dated symbolic practices selected from calculated transit pressure.

These editorial suggestions do not strengthen a planet, change a label, or
claim to cure a condition. The devotional names are traditional; the short
practices and secular alternatives are product wording, not quoted scripture.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List


MONTHLY_REMEDY_VERSION = "career-monthly-remedies-1.0.0"
DEVOTIONAL_REFERENCE = "https://sanskritdocuments.org/doc_z_misc_navagraha/navagrahastotram.html"
_PRACTICES = {
    "Sun": ("Surya", "Sunday", "offer quiet help without seeking recognition", "authority and recognition"),
    "Moon": ("Chandra", "Monday", "set aside a few quiet minutes before responding to a difficult conversation", "changing needs and responses"),
    "Mars": ("Mangala", "Tuesday", "pause before an argument and choose a calm response", "urgency and conflict"),
    "Mercury": ("Budha", "Wednesday", "spend a few minutes in quiet reading or careful writing", "communication and judgment"),
    "Jupiter": ("Brihaspati", "Thursday", "share learning freely with someone who needs help", "expectations, learning and guidance"),
    "Venus": ("Shukra", "Friday", "make a small gesture of kindness without expecting anything in return", "agreements and relationships"),
    "Saturn": ("Shani", "Saturday", "offer a small act of service to an older person or someone doing demanding work", "patience, duty and sustained effort"),
    "Rahu": ("Rahu", None, "sit quietly and let an urgent wish pass before acting on it", "restlessness and unfamiliar situations"),
    "Ketu": ("Ketu", None, "spend a few quiet minutes reconnecting with what matters to you", "detachment and changing priorities"),
}


def month_remedies(month: Dict[str, Any], monthly: Dict[str, Any], enabled: bool) -> List[Dict[str, Any]]:
    if not enabled:
        return []
    evidence = {item["id"]: item for item in monthly.get("evidence") or []}
    selected: Dict[str, List[Dict[str, Any]]] = {}
    for identity in month.get("evidence_ids") or []:
        item = evidence[identity]
        if item.get("theme") == "review" and item.get("transit_body"):
            selected.setdefault(item["transit_body"], []).append(item)
    result = []
    for body, contacts in selected.items():
        # A body can aspect several career targets on the same dates. Each
        # distinct interval is explained once; all source IDs are retained.
        intervals = []
        for left, right in sorted({(max(month["start_date"], c["start_date"]), min(month["end_date"], c["end_date"])) for c in contacts}):
            if intervals and left <= (date.fromisoformat(intervals[-1][1]) + timedelta(days=1)).isoformat():
                intervals[-1] = (intervals[-1][0], max(intervals[-1][1], right))
            else:
                intervals.append((left, right))
        dates = "; ".join(left if left == right else left + " to " + right for left, right in intervals)
        if monthly.get("system") == "vedic" and body in _PRACTICES:
            deity, weekday, alternative, theme = _PRACTICES[body]
            practice = ("On " + weekday + "s within these dates" if weekday else "Within these dates")
            practice += ", if it fits your beliefs, read or recite a prayer to " + deity + "."
            alternative = "A non-religious alternative is to " + alternative + "."
        else:
            theme = {"Saturn": "patience and responsibility", "Jupiter": "expectations and growth",
                     "Uranus": "change and restlessness", "Neptune": "uncertainty and idealisation",
                     "Pluto": "control and deep change"}.get(body, "the pressure described in this contact")
            practice = "During these dates, take a few quiet minutes to reflect on " + theme + ". Write down one response you can choose deliberately."
            alternative = "This is a reflective practice associated with the planet's theme."
        result.append({
            "id": "monthly:remedy:" + str(month["index"]) + ":" + body.lower(),
            "planet": body, "dates": dates,
            "reason": body + " shows a demanding career contact during " + dates + ". The practice focuses on " + theme + ".",
            "practice": practice, "alternative": alternative,
            "evidence_ids": [item["id"] for item in contacts],
        })
    return result


def add_monthly_remedies(monthly: Dict[str, Any], enabled: bool) -> None:
    monthly["remedy_method_version"] = MONTHLY_REMEDY_VERSION
    monthly["remedies_enabled"] = bool(enabled)
    monthly["remedy_note"] = "Remedies are optional symbolic practices. They do not change the transit label or promise a career result."
    for month in monthly.get("months") or []:
        month["remedies"] = month_remedies(month, monthly, enabled)
        month["remedy_status"] = "not_requested" if not enabled else "suggested" if month["remedies"] else "no_targeted_remedy"


def validate_monthly_remedies(monthly: Dict[str, Any]) -> None:
    if not monthly.get("remedy_method_version"):
        return  # Stored reports before this additive feature.
    if monthly["remedy_method_version"] != MONTHLY_REMEDY_VERSION:
        raise ValueError("Monthly remedies use an unsupported method version.")
    for month in monthly.get("months") or []:
        expected = month_remedies(month, monthly, monthly.get("remedies_enabled", False))
        status = "not_requested" if not monthly.get("remedies_enabled") else "suggested" if expected else "no_targeted_remedy"
        if month.get("remedies") != expected or month.get("remedy_status") != status:
            raise ValueError("Monthly remedies disagree with the dated transit evidence.")
