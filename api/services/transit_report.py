"""Calculation and interpretation pipeline for queued six-month transit reports."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from . import ephem
from .llm_client import LLMUnavailableError, generate_section_text_with_metadata
from .monthly_horoscope import (
    _HOUSE_THEMES,
    _PLANET_MEANINGS,
    _birth_time_note,
    _display_sign,
    _event_context,
    _group_calculated_events,
    _house_for_body,
    _make_natal_profile,
    _normalize_month_chart,
)
from .transits_engine import _calculate_exact_hit_time, compute_transits

logger = logging.getLogger(__name__)

TRANSIT_REPORT_PIPELINE_VERSION = "transit-timeline-report-v6"
_VEDIC_TRANSIT_BODIES = ("Jupiter", "Saturn", "Mars", "Rahu", "Ketu")
# Each selected graha receives the universal seventh aspect. Mars, Jupiter and
# Saturn also receive their classical special full aspects; no additional
# Rahu/Ketu aspect scheme is assumed.
_VEDIC_ASPECT_BODIES = _VEDIC_TRANSIT_BODIES
_VEDIC_NATAL_TARGET_ORDER = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
_ZODIAC_SIGNS = (
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
    "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
)
_ASPECT_ANGLES = {
    "conjunction": 0.0, "sextile": 60.0, "square": 90.0,
    "trine": 120.0, "quincunx": 150.0, "opposition": 180.0,
}
_REPORT_WESTERN_TRANSITS = ["Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"]
_RETROGRADE_PLANETS = ("Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto")
_AREA_CONFIG = {
    "career_business": {
        "title": "Career and business", "houses": {2, 6, 10, 11},
        "natal_targets": {"Sun", "Mercury", "Mars", "Jupiter", "Saturn", "Ascendant", "Midheaven", "MC"},
        "gochar_bodies": {"Jupiter", "Saturn", "Mars"},
        "focus": "balancing visible progress with the time, authority, and support available",
        "reader_guidance": "Use the windows to clarify ownership, roles, and deadlines before accepting extra responsibility. A written priority and a scheduled review make progress easier to assess.",
        "action": "Choose one measurable work priority and agree on the next review date.",
    },
    "money_finances": {
        "title": "Money and finances", "houses": {2, 8, 11},
        "natal_targets": {"Venus", "Jupiter", "Saturn", "Pluto"},
        "gochar_bodies": {"Jupiter", "Saturn"},
        "focus": "balancing growth goals with known costs, shared obligations, and a sustainable reserve",
        "reader_guidance": "Separate confirmed figures from estimates. Review fixed costs, cash flow, and shared obligations before changing a budget or savings plan; pause when terms are unclear.",
        "action": "Review recurring costs and upcoming commitments before making a discretionary change.",
    },
    "love_relationships": {
        "title": "Love and relationships", "houses": {5, 7, 8},
        "natal_targets": {"Moon", "Venus", "Mars", "Descendant"},
        "gochar_bodies": {"Venus", "Mars", "Jupiter"},
        "focus": "clear communication, mutual expectations, and reciprocity",
        "reader_guidance": "Use a direct check-in about expectations and availability instead of guessing what another person intends. Make room for listening, honest boundaries, and shared agreement.",
        "action": "Make time for one direct conversation and listen for the need beneath the request.",
    },
    "health_wellbeing": {
        "title": "Health and well-being", "houses": {1, 6, 12},
        "natal_targets": {"Sun", "Moon", "Mars", "Saturn", "Ascendant"},
        "gochar_bodies": {"Saturn", "Mars"},
        "focus": "managing demands while protecting rest and reliable routines",
        "reader_guidance": "Use the timing to notice workload and daily rhythms, then choose a manageable adjustment. This symbolic section is not a health assessment; discuss symptoms and care with a qualified clinician.",
        "action": "Protect a realistic rest break in the week and adjust your schedule if it is not working.",
    },
}

_ASPECT_PHRASES = {
    "conjunction": "forms a conjunction with",
    "sextile": "forms a sextile to",
    "square": "forms a square to",
    "trine": "forms a trine to",
    "quincunx": "forms a quincunx to",
    "opposition": "forms an opposition to",
}

_VEDIC_ASPECT_ORDINALS = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
    6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
}


def _normalize_western_transit_bodies(values: Any) -> Any:
    """Normalize common lunar-node names while retaining ordinary body choices."""
    if not isinstance(values, (list, tuple, set)):
        return values
    aliases = {
        "rahu": "TrueNode", "northnode": "TrueNode", "northlunarnode": "TrueNode",
        "ketu": "Ketu", "southnode": "Ketu", "southlunarnode": "Ketu",
        "truenode": "TrueNode", "meannode": "MeanNode",
    }
    known_bodies = {
        name.casefold(): name
        for name in (
            "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
            "Uranus", "Neptune", "Pluto", "Chiron", "TrueNode", "MeanNode",
            "Ascendant", "Midheaven", "Descendant", "IC",
        )
    }
    normalized: list[Any] = []
    seen: set[str] = set()
    for value in values:
        token = re.sub(r"[^a-z]", "", str(value or "").casefold())
        canonical = aliases.get(token, known_bodies.get(str(value or "").strip().casefold(), value))
        key = str(canonical).casefold()
        if key in seen:
            continue
        normalized.append(canonical)
        seen.add(key)
    return normalized


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _month_key(day: date) -> str:
    return day.strftime("%Y-%m")


def _month_label(key: str) -> str:
    return datetime.strptime(key, "%Y-%m").strftime("%B %Y")


def _timeline_months(start: date, end: date) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        key = _month_key(cursor)
        result.append({"key": key, "label": _month_label(key)})
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return result


def _make_runs(by_key: dict[tuple[str, ...], list[date]]) -> list[tuple[tuple[str, ...], date, date]]:
    runs: list[tuple[tuple[str, ...], date, date]] = []
    for key, days in by_key.items():
        unique_days = sorted(set(days))
        if not unique_days:
            continue
        first = previous = unique_days[0]
        for current in unique_days[1:]:
            if (current - previous).days > 1:
                runs.append((key, first, previous))
                first = current
            previous = current
        runs.append((key, first, previous))
    return runs


def _vedic_aspect_distances(transit_body: str) -> set[int]:
    """Return full Parashari sign-counted aspects for a selected transit graha."""
    distances = {7}
    if transit_body == "Mars":
        distances.update({4, 8})
    elif transit_body == "Jupiter":
        distances.update({5, 9})
    elif transit_body == "Saturn":
        distances.update({3, 10})
    return distances


def _vedic_daily_events(
    chart: dict[str, Any],
    natal: dict[str, Any],
    start: date,
    end: date,
    options: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build sign-based Gochar and Parashari drishti windows from daily positions."""
    timezone_name = str((chart.get("place") or {}).get("tz") or "UTC")
    ayanamsha = str((chart.get("options") or {}).get("ayanamsha") or "lahiri")
    node_model = str((chart.get("options") or {}).get("lunar_node") or "true")
    time_known = chart.get("time_known", True) is not False
    natal_bodies = natal.get("body_by_name") or {}
    natal_targets = options.get("natal_targets")
    if natal_targets:
        selected = {str(item).casefold() for item in natal_targets}
        target_names = [name for name in _VEDIC_NATAL_TARGET_ORDER if name.casefold() in selected]
    else:
        target_names = list(_VEDIC_NATAL_TARGET_ORDER)
    target_names = [
        name for name in target_names
        if name in natal_bodies and (time_known or name != "Moon")
    ]
    requested_transits = options.get("transit_bodies")
    transit_bodies = (
        [name for name in _VEDIC_TRANSIT_BODIES if any(str(x).casefold() == name.casefold() for x in requested_transits)]
        if requested_transits
        else list(_VEDIC_TRANSIT_BODIES)
    )

    lagna_sign = natal.get("lagna_sign_index") if time_known else None
    moon = natal_bodies.get("Moon") or {}
    moon_sign = moon.get("sign_index") if time_known else None
    sign_days: dict[tuple[str, int], list[date]] = defaultdict(list)
    drishti_days: dict[tuple[str, str, int], list[date]] = defaultdict(list)
    ingresses: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    previous_signs: dict[str, int] = {}
    last_snapshot_month: str | None = None

    day = start - timedelta(days=1)
    while day <= end:
        jd = ephem.to_jd_utc(day.isoformat(), "12:00:00", timezone_name)
        positions = ephem.positions_ecliptic(
            jd,
            sidereal=True,
            ayanamsha=ayanamsha,
            lunar_node=node_model,
        )
        node = positions.get("TrueNode") or positions.get("MeanNode")
        signs: dict[str, int] = {
            name: int(float(positions[name]["lon"]) // 30) % 12
            for name in _VEDIC_TRANSIT_BODIES[:3]
            if name in positions
        }
        if node:
            rahu_sign = int(float(node["lon"]) // 30) % 12
            signs["Rahu"] = rahu_sign
            signs["Ketu"] = (rahu_sign + 6) % 12

        for body in transit_bodies:
            transit_sign = signs.get(body)
            if transit_sign is None:
                continue
            previous_sign = previous_signs.get(body)
            if start <= day <= end:
                sign_days[(body, transit_sign)].append(day)
                if previous_sign is not None and previous_sign != transit_sign:
                    ingresses.append({
                        "date": day.isoformat(),
                        "planet": body,
                        "from_sign": _display_sign(previous_sign * 30.0),
                        "to_sign": _display_sign(transit_sign * 30.0),
                        "from_house_lagna": ((previous_sign - int(lagna_sign)) % 12) + 1 if lagna_sign is not None else None,
                        "to_house_lagna": ((transit_sign - int(lagna_sign)) % 12) + 1 if lagna_sign is not None else None,
                        "from_house_moon": ((previous_sign - int(moon_sign)) % 12) + 1 if moon_sign is not None else None,
                        "to_house_moon": ((transit_sign - int(moon_sign)) % 12) + 1 if moon_sign is not None else None,
                    })
                if day >= start and _month_key(day) != last_snapshot_month:
                    snapshots.append({"date": day.isoformat(), "signs": {}})
                    last_snapshot_month = _month_key(day)
                if snapshots and snapshots[-1]["date"][:7] == day.strftime("%Y-%m"):
                    snapshots[-1]["signs"][body] = _display_sign(transit_sign * 30.0)

            if body in _VEDIC_ASPECT_BODIES and start <= day <= end:
                for target in target_names:
                    natal_sign = natal_bodies[target].get("sign_index")
                    if natal_sign is None:
                        continue
                    distance = (int(natal_sign) - transit_sign) % 12 + 1
                    if distance in _vedic_aspect_distances(body):
                        drishti_days[(body, target, distance)].append(day)
            previous_signs[body] = transit_sign
        day += timedelta(days=1)

    events: list[dict[str, Any]] = []
    for (body, sign), first, last in _make_runs({
        key: values for key, values in sign_days.items()
    }):
        period_event = {
            "event_type": "gochar_period",
            "transit_body": body,
            "transit_sign": _display_sign(sign * 30.0),
            "start_date": first.isoformat(),
            "end_date": last.isoformat(),
            "contact": f"{body} Gochar in {_display_sign(sign * 30.0)}",
            "evidence": {"method": "daily_sidereal_sign_scan", "sign": _display_sign(sign * 30.0)},
            "score": 0.5,
        }
        period_event["interpretation"] = _transit_event_interpretation(period_event, "vedic")
        events.append(period_event)

    for (body, target, distance), first, last in _make_runs(drishti_days):
        house = _house_for_body(natal, target) if time_known else None
        natal_sign_index = int(natal_bodies[target]["sign_index"])
        transit_sign = _display_sign(((natal_sign_index - (distance - 1)) % 12) * 30.0)
        contact = {
            "transit_body": body,
            "transit_sign": transit_sign,
            "natal_body": target,
            "aspect": "graha_drishti",
            "aspect_number": distance,
            "aspect_strength": "full",
            "start_date": first.isoformat(),
            "end_date": last.isoformat(),
            "natal_house": house,
            "natal_house_theme": _HOUSE_THEMES.get(house, "") if house else "",
            "score": 4.0 if body in {"Saturn", "Jupiter"} else 3.5,
            "sign_based": True,
        }
        from .monthly_horoscope import _natural_contact_label

        contact["contact"] = _natural_contact_label(contact)
        contact["interpretation"] = _transit_event_interpretation(contact, "vedic")
        contact["evidence"] = {
            "method": "daily_sidereal_sign_scan_parashari_drishti",
            "aspect_number": distance,
            "aspect_strength": "full",
            "natal_sign": natal_bodies[target].get("sign"),
            "transit_sign": transit_sign,
            "natal_house": house,
        }
        events.append({"event_type": "graha_drishti", **contact})

    for ingress in ingresses:
        _refine_vedic_ingress(chart, ingress, timezone_name)
        ingress_event = {
            "event_type": "gochar_ingress",
            "transit_body": ingress["planet"],
            "transit_sign": ingress["to_sign"],
            "start_date": ingress["date"],
            "end_date": ingress["date"],
            "contact": f"{ingress['planet']} moves from {ingress['from_sign']} to {ingress['to_sign']}",
            "evidence": {"method": "daily_sidereal_ingress_scan", **ingress},
            "score": 3.0,
        }
        ingress_event["interpretation"] = _transit_event_interpretation(ingress_event, "vedic")
        events.append(ingress_event)

    events.sort(key=lambda item: (item["start_date"], item["event_type"], item.get("transit_body", "")))
    return events, snapshots, ingresses


def _western_events(
    chart: dict[str, Any],
    natal: dict[str, Any],
    start: date,
    end: date,
    options: dict[str, Any],
) -> list[dict[str, Any]]:
    timezone_name = str((chart.get("place") or {}).get("tz") or "UTC")
    zone = ZoneInfo(timezone_name)
    report_options = dict(options)
    if not report_options.get("transit_bodies"):
        report_options["transit_bodies"] = list(_REPORT_WESTERN_TRANSITS)
    report_options["transit_bodies"] = _normalize_western_transit_bodies(
        report_options.get("transit_bodies")
    )
    local_start = datetime.combine(start, time.min, tzinfo=zone)
    local_end = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone) - timedelta(seconds=1)
    raw_events = compute_transits(
        chart,
        {
            "from_datetime_utc": _as_utc(local_start).isoformat(),
            "to_datetime_utc": _as_utc(local_end).isoformat(),
            "ensure_end_sample": True,
            "step_days": int(report_options.get("step_days") or 1),
            "transit_bodies": report_options.get("transit_bodies"),
            "natal_targets": report_options.get("natal_targets"),
            "aspects": {
                "orb_deg": float(3.0 if report_options.get("orb_deg") is None else report_options.get("orb_deg")),
                "types": report_options.get("aspect_types") or [
                    "conjunction", "opposition", "square", "trine", "sextile", "quincunx"
                ],
            },
        },
    )
    localized: list[dict[str, Any]] = []
    for original in raw_events:
        item = dict(original)
        sample = item.get("sample_time_utc")
        if sample:
            try:
                item["date"] = _parse_utc(sample).astimezone(zone).date().isoformat()
            except (ValueError, TypeError, OverflowError):
                pass
        try:
            observed_day = date.fromisoformat(str(item.get("date"))[:10])
        except ValueError:
            continue
        if start <= observed_day <= end:
            localized.append(item)

    groups = _group_calculated_events(
        localized,
        step_days=int(report_options.get("step_days") or 1),
        tz_name=timezone_name,
    )
    events: list[dict[str, Any]] = []
    position_cache: dict[str, dict[str, dict[str, Any]]] = {}
    for group in groups:
        context = _event_context(group, natal)
        start_day = date.fromisoformat(context["start_date"])
        end_day = date.fromisoformat(context["end_date"])
        exact_details = _exact_contact_crossings(
            chart, natal, context, zone, position_cache,
            forecast_start=start, forecast_end=end,
        )
        if not exact_details and context.get("exact_hit_time_utc"):
            try:
                exact_moment = _parse_utc(context["exact_hit_time_utc"])
                if start <= exact_moment.astimezone(zone).date() <= end:
                    position = _positions_at(chart, exact_moment).get(context["transit_body"]) or {}
                    exact_details = [{
                        "utc": exact_moment.isoformat(timespec="seconds").replace("+00:00", "Z"),
                        "local": exact_moment.astimezone(zone).isoformat(timespec="minutes"),
                        "motion": "retrograde" if float(position.get("speed_lon") or 0.0) < 0.0 else "direct",
                    }]
            except (ValueError, TypeError, OverflowError):
                exact_details = []
        exact_local = exact_details[0]["local"] if exact_details else None
        event = {
            "event_type": "western_transit_contact",
            "transit_body": context["transit_body"],
            "natal_body": context["natal_body"],
            "aspect": context["aspect"],
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "contact": context["contact_label"],
            "transit_sign": context.get("transit_sign"),
            "natal_sign": context.get("natal_sign"),
            "natal_house": context.get("natal_house"),
            "natal_house_theme": context.get("natal_house_theme"),
            "score": context.get("score", 0),
            "evidence": {
                "method": "sampled_tropical_degree_aspect_scan",
                "timing_method": "verified_exact_crossings" if exact_details else "sampled_within_orb",
                "orb_deg": context.get("orb"),
                "sample_count": context.get("sample_count"),
                "exact_contact_local": exact_local,
                "exact_contact_locals": [item["local"] for item in exact_details],
                "exact_contact_details": exact_details,
                "motion": context.get("motion"),
                "phase": context.get("phase"),
                "zodiac": context.get("zodiac"),
            },
        }
        event["interpretation"] = _transit_event_interpretation(event, "western")
        events.append(event)
    events.sort(key=lambda item: (item["start_date"], -float(item.get("score") or 0), item["contact"]))
    return events


def _positions_at(chart: dict[str, Any], when: datetime) -> dict[str, dict[str, Any]]:
    moment = when.astimezone(timezone.utc)
    jd = ephem.to_jd_utc(moment.date().isoformat(), moment.strftime("%H:%M:%S.%f"), "UTC")
    settings = chart.get("options") or {}
    positions = ephem.positions_ecliptic(
        jd,
        sidereal=str(chart.get("system")) == "vedic",
        ayanamsha=str(settings.get("ayanamsha") or "lahiri"),
        lunar_node=str(settings.get("lunar_node") or "true"),
    )
    if "Ketu" not in positions:
        node_name = "MeanNode" if str(settings.get("lunar_node") or "true").casefold() == "mean" else "TrueNode"
        node = positions.get(node_name) or positions.get("TrueNode") or positions.get("MeanNode")
        if node and node.get("lon") is not None:
            positions["Ketu"] = {
                **node,
                "lon": (float(node["lon"]) + 180.0) % 360.0,
                "lat": -float(node.get("lat") or 0.0),
            }
    return positions


def _natal_longitude(natal: dict[str, Any], target: str) -> float | None:
    body = (natal.get("body_by_name") or {}).get(target)
    if body and body.get("longitude") is not None:
        return float(body["longitude"]) % 360.0
    angle_key = {
        "ascendant": "ascendant", "asc": "ascendant",
        "midheaven": "mc", "mc": "mc", "descendant": "descendant",
        "ic": "ic",
    }.get(target.replace(" ", "").casefold())
    value = (natal.get("angles") or {}).get(angle_key) if angle_key else None
    try:
        return float(value) % 360.0 if value is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _refine_western_peak(
    chart: dict[str, Any],
    natal: dict[str, Any],
    group: dict[str, Any],
    zone: ZoneInfo,
) -> str | None:
    """Find an exact slow-planet aspect root near its closest sampled observation."""
    aspect = str(group.get("aspect") or "").casefold()
    angle = _ASPECT_ANGLES.get(aspect)
    target = str(group.get("natal_body") or "")
    natal_lon = _natal_longitude(natal, target)
    transit = str(group.get("transit_body") or "")
    if angle is None or natal_lon is None or not transit:
        return None
    try:
        peak_day = date.fromisoformat(str(group.get("_peak_date") or group.get("start_date")))
    except ValueError:
        return None
    sample = datetime.combine(peak_day, time(hour=12), tzinfo=zone)
    try:
        position = _positions_at(chart, sample).get(transit) or {}
        exact_utc = _calculate_exact_hit_time(
            float(position.get("lon")),
            float(position.get("speed_lon")),
            natal_lon,
            angle,
            sample,
            position_at=lambda when: (_positions_at(chart, when).get(transit) or {}).get("lon"),
        )
        if not exact_utc:
            return None
        exact_local = _parse_utc(exact_utc).astimezone(zone)
        if exact_local.date() < date.fromisoformat(str(group["start_date"])) - timedelta(days=2):
            return None
        if exact_local.date() > date.fromisoformat(str(group["end_date"])) + timedelta(days=2):
            return None
        return exact_local.isoformat(timespec="minutes")
    except (KeyError, TypeError, ValueError, OverflowError, ArithmeticError):
        logger.exception("TRANSIT_REPORT_EXACT_CONTACT_REFINEMENT_FAILED")
        return None


def _exact_contact_crossings(
    chart: dict[str, Any],
    natal: dict[str, Any],
    group: dict[str, Any],
    zone: ZoneInfo,
    position_cache: dict[str, dict[str, dict[str, Any]]],
    *,
    forecast_start: date,
    forecast_end: date,
) -> list[dict[str, str]]:
    """Find every numerically bracketed pass inside a sampled contact window."""
    aspect = str(group.get("aspect") or "").casefold()
    angle = _ASPECT_ANGLES.get(aspect)
    transit = str(group.get("transit_body") or "")
    target = str(group.get("natal_body") or "")
    natal_lon = _natal_longitude(natal, target)
    if angle is None or natal_lon is None or not transit:
        return []
    try:
        first_day = date.fromisoformat(str(group["start_date"])[:10])
        last_day = date.fromisoformat(str(group["end_date"])[:10])
    except (KeyError, TypeError, ValueError):
        return []

    local_start = datetime.combine(first_day, time.min, tzinfo=zone)
    local_end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=zone)
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)
    report_start = datetime.combine(forecast_start, time.min, tzinfo=zone).astimezone(timezone.utc)
    report_end = datetime.combine(forecast_end + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    root_start = max(start_utc - timedelta(days=1), report_start)
    root_end = min(end_utc + timedelta(days=1), report_end)
    scan_start = root_start - timedelta(hours=6)
    scan_end = root_end + timedelta(hours=6)
    candidates = [natal_lon + angle]
    if angle not in (0.0, 180.0):
        candidates.append(natal_lon - angle)

    def positions_at(when: datetime) -> dict[str, dict[str, Any]]:
        key = when.astimezone(timezone.utc).isoformat(timespec="microseconds")
        if key not in position_cache:
            position_cache[key] = _positions_at(chart, when)
        return position_cache[key]

    def residual(when: datetime, exact_longitude: float) -> float | None:
        position = positions_at(when).get(transit) or {}
        value = position.get("lon")
        try:
            longitude = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(longitude):
            return None
        return (longitude - exact_longitude + 180.0) % 360.0 - 180.0

    found: list[datetime] = []
    step = timedelta(hours=6)
    for exact_longitude in candidates:
        previous_time = scan_start
        previous_value = residual(previous_time, exact_longitude)
        current_time = min(previous_time + step, scan_end)
        while current_time > previous_time:
            current_value = residual(current_time, exact_longitude)
            if current_value is not None and previous_value is not None:
                if abs(current_value) <= 1e-8:
                    root = current_time
                elif previous_value * current_value < 0.0 and abs(previous_value - current_value) < 180.0:
                    left, right = previous_time, current_time
                    left_value = previous_value
                    for _ in range(48):
                        midpoint = left + (right - left) / 2
                        middle_value = residual(midpoint, exact_longitude)
                        if middle_value is None:
                            break
                        if abs(middle_value) <= 1e-8 or (right - left).total_seconds() <= 0.5:
                            left = right = midpoint
                            break
                        if left_value * middle_value <= 0.0:
                            right = midpoint
                        else:
                            left = midpoint
                            left_value = middle_value
                    root = left + (right - left) / 2
                else:
                    root = None
                if root is not None and root_start <= root < root_end:
                    if not found or all(abs((root - item).total_seconds()) > 30 for item in found):
                        found.append(root)
            previous_time = current_time
            previous_value = current_value
            current_time = min(current_time + step, scan_end)

    details: list[dict[str, str]] = []
    for root in sorted(found):
        position = positions_at(root).get(transit) or {}
        try:
            speed = float(position.get("speed_lon") or 0.0)
        except (TypeError, ValueError, OverflowError):
            speed = 0.0
        details.append({
            "utc": root.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "local": root.astimezone(zone).isoformat(timespec="minutes"),
            "motion": "retrograde" if speed < 0.0 else "direct",
        })
    return details


def _julian_to_datetime(jd: float) -> datetime:
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(days=float(jd) - 2440587.5)


def _julian_at(when: datetime) -> float:
    moment = when.astimezone(timezone.utc)
    return ephem.to_jd_utc(moment.date().isoformat(), moment.strftime("%H:%M:%S.%f"), "UTC")


def _bisect_root(function: Any, left: float, right: float, *, iterations: int = 48) -> float | None:
    try:
        f_left, f_right = float(function(left)), float(function(right))
    except (TypeError, ValueError, ArithmeticError):
        return None
    if not math.isfinite(f_left) or not math.isfinite(f_right) or f_left * f_right > 0:
        return None
    if f_left == 0:
        return left
    if f_right == 0:
        return right
    for _ in range(iterations):
        midpoint = (left + right) / 2.0
        try:
            f_mid = float(function(midpoint))
        except (TypeError, ValueError, ArithmeticError):
            return None
        if not math.isfinite(f_mid):
            return None
        if abs(f_mid) < 1e-9 or right - left < 1e-7:
            return midpoint
        if f_left * f_mid <= 0:
            right, f_right = midpoint, f_mid
        else:
            left, f_left = midpoint, f_mid
    return (left + right) / 2.0


def _sidereal_body_longitude(chart: dict[str, Any], when: datetime, body: str) -> float | None:
    positions = _positions_at(chart, when)
    if body == "Rahu":
        key = "TrueNode" if str((chart.get("options") or {}).get("lunar_node") or "true").casefold() == "true" else "MeanNode"
        item = positions.get(key) or positions.get("TrueNode") or positions.get("MeanNode")
    elif body == "Ketu":
        key = "TrueNode" if str((chart.get("options") or {}).get("lunar_node") or "true").casefold() == "true" else "MeanNode"
        item = positions.get(key) or positions.get("TrueNode") or positions.get("MeanNode")
        if item:
            return (float(item["lon"]) + 180.0) % 360.0
    else:
        item = positions.get(body)
    return float(item["lon"]) % 360.0 if item and item.get("lon") is not None else None


def _refine_vedic_ingress(chart: dict[str, Any], ingress: dict[str, Any], timezone_name: str) -> None:
    """Attach an ephemeris-refined sidereal sign-ingress time when a crossing is bracketed."""
    zone = ZoneInfo(timezone_name)
    try:
        observed_day = date.fromisoformat(str(ingress["date"]))
        sign_index = _ZODIAC_SIGNS.index(str(ingress["to_sign"]))
    except (KeyError, ValueError):
        ingress["timing_method"] = "daily_sign_scan"
        return
    boundary = sign_index * 30.0
    local_midnight = datetime.combine(observed_day, time.min, tzinfo=zone)
    scan_start = local_midnight.astimezone(timezone.utc) - timedelta(days=1)
    left = _julian_at(scan_start)
    stop = _julian_at(scan_start + timedelta(days=4))
    step = 3.0 / 24.0

    def residual(jd: float) -> float:
        when = _julian_to_datetime(jd)
        longitude = _sidereal_body_longitude(chart, when, str(ingress.get("planet") or ""))
        if longitude is None:
            return float("nan")
        return (longitude - boundary + 180.0) % 360.0 - 180.0

    previous_jd, previous = left, residual(left)
    current = left + step
    while current <= stop + 1e-9:
        value = residual(current)
        if math.isfinite(previous) and math.isfinite(value) and previous * value <= 0 and abs(previous - value) < 30:
            root = _bisect_root(residual, previous_jd, current)
            if root is not None:
                exact_local = _julian_to_datetime(root).astimezone(zone)
                if abs((exact_local.date() - observed_day).days) <= 1:
                    ingress["exact_time_local"] = exact_local.isoformat(timespec="minutes")
                    ingress["timing_method"] = "verified_sidereal_sign_ingress"
                    return
        previous_jd, previous = current, value
        current += step
    ingress["timing_method"] = "daily_sign_scan"


def _retrograde_calendar(
    chart: dict[str, Any], start: date, end: date, timezone_name: str
) -> list[dict[str, Any]]:
    """Calculate complete retrograde cycles that overlap the requested window."""
    zone = ZoneInfo(timezone_name)
    local_start = datetime.combine(start, time.min, tzinfo=zone).astimezone(timezone.utc)
    local_end = (datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone) - timedelta(microseconds=1)).astimezone(timezone.utc)
    scan_start, scan_end = local_start - timedelta(days=370), local_end + timedelta(days=370)
    cursor = scan_start
    cursor_jd = _julian_at(cursor)
    cursor_positions = _positions_at(chart, cursor)
    stations: dict[str, list[dict[str, Any]]] = defaultdict(list)
    step_days = 2.0
    while cursor < scan_end:
        next_cursor = min(cursor + timedelta(days=step_days), scan_end)
        next_jd = _julian_at(next_cursor)
        next_positions = _positions_at(chart, next_cursor)
        for body in _RETROGRADE_PLANETS:
            before = float((cursor_positions.get(body) or {}).get("speed_lon") or 0.0)
            after = float((next_positions.get(body) or {}).get("speed_lon") or 0.0)
            if before == 0.0 or after == 0.0 or before * after >= 0:
                continue

            def speed_at(jd: float, planet: str = body) -> float:
                return float((_positions_at(chart, _julian_to_datetime(jd)).get(planet) or {}).get("speed_lon") or 0.0)

            root = _bisect_root(speed_at, cursor_jd, next_jd)
            if root is None:
                continue
            moment = _julian_to_datetime(root)
            motion = "retrograde" if after < 0 else "direct"
            longitude = float((_positions_at(chart, moment).get(body) or {}).get("lon") or 0.0)
            stations[body].append({
                "moment_utc": moment,
                "motion": motion,
                "local": moment.astimezone(zone),
                "sign": _ZODIAC_SIGNS[int(longitude // 30.0) % 12],
            })
        cursor, cursor_jd, cursor_positions = next_cursor, next_jd, next_positions

    result: list[dict[str, Any]] = []
    for body, entries in stations.items():
        entries.sort(key=lambda item: item["moment_utc"])
        for index, station in enumerate(entries):
            if station["motion"] != "retrograde":
                continue
            direct = next((item for item in entries[index + 1:] if item["motion"] == "direct"), None)
            if direct is None or direct["moment_utc"] < local_start or station["moment_utc"] > local_end:
                continue
            result.append({
                "planet": body,
                "start": station["local"].isoformat(timespec="minutes"),
                "end": direct["local"].isoformat(timespec="minutes"),
                "start_sign": station["sign"],
                "end_sign": direct["sign"],
                "start_within_window": local_start <= station["moment_utc"] <= local_end,
                "end_within_window": local_start <= direct["moment_utc"] <= local_end,
                "status": "complete_cycle" if station["moment_utc"] >= local_start and direct["moment_utc"] <= local_end else "overlapping_cycle",
            })
    return sorted(result, key=lambda item: (item["start"], item["planet"]))


def _eclipse_alerts(
    chart: dict[str, Any], natal: dict[str, Any], start: date, end: date, timezone_name: str
) -> list[dict[str, Any]]:
    from .birthday_forecast import BirthdayEphemeris, _eclipse_events

    zone = ZoneInfo(timezone_name)
    start_utc = datetime.combine(start, time.min, tzinfo=zone).astimezone(timezone.utc)
    end_utc = (datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone)).astimezone(timezone.utc)
    sky_events = _eclipse_events(BirthdayEphemeris(), start_utc, end_utc, zone)
    targets: list[tuple[str, float]] = []
    for name, item in (natal.get("body_by_name") or {}).items():
        try:
            targets.append((str(name), float(item["longitude"]) % 360.0))
        except (KeyError, TypeError, ValueError):
            continue
    for name in ("Ascendant", "Midheaven", "Descendant", "IC"):
        longitude = _natal_longitude(natal, name)
        if longitude is not None:
            targets.append((name, longitude))

    result: list[dict[str, Any]] = []
    for item in sky_events:
        exact_utc = _parse_utc(str(item.get("exact_time_utc") or ""))
        positions = _positions_at(chart, exact_utc)
        solar = "solar" in str(item.get("title") or "").casefold()
        body = "Sun" if solar else "Moon"
        longitude = float((positions.get(body) or {}).get("lon") or 0.0) % 360.0
        sign = _ZODIAC_SIGNS[int(longitude // 30.0) % 12]
        contacts: list[dict[str, Any]] = []
        for target_name, target_lon in targets:
            separation = abs(((longitude - target_lon + 180.0) % 360.0) - 180.0)
            nearest = min(
                ((aspect, abs(separation - angle)) for aspect, angle in _ASPECT_ANGLES.items()),
                key=lambda pair: pair[1],
            )
            if nearest[1] <= 3.0:
                contacts.append({
                    "natal_point": target_name,
                    "aspect": nearest[0],
                    "orb_deg": round(nearest[1], 2),
                    "natal_house": _house_for_body(natal, target_name),
                })
        contacts.sort(key=lambda value: (value["orb_deg"], value["natal_point"]))
        local = exact_utc.astimezone(zone)
        title = str(item.get("title") or "Eclipse")
        result.append({
            "title": title,
            "kind": "solar" if solar else "lunar",
            "global_max_local": local.isoformat(timespec="minutes"),
            "global_max_utc": exact_utc.isoformat(timespec="minutes").replace("+00:00", "Z"),
            "sign": sign,
            "degree_in_sign": round(longitude % 30.0, 2),
            "natal_contacts_within_3_degrees": contacts,
            "interpretation": (
                f"The global maximum occurs with the {body} in {sign}. "
                + (f"The selected chart has a close {contacts[0]['aspect']} to natal {contacts[0]['natal_point']} (orb {contacts[0]['orb_deg']} degrees). " if contacts else "No major natal point falls within 3 degrees of a listed major aspect. ")
                + "This is a symbolic calendar marker; local visibility is not calculated and no event outcome is implied."
            ),
        })
    return result


def _event_month(event: dict[str, Any]) -> str:
    return str(event.get("start_date") or "")[:7]


def _index_score(value: float) -> int:
    return max(0, min(10, int(round(2.5 * math.sqrt(max(0.0, value))))))


def _build_dashboard(months: list[dict[str, Any]], events: list[dict[str, Any]], system: str) -> dict[str, Any]:
    rows = []
    for month in months:
        month_start = date.fromisoformat(month["key"] + "-01")
        month_end = date(
            month_start.year + (month_start.month == 12),
            1 if month_start.month == 12 else month_start.month + 1, 1,
        ) - timedelta(days=1)
        month_events = [
            event for event in events
            if date.fromisoformat(event["start_date"]) <= month_end
            and date.fromisoformat(event["end_date"]) >= month_start
        ]
        if system == "vedic":
            constructive = len({event.get("transit_body") for event in month_events if event.get("transit_body") == "Jupiter" and event.get("event_type") in {"gochar_period", "graha_drishti", "gochar_ingress"}})
            review = len({event.get("transit_body") for event in month_events if event.get("transit_body") in {"Saturn", "Mars", "Rahu", "Ketu"} and event.get("event_type") in {"gochar_period", "graha_drishti", "gochar_ingress"}})
            labels = ("Jupiter / growth themes", "Review / discipline themes")
        else:
            significant = [event for event in month_events if event.get("event_type") == "western_transit_contact"]
            constructive = len({
                (event.get("transit_body"), event.get("aspect"), event.get("natal_body"))
                for event in significant if event.get("aspect") in {"trine", "sextile"}
            })
            review = len({
                (event.get("transit_body"), event.get("aspect"), event.get("natal_body"))
                for event in significant if event.get("aspect") in {"square", "opposition", "quincunx"}
            })
            labels = ("Supportive aspect emphasis", "Review / adjustment emphasis")
        opportunity_index = _index_score(float(constructive))
        review_index = _index_score(float(review))
        month["opportunity_index"] = opportunity_index
        month["review_index"] = review_index
        focus_count = len(month_events) if system == "vedic" else len(significant)
        rows.append({
            "month": month["key"], "label": month["label"],
            "opportunity_index": opportunity_index, "review_index": review_index,
            "event_count": focus_count,
            "highlights": list(month.get("highlights") or []),
        })
    return {
        "rows": rows,
        "supportive_label": labels[0] if months else "Supportive emphasis",
        "review_label": labels[1] if months else "Review emphasis",
        "scale": "0-10 editorial exposure index based on calculated report events; not a probability or outcome forecast.",
    }


def _unique_contact_events(events: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    """Keep repeated exact passes available in calendars while avoiding duplicate prose."""
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in events:
        key = str(event.get("contact") or event.get("id") or "").strip().casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        selected.append(event)
        if limit is not None and len(selected) >= limit:
            break
    return selected


def _format_event_window(event: dict[str, Any]) -> str:
    try:
        start_day = date.fromisoformat(str(event.get("start_date"))[:10])
        end_day = date.fromisoformat(str(event.get("end_date") or event.get("start_date"))[:10])
    except (TypeError, ValueError):
        return ""
    if start_day == end_day:
        return start_day.strftime("%d %b %Y")
    return f"{start_day.strftime('%d %b %Y')} to {end_day.strftime('%d %b %Y')}"


def _planetary_link_summary(event: dict[str, Any]) -> str:
    transit = str(event.get("transit_body") or "the transiting planet")
    target = str(event.get("natal_body") or "the natal point")
    transit_meaning = _PLANET_MEANINGS.get(transit, "a changing focus")
    target_meaning = _PLANET_MEANINGS.get(target, "a personal theme")
    if transit.casefold() == target.casefold():
        return f"revisits the natal {transit} theme of {transit_meaning}"
    return f"links {transit_meaning} with natal {target}'s themes of {target_meaning}"


def _transit_event_interpretation(event: dict[str, Any], system: str) -> str:
    transit = str(event.get("transit_body") or "The transiting planet")
    target = str(event.get("natal_body") or "natal placement")
    transit_meaning = _PLANET_MEANINGS.get(transit) or {
        "Rahu": "ambition and unfamiliar aims",
        "Ketu": "review and release",
    }.get(transit, "a changing focus")
    target_meaning = _PLANET_MEANINGS.get(target, "a personal theme")
    house = event.get("natal_house")
    house_theme = str(event.get("natal_house_theme") or "").strip()

    if event.get("event_type") == "gochar_period":
        window = _format_event_window(event)
        sign = str(event.get("transit_sign") or "the listed sign")
        return (
            f"In sidereal Gochar, {transit} occupies {sign} during {window}. Traditional symbolism links this period with "
            f"{transit_meaning}. Read it as broad context alongside the report's natal sign contacts, not as a specific forecast. "
            "Notice where the theme appears in your responsibilities and choose a practical step. "
            "This is sign-based Gochar, not a degree-exact natal aspect or a guaranteed event. Let current information guide important choices."
        )

    if event.get("event_type") == "gochar_ingress":
        evidence = event.get("evidence") or {}
        source_sign = str(evidence.get("from_sign") or "the previous sign")
        destination_sign = str(evidence.get("to_sign") or "a new sign")
        window = _format_event_window(event)
        from_house = evidence.get("from_house_lagna")
        to_house = evidence.get("to_house_lagna")
        if from_house and to_house:
            from_theme = _HOUSE_THEMES.get(int(from_house), "the prior chart area")
            to_theme = _HOUSE_THEMES.get(int(to_house), "a new chart area")
            house_context = f"From the Lagna, its house emphasis shifts from {from_theme} to {to_theme}."
        else:
            house_context = "No Lagna-based house emphasis is assigned for this birth-time setting."
        return (
            f"The daily sidereal scan places {transit} in {destination_sign} on {window}, following its move from {source_sign}. "
            f"{house_context} In Vedic Gochar, an ingress marks a change in sign context, not a degree-exact natal aspect or a guaranteed event. "
            "Review affected priorities gradually and use the date as a check-in rather than a deadline. Let practical circumstances guide the next step."
        )

    if event.get("sign_based"):
        ordinal = int(event.get("aspect_number") or 7)
        ordinal_text = _VEDIC_ASPECT_ORDINALS.get(ordinal, f"{ordinal}th")
        transit_sign = str(event.get("transit_sign") or "").strip()
        source_sign = f" in {transit_sign}" if transit_sign else ""
        reading = (
            f"In the sidereal chart, {transit}{source_sign} casts its {ordinal_text}-sign Graha Drishti to the sign containing natal {target}. "
            f"The traditional symbolism links {transit_meaning} with {target_meaning}."
        )
        if house and house_theme:
            reading += f" That natal placement is in house {house}, associated with {house_theme}."
        else:
            reading += " Birth-time-dependent house context is not used for this contact."
        return reading + " Use the window as a prompt to review this topic with care; it is sign-based, not a degree-exact aspect or guaranteed event."

    aspect = str(event.get("aspect") or "contact").casefold()
    aspect_phrase = _ASPECT_PHRASES.get(aspect, "makes a contact with")
    transit_sign = str(event.get("transit_sign") or "").strip()
    natal_sign = str(event.get("natal_sign") or "").strip()
    evidence = event.get("evidence") or {}
    orb = evidence.get("orb_deg")
    phase = str(evidence.get("phase") or "").casefold()
    motion = str(evidence.get("motion") or "").casefold()
    transit_placement = f" in {transit_sign}" if transit_sign else ""
    natal_placement = f" in {natal_sign}" if natal_sign else ""
    reading = (
        f"{transit}{transit_placement} {aspect_phrase} your natal {target}{natal_placement}. "
        + "This contact " + _planetary_link_summary(event) + "."
    )
    if house and house_theme:
        reading += f" Your natal {target} is in house {house}, associated with {house_theme}."
    elif target.casefold() in {"ascendant", "midheaven", "descendant", "ic", "mc"}:
        reading += f" The contact involves the natal {target}, a chart angle used to describe direction and orientation."
    else:
        reading += " Birth-time-dependent house context is not used for this contact."
    if aspect in {"trine", "sextile"}:
        dynamic = "This supportive aspect can make coordination easier, though its value still depends on choices and circumstances."
        prompt = f"Look for one concrete way to apply {transit_meaning} to {house_theme or target_meaning}, then review the result before expanding the effort."
    elif aspect == "square":
        dynamic = "This challenging angle flags friction between the themes; it does not predict failure or call for a dramatic response."
        prompt = f"Check whether pressure around {transit_meaning} is complicating {house_theme or target_meaning}; set one clear limit and adjust the plan if needed."
    elif aspect == "opposition":
        dynamic = "This angle places two needs in contrast, making balance and perspective more useful than an all-or-nothing choice."
        prompt = f"Compare {transit_meaning} with {house_theme or target_meaning}, clarify what each requires, and choose a workable boundary or compromise."
    elif aspect == "quincunx":
        dynamic = "This adjustment aspect can expose an awkward fit in timing or approach; small changes are easier to assess."
        prompt = f"Notice where {transit_meaning} does not fit smoothly with {house_theme or target_meaning}; change one part of the timing or method and reassess."
    else:
        dynamic = "This close contact concentrates both themes, which may bring focus as well as intensity."
        prompt = f"Give {transit_meaning} and {target_meaning} one clear priority; decide what can wait before adding another commitment."
    reading += " " + dynamic
    timing_notes = []
    if orb is not None:
        try:
            timing_notes.append(f"the closest reported orb is {float(orb):.2f} degrees")
        except (TypeError, ValueError, OverflowError):
            pass
    if phase in {"applying", "separating"}:
        timing_notes.append(f"the recorded phase is {phase}")
    if motion in {"direct", "retrograde"}:
        timing_notes.append(f"the transit is {motion}")
    if timing_notes:
        reading += " Timing evidence: " + "; ".join(timing_notes) + "."
    reading += " " + prompt + " Treat this as symbolic context, not a guaranteed outcome."
    return reading


def _area_event_relevance(event: dict[str, Any], config: dict[str, Any]) -> int:
    try:
        house = int(event.get("natal_house")) if event.get("natal_house") is not None else None
    except (TypeError, ValueError):
        house = None
    if house in config["houses"]:
        return 4
    target = str(event.get("natal_body") or "").casefold()
    if target in {str(name).casefold() for name in config["natal_targets"]}:
        return 2
    if event.get("event_type") in {"gochar_period", "gochar_ingress"} and event.get("transit_body") in config["gochar_bodies"]:
        return 1
    return 0


def _area_narratives(events: list[dict[str, Any]], system: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for key, config in _AREA_CONFIG.items():
        scored = [
            (event, _area_event_relevance(event, config))
            for event in events
            if system == "vedic" or event.get("event_type") == "western_transit_contact"
        ]
        relevant = [item for item in scored if item[1] > 0]
        relevant.sort(key=lambda pair: (-pair[1], -abs(float(pair[0].get("score") or 0.0)), pair[0]["start_date"]))
        selected = _unique_contact_events([item[0] for item in relevant], limit=3)
        if selected:
            evidence = "; ".join(
                f"{event['contact']} ({_format_event_window(event)})" for event in selected
            )
        else:
            evidence = "no close natal contact matched this section's chart filters"
        direct_houses = sorted({
            int(event["natal_house"])
            for event in selected
            if event.get("natal_house") is not None and int(event["natal_house"]) in config["houses"]
        })
        if direct_houses:
            house_notes = "; ".join(
                f"house {house} ({_HOUSE_THEMES.get(house, 'natal chart themes')})"
                for house in direct_houses[:2]
            )
            house_context = f"The closest house links are {house_notes}."
        elif selected:
            house_context = "These selected contacts reach related natal planets or broad sign periods, rather than directly activating one of this section's main houses."
        else:
            house_context = "No direct natal-house activation stood out under the selected targets and timing settings."
        if selected:
            lead = selected[0]
            chart_link = (
                f"The clearest personal link is {lead['contact']}; it "
                f"{_planetary_link_summary(lead)}."
            )
        else:
            chart_link = "No selected close contact provides a direct natal-planet link for this section."
        method_note = (
            "Vedic dates use sidereal Gochar and sign-level Graha Drishti, not degree-exact aspects."
            if system == "vedic" else
            "Western dates use tropical degree contacts, with exact times printed only after numerical verification."
        )
        title = config["title"]
        narrative = (
            f"For {title.lower()}, the central theme is {config['focus']}. The closest calculated windows are {evidence}. "
            f"{chart_link} {house_context} {config['reader_guidance']} "
            f"Micro-action: {config['action']} {method_note} "
            "Ground consequential choices in current facts and qualified guidance where appropriate."
        )
        result[key] = {
            "title": title,
            "narrative": narrative,
            "selected_event_ids": [event["id"] for event in selected],
            "evidence_contacts": [event["contact"] for event in selected],
            "micro_action": config["action"],
        }
    return result


def _vedic_monthly_fallback(
    month: dict[str, Any],
    strongest: list[dict[str, Any]],
    house_themes: list[str],
    *,
    count: int,
    opportunity: int,
    review: int,
) -> str:
    def short_contact(event: dict[str, Any]) -> str:
        event_type = str(event.get("event_type") or "")
        body = str(event.get("transit_body") or "A transiting graha")
        if event_type == "graha_drishti":
            aspect_number = int(event.get("aspect_number") or 7)
            ordinal = _VEDIC_ASPECT_ORDINALS.get(aspect_number, f"{aspect_number}th")
            target = str(event.get("natal_body") or "natal graha")
            evidence = event.get("evidence") or {}
            natal_sign = str(event.get("natal_sign") or evidence.get("natal_sign") or "").strip()
            transit_sign = str(event.get("transit_sign") or "").strip()
            contact = f"{body}'s {ordinal}-sign aspect"
            if transit_sign:
                contact += f" from {transit_sign}"
            contact += f" to natal {target}"
            if natal_sign:
                contact += f" in {natal_sign}"
        elif event_type == "gochar_period":
            contact = f"{body} in {event.get('transit_sign') or 'its current sign'}"
        elif event_type == "gochar_ingress":
            evidence = event.get("evidence") or {}
            contact = f"{body} enters {evidence.get('to_sign') or 'a new sign'}"
        else:
            contact = str(event.get("contact") or "a selected sign-based contact")
        try:
            start = date.fromisoformat(str(event.get("start_date"))[:10])
            end = date.fromisoformat(str(event.get("end_date") or event.get("start_date"))[:10])
            start_label = start.strftime("%d %b").lstrip("0")
            end_label = end.strftime("%d %b").lstrip("0")
            date_label = start_label if start == end else f"{start_label} to {end_label}"
            return f"{contact} ({date_label})"
        except (TypeError, ValueError):
            return contact

    contact_options = [short_contact(event) for event in strongest[:2]]
    contact_options = [contact for contact in contact_options if contact]
    label = str(month.get("label") or "This month")
    if house_themes:
        chart_context = f"These links involve {house_themes[0]}."
    else:
        chart_context = "No time-dependent house emphasis is assigned to these links."
    if opportunity > review:
        guidance = "Advance one priority and set a checkpoint to review conditions."
    elif review > opportunity:
        guidance = "Confirm assumptions, clarify expectations, and leave room for adjustment."
    else:
        guidance = "Keep one forward step and one review checkpoint visible."

    def compose(limit: int) -> str:
        contacts = contact_options[:limit]
        if contacts:
            contact_sentence = "The clearest contacts are " + " and ".join(contacts) + "."
        else:
            contact_sentence = "No close natal sign contact matched the selected scan settings."
        return (
            f"{label} includes {count} major Vedic transit windows. {contact_sentence} {chart_context} "
            f"Supportive emphasis is {opportunity}/10 and review emphasis is {review}/10; these editorial scores describe the contact mix, not probabilities. "
            f"{guidance} Use the dates as prompts for timely review, not fixed predictions. "
            "This report uses sidereal Gochar and sign-based Graha Drishti, not degree-exact aspects. "
            "Let current facts and direct communication guide important choices."
        )

    narrative = compose(2)
    if len(narrative.split()) > 110:
        narrative = compose(1)
    if len(narrative.split()) > 110:
        narrative = compose(0)
    for filler in (
        "Compare these themes with current responsibilities before changing course.",
        "Review plans as new information becomes available.",
    ):
        if len(narrative.split()) >= 90:
            break
        if len(narrative.split()) + len(filler.split()) <= 110:
            narrative += " " + filler
    return narrative


def _monthly_narratives(months: list[dict[str, Any]], events: list[dict[str, Any]], system: str) -> None:
    forecast_start = date.fromisoformat(str((months[0] if months else {}).get("coverage_from") or "1900-01-01"))
    forecast_end = date.fromisoformat(str((months[-1] if months else {}).get("coverage_to") or "2999-12-31"))
    for month in months:
        month_start = date.fromisoformat(month["key"] + "-01")
        month_end = date(
            month_start.year + (month_start.month == 12),
            1 if month_start.month == 12 else month_start.month + 1, 1,
        ) - timedelta(days=1)
        month_events = [
            event for event in events
            if date.fromisoformat(event["start_date"]) <= month_end
            and date.fromisoformat(event["end_date"]) >= month_start
            and (system == "vedic" or event.get("event_type") == "western_transit_contact")
        ]
        def monthly_priority(event: dict[str, Any]) -> tuple[int, int, int, float, str]:
            evidence = event.get("evidence") or {}
            exact_in_month = any(
                str(detail.get("local") or "")[:7] == month["key"]
                for detail in evidence.get("exact_contact_details") or []
                if isinstance(detail, dict)
            )
            try:
                event_start = date.fromisoformat(str(event["start_date"])[:10])
                event_end = date.fromisoformat(str(event["end_date"])[:10])
            except (KeyError, TypeError, ValueError):
                event_start = event_end = month_start
            event_changes_in_month = (
                (month_start <= event_start <= month_end and event_start > forecast_start)
                or (month_start <= event_end <= month_end and event_end < forecast_end)
            )
            duration = max(0, (event_end - event_start).days)
            return (
                -int(exact_in_month),
                -int(event_changes_in_month),
                duration,
                -abs(float(event.get("score") or 0.0)),
                str(event.get("start_date") or ""),
            )

        ranked = sorted(month_events, key=monthly_priority)
        strongest = _unique_contact_events(ranked, limit=3)
        month["highlights"] = [event["contact"] for event in strongest]
        evidence = "; ".join(
            f"{event['contact']} ({_format_event_window(event)})" for event in strongest
        ) or "no close transit window was identified by the selected scan settings"
        house_themes = list(dict.fromkeys(
            str(event.get("natal_house_theme") or "").strip()
            for event in strongest if event.get("natal_house_theme")
        ))
        chart_context = (
            " The natal placements connect these contacts with " + ", ".join(house_themes[:2]) + "."
            if house_themes else " The selected contacts do not add a time-dependent natal house emphasis here."
        )
        chart_links = []
        for event in strongest[:2]:
            chart_links.append(f"{event['contact']} {_planetary_link_summary(event)}")
        chart_link_note = (
            " Chart-specific readings: " + "; and ".join(chart_links) + "."
            if chart_links else " No close natal contact matched the selected scan settings."
        )
        method_note = (
            " Exact degree contacts are not claimed for the Vedic sign-based periods."
            if system == "vedic" else " Exact times appear only when the ephemeris verifies a crossing."
        )
        opportunity = int(month.get("opportunity_index") or 0)
        review = int(month.get("review_index") or 0)
        if opportunity > review:
            planning_prompt = "The supportive count is higher than the review count; choose one priority to advance, then set a checkpoint to see whether conditions still support it."
        elif review > opportunity:
            planning_prompt = "The review count is higher than the supportive count; confirm assumptions, clarify one expectation, and leave room for a practical adjustment."
        else:
            planning_prompt = "The counts are balanced; keep one forward step and one review checkpoint visible in your plan."
        count = int(month.get("event_count") or 0)
        if system == "vedic":
            month["narrative"] = _vedic_monthly_fallback(
                month,
                strongest,
                house_themes,
                count=count,
                opportunity=opportunity,
                review=review,
            )
        else:
            month["narrative"] = (
                f"For the dates covered in {month['label']}, the scan found {count} windows for the selected transiting planets. "
                f"The clearest chart contacts are {evidence}.{chart_context}{chart_link_note} "
                f"Supportive emphasis is {opportunity}/10 and review emphasis is {review}/10; these editorial indexes describe contact counts, not outcome odds. "
                f"{planning_prompt} Let current facts guide decisions. {method_note}"
            )
        month["selected_event_ids"] = [event["id"] for event in strongest]


def _overview_narrative(
    start: date, end: date, events: list[dict[str, Any]], months: list[dict[str, Any]], system: str,
) -> str:
    major = [
        event for event in events
        if system == "vedic" or event.get("event_type") == "western_transit_contact"
    ]
    leading_events = _unique_contact_events(sorted(
        major, key=lambda item: (-abs(float(item.get("score") or 0.0)), item["start_date"])
    ), limit=3)
    contact_summary = "; ".join(item["contact"] for item in leading_events)
    if not contact_summary:
        contact_summary = "No close contact matched the selected transit bodies, natal targets, and scan settings."
    bodies = sorted(
        {str(item.get("transit_body")) for item in major if item.get("transit_body")},
        key=lambda name: (-sum(1 for item in major if item.get("transit_body") == name), name),
    )[:3]
    active_months = sorted(months, key=lambda item: (-int(item.get("event_count") or 0), item["key"]))[:3]
    month_summary = ", ".join(item["label"] for item in active_months) or "the selected forecast period"
    method = (
        "Vedic timing follows sidereal Gochar and sign-based Graha Drishti; it does not claim degree-exact natal aspects."
        if system == "vedic" else
        "Western timing follows tropical degree contacts, with exact times shown only after a crossing is numerically verified."
    )
    return (
        f"Across {start.strftime('%d %B %Y')} through {end.strftime('%d %B %Y')}, the {system.title()} scan identified "
        f"{len(major)} calculated transit windows under the selected settings. The most represented transiting bodies are "
        f"{', '.join(bodies) if bodies else 'none'}; the highest-salience contacts include {contact_summary}. "
        f"More windows are grouped in {month_summary}. {method} The dashboard compares supportive emphasis with review emphasis by month. "
        "These indexes describe the report's calculated event mix, not probabilities or predicted outcomes. Use the month pages to compare symbolic timing with your actual responsibilities, relationships, and resources. "
        "Choose specific, reversible steps where useful, check assumptions when plans feel demanding, and let current evidence guide important decisions."
    )


def _peak_calendar(events: list[dict[str, Any]], system: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for event in events:
        if system == "western":
            if event.get("event_type") != "western_transit_contact":
                continue
            evidence = event.get("evidence") or {}
            exact_details = evidence.get("exact_contact_details") or []
            if exact_details:
                for detail in exact_details:
                    motion = str(detail.get("motion") or "").strip()
                    motion_note = f" ({motion})" if motion else ""
                    entries.append({
                        "event_id": event["id"], "date": str(detail.get("local") or "")[:16],
                        "contact": event["contact"],
                        "status": "verified exact contact" + motion_note,
                        "event_type": event["event_type"], "exact": True,
                    })
            else:
                entries.append({
                    "event_id": event["id"], "date": event["start_date"][:16],
                    "contact": event["contact"],
                    "status": "sampled window; exact crossing unverified",
                    "event_type": event["event_type"], "exact": False,
                })
        elif event.get("event_type") == "gochar_ingress":
            evidence = event.get("evidence") or {}
            exact = evidence.get("exact_time_local")
            entries.append({
                "event_id": event["id"], "date": (exact or event["start_date"])[:16],
                "contact": event["contact"],
                "status": "verified sidereal sign ingress" if exact else "daily sign-scan date; time unverified",
                "event_type": event["event_type"], "exact": bool(exact),
            })
        elif event.get("event_type") == "graha_drishti":
            entries.append({
                "event_id": event["id"], "date": f"{event['start_date']} to {event['end_date']}",
                "contact": event["contact"], "status": "sign-based window; no exact time claimed",
                "event_type": event["event_type"], "exact": False,
            })
    return sorted(entries, key=lambda item: (str(item["date"]), item["contact"]))


def _methodology(chart: dict[str, Any], settings: dict[str, Any], system: str) -> dict[str, Any]:
    if system == "vedic":
        calculation = (
            "Sidereal positions use the configured ayanamsha. Gochar sign windows and classical Parashari Graha Drishti are scanned daily. "
            "Every included graha receives a full seventh-sign aspect; Mars also receives full fourth/eighth aspects, Jupiter fifth/ninth, and Saturn third/tenth. "
            "Rahu and Ketu use only the seventh aspect here; additional node-aspect conventions are not applied. "
            "Only full sign-counted aspects are reported; fractional aspect strengths and degree-exact drishti are not calculated. "
            "A sign ingress clock time is shown only when a boundary crossing is numerically refined; Graha Drishti is sign-based and has no exact degree contact time."
        )
    else:
        calculation = (
            "Tropical planetary longitudes are calculated with the configured ephemeris and scanned at the requested cadence. Natal contacts are grouped into local-calendar windows. "
            "Every contact window is searched for repeated exact crossings, including retrograde return passes. Exact times are shown only after a numerical crossing is bracketed and refined; remaining dates are labelled as sampled windows."
        )
    backend = "moseph" if (os.getenv("EPHEMERIS_BACKEND") or "swieph").strip().casefold() == "moseph" else "swieph"
    dashboard_method = (
        "Monthly scores use a 0-10 editorial scale: Western counts distinct selected-planet aspect/target contacts by supportive or review aspect class; "
        "Vedic counts distinct Jupiter versus Saturn/Mars/Rahu/Ketu influences. The displayed score is rounded from 2.5 times the square root of the count."
    )
    return {
        "calculation": calculation,
        "ephemeris_backend": "Moshier analytic ephemeris" if backend == "moseph" else "Swiss Ephemeris with configured data files",
        "system": system,
        "zodiac": chart.get("zodiac"),
        "house_system": chart.get("house_system"),
        "ayanamsha": (chart.get("options") or {}).get("ayanamsha") if system == "vedic" else None,
        "timezone": (chart.get("place") or {}).get("tz") or "UTC",
        "sampling": settings.get("sampling"),
        "transit_bodies": settings.get("transit_bodies"),
        "natal_targets": settings.get("natal_targets"),
        "aspect_types": settings.get("aspect_types"),
        "orb_deg": settings.get("orb_deg"),
        "dashboard_note": "Monthly indexes describe the prominence of selected calculated event classes. They are editorial summaries, not statistical probabilities, risk of harm, or financial estimates.",
        "dashboard_method": dashboard_method,
        "limitations": [
            "Astrology is a symbolic interpretive tradition and does not establish cause or guarantee outcomes.",
            "No local eclipse visibility calculation is included.",
            "Well-being language is reflective and is not medical diagnosis or treatment guidance.",
            "Financial themes are not investment, tax, or legal advice.",
            "When birth time is unknown, time-dependent angles and houses are omitted.",
            "Exact transit timing is conditional on the supplied birth date, time, place, and time zone; approximate birth times can shift time-sensitive natal placements, houses, and contacts.",
        ],
    }


async def _interpret_with_llm(report: dict[str, Any]) -> tuple[str, str, int]:
    system_name = report["meta"]["system"]
    months = report.get("monthly_timeline") or []
    events_per_month = 3 if system_name == "vedic" else 2
    event_limit = min(24, max(1, len(months) * events_per_month))
    events = sorted(
        report["events"],
        key=lambda item: (-float(item.get("score") or 0), item["start_date"], item["id"]),
    )[:event_limit]
    evidence = [
        {
            "id": item["id"],
            "type": item["event_type"],
            "contact": item["contact"],
            "transit_body": item.get("transit_body"),
            "natal_body": item.get("natal_body"),
            "aspect": item.get("aspect"),
            "start_date": item["start_date"],
            "end_date": item["end_date"],
            "transit_sign": item.get("transit_sign"),
            "natal_sign": item.get("natal_sign"),
            "natal_house": item.get("natal_house"),
            "natal_house_theme": item.get("natal_house_theme"),
            "calculation_evidence": item.get("evidence"),
        }
        for item in events
    ]
    life_areas = report.get("life_areas") or {}
    completion_token_budget = (
        700
        + len(life_areas) * 200
        + len(months) * 200
        + len(events) * 150
    )
    method = (
        "Interpret Western tropical degree-based aspects, including their recorded orb, phase and dates."
        if system_name == "western"
        else "Interpret Vedic sidereal sign-based Gochar and Parashari Graha Drishti. Never describe these as degree-exact aspects."
    )
    system_prompt = (
        "You write careful, reflective astrology report copy. Use only the supplied calculated evidence. "
        "Do not invent dates, chart facts, guaranteed outcomes, medical claims, or financial promises. "
        "Use non-deterministic language and practical reflection prompts. For each contact, explain both planetary themes, "
        "the aspect dynamic, and the supplied natal house when present. Do not claim an exact time unless exact crossing evidence is supplied. "
        + method + " Return only valid JSON."
    )
    user_prompt = json.dumps(
        {
            "task": (
                "Write a 120-160 word overview; a 90-115 word narrative for each supplied life-area key; "
                "exactly one 90-110 word narrative for every supplied month, aiming for about 95 words; "
                "and exactly one 55-80 word interpretation for every supplied event. Count the words and keep each text inside its requested range. "
                + ("For Vedic monthly text, prioritize no more than two concise sign-based contacts per month. " if system_name == "vedic" else "")
                + "Keep each statement specific to the calculated evidence and avoid repeating generic advice."
            ),
            "report_system": system_name,
            "window": report["window"],
            "events": evidence,
            "life_areas": {
                key: {"title": value.get("title"), "selected_evidence": value.get("evidence_contacts")}
                for key, value in (report.get("life_areas") or {}).items()
            },
            "months": [
                {
                    "key": item.get("key"), "label": item.get("label"),
                    "coverage_from": item.get("coverage_from"),
                    "coverage_to": item.get("coverage_to"),
                    "partial_period": item.get("partial_period"),
                    "event_count": item.get("event_count"),
                    "highlights": item.get("highlights"),
                }
                for item in report.get("monthly_timeline") or []
            ],
            "response_shape": {
                "overview": "string",
                "life_areas": {"career_business": "string", "money_finances": "string", "love_relationships": "string", "health_wellbeing": "string"},
                "monthly_forecasts": [{"month": "YYYY-MM", "text": "string"}],
                "interpretations": [{"event_id": "E001", "text": "string"}],
            },
        },
        ensure_ascii=False,
    )
    text, model = await generate_section_text_with_metadata(
        system_prompt,
        user_prompt,
        max_tokens=min(16000, completion_token_budget),
        response_format={"type": "json_object"},
    )
    try:
        result = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise LLMUnavailableError("Transit report LLM returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise LLMUnavailableError("Transit report LLM response must be a JSON object")
    overview = str(result.get("overview") or "").strip()
    interpretations = result.get("interpretations")
    if not overview or not isinstance(interpretations, list):
        raise LLMUnavailableError("Transit report LLM response is missing required report content")
    valid_ids = {item["id"] for item in events}
    by_id: dict[str, str] = {}
    for item in interpretations:
        if not isinstance(item, dict):
            continue
        event_id = str(item.get("event_id") or "")
        content = _fit_word_range(item.get("text"), 55, 80)
        if event_id in valid_ids and content:
            by_id[event_id] = content
    for event in report["events"]:
        if event["id"] in by_id:
            event["interpretation"] = by_id[event["id"]]
    area_text = result.get("life_areas")
    if isinstance(area_text, dict):
        for key, text_value in area_text.items():
            fitted = _fit_word_range(text_value, 90, 115)
            if key in report.get("life_areas", {}) and fitted:
                report["life_areas"][key]["narrative"] = fitted
    month_text = result.get("monthly_forecasts")
    if isinstance(month_text, list):
        month_by_key = {str(item.get("key")): item for item in report.get("monthly_timeline") or []}
        for item in month_text:
            if not isinstance(item, dict):
                continue
            month_key = str(item.get("month") or "")
            fitted = _fit_word_range(item.get("text"), 90, 110)
            if month_key in month_by_key and fitted:
                month_by_key[month_key]["narrative"] = fitted
    fitted_overview = _fit_word_range(overview, 120, 160)
    if fitted_overview:
        overview = fitted_overview
    else:
        overview = str(report.get("overview") or overview)
    return overview, model, len(by_id)


def _fit_word_range(value: Any, minimum: int, maximum: int) -> str | None:
    """Keep complete sentences inside a requested word range where possible."""
    text = " ".join(str(value or "").split())
    words = text.split()
    if minimum <= len(words) <= maximum:
        return text
    if len(words) < minimum:
        return None

    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    accepted: list[str] = []
    for sentence in sentences:
        candidate = " ".join([*accepted, sentence])
        if len(candidate.split()) > maximum:
            break
        accepted.append(sentence)
    candidate = " ".join(accepted)
    if minimum <= len(candidate.split()) <= maximum:
        return candidate

    clipped = " ".join(words[:maximum]).rstrip(" ,;:-")
    if clipped and clipped[-1] not in ".!?":
        clipped += "."
    return clipped if minimum <= len(clipped.split()) <= maximum else None


async def build_transit_report(
    chart_input: dict[str, Any],
    window: dict[str, Any],
    options: dict[str, Any],
    *,
    name: str | None = None,
    place_label: str | None = None,
    llm: bool = True,
) -> dict[str, Any]:
    """Calculate a system-specific timeline and return a PDF-ready JSON model."""
    from .chart_settings import normalize_chart_settings

    chart = _normalize_month_chart(normalize_chart_settings(chart_input))
    options = dict(options or {})
    if chart["system"] == "western":
        options["transit_bodies"] = _normalize_western_transit_bodies(
            options.get("transit_bodies") or _REPORT_WESTERN_TRANSITS
        )
        options["aspect_types"] = options.get("aspect_types") or [
            "conjunction", "opposition", "square", "trine", "sextile", "quincunx"
        ]
        options["orb_deg"] = 3.0 if options.get("orb_deg") is None else float(options["orb_deg"])
    start = date.fromisoformat(str(window.get("from") or window.get("start")))
    end = date.fromisoformat(str(window.get("to") or window.get("end")))
    timezone_name = str((chart.get("place") or {}).get("tz") or "UTC")
    ZoneInfo(timezone_name)  # Fail the job clearly for invalid IANA names.
    natal = _make_natal_profile(chart)
    if chart["system"] == "vedic":
        events, gochar_snapshots, ingresses = _vedic_daily_events(
            chart, natal, start, end, options
        )
    else:
        events = _western_events(chart, natal, start, end, options)
        gochar_snapshots, ingresses = [], []

    for index, event in enumerate(events, start=1):
        event["id"] = f"E{index:03d}"
    monthly_timeline = _timeline_months(start, end)
    for month in monthly_timeline:
        month_start = date.fromisoformat(f"{month['key']}-01")
        month_end = date(
            month_start.year + (month_start.month == 12),
            1 if month_start.month == 12 else month_start.month + 1,
            1,
        ) - timedelta(days=1)
        covered_start = max(start, month_start)
        covered_end = min(end, month_end)
        month["coverage_from"] = covered_start.isoformat()
        month["coverage_to"] = covered_end.isoformat()
        month["partial_period"] = covered_start != month_start or covered_end != month_end
        month_events = [
            event for event in events
            if date.fromisoformat(event["start_date"]) <= month_end
            and date.fromisoformat(event["end_date"]) >= month_start
        ]
        focused_events = [
            event for event in month_events
            if chart["system"] == "vedic" or event.get("event_type") == "western_transit_contact"
        ]
        month["event_count"] = len(focused_events)
        month["all_event_count"] = len(month_events)
        month["highlights"] = [event["contact"] for event in _unique_contact_events(sorted(
            focused_events,
            key=lambda item: (-float(item.get("score") or 0), item.get("start_date") or ""),
        ), limit=3)]
    zodiac = str(chart.get("zodiac") or ("sidereal" if chart["system"] == "vedic" else "tropical"))
    default_transits = (
        list(_VEDIC_TRANSIT_BODIES)
        if chart["system"] == "vedic"
        else list(_REPORT_WESTERN_TRANSITS)
    )
    if events:
        most_common = sorted(
            {str(event.get("transit_body") or "") for event in events if event.get("transit_body")},
            key=lambda body: (
                -sum(1 for event in events if event.get("transit_body") == body),
                body,
            ),
        )[:3]
        overview = (
            f"From {start.strftime('%d %B %Y')} through {end.strftime('%d %B %Y')}, the "
            f"{chart['system'].title()} scan identified {len(events)} calculated transit windows. "
            + (f"The most represented transiting bodies are {', '.join(most_common)}. " if most_common else "")
            + "Dates and contacts follow the selected calculation method and settings; use the interpretations as prompts for reflection."
        )
    else:
        overview = (
            f"From {start.strftime('%d %B %Y')} through {end.strftime('%d %B %Y')}, no reportable contacts "
            "matched the selected calculation settings. Try a wider orb, more transit bodies, or a finer sampling cadence."
        )
    requested_vedic_targets = options.get("natal_targets")
    requested_vedic_target_names = {str(item).casefold() for item in requested_vedic_targets or []}
    report_vedic_targets = [
        target for target in _VEDIC_NATAL_TARGET_ORDER
        if target in natal.get("body_by_name", {})
        and (chart.get("time_known", True) is not False or target != "Moon")
        and (not requested_vedic_targets or target.casefold() in requested_vedic_target_names)
    ]
    configured_western_targets = options.get("natal_targets")
    if chart["system"] == "western":
        if configured_western_targets is None:
            western_targets = list((natal.get("body_by_name") or {}).keys())
            if chart.get("time_known", True) is not False:
                if (natal.get("angles") or {}).get("ascendant") is not None:
                    western_targets.append("Ascendant")
                if (natal.get("angles") or {}).get("mc") is not None:
                    western_targets.append("Midheaven")
        elif isinstance(configured_western_targets, (list, tuple, set)):
            western_targets = [str(item) for item in configured_western_targets]
        else:
            western_targets = [str(configured_western_targets)]
        report_western_targets = list(dict.fromkeys(western_targets))
    else:
        report_western_targets = None
    report: dict[str, Any] = {
        "meta": {
            "product": "transit_timeline_report",
            "pipeline_version": TRANSIT_REPORT_PIPELINE_VERSION,
            "system": chart["system"],
            "zodiac": zodiac,
            "house_system": chart.get("house_system"),
            "ayanamsha": (chart.get("options") or {}).get("ayanamsha") if chart["system"] == "vedic" else None,
            "timezone": timezone_name,
            "llm_requested": bool(llm),
        },
        "window": {"from": start.isoformat(), "to": end.isoformat()},
        "profile": {
            "name": name,
            "place_label": place_label,
            "birth_date": chart.get("date"),
            "birth_time_known": chart.get("time_known", True) is not False,
            "time_precision": chart.get("birth_time_precision"),
            "sun_sign": (natal.get("body_by_name") or {}).get("Sun", {}).get("sign"),
            "moon_sign": (natal.get("body_by_name") or {}).get("Moon", {}).get("sign") if natal.get("time_known") else None,
            "lagna_sign": natal.get("lagna_sign"),
            "birth_time_note": _birth_time_note(
                chart,
                time_known=chart.get("time_known", True) is not False,
            ),
        },
        "natal_chart": natal,
        "settings": {
            "sampling": "daily sign scan" if chart["system"] == "vedic" else f"every {int(options.get('step_days') or 1)} day(s)",
            "transit_bodies": options.get("transit_bodies") or default_transits,
            "natal_targets": report_vedic_targets if chart["system"] == "vedic" else report_western_targets,
            "aspect_types": options.get("aspect_types") if chart["system"] == "western" else None,
            "orb_deg": options.get("orb_deg", 3.0) if chart["system"] == "western" else None,
        },
        "method": {
            "western": (
                "Tropical transit positions are sampled at the requested cadence. Contact windows are grouped by the chart-location calendar date; exact contact times are displayed only when the ephemeris verifies a crossing."
            ) if chart["system"] == "western" else None,
            "vedic": (
                "Sidereal Gochar signs and classical Parashari Graha Drishti are scanned daily. Every included graha aspects the seventh sign; Mars additionally aspects the fourth and eighth, Jupiter the fifth and ninth, and Saturn the third and tenth. Rahu and Ketu use only the seventh aspect; optional additional node aspects are not applied. Only full sign-counted aspects are reported; fractional aspect strengths are not calculated. Sign-based windows and ingress dates are not degree-exact aspect times."
            ) if chart["system"] == "vedic" else None,
            "birth_time_caveat": natal.get("warnings") or [],
        },
        "overview": overview,
        "monthly_timeline": monthly_timeline,
        "gochar_snapshots": gochar_snapshots,
        "gochar_ingresses": ingresses,
        "events": events,
        "llm": {"requested": bool(llm), "used": False, "model": None, "interpreted_event_count": 0},
    }
    report["annual_dashboard"] = _build_dashboard(monthly_timeline, events, chart["system"])
    _monthly_narratives(monthly_timeline, events, chart["system"])
    report["annual_dashboard"] = _build_dashboard(monthly_timeline, events, chart["system"])
    report["life_areas"] = _area_narratives(events, chart["system"])
    report["overview"] = _overview_narrative(start, end, events, monthly_timeline, chart["system"])
    report["major_transits"] = _unique_contact_events(sorted(
        [
            event for event in events
            if (chart["system"] == "western" and event.get("event_type") == "western_transit_contact")
            or (chart["system"] == "vedic" and event.get("transit_body") in _VEDIC_TRANSIT_BODIES)
        ],
        key=lambda item: (-abs(float(item.get("score") or 0.0)), item["start_date"], item["contact"]),
    ), limit=10)
    report["exact_peak_calendar"] = _peak_calendar(events, chart["system"])
    try:
        report["retrograde_calendar"] = _retrograde_calendar(chart, start, end, timezone_name)
    except Exception as exc:
        logger.exception("TRANSIT_REPORT_RETROGRADE_CALENDAR_FAILED")
        report["retrograde_calendar"] = []
        report.setdefault("warnings", []).append(f"Retrograde station dates could not be completed: {type(exc).__name__}.")
    try:
        report["eclipse_alerts"] = _eclipse_alerts(chart, natal, start, end, timezone_name)
    except Exception as exc:
        logger.exception("TRANSIT_REPORT_ECLIPSE_CALENDAR_FAILED")
        report["eclipse_alerts"] = []
        report.setdefault("warnings", []).append(f"Eclipse alert dates could not be completed: {type(exc).__name__}.")
    report["remedies"] = [
        {"area": config["title"], "action": config["action"]}
        for config in _AREA_CONFIG.values()
    ] + [
        {"area": "Weekly reflection", "action": "Write down one priority, one open question, and one next step; revisit the note a week later."},
        {"area": "Calendar boundaries", "action": "Reserve a short planning check-in before major commitments and leave room to revise dates."},
    ]
    report["methodology"] = _methodology(chart, report["settings"], chart["system"])
    if llm:
        overview, model, interpreted_count = await _interpret_with_llm(report)
        report["overview"] = overview
        report["llm"] = {
            "requested": True,
            "used": True,
            "model": model,
            "interpreted_event_count": interpreted_count,
        }
    return report
