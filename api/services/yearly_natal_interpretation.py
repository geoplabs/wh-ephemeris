"""Chart-grounded interpretation profile for Section 02 of yearly reports.

This module turns already-calculated natal positions, aspects, houses, and
selected transit contacts into reusable, evidence-linked reading material. It
does not calculate astrology or infer missing placements.
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from .yearly_interpretation_layer import (
    SECTION02_MAX_TRANSITS_PER_MONTH,
    SECTION02_TOP_TRANSIT_LIMIT,
    calculated_event_window_days,
    canonical_event_id,
    canonical_event_key,
    verified_exact_contact_time,
)


PLANET_THEMES = {
    "sun": "purpose, agency, and identity",
    "moon": "emotional needs and instinctive responses",
    "mercury": "thinking, communication, and learning",
    "venus": "relationships, values, and cooperation",
    "mars": "initiative, effort, and assertion",
    "jupiter": "growth, learning, and wider aims",
    "saturn": "responsibility, structure, and limits",
    "uranus": "independence, change, and experimentation",
    "neptune": "imagination, ideals, and boundaries",
    "pluto": "deep change, control, and renewal",
    "chiron": "sensitive learning and repair",
    "truenode": "growth through unfamiliar experience",
    "meannode": "growth through unfamiliar experience",
    "northnode": "growth through unfamiliar experience",
    "southnode": "familiar patterns and release",
    "ascendant": "self-presentation and approach",
    "midheaven": "public direction and reputation",
    "mc": "public direction and reputation",
}

PLANET_WEIGHTS = {
    "sun": 5.0, "moon": 5.0, "mercury": 4.0, "venus": 4.0, "mars": 4.0,
    "jupiter": 3.2, "saturn": 3.2, "uranus": 2.3, "neptune": 2.0,
    "pluto": 2.2, "chiron": 1.0, "truenode": 0.7, "meannode": 0.7,
    "northnode": 0.7, "southnode": 0.7,
}

SIGN_RULERS = {
    "Aries": "Mars", "Taurus": "Venus", "Gemini": "Mercury", "Cancer": "Moon",
    "Leo": "Sun", "Virgo": "Mercury", "Libra": "Venus", "Scorpio": "Mars",
    "Sagittarius": "Jupiter", "Capricorn": "Saturn", "Aquarius": "Saturn",
    "Pisces": "Jupiter",
}

HOUSE_THEMES = {
    1: "identity, approach, and self-direction",
    2: "income, possessions, and personal values",
    3: "communication, learning, and local connections",
    4: "home, family, and foundations",
    5: "creativity, pleasure, and self-expression",
    6: "daily work, routines, and service",
    7: "partnerships, clients, and agreements",
    8: "shared resources, commitments, and change",
    9: "higher learning, travel, and wider perspectives",
    10: "career, responsibility, and public role",
    11: "friends, networks, and long-term aims",
    12: "rest, reflection, and work behind the scenes",
}

SIGN_THEMES = {
    "aries": "initiative and direct action",
    "taurus": "stability and practical values",
    "gemini": "curiosity and exchange of ideas",
    "cancer": "emotional awareness and protection",
    "leo": "creative self-expression and recognition",
    "virgo": "analysis and steady improvement",
    "libra": "cooperation and balance",
    "scorpio": "depth and sustained change",
    "sagittarius": "exploration and broader learning",
    "capricorn": "patience and long-term structure",
    "aquarius": "independence and shared ideals",
    "pisces": "imagination and compassion",
}

ASPECT_GUIDANCE = {
    "conjunction": (
        "focus both functions together",
        "keep their separate needs visible when they compete",
    ),
    "trine": (
        "let the two functions support one another",
        "put the easier flow to deliberate use rather than taking it for granted",
    ),
    "sextile": (
        "offer a cooperative opening between the two functions",
        "the opening still benefits from initiative and follow-through",
    ),
    "square": (
        "turn friction between the two functions into motivation to act",
        "adjust the approach before pressure escalates",
    ),
    "opposition": (
        "make both sides of the issue easier to see",
        "coordinate competing needs instead of reacting from only one side",
    ),
    "quincunx": (
        "encourage flexible problem-solving between unlike needs",
        "expect small, repeated adjustments rather than one final fix",
    ),
}

ASPECT_VERBS = {
    "conjunction": "conjoins",
    "conjunct": "conjoins",
    "opposition": "opposes",
    "opposite": "opposes",
    "square": "squares",
    "trine": "trines",
    "sextile": "sextiles",
    "quincunx": "makes a quincunx to",
    "inconjunct": "makes an inconjunct to",
}

TRANSIT_VERBS = {
    **ASPECT_VERBS,
    "enters": "enters",
}
PROFILE_VERSION = "8"

NATAL_ASPECT_VERBS = {
    "square": "squares",
    "trine": "trines",
    "sextile": "sextiles",
    "opposition": "opposes",
    "quincunx": "forms a quincunx to",
    "inconjunct": "forms an inconjunct to",
}


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _point_key(value: Any) -> str:
    key = _key(value)
    return {"asc": "ascendant", "mc": "midheaven"}.get(key, key)


def _pretty_planet(value: Any) -> str:
    text = str(value or "Chart point").strip()
    return {
        "truenode": "True Node",
        "meannode": "Mean Node",
        "northnode": "North Node",
        "southnode": "South Node",
        "mc": "Midheaven",
        "asc": "Ascendant",
    }.get(_key(text), text)


def _safe_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _section02_timing_quality(item: Dict[str, Any]) -> str:
    """Classify dates only from their recorded timing provenance."""
    if verified_exact_contact_time(item) is not None:
        return "verified_exact"
    provenance = " ".join(str(item.get(key) or "") for key in (
        "timing_method", "date_basis", "contact_timing",
    )).casefold()
    if any(token in provenance for token in ("sampled", "closest_approach", "closest daily", "within_orb")):
        return "sampled_within_orb"
    return "unverified"


def _section02_timing_qualification(item: Dict[str, Any]) -> str:
    quality = _section02_timing_quality(item)
    if quality == "verified_exact":
        return "verified exact contact date"
    if quality == "sampled_within_orb":
        return "sampled within orb; exact contact date not verified"
    return "calculated observation; exact contact date not verified"


def _section02_display_date(item: Dict[str, Any]) -> str:
    """Readable date cell that retains separate exact passes and sample status."""
    def short_date(value: Any) -> str:
        raw = str(value or "")[:10]
        try:
            return datetime.strptime(raw, "%Y-%m-%d").strftime("%d %b").lstrip("0")
        except ValueError:
            return raw

    exact_dates = [str(value)[:10] for value in item.get("exact_pass_dates") or [] if value]
    if exact_dates:
        labels = [short_date(value) for value in exact_dates]
        date_text = ", ".join(labels)
        qualifier = "exact passes" if len(exact_dates) > 1 else "exact"
        return f"{date_text} ({qualifier})"
    date_text = short_date(item.get("date"))
    if _section02_timing_quality(item) == "sampled_within_orb":
        return f"{date_text} (sampled)"
    return f"{date_text} (unverified)"


def _section02_timing_intro(item: Dict[str, Any]) -> str:
    exact_dates = sorted({str(value)[:10] for value in item.get("exact_pass_dates") or [] if value})
    if not exact_dates and _section02_timing_quality(item) == "verified_exact":
        exact_dates = [str(item.get("date") or "")[:10]]
    if len(exact_dates) > 1:
        labels = [_date_label(value) for value in exact_dates]
        pass_list = ", ".join(labels[:-1]) + f" and {labels[-1]}"
        return f"The verified exact passes occur on {pass_list}. "
    if exact_dates:
        return f"Verified exact contact on {_date_label(exact_dates[0])}: "
    date = _date_label(item.get("date"))
    if _section02_timing_quality(item) == "sampled_within_orb":
        return f"Sampled within orb around {date}; exact contact date not verified: "
    return f"Calculated observation on {date}; exact contact date not verified: "


def _section02_timing_sentence(item: Dict[str, Any]) -> str:
    """Render the timing qualification as a complete sentence for house cards."""
    exact_dates = sorted({str(value)[:10] for value in item.get("exact_pass_dates") or [] if value})
    if not exact_dates and _section02_timing_quality(item) == "verified_exact":
        exact_dates = [str(item.get("date") or "")[:10]]
    labels = [_date_label(value) for value in exact_dates if value]
    if len(labels) == 1:
        return f"The verified exact contact occurred on {labels[0]}."
    if len(labels) > 1:
        return f"Verified exact passes occurred on {', '.join(labels[:-1])} and {labels[-1]}."
    date = _date_label(item.get("date"))
    if _section02_timing_quality(item) == "sampled_within_orb":
        return f"The contact was sampled within orb around {date}; its exact date was not verified."
    return f"A calculated observation is listed for {date}; the exact contact date was not verified."


def _date_label(value: Any) -> str:
    raw = str(value or "").strip()[:10]
    try:
        return datetime.strptime(raw, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return raw


def _position_index(chart: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        _key(item.get("name")): item
        for item in chart.get("positions") or []
        if isinstance(item, dict) and item.get("name")
    }


def _angle_index(chart: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result = {}
    for key, item in (chart.get("angles") or {}).items():
        if not isinstance(item, dict):
            continue
        normalized = _key(item.get("name") or key)
        if normalized in {"asc", "ascendant"}:
            result["ascendant"] = item
        elif normalized in {"mc", "midheaven"}:
            result["midheaven"] = item
    return result


def _location(name: Any, positions: Dict[str, Dict[str, Any]], angles: Dict[str, Dict[str, Any]]) -> str:
    normalized = _key(name)
    angle_key = "ascendant" if normalized in {"asc", "ascendant"} else (
        "midheaven" if normalized in {"mc", "midheaven"} else None
    )
    point = angles.get(angle_key) if angle_key else positions.get(normalized)
    if not point:
        return ""
    details = []
    if point.get("sign"):
        details.append(str(point["sign"]))
    if point.get("house") is not None:
        details.append(f"house {point['house']}")
    return f" in {', '.join(details)}" if details else ""


def _house_theme(house: Any, houses: Dict[int, Dict[str, Any]]) -> str:
    try:
        number = int(house)
    except (TypeError, ValueError, OverflowError):
        return ""
    row = houses.get(number) or {}
    return str(row.get("theme") or HOUSE_THEMES.get(number) or "").strip()


def _time_quality(chart: Dict[str, Any]) -> tuple[str, str]:
    if chart.get("time_known") is False:
        return (
            "unknown",
            "Birth time is unknown. Houses and angles are omitted, the chart uses a local-noon reference, and Moon-sensitive interpretations are excluded.",
        )
    precision = str(chart.get("birth_time_precision") or "").casefold().replace("_", " ")
    uncertainty = _safe_float(chart.get("birth_time_uncertainty_minutes")) or 0.0
    if uncertainty > 0 or any(word in precision for word in ("approx", "estimate", "uncertain", "rounded", "range")):
        return (
            "approximate",
            "The supplied birth time is approximate. House and angle placements and contacts to them use that estimate and may shift; degree-sensitive fast-planet contacts may also vary.",
        )
    return (
        "known",
        "House and angle readings use the supplied birth time and selected house system; their precision depends on the accuracy of that time.",
    )


def _ascendant_boundary_note(chart: Dict[str, Any]) -> str:
    """Flag a sign-boundary Ascendant unless the birth time was verified."""
    if chart.get("time_known") is False:
        return ""
    precision = str(chart.get("birth_time_precision") or "").casefold()
    uncertainty = _safe_float(chart.get("birth_time_uncertainty_minutes")) or 0.0
    if precision in {"exact", "verified"} and uncertainty <= 0:
        return ""
    ascendant = (chart.get("angles") or {}).get("ascendant") or {}
    degree = _safe_float(ascendant.get("degree"))
    if degree is None or min(degree, 30.0 - degree) > 1.0:
        return ""
    return (
        "The Ascendant is within one degree of a sign boundary. If the recorded birth time is uncertain, "
        "its sign and house assignments may change; check the birth record before relying on them."
    )


def _activation_contact(
    activation: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
) -> tuple[str, str]:
    """Return a human-readable contact label and grounded reading."""
    transit = _pretty_planet(activation.get("transit_body"))
    target = _pretty_planet(activation.get("natal_body"))
    aspect = str(activation.get("aspect") or "contact").strip().casefold()
    verb = TRANSIT_VERBS.get(aspect)
    if not verb:
        verb = f"forms a {aspect} contact to" if aspect else "contacts"

    house_ingress = _key(target).startswith("house") or aspect == "enters"
    if house_ingress:
        raw_house = activation.get("natal_house")
        match = re.search(r"(\d{1,2})", str(target))
        if raw_house is None and match:
            raw_house = match.group(1)
        try:
            house_number = int(raw_house)
        except (TypeError, ValueError, OverflowError):
            house_number = 0
        theme = _house_theme(house_number, houses)
        contact = f"{transit} enters house {house_number}" if house_number else f"{transit} enters a house"
        reading = (
            f"Transiting {transit} enters house {house_number}, {theme}. "
            f"This brings {PLANET_THEMES.get(_key(transit), 'a new emphasis')} into this life area; use the period to review it rather than assume an outcome."
            if house_number else
            f"A calculated house ingress by transiting {transit}. The house number is unavailable, so no life area is assigned."
        )
        return contact, reading

    if _is_midpoint_activation(activation):
        midpoint = str(activation.get("midpoint_of") or activation.get("natal_body") or "natal")
        pair = re.sub(r"\s+midpoint(?:\s+axis)?$", "", midpoint, flags=re.IGNORECASE)
        is_axis = bool(activation.get("midpoint_axis"))
        midpoint = f"{pair} midpoint axis" if is_axis else f"{pair} midpoint"
        bodies = [part.strip() for part in pair.split("/") if part.strip()]
        themes = [PLANET_THEMES.get(_key(body), "its chart theme") for body in bodies]
        combined = " and ".join(themes) if themes else "combined natal themes"
        contact = f"{transit} {aspect} natal {midpoint}"
        point_label = "midpoint axis" if is_axis else "midpoint"
        reading = (
            f"This is a contact to the calculated {point_label} of {pair}; it brings {combined} together "
            "as one composite point, not as separate contacts to each planet."
        )
        return contact, reading

    target_house = activation.get("natal_house")
    if target_house is None:
        point = positions.get(_key(target))
        target_house = point.get("house") if point else None
    theme = _house_theme(target_house, houses)
    natal_theme = PLANET_THEMES.get(_key(target), "the natal chart theme")
    transit_theme = PLANET_THEMES.get(_key(transit), "a transiting planetary theme")
    angle_themes = {
        "asc": "self-presentation and first impressions",
        "ascendant": "self-presentation and first impressions",
        "mc": "public direction and responsibility",
        "midheaven": "public direction and responsibility",
        "dsc": "partnership expectations and agreements",
        "descendant": "partnership expectations and agreements",
        "ic": "home, privacy, and foundations",
        "imumcoeli": "home, privacy, and foundations",
    }
    angle_theme = angle_themes.get(_point_key(target))
    if angle_theme:
        angle_action = {
            "conjunction": "Name the choice that most needs your attention.",
            "conjunct": "Name the choice that most needs your attention.",
            "square": "Identify one expectation or effort that needs adjustment.",
            "opposition": "Compare both sides before choosing your response.",
            "trine": "Give the easier opening direction with one clear next step.",
            "sextile": "Act deliberately if a practical option appears.",
            "quincunx": "Make a small adjustment rather than forcing a quick resolution.",
            "inconjunct": "Make a small adjustment rather than forcing a quick resolution.",
        }.get(aspect, "Use the contact to clarify one practical priority.")
        contact = f"{transit} {aspect} natal {target}"
        reading = (
            f"Transiting {transit} {verb} your {target}, linking {transit_theme} with {angle_theme}. "
            f"{angle_action}"
        )
        return contact, re.sub(r"\s+", " ", reading).strip()

    aspect_frame = {
        "conjunction": "The conjunction concentrates both themes, so decide which needs your attention first.",
        "conjunct": "The conjunction concentrates both themes, so decide which needs your attention first.",
        "square": "The square points to friction between these themes; identify one expectation or effort that can be adjusted.",
        "opposition": "The opposition brings both sides into view; compare what each requires before choosing a response.",
        "trine": "The trine offers an easier channel between these themes; give it direction through a specific next step.",
        "sextile": "The sextile can support cooperation between these themes when you act on a practical opening.",
        "quincunx": "The quincunx suggests the themes may need small adjustments to work together.",
        "inconjunct": "The inconjunct suggests the themes may need small adjustments to work together.",
    }.get(aspect, "Consider how these two chart themes interact before making a decision.")
    house_clause = ""
    if theme and target_house is not None:
        try:
            target_house_number = int(target_house)
        except (TypeError, ValueError, OverflowError):
            target_house_number = 0
        target_key = _key(target)
        ruled_houses = [
            (number, str(row.get("theme") or HOUSE_THEMES.get(number) or "").strip())
            for number, row in sorted(houses.items())
            if target_key and _key(row.get("ruler")) == target_key
        ][:2]
        placement = f"Your natal {target} is in house {target_house_number}, associated with {theme}"
        if ruled_houses:
            ruler_text = ", ".join(
                f"house {number} ({ruled_theme})" if ruled_theme else f"house {number}"
                for number, ruled_theme in ruled_houses
            )
            placement += f"; it also rules {ruler_text}"
        house_clause = f" {placement}."
    contact = f"{transit} {aspect} natal {target}"
    aspect_frame = {
        "conjunction": "Choose which theme deserves your attention first.",
        "conjunct": "Choose which theme deserves your attention first.",
        "square": "Name one adjustment that could reduce friction.",
        "opposition": "Compare both demands before choosing a response.",
        "trine": "Give the easier channel one clear purpose.",
        "sextile": "Act if a practical opening appears.",
        "quincunx": "Adjust one condition and review whether it helps.",
        "inconjunct": "Adjust one condition and review whether it helps.",
    }.get(aspect, "Choose one practical way to work with these themes.")
    reading = (
        f"Transiting {transit} {verb} your natal {target}. "
        f"This links {transit_theme} with {natal_theme}.{house_clause} {aspect_frame}"
    )
    return contact, re.sub(r"\s+", " ", reading).strip()


def _deduplicate_section02_activation_readings(rows: List[Dict[str, Any]]) -> None:
    """Remove exact repeated chart-context sentences from later contact rows.

    Contact labels, dates, and the rest of each interpretation remain intact;
    this avoids reprinting the same natal placement/rulership explanation when
    several selected transits activate the same natal planet.
    """
    def sentence_key(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()

    seen: set[str] = set()
    for row in rows:
        original = re.sub(r"\s+", " ", str(row.get("reading") or "")).strip()
        if not original:
            continue
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[.!?])\s+", original)
            if sentence.strip()
        ]
        kept = [sentence for sentence in sentences if sentence_key(sentence) not in seen]
        revised = " ".join(kept).strip()
        # A short or malformed remainder is not worth the risk of removing
        # needed context; preserve the generated reading in that case.
        if revised and len(revised.split()) >= 8:
            row["reading"] = revised
        for sentence in sentences:
            key = sentence_key(sentence)
            if key:
                seen.add(key)


def _activation_matches(
    activation: Dict[str, Any],
    *,
    body_names: Iterable[str] = (),
    house_numbers: Iterable[int] = (),
    angle_names: Iterable[str] = (),
) -> bool:
    if _is_midpoint_activation(activation):
        return False
    target = _point_key(activation.get("natal_body"))
    body_keys = {_point_key(name) for name in body_names}
    angle_keys = {_point_key(name) for name in angle_names}
    if target in body_keys | angle_keys:
        return True
    try:
        house = int(activation.get("natal_house"))
    except (TypeError, ValueError, OverflowError):
        house = 0
    if house and house in set(house_numbers):
        return True
    house_match = re.fullmatch(r"house(\d{1,2})", target)
    return bool(house_match and int(house_match.group(1)) in set(house_numbers))


def _is_midpoint_activation(activation: Dict[str, Any]) -> bool:
    return (
        _key(activation.get("natal_point_type")) == "midpoint"
        or "midpoint" in _key(activation.get("natal_body"))
        or "/" in str(activation.get("natal_body") or "")
        or bool(activation.get("midpoint_of"))
    )


def _angle_houses(chart: Dict[str, Any], houses: Dict[int, Dict[str, Any]]) -> Dict[str, int]:
    """Resolve angle-to-house membership from calculated cusp longitudes."""
    result: Dict[str, int] = {}
    cusps = []
    for number, row in houses.items():
        longitude = _safe_float(row.get("cusp_longitude"))
        if longitude is not None:
            cusps.append((number, longitude % 360.0))
    if len(cusps) != 12:
        return result
    cusps.sort(key=lambda item: item[0])
    for angle_name, angle in _angle_index(chart).items():
        longitude = _safe_float(angle.get("longitude"))
        if longitude is None:
            continue
        longitude %= 360.0
        for index, (number, start) in enumerate(cusps):
            end = cusps[(index + 1) % len(cusps)][1]
            span = (end - start) % 360.0
            offset = (longitude - start) % 360.0
            if offset < span or math.isclose(offset, 0.0, abs_tol=1e-7):
                result[angle_name] = number
                break
    return result


def _house_relationship(
    activation: Dict[str, Any],
    house_number: int,
    house: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    angle_houses: Dict[str, int],
) -> tuple[str, str] | None:
    """Return the explicit calculated basis when a contact activates a house."""
    if _is_midpoint_activation(activation):
        return None
    target = _point_key(activation.get("natal_body"))
    aspect = _key(activation.get("aspect"))
    if target.startswith("house") and aspect == "enters":
        match = re.fullmatch(r"house(\d{1,2})", target)
        if match and int(match.group(1)) == house_number:
            return "transit_house_entry", f"transit enters house {house_number}"

    point = positions.get(target)
    if point and point.get("house") is not None:
        try:
            if int(point["house"]) == house_number:
                return "direct_natal_planet", f"direct contact to natal {_pretty_planet(activation.get('natal_body'))} in house {house_number}"
        except (TypeError, ValueError, OverflowError):
            pass

    ruler = _point_key(house.get("ruler"))
    if ruler and target == ruler and point:
        location = _location(ruler, positions, {})
        suffix = location.strip() if location else ""
        return "house_ruler", f"contact to {house.get('ruler')} as ruler of house {house_number}{', placed ' + suffix if suffix else ''}"

    if target in {"ascendant", "midheaven"} and angle_houses.get(target) == house_number:
        return "natal_angle", f"direct contact to the natal {_pretty_planet(target)} located in house {house_number}"
    return None


def _activation_significance(
    item: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    chart_ruler: str | None,
) -> float:
    """Annual Section 02 priority: slower cycles and natal importance lead."""
    transit = _key(item.get("transit_body"))
    target = _point_key(item.get("natal_body"))
    transit_weight = {
        "pluto": 7.0, "neptune": 6.4, "uranus": 6.0, "saturn": 5.7,
        "jupiter": 5.5, "mars": 3.1, "venus": 2.8, "mercury": 2.6,
        "sun": 2.3, "truenode": 2.3, "northnode": 2.3, "meannode": 2.1,
        "southnode": 1.8, "moon": 0.2,
    }.get(transit, 1.5)
    target_weight = {
        "ascendant": 5.0, "midheaven": 5.0, "sun": 4.8, "moon": 4.4,
        "saturn": 3.5, "jupiter": 3.4, "mars": 3.2, "venus": 3.0,
        "mercury": 3.0, "uranus": 2.8, "neptune": 2.6, "pluto": 2.8,
    }.get(target, 2.0)
    point = positions.get(target)
    if point:
        try:
            if int(point.get("house")) in {1, 4, 7, 10}:
                target_weight += 0.8
        except (TypeError, ValueError, OverflowError):
            pass
    if chart_ruler and target == _point_key(chart_ruler):
        target_weight += 0.8
    aspect = _key(item.get("aspect"))
    aspect_weight = {
        "conjunction": 1.0, "conjunct": 1.0, "opposition": 0.9,
        "square": 0.88, "trine": 0.78, "sextile": 0.66,
        "quincunx": 0.5, "inconjunct": 0.5,
    }.get(aspect, 0.4)
    orb = _safe_float(item.get("orb"))
    precision_weight = 1.0 if orb is None else 0.92 + 0.16 * (1.0 - min(max(orb, 0.0), 5.0) / 5.0)
    score = (transit_weight + target_weight) * aspect_weight * precision_weight
    window_days = calculated_event_window_days(item)
    if window_days is not None:
        # A measured contact window adds a modest annual relevance bonus;
        # exactness remains a separate contact-strength consideration.
        duration_bonus = min(1.0, math.log1p(window_days) / math.log1p(90.0))
        score += duration_bonus * 0.75
    if _is_midpoint_activation(item):
        score *= 0.88
    return score


SECTION02_VERIFIED_CONTACT_MIN_RELATIVE_SIGNIFICANCE = 0.70


def _best_relevant_activation(
    activations: List[Dict[str, Any]],
    positions: Dict[str, Dict[str, Any]],
    chart_ruler: str | None = None,
) -> Dict[str, Any] | None:
    """Prefer a verified exact date when it remains materially relevant.

    A verified crossing can be more useful to a reader than the strongest
    sampled-within-orb observation. It should not, however, displace a much
    more significant activation simply because its timestamp is exact. Exact
    candidates within 70% of the strongest relevance score are treated as
    comparably relevant and preferred for the dated explanation.
    """
    scored = [
        (_activation_significance(item, positions, chart_ruler), item)
        for item in activations
        if isinstance(item, dict)
    ]
    if not scored:
        return None
    strongest = max(score for score, _ in scored)
    exact = [
        (score, item)
        for score, item in scored
        if _section02_timing_quality(item) == "verified_exact"
        and score >= strongest * SECTION02_VERIFIED_CONTACT_MIN_RELATIVE_SIGNIFICANCE
    ]
    pool = exact or scored
    return max(
        pool,
        key=lambda row: (row[0], str(row[1].get("date") or "")),
    )[1]


def _section02_contact_family(item: Dict[str, Any]) -> tuple[str, str, str, str, str]:
    """Identify repeat passes of the same calculated transit contact."""
    transit = _key(item.get("transit_body"))
    target = _point_key(item.get("canonical_natal_body") or item.get("natal_body"))
    aspect = _key(item.get("aspect"))
    aspect = {
        "conj": "conjunction", "conjunct": "conjunction",
        "opp": "opposition", "inconj": "quincunx", "inconjunct": "quincunx",
    }.get(aspect, aspect)
    point_type = _key(item.get("natal_point_type"))
    midpoint = _key(item.get("midpoint_of"))
    if _is_midpoint_activation(item) and not point_type:
        point_type = "midpoint"
    return transit, target, aspect, point_type, midpoint


def _select_section02_transits(
    activations: List[Dict[str, Any]],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    *,
    limit: int = SECTION02_TOP_TRANSIT_LIMIT,
) -> List[Dict[str, Any]]:
    """Select distinctive annual contacts, de-emphasizing short-lived repeats."""
    asc = angles.get("ascendant") or {}
    chart_ruler = SIGN_RULERS.get(str(asc.get("sign") or ""))
    families: Dict[tuple[str, str, str, str, str], List[Dict[str, Any]]] = {}
    seen = set()
    for item in activations:
        if not isinstance(item, dict):
            continue
        identity = (
            str(item.get("date") or ""), _key(item.get("transit_body")),
            _key(item.get("canonical_natal_body") or item.get("natal_body")),
            _key(item.get("aspect")),
        )
        if identity in seen:
            continue
        seen.add(identity)
        # Daily Moon contacts help contextualize a period, but do not define an
        # annual chart-reference shortlist.
        if _key(item.get("transit_body")) == "moon":
            continue
        families.setdefault(_section02_contact_family(item), []).append(item)

    # Treat a contact family as one annual item. Keep all verified exact passes
    # as dated evidence; if exact passes are unavailable, retain only the
    # closest observed sample so repeated in-orb samples do not crowd the list.
    candidates = []
    for family_rows in families.values():
        exact_rows = [
            item for item in family_rows
            if _section02_timing_quality(item) == "verified_exact"
        ]
        if exact_rows:
            exact_by_date: Dict[str, Dict[str, Any]] = {}
            for item in exact_rows:
                date = str(item.get("date") or "")
                previous = exact_by_date.get(date)
                item_score = abs(_safe_float(item.get("score")) or 0.0)
                previous_score = abs(_safe_float(previous.get("score")) or 0.0) if previous else -1.0
                if previous is None or item_score > previous_score:
                    exact_by_date[date] = item
            pass_dates = sorted(date for date in exact_by_date if date)
            representative = dict(exact_by_date[pass_dates[0]]) if pass_dates else dict(exact_rows[0])
            representative["exact_pass_dates"] = pass_dates
            representative["date_qualification"] = "verified exact contact date"
            representative["timing_quality"] = "verified_exact"
            family_significance = max(
                _activation_significance(item, positions, chart_ruler)
                for item in exact_rows
            )
        else:
            def sample_quality(item: Dict[str, Any]) -> tuple[float, float, str]:
                orb = _safe_float(item.get("orb"))
                score = _safe_float(item.get("score")) or 0.0
                return (
                    orb if orb is not None else math.inf,
                    -abs(score),
                    str(item.get("date") or ""),
                )

            representative = dict(min(family_rows, key=sample_quality))
            representative["exact_pass_dates"] = []
            representative["date_qualification"] = _section02_timing_qualification(representative)
            representative["timing_quality"] = _section02_timing_quality(representative)
            family_significance = max(
                _activation_significance(item, positions, chart_ruler)
                for item in family_rows
            )
        representative["display_date"] = _section02_display_date(representative)
        candidates.append((family_significance, representative))

    selected: List[Dict[str, Any]] = []
    month_counts: Dict[str, int] = {}
    transit_counts: Dict[str, int] = {}
    target_counts: Dict[str, int] = {}
    family_counts: Dict[tuple[str, str, str, str, str], int] = {}
    remaining = list(candidates)
    while remaining and len(selected) < limit:
        # Enforce the monthly preference when alternatives exist. If every
        # remaining event is in an already-full month, relax it so the
        # reference list does not become shorter than its available evidence.
        month_eligible = [
            row for row in remaining
            if month_counts.get(str(row[1].get("date") or "")[:7], 0)
            < SECTION02_MAX_TRANSITS_PER_MONTH
        ]
        eligible = month_eligible or remaining

        # Prefer a new transit-to-natal contact family before selecting a
        # second exact pass of a contact already represented. Repeated passes
        # remain eligible when fewer than the requested number of distinct
        # contacts exist.
        distinct_families = [
            row for row in eligible
            if family_counts.get(_section02_contact_family(row[1]), 0) == 0
        ]
        if distinct_families:
            eligible = distinct_families

        # An annual reference should not fill its remaining slots with brief
        # Sun, Mercury, Venus or Mars contacts while distinct slower contacts
        # are available. Keep those brief contacts eligible when the year has
        # too little slower evidence to fill the list.
        fast_bodies = {"sun", "mercury", "venus", "mars"}
        selected_fast = sum(
            _key(row.get("transit_body")) in fast_bodies for row in selected
        )
        if selected_fast >= 2:
            slower = [
                row for row in eligible
                if _key(row[1].get("transit_body")) not in fast_bodies
            ]
            if slower:
                eligible = slower

        ranked = []
        for base_score, item in eligible:
            month = str(item.get("date") or "")[:7]
            transit = _key(item.get("transit_body"))
            target = _key(item.get("canonical_natal_body") or item.get("natal_body"))
            family = _section02_contact_family(item)
            diversity_adjusted = base_score / (
                1.0 + 0.35 * month_counts.get(month, 0)
                + 0.28 * transit_counts.get(transit, 0)
                + 0.18 * target_counts.get(target, 0)
                + 0.5 * family_counts.get(family, 0)
            )
            ranked.append((diversity_adjusted, base_score, str(item.get("date") or ""), item))
        if not ranked:
            break
        _, _, _, chosen = max(ranked, key=lambda row: (row[0], row[1], row[2]))
        selected.append(chosen)
        month_counts[str(chosen.get("date") or "")[:7]] = month_counts.get(str(chosen.get("date") or "")[:7], 0) + 1
        transit_key = _key(chosen.get("transit_body"))
        transit_counts[transit_key] = transit_counts.get(transit_key, 0) + 1
        target_key = _key(chosen.get("canonical_natal_body") or chosen.get("natal_body"))
        target_counts[target_key] = target_counts.get(target_key, 0) + 1
        family = _section02_contact_family(chosen)
        family_counts[family] = family_counts.get(family, 0) + 1
        remaining = [row for row in remaining if row[1] is not chosen]
    return selected


def _collapse_section02_house_contacts(
    matching: List[tuple[Dict[str, Any], tuple[str, str]]],
) -> List[tuple[Dict[str, Any], tuple[str, str]]]:
    """Keep one evidence row per contact family while retaining exact pass dates."""
    families: Dict[tuple[str, str, str, str, str], List[tuple[Dict[str, Any], tuple[str, str]]]] = {}
    for item, relation in matching:
        families.setdefault(_section02_contact_family(item), []).append((item, relation))

    collapsed = []
    for rows in families.values():
        exact_rows = [
            pair for pair in rows
            if _section02_timing_quality(pair[0]) == "verified_exact"
        ]
        if exact_rows:
            by_date = {str(item.get("date") or ""): (item, relation) for item, relation in exact_rows}
            exact_dates = sorted(date for date in by_date if date)
            representative, relation = by_date[exact_dates[0]] if exact_dates else exact_rows[0]
            representative = dict(representative)
            representative["exact_pass_dates"] = exact_dates
            representative["timing_quality"] = "verified_exact"
            representative["date_qualification"] = "verified exact contact date"
        else:
            def sample_key(pair: tuple[Dict[str, Any], tuple[str, str]]) -> tuple[float, float, str]:
                item = pair[0]
                orb = _safe_float(item.get("orb"))
                score = _safe_float(item.get("score")) or 0.0
                return (
                    orb if orb is not None else math.inf,
                    -abs(score),
                    str(item.get("date") or ""),
                )

            representative, relation = min(rows, key=sample_key)
            representative = dict(representative)
            representative["exact_pass_dates"] = []
            representative["timing_quality"] = _section02_timing_quality(representative)
            representative["date_qualification"] = _section02_timing_qualification(representative)
        representative["display_date"] = _section02_display_date(representative)
        collapsed.append((representative, relation))
    return collapsed


def _house_activation_reading(
    activation: Dict[str, Any],
    house_number: int,
    theme: str,
    relationship: str,
) -> str:
    transit = _pretty_planet(activation.get("transit_body"))
    target = _pretty_planet(activation.get("natal_body"))
    aspect = str(activation.get("aspect") or "contact").strip().casefold()
    transit_theme = PLANET_THEMES.get(_key(activation.get("transit_body")), "a transiting theme")
    target_theme = PLANET_THEMES.get(_key(activation.get("natal_body")), "a natal chart theme")
    # Keep the practical close tied to the specific house topic. Aspect-only
    # advice made every house card sound alike and added little for the reader.
    action_by_house = {
        1: "choose which priority should guide your next step",
        2: "check the costs and resources this choice would require",
        3: "confirm what was agreed before replying or sharing details",
        4: "agree on one practical household arrangement before changing plans",
        5: "give one creative or personal project a manageable scope",
        6: "compare the workload with the time available for routine and rest",
        7: "clarify shared responsibilities and terms before committing",
        8: "check how shared obligations are assigned and documented",
        9: "review the time, cost, and support behind a learning or travel plan",
        10: "define the responsibility and support expected in a public role",
        11: "choose one shared aim and agree on a practical next step",
        12: "protect time for reflection and decide what can reasonably wait",
    }
    action = action_by_house.get(
        int(house_number), "check the practical requirements before making a commitment",
    )
    if aspect in {"square", "opposition", "quincunx", "inconjunct"}:
        # The practical action itself communicates the caution. Lowercase it
        # because it follows a comma in the rendered sentence.
        action = action[:1].lower() + action[1:]
    elif aspect in {"trine", "sextile"}:
        action = f"use the opening to {action}"
    relationship_lower = str(relationship or "").strip()
    ingress = bool(re.search(r"\btransit enters house\b", relationship_lower, re.IGNORECASE))
    direct = re.search(
        r"direct contact to natal (.+?) in house (\d+)", relationship_lower,
        re.IGNORECASE,
    )
    ruler = re.search(
        r"contact to (.+?) as ruler of house (\d+)(?:, placed (.+))?",
        relationship_lower,
        re.IGNORECASE,
    )
    angle = re.search(
        r"direct contact to the natal (.+?) located in house (\d+)",
        relationship_lower,
        re.IGNORECASE,
    )
    if ingress:
        contact_sentence = f"Transiting {transit} enters house {int(house_number)}."
        basis_sentence = f"This is a direct entry into the house of {theme.casefold()}."
    else:
        verb = TRANSIT_VERBS.get(aspect, f"forms a {aspect} contact to")
        contact_sentence = f"Transiting {transit} {verb} your natal {target}."
        if direct:
            basis_sentence = (
                f"The direct contact activates your natal {direct.group(1)} in house {int(house_number)}."
            )
        elif ruler:
            ruler_name = _pretty_planet(ruler.group(1))
            ruler_location = f", placed {ruler.group(3)}" if ruler.group(3) else ""
            basis_sentence = (
                f"It reaches house {int(house_number)} through its ruler, {ruler_name}{ruler_location}."
            )
        elif angle:
            basis_sentence = (
                f"It directly activates your natal {angle.group(1)} in house {int(house_number)}."
            )
        else:
            basis_sentence = f"The calculated relationship connects this contact with house {int(house_number)}."
    if _key(activation.get("transit_body")) == _key(activation.get("natal_body")):
        connection_sentence = (
            f"This brings {target_theme} into the house themes of {theme.casefold()}."
        )
    else:
        connection_sentence = (
            f"This links {transit_theme} with {target_theme} through the house themes of {theme.casefold()}."
        )
    return " ".join((
        _section02_timing_sentence(activation),
        contact_sentence,
        basis_sentence,
        connection_sentence,
        f"For {theme.casefold()}, {action}.",
    ))


def _related_2027_text(
    activations: List[Dict[str, Any]],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
    *,
    body_names: Iterable[str] = (),
    house_numbers: Iterable[int] = (),
    angle_names: Iterable[str] = (),
) -> str:
    related = [
        item for item in activations
        if _activation_matches(
            item, body_names=body_names, house_numbers=house_numbers, angle_names=angle_names
        )
    ]
    if not related:
        return (
            "These natal factors remain background context; no selected 2027 contact directly activates them."
        )
    body_keys = {_point_key(name) for name in body_names}
    angle_keys = {_point_key(name) for name in angle_names}
    direct = [
        item for item in related
        if _point_key(item.get("natal_body")) in body_keys | angle_keys
    ]
    ascendant = angles.get("ascendant") or {}
    chart_ruler = SIGN_RULERS.get(str(ascendant.get("sign") or ""))
    selected = _best_relevant_activation(direct or related, positions, chart_ruler)
    if selected is None:
        return "These natal factors remain background context; no selected 2027 contact directly activates them."
    transit = _pretty_planet(selected.get("transit_body"))
    target = _pretty_planet(selected.get("natal_body"))
    aspect = str(selected.get("aspect") or "contact").casefold()
    verb = TRANSIT_VERBS.get(aspect, f"forms a {aspect} contact to")
    location = _location(target, positions, angles)
    if direct:
        if _is_midpoint_activation(selected):
            target = str(selected.get("natal_body") or "a natal midpoint")
            return (
                f"{_section02_timing_intro(selected)}transiting {transit} {verb} the natal {target}; "
                "this brings the midpoint's combined themes into the year's timing."
            )
        target_theme = PLANET_THEMES.get(_key(target), "this natal point's theme")
        if len(body_keys) > 1 and _point_key(target) in body_keys:
            return (
                f"{_section02_timing_intro(selected)}transiting {transit} {verb} natal {target}{location}, "
                f"activating the {target} component of this multi-planet natal pattern."
            )
        return (
            f"{_section02_timing_intro(selected)}transiting {transit} {verb} natal {target}{location}, "
            f"directly activating {target_theme}."
        )
    house_number = selected.get("natal_house")
    theme = _house_theme(house_number, houses)
    return (
        f"{_section02_timing_intro(selected)}{transit} {aspect} natal {target} brings "
        f"{theme or 'this life area'} into the dated forecast."
    )


def _aspect_2027_relevance(
    activations: List[Dict[str, Any]],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    point_names: Iterable[str],
) -> str:
    point_keys = {_point_key(name) for name in point_names}
    direct = [item for item in activations if _point_key(item.get("natal_body")) in point_keys]
    if not direct:
        return "No selected 2027 contact directly reaches either point in this aspect."
    ascendant = angles.get("ascendant") or {}
    chart_ruler = SIGN_RULERS.get(str(ascendant.get("sign") or ""))
    event = _best_relevant_activation(direct, positions, chart_ruler)
    if event is None:
        return "No selected 2027 contact directly reaches either point in this aspect."
    transit = _pretty_planet(event.get("transit_body"))
    aspect = str(event.get("aspect") or "contact").casefold()
    target = _pretty_planet(event.get("natal_body"))
    verb = TRANSIT_VERBS.get(aspect, f"forms a {aspect} contact to")
    return (
        f"{_section02_timing_intro(event)}transiting {transit} {verb} natal {target}"
        f"{_location(target, positions, angles)}; this brings one side of the natal pattern into the year's timing."
    )


def _aspect_readings(
    chart: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
    activations: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    candidates = []
    seen_pairs = set()
    time_sensitive_points = {"moon", "asc", "ascendant", "mc", "midheaven"}
    eligible_aspects = [
        item for item in chart.get("aspects") or []
        if isinstance(item, dict)
        and (
            chart.get("time_known") is not False
            or (
                _key(item.get("p1")) not in time_sensitive_points
                and _key(item.get("p2")) not in time_sensitive_points
            )
        )
    ]
    eligible_aspects.sort(
        key=lambda item: _safe_float(item.get("orb"))
        if _safe_float(item.get("orb")) is not None else math.inf
    )
    # These are the same closest contacts retained in the printed natal-aspect table.
    for aspect in eligible_aspects[:12]:
        p1 = _pretty_planet(aspect.get("p1"))
        p2 = _pretty_planet(aspect.get("p2"))
        k1, k2 = _key(p1), _key(p2)
        if not p1 or not p2 or k1 == k2:
            continue
        if chart.get("time_known") is False and (
            k1 in {"moon", "ascendant", "midheaven", "mc"}
            or k2 in {"moon", "ascendant", "midheaven", "mc"}
        ):
            continue
        kind = str(aspect.get("type") or "").strip().casefold()
        if kind not in ASPECT_GUIDANCE:
            continue
        orb = _safe_float(aspect.get("orb"))
        if orb is None or orb < 0:
            continue
        pair_key = tuple(sorted((k1, k2)))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)
        weight = PLANET_WEIGHTS.get(k1, 1.0) + PLANET_WEIGHTS.get(k2, 1.0)
        importance_score = weight / (1.0 + orb)
        candidates.append((importance_score, orb, aspect, p1, p2, kind))

    candidates.sort(key=lambda item: (-item[0], item[1], _key(item[3]), _key(item[4])))
    results = []
    for _, orb, raw, p1, p2, kind in candidates[:3]:
        strength, challenge = ASPECT_GUIDANCE[kind]
        relevance = _aspect_2027_relevance(activations, positions, angles, (p1, p2))
        aspect_title = f"{p1} {kind.title()} {p2} (orb {orb:.2f} deg)"
        p1_location = _location(p1, positions, angles)
        p2_location = _location(p2, positions, angles)
        if kind == "conjunction":
            location_text = f"{p1}{p1_location} and {p2}{p2_location} are conjunct."
        else:
            verb = NATAL_ASPECT_VERBS.get(kind, f"forms a {kind} aspect to")
            location_text = f"{p1}{p1_location} {verb} {p2}{p2_location}."
        p1_theme = PLANET_THEMES.get(_key(p1), "its chart function")
        p2_theme = PLANET_THEMES.get(_key(p2), "its chart function")
        interpretation = (
            f"{location_text} This natal link connects {p1_theme} with {p2_theme}. "
            f"It can {strength}. To work with this pattern, {challenge}."
        )
        results.append({
            "title": aspect_title,
            "p1": p1,
            "p2": p2,
            "aspect": kind,
            "orb": round(orb, 2),
            "strength": strength,
            "challenge": challenge,
            "interpretation": interpretation,
            "2027_relevance": relevance,
            "reading": f"{interpretation} 2027 link: {relevance}",
        })
    return results


def _signature(
    key: str,
    title: str,
    natal_pattern: str,
    activations: List[Dict[str, Any]],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
    *,
    body_names: Iterable[str] = (),
    house_numbers: Iterable[int] = (),
    angle_names: Iterable[str] = (),
) -> Dict[str, Any]:
    return {
        "key": key,
        "title": title,
        "natal_pattern": natal_pattern,
        "why_it_matters_in_2027": _related_2027_text(
            activations, positions, angles, houses,
            body_names=body_names, house_numbers=house_numbers,
            angle_names=angle_names,
        ),
        "source_bodies": [_pretty_planet(name) for name in body_names],
        "source_houses": sorted(set(house_numbers)),
    }


def _natal_relationship_signature_title(p1: str, p2: str) -> str:
    """Name the two calculated natal functions instead of using a generic aspect label."""
    short_themes = {
        "sun": "identity", "moon": "feelings", "mercury": "thinking",
        "venus": "values", "mars": "initiative", "jupiter": "growth",
        "saturn": "duty", "uranus": "change", "neptune": "ideals",
        "pluto": "renewal", "chiron": "sensitivity", "truenode": "development",
        "meannode": "development", "northnode": "development", "southnode": "familiar patterns",
        "ascendant": "approach", "midheaven": "public direction", "mc": "public direction",
    }
    left = _pretty_planet(p1)
    right = _pretty_planet(p2)
    left_theme = short_themes.get(_key(p1), "personal priorities")
    right_theme = short_themes.get(_key(p2), "personal priorities")
    return f"{left} / {right}: {left_theme} and {right_theme}"


def _natal_relationship_signature_text(
    aspect: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    *,
    include_house_context: bool = True,
) -> str:
    """Summarize the lived pattern without duplicating the aspect reference card.

    Section 02 uses this for the short natal-signature panel.  The adjacent
    aspect detail remains the place for orb, aspect definition, and the full
    strength/challenge explanation.
    """
    p1 = _pretty_planet(aspect.get("p1"))
    p2 = _pretty_planet(aspect.get("p2"))
    # _aspect_readings emits ``aspect`` while some normalized records use
    # ``type``. Accept either schema so a valid measured aspect does not fall
    # through to the grammatical fallback (for example, "a aspect").
    kind = str(
        aspect.get("type") or aspect.get("aspect") or aspect.get("aspect_type") or ""
    ).strip().casefold()

    def location(name: str) -> str:
        point = positions.get(_key(name)) or {}
        details = [str(point["sign"])] if point.get("sign") else []
        if include_house_context and point.get("house") is not None:
            details.append(f"house {point['house']}")
        return f" in {', '.join(details)}" if details else ""

    p1_location = location(p1)
    p2_location = location(p2)
    if kind == "conjunction":
        geometry = f"{p1}{p1_location} and {p2}{p2_location} are conjunct."
    else:
        verb = NATAL_ASPECT_VERBS.get(kind)
        if not verb:
            verb = "has a measured aspect to"
        geometry = f"{p1}{p1_location} {verb} {p2}{p2_location}."

    signature_themes = {
        "sun": "identity and purpose", "moon": "emotional needs",
        "mercury": "thinking and communication", "venus": "values and connection",
        "mars": "initiative and effort", "jupiter": "growth and perspective",
        "saturn": "responsibility and structure", "uranus": "independence and change",
        "neptune": "ideals and imagination", "pluto": "power and renewal",
        "chiron": "sensitivity and learning", "northnode": "developmental direction",
        "truenode": "developmental direction", "meannode": "developmental direction",
        "southnode": "familiar patterns", "ascendant": "self-presentation",
        "midheaven": "public direction",
    }
    p1_theme = signature_themes.get(_key(p1), "its chart function")
    p2_theme = signature_themes.get(_key(p2), "its chart function")
    pattern_guidance = {
        "conjunction": "Their needs can arise together, so make room for both before settling on a response.",
        "square": "The two functions can pull in different directions; name the trade-off and adjust one part at a time.",
        "opposition": "Both sides deserve a voice; compare their needs before committing to one response.",
        "trine": "The functions can cooperate readily; use that ease deliberately where their chart topics meet.",
        "sextile": "The chart offers a cooperative opening, but it becomes useful through a chosen action and follow-through.",
        "quincunx": "The functions may not coordinate automatically; small adjustments can help them serve one decision.",
        "inconjunct": "The functions may not coordinate automatically; small adjustments can help them serve one decision.",
    }.get(kind, "Notice when both functions are called on and decide how each can be represented.")

    h1 = positions.get(_key(p1), {}).get("house") if include_house_context else None
    h2 = positions.get(_key(p2), {}).get("house") if include_house_context else None
    house_sentence = ""
    if h1 is not None and h2 is not None:
        try:
            h1, h2 = int(h1), int(h2)
        except (TypeError, ValueError, OverflowError):
            h1 = h2 = None
    if h1 is not None and h2 is not None:
        if h1 == h2:
            house_theme = HOUSE_THEMES.get(h1)
            if house_theme:
                house_sentence = f"Both placements express this pattern through the {h1}{_ordinal_suffix(h1)} house of {house_theme}."
        else:
            first_theme = HOUSE_THEMES.get(h1)
            second_theme = HOUSE_THEMES.get(h2)
            if first_theme and second_theme:
                house_sentence = (
                    f"It links the {h1}{_ordinal_suffix(h1)} house of {first_theme} with the "
                    f"{h2}{_ordinal_suffix(h2)} house of {second_theme}."
                )
    return " ".join(part for part in (
        geometry,
        f"This pattern connects {p1_theme} with {p2_theme}.",
        house_sentence,
        pattern_guidance,
    ) if part)


def _ordinal_suffix(value: int) -> str:
    if 10 <= value % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")


def _build_signatures(
    chart: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    angles: Dict[str, Dict[str, Any]],
    houses: Dict[int, Dict[str, Any]],
    activations: List[Dict[str, Any]],
    aspects: List[Dict[str, Any]],
    *,
    include_activation_in_cluster_score: bool = True,
    include_angular_house_signature: bool = False,
    max_signatures: int = 3,
    enhance_interpretations: bool = False,
) -> List[Dict[str, Any]]:
    known_time = chart.get("time_known") is not False
    house_system = re.sub(r"[^a-z]", "", str(chart.get("house_system") or "").casefold())
    whole_sign = house_system in {"wholesign", "ws"}
    signatures: List[Dict[str, Any]] = []
    concentration_house = None

    if known_time:
        ranked_clusters = []
        for number, house in houses.items():
            names = [
                str(name) for name in house.get("planets") or []
                if _key(name) in PLANET_WEIGHTS and _key(name) not in {"truenode", "meannode"}
            ]
            names.sort(key=lambda name: (-PLANET_WEIGHTS.get(_key(name), 0.0), _key(name)))
            weight = sum(PLANET_WEIGHTS.get(_key(name), 0.0) for name in names)
            if len(names) >= 2 and weight >= 5.0:
                activation_count = (
                    sum(
                        1 for item in activations
                        if _activation_matches(item, body_names=names, house_numbers=(number,))
                    )
                    if include_activation_in_cluster_score else 0
                )
                ranked_clusters.append((weight + min(activation_count, 3) * 0.65 + (0.5 if number == 10 else 0), number, names))
        if ranked_clusters:
            _, number, names = max(ranked_clusters, key=lambda item: (item[0], -item[1]))
            concentration_house = number
            house = houses[number]
            planet_text = ", ".join(_pretty_planet(name) for name in names)
            theme = str(house.get("theme") or HOUSE_THEMES.get(number, "this life area"))
            ruler = str(house.get("ruler") or "its ruler")
            ruler_place = str(house.get("ruler_placement") or "a calculated placement")
            if enhance_interpretations:
                planet_roles = {
                    "sun": "The Sun centers this area on purpose and visibility.",
                    "moon": "The Moon brings emotional responsiveness.",
                    "mercury": "Mercury gives it a focus on thinking and communication.",
                    "venus": "Venus emphasizes values and cooperation.",
                    "mars": "Mars adds initiative and direct effort.",
                    "jupiter": "Jupiter broadens its reach through learning and possibility.",
                    "saturn": "Saturn emphasizes patience, structure, and accountability.",
                    "uranus": "Uranus introduces experimentation and change.",
                    "neptune": "Neptune adds ideals and imagination.",
                    "pluto": "Pluto raises questions of control and deep change.",
                    "chiron": "Chiron points to an area for careful learning.",
                }
                role_sentences = [
                    planet_roles.get(_key(name), f"{_pretty_planet(name)} adds its chart theme.")
                    for name in names
                ]
                house_sign = str(house.get("cusp_sign") or "the calculated sign")
                house_connection = (
                    f"Whole Sign places {house_sign} in house {number}; its ruler {ruler} at {ruler_place} "
                    "shows where these priorities connect in the chart."
                    if whole_sign else
                    f"The {house_sign} house cusp and {ruler} at {ruler_place} show where these priorities connect in the chart."
                )
                natal = (
                    f"{planet_text} occupy house {number}, concentrating natal emphasis in {theme.casefold()}. "
                    f"{' '.join(role_sentences)} "
                    f"{house_connection}"
                )
            else:
                house_sign = str(house.get("cusp_sign") or "the calculated sign")
                house_connection = (
                    f"Whole Sign places {house_sign} in house {number}; its ruler {ruler} at {ruler_place} "
                    "shows where this area connects in the chart."
                    if whole_sign else
                    f"The {house_sign} house cusp and {ruler} at {ruler_place} show where this area connects in the chart."
                )
                natal = (
                    f"{planet_text} occupy house {number}, concentrating natal emphasis in {theme.casefold()}. "
                    f"{house_connection}"
                )
            ascendant = angles.get("ascendant")
            chart_ruler = SIGN_RULERS.get(str(ascendant.get("sign") or "")) if ascendant else None
            if chart_ruler and _key(chart_ruler) in {_key(name) for name in names}:
                natal += f" {chart_ruler} is also the chart ruler, joining self-direction to this concentration."
            angle = angles.get("midheaven")
            if number == 10 and angle:
                if whole_sign:
                    natal += (
                        f" The Midheaven is in {angle.get('sign')}, a measured angle considered alongside the sign-based 10th house."
                    )
                else:
                    natal += f" The Midheaven in {angle.get('sign')} marks the public-role angle."
            signature_title = (
                f"House {number}: {planet_text}"
                if include_angular_house_signature
                else f"A concentration in house {number}"
            )
            signatures.append(_signature(
                "house_concentration", signature_title, natal,
                activations, positions, angles, houses,
                body_names=names, house_numbers=(number,),
                angle_names=("Midheaven",) if number == 10 else (),
            ))
            # Rank the actual concentration, not just the signature category.
            # Angular clusters and clusters with several prominent planets
            # should lead over a generic house/ruler summary.
            cluster_weight = sum(PLANET_WEIGHTS.get(_key(name), 0.0) for name in names)
            signatures[-1]["selection_priority"] = (
                4.6 + min(1.4, cluster_weight * 0.15)
                + (0.25 if number in {1, 4, 7, 10} else 0.0)
            )

    if include_angular_house_signature and known_time:
        angular_names = []
        for number in (1, 4, 7, 10):
            row = houses.get(number) or {}
            angular_names.extend(
                str(name) for name in row.get("planets") or []
                if _key(name) in PLANET_WEIGHTS and _key(name) not in {"truenode", "meannode"}
            )
        angular_names = list(dict.fromkeys(angular_names))
        if angular_names:
            placements = [
                f"{_pretty_planet(name)} in house {positions.get(_key(name), {}).get('house')}"
                for name in angular_names
                if positions.get(_key(name), {}).get("house") is not None
            ]
            if placements:
                natal = (
                    f"{', '.join(placements)} place these planetary functions in angular houses, "
                    "making their themes prominent in everyday choices and visible responsibilities. "
                    "Their different house topics show where that emphasis is expressed."
                )
                signatures.append(_signature(
                    "angular_house_emphasis", "Planets in angular houses", natal,
                    activations, positions, angles, houses,
                    body_names=angular_names,
                    house_numbers=tuple(number for number in (1, 4, 7, 10) if (houses.get(number) or {}).get("planets")),
                ))
                angular_weight = sum(PLANET_WEIGHTS.get(_key(name), 0.0) for name in angular_names)
                signatures[-1]["selection_priority"] = 3.7 + min(1.1, angular_weight * 0.1)

    if known_time and angles.get("midheaven") and 10 in houses and concentration_house != 10:
        mc = angles["midheaven"]
        tenth = houses[10]
        ruler = str(tenth.get("ruler") or "the 10th-house ruler")
        ruler_place = str(tenth.get("ruler_placement") or "a calculated placement")
        ruler_theme = PLANET_THEMES.get(_key(ruler)) or "the ruler's themes"
        tenth_sign = str(tenth.get("cusp_sign") or "the calculated sign")
        house_context = (
            f"Whole Sign places {tenth_sign} in house 10, ruled by {ruler} at {ruler_place}"
            if whole_sign else f"The 10th-house cusp is in {tenth_sign}, ruled by {ruler} at {ruler_place}"
        )
        natal = (
            f"The Midheaven in {mc.get('sign')} describes the public-role angle. {house_context}; "
            f"this links career themes with {ruler_theme}."
        )
        signatures.append(_signature(
            "career_axis", "Public direction and the career ruler", natal,
            activations, positions, angles, houses,
            body_names=(ruler,), house_numbers=(10,), angle_names=("Midheaven",),
        ))
        signatures[-1]["selection_priority"] = 3.9

    ascendant = angles.get("ascendant") if known_time else None
    if ascendant:
        sun = positions.get("sun")
        moon = positions.get("moon")
        asc_ruler = SIGN_RULERS.get(str(ascendant.get("sign") or ""))
        ruler_position = positions.get(_key(asc_ruler)) if asc_ruler else None
        core_bodies = [name for name, point in (("Sun", sun), ("Moon", moon)) if point]
        sun_theme = PLANET_THEMES.get("sun", "purpose and identity")
        moon_theme = PLANET_THEMES.get("moon", "emotional needs")
        core_themes = []
        if sun:
            core_themes.append(sun_theme)
        if moon:
            core_themes.append(moon_theme)
        core_themes.append("self-presentation and approach")
        present_points = [
            f"Sun{_location('Sun', positions, angles)}" if sun else None,
            f"Moon{_location('Moon', positions, angles)}" if moon else None,
        ]
        present_points = [point for point in present_points if point]
        if enhance_interpretations:
            natal = (
                f"{', '.join(present_points)} and {ascendant.get('sign')} rising combine "
                f"{SIGN_THEMES.get(_key(sun.get('sign')), 'the Sun sign style') if sun else 'purpose'} with "
                f"{SIGN_THEMES.get(_key(moon.get('sign')), 'the Moon sign style') if moon else 'emotional needs'}, "
                f"while the rising sign shapes how you approach new situations."
            )
        else:
            natal = (
                f"{', '.join(present_points)} and {ascendant.get('sign')} rising bring "
                f"{', '.join(core_themes)} together."
            )
        if core_bodies:
            asc_sign = str(ascendant.get("sign") or "")
            signatures.append(_signature(
                "personal_core", f"Sun, Moon and {asc_sign} rising", natal,
                activations, positions, angles, houses,
                body_names=core_bodies,
                angle_names=("Ascendant",),
            ))
            signatures[-1]["selection_priority"] = 4.35
        tenth_ruler = str((houses.get(10) or {}).get("ruler") or "")
        ruler_is_already_featured = (
            concentration_house is not None
            and ruler_position
            and ruler_position.get("house") == concentration_house
            and _key(asc_ruler) in {
                _key(name) for name in (houses.get(concentration_house) or {}).get("planets") or []
            }
        )
        ruler_is_career_axis_ruler = (
            any(item.get("key") == "career_axis" for item in signatures)
            and asc_ruler
            and _key(asc_ruler) == _key(tenth_ruler)
        )
        if asc_ruler and ruler_position and not ruler_is_already_featured and not ruler_is_career_axis_ruler:
            if ruler_position.get("house") is not None:
                ruler_house_theme = HOUSE_THEMES.get(
                    int(ruler_position["house"]), "the ruler's house theme"
                )
            else:
                ruler_house_theme = PLANET_THEMES.get(_key(asc_ruler), "its natal themes")
            chart_ruler_text = (
                f"With {ascendant.get('sign')} rising, {asc_ruler} is the chart ruler. Its placement"
                f"{_location(asc_ruler, positions, angles)} connects self-direction with "
                f"{ruler_house_theme}."
            )
            signatures.append(_signature(
                "chart_ruler", "The chart ruler's placement", chart_ruler_text,
                activations, positions, angles, houses,
                body_names=(asc_ruler,), angle_names=("Ascendant",),
            ))
            ruler_house = ruler_position.get("house")
            signatures[-1]["selection_priority"] = (
                3.8 + min(0.55, PLANET_WEIGHTS.get(_key(asc_ruler), 0.0) * 0.1)
                + (0.35 if ruler_house in {1, 4, 7, 10} else 0.0)
            )
    elif not known_time:
        sun = positions.get("sun")
        mercury = positions.get("mercury")
        if sun and mercury:
            sun_sign = str(sun.get("sign") or "the supplied sign")
            mercury_sign = str(mercury.get("sign") or "the supplied sign")
            sun_style = SIGN_THEMES.get(_key(sun_sign), "its sign qualities")
            mercury_style = SIGN_THEMES.get(_key(mercury_sign), "its sign qualities")
            if _key(sun_sign) == _key(mercury_sign):
                natal = (
                    f"The Sun and Mercury in {sun_sign} bring purpose, identity, thinking, and communication together through "
                    f"{sun_style}. The birth time is unknown, so houses, angles, and Moon-sensitive patterns are not assigned."
                )
            else:
                natal = (
                    f"The Sun in {sun_sign} connects purpose and identity with {sun_style}; Mercury in {mercury_sign} connects "
                    f"thinking and communication with {mercury_style}. The birth time is unknown, so houses, angles, and "
                    f"Moon-sensitive patterns are not assigned."
                )
            signatures.append(_signature(
                "date_level_planets", "Sun and communication themes", natal,
                activations, positions, angles, houses, body_names=("Sun", "Mercury"),
            ))
    else:
        available = [
            name for name in ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
            if positions.get(_key(name))
        ]
        if available:
            descriptions = [
                f"{name}{_location(name, positions, angles)} relates to {PLANET_THEMES.get(_key(name), 'its chart function')}"
                for name in available[:3]
            ]
            natal = (
                "Available natal placements: " + "; ".join(descriptions) + ". "
                "An Ascendant-based synthesis is not provided because no calculated Ascendant is available."
            )
            signatures.append(_signature(
                "available_planets", "Available natal themes", natal,
                activations, positions, angles, houses, body_names=available[:3],
            ))

    # When a chart has too few reliable house or angle factors, use a distinct
    # close natal relationship as a signature rather than inventing a house.
    existing_bodies = {
        _key(name) for item in signatures for name in item.get("source_bodies") or []
    }
    if len(signatures) < max_signatures:
        for aspect in aspects:
            p1, p2 = _key(aspect.get("p1")), _key(aspect.get("p2"))
            if p1 in existing_bodies and p2 in existing_bodies:
                continue
            signatures.append(_signature(
                "natal_relationship", _natal_relationship_signature_title(aspect["p1"], aspect["p2"]),
                _natal_relationship_signature_text(
                    aspect, positions, include_house_context=known_time,
                ), activations, positions, angles, houses,
                body_names=(aspect["p1"], aspect["p2"]),
            ))
            signature = signatures[-1]
            orb = _safe_float(aspect.get("orb"))
            aspect_weight = sum(
                PLANET_WEIGHTS.get(_key(name), 0.8)
                for name in (aspect.get("p1"), aspect.get("p2"))
            )
            if max_signatures > 3:
                # Strong, close natal aspects can be defining chart patterns in
                # their own right. Give their calculated strength enough weight
                # to compete with generic structural summaries, while later
                # diversity filtering prevents duplicate planet pairs.
                signature["selection_priority"] = 3.7 + min(
                    2.3, aspect_weight / (1.0 + max(0.0, orb or 0.0)) * 0.3
                )
            existing_bodies.update((p1, p2))
            if len(signatures) >= max_signatures:
                break
    return signatures[:max_signatures]


def _select_distinct_signatures(signatures: List[Dict[str, Any]], limit: int = 3) -> List[Dict[str, Any]]:
    """Prefer distinct natal structures over repeated descriptions of one cluster."""
    priority = {
        "house_concentration": 4.6,
        "angular_house_emphasis": 3.7,
        "career_axis": 3.9,
        "chart_ruler": 3.8,
        "personal_core": 4.35,
        "date_level_planets": 3.1,
        "natal_relationship": 3.0,
        "available_planets": 1.0,
    }
    candidates = sorted(
        signatures,
        key=lambda item: (
            -float(item.get("selection_priority") or priority.get(str(item.get("key") or ""), 0.0)),
            str(item.get("key") or ""),
        ),
    )
    selected: List[Dict[str, Any]] = []
    body_sets: List[set[str]] = []
    for item in candidates:
        body_set = {_key(name) for name in item.get("source_bodies") or [] if _key(name)}
        if any(
            body_set and prior and len(body_set & prior) / min(len(body_set), len(prior)) >= 0.8
            for prior in body_sets
        ):
            continue
        # A 10th-house concentration already expresses the career axis as a
        # natal pattern; avoid using a second signature to restate it.
        if item.get("key") == "career_axis" and any(
            selected_item.get("key") == "house_concentration"
            and 10 in set(selected_item.get("source_houses") or [])
            for selected_item in selected
        ):
            continue
        selected.append(item)
        body_sets.append(body_set)
        if len(selected) >= limit:
            break
    return selected


def build_natal_interpretation_profile(
    chart: Dict[str, Any] | None,
    *,
    interpretation_layer: Optional[Dict[tuple, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Create an auditable, reusable Section 02 interpretation profile."""
    chart = chart if isinstance(chart, dict) else {}
    interpretation_layer = interpretation_layer or {}
    positions = _position_index(chart)
    known_time = chart.get("time_known") is not False
    if not known_time:
        positions = {
            key: {**position, "house": None}
            for key, position in positions.items()
        }
    angles = _angle_index(chart) if known_time else {}
    houses = {
        int(item.get("number")): item
        for item in chart.get("houses") or []
        if known_time and isinstance(item, dict) and str(item.get("number") or "").isdigit()
    }
    time_quality, time_note = _time_quality(chart)
    legacy_activations = []
    for raw in chart.get("activations") or []:
        if not isinstance(raw, dict) or not str(raw.get("date") or "")[:4].isdigit():
            continue
        if known_time:
            legacy_activations.append(raw)
            continue
        target = _key(raw.get("natal_body"))
        if target in {"moon", "ascendant", "asc", "midheaven", "mc"} or target.startswith("house"):
            continue
        if target not in positions:
            continue
        # Retain planetary transit contacts, but remove stale birth-time house data.
        legacy_activations.append({**raw, "natal_house": None})
    section02_source = chart.get("section02_activations")
    section02_activations = []
    for raw in section02_source if isinstance(section02_source, list) else legacy_activations:
        if not isinstance(raw, dict) or not str(raw.get("date") or "")[:4].isdigit():
            continue
        if known_time:
            section02_activations.append(raw)
            continue
        target = _key(raw.get("natal_body"))
        if raw.get("natal_point_type") == "midpoint":
            section02_activations.append({**raw, "natal_house": None})
            continue
        if target in {"moon", "ascendant", "asc", "midheaven", "mc"} or target.startswith("house"):
            continue
        if target not in positions:
            continue
        section02_activations.append({**raw, "natal_house": None})

    # Aspect relevance must use the complete Section 02 contact pool. The
    # legacy 18-row score shortlist can omit a real contact shown elsewhere.
    aspects = _aspect_readings(chart, positions, angles, houses, section02_activations)
    legacy_activation_rows = []
    for item in legacy_activations[:8]:
        contact, reading = _activation_contact(item, positions, angles, houses)
        record = interpretation_layer.get(canonical_event_key(item), {})
        legacy_activation_rows.append({
            "date": str(item.get("date") or ""),
            "canonical_event_id": canonical_event_id(item),
            "contact": contact,
            "natal_body": _pretty_planet(item.get("natal_body")),
            "transit_body": _pretty_planet(item.get("transit_body")),
            "aspect": str(item.get("aspect") or "").casefold(),
            "natal_house": item.get("natal_house"),
            "orb": item.get("orb"),
            "reading": reading,
            "focus_links": record.get("focus_links", []),
        })

    section02_selected = _select_section02_transits(section02_activations, positions, angles)
    section02_activation_rows = []
    for item in section02_selected:
        contact, reading = _activation_contact(item, positions, angles, houses)
        record = interpretation_layer.get(canonical_event_key(item), {})
        section02_activation_rows.append({
            "date": str(item.get("date") or ""),
            "display_date": str(item.get("display_date") or _section02_display_date(item)),
            "date_qualification": str(item.get("date_qualification") or _section02_timing_qualification(item)),
            "timing_quality": str(item.get("timing_quality") or _section02_timing_quality(item)),
            "exact_pass_dates": list(item.get("exact_pass_dates") or []),
            "canonical_event_id": canonical_event_id(item),
            "contact": contact,
            "natal_body": _pretty_planet(item.get("natal_body")),
            "canonical_natal_body": str(item.get("canonical_natal_body") or item.get("natal_body") or ""),
            "natal_point_type": str(item.get("natal_point_type") or ""),
            "midpoint_of": str(item.get("midpoint_of") or ""),
            "midpoint_axis": bool(item.get("midpoint_axis")),
            "transit_body": _pretty_planet(item.get("transit_body")),
            "aspect": str(item.get("aspect") or "").casefold(),
            "natal_house": item.get("natal_house"),
            "orb": item.get("orb"),
            "reading": reading,
            "focus_links": record.get("focus_links", []),
            "score": item.get("score"),
        })
    _deduplicate_section02_activation_readings(section02_activation_rows)

    house_profiles = []
    angle_houses = _angle_houses(chart, houses) if known_time else {}
    for number, house in sorted(houses.items()):
        matching_with_basis = []
        for item in section02_activations:
            # A brief lunar transit is useful date context, not sufficient on
            # its own to mark an entire house as a defining annual activation.
            if _key(item.get("transit_body")) == "moon":
                continue
            relation = _house_relationship(item, number, house, positions, angle_houses)
            if relation:
                matching_with_basis.append((item, relation))
        matching_with_basis = _collapse_section02_house_contacts(matching_with_basis)
        matching_with_basis.sort(
            key=lambda pair: (-_activation_significance(pair[0], positions, None), str(pair[0].get("date") or ""))
        )
        matching = [item for item, _ in matching_with_basis]
        selected_basis = matching_with_basis[0][1] if matching_with_basis else None
        activation_reading = (
            _house_activation_reading(
                matching[0], number,
                str(house.get("theme") or HOUSE_THEMES.get(number, "this life area")),
                selected_basis[1],
            )
            if matching and selected_basis else ""
        )
        house_profiles.append({
            "number": number,
            "theme": str(house.get("theme") or HOUSE_THEMES.get(number) or ""),
            "active_2027": bool(matching),
            "selected_contacts": [
                {
                    "date": str(item.get("date") or ""),
                    "display_date": str(item.get("display_date") or _section02_display_date(item)),
                    "date_qualification": _section02_timing_qualification(item),
                    "timing_quality": _section02_timing_quality(item),
                    "exact_pass_dates": list(item.get("exact_pass_dates") or []),
                    "contact": " ".join(str(item.get(key) or "").strip() for key in (
                        "transit_body", "aspect", "natal_body"
                    ) if str(item.get(key) or "").strip()),
                    "transit_body": str(item.get("transit_body") or ""),
                    "natal_body": str(item.get("natal_body") or ""),
                    "aspect": str(item.get("aspect") or ""),
                    "basis": relation[0],
                    "relationship": relation[1],
                }
                for item, relation in matching_with_basis[:2]
            ],
            "activation_interpretation": activation_reading,
        })

    return {
        "profile_version": PROFILE_VERSION,
        "time_known": chart.get("time_known") is not False,
        "time_quality": time_quality,
        "time_note": time_note,
        "ascendant_boundary_note": _ascendant_boundary_note(chart),
        "house_system": chart.get("house_system"),
        "signatures": _build_signatures(chart, positions, angles, houses, legacy_activations, aspects),
        "section02_signatures": _select_distinct_signatures(
            _build_signatures(
                chart, positions, angles, houses, section02_activations, aspects,
                include_activation_in_cluster_score=False,
                include_angular_house_signature=True,
                max_signatures=12,
                enhance_interpretations=True,
            ),
            limit=3,
        ),
        "significant_aspects": aspects,
        "houses": house_profiles,
        "top_transits": legacy_activation_rows,
        "section02_top_transits": section02_activation_rows,
        "source_facts": {
            "position_count": len(chart.get("positions") or []),
            "aspect_count": len(chart.get("aspects") or []),
            "house_count": len(houses),
            "activation_count": len(legacy_activations),
            "section02_activation_count": len(section02_activations),
        },
    }


__all__ = ["build_natal_interpretation_profile"]
