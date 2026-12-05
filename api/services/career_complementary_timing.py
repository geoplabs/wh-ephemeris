"""Career-relevant secondary progression, solar-arc, and solar-return evidence.

These methods are independent context streams. They do not alter the
transit-based promotion, job-change, or financial event labels.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
import logging
from math import isfinite
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .aspects import MAJOR
from .career_symbols import ZODIAC_NAMES
from .career_timing import _house_section
from .dignities import RULERS
from .ephem import positions_ecliptic, to_jd_utc
from .houses import house_of, houses as calculate_houses

logger = logging.getLogger(__name__)

METHOD_VERSION = "career-complementary-timing-1.1.2"
ORB_LIMIT = 1.0
TROPICAL_YEAR_DAYS = 365.2422
MOVING_BODIES = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")
DIRECTED_BODIES = MOVING_BODIES + ("Uranus", "Neptune", "Pluto")
ASPECTS = tuple((name, MAJOR[name]) for name in ("conjunction", "sextile", "square", "trine", "opposition"))
SAMPLE_STEP_DAYS = 7


def _longitude(value: Any) -> Optional[float]:
    try:
        result = float(value) % 360.0
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def _angle_difference(left: float, right: float) -> float:
    return abs((left - right + 180.0) % 360.0 - 180.0)


def _aspect_orb(left: float, right: float, angle: float) -> float:
    return abs(_angle_difference(left, right) - angle)


def _sign(longitude: float) -> str:
    return ZODIAC_NAMES[int(longitude // 30.0) % 12]


def _target_points(chart: Dict[str, Any], targets: Dict[str, Dict[str, Any]], events: Dict[str, Any]):
    bodies = {
        str(item.get("name")): _longitude(item.get("lon"))
        for item in chart.get("bodies") or []
        if isinstance(item, dict) and item.get("name")
    }
    mc = _longitude((chart.get("angles") or {}).get("mc"))
    relevant_houses = {house for spec in events.values() for house in spec.get("houses", [])} | {7}
    points = []
    for name, role in targets.items():
        if name == "Midheaven":
            longitude = mc
        else:
            longitude = bodies.get(name)
        if longitude is None:
            continue
        houses = sorted(set(role.get("houses") or []))
        if name != "Midheaven" and not (set(houses) & relevant_houses):
            continue
        event_topics = [
            event_id for event_id, spec in events.items()
            if set(houses) & set(spec.get("houses") or [])
        ]
        points.append({
            "name": name,
            "longitude": longitude,
            "houses": houses,
            "references": list(role.get("references") or []),
            "event_topics": event_topics,
            "is_midheaven": name == "Midheaven",
            "is_career_ruler": "ruler:10" in (role.get("references") or []),
        })
    return points


def _daily_jd(day: date) -> float:
    return to_jd_utc(day.isoformat(), "12:00:00", "UTC")


def _progressed_jd(natal_jd: float, sample_jd: float) -> float:
    # Secondary directions: one mean solar day after birth for each tropical year.
    return natal_jd + (sample_jd - natal_jd) / TROPICAL_YEAR_DAYS


def _contact_windows(
    method: str,
    start: date,
    end_exclusive: date,
    targets: List[Dict[str, Any]],
    moving_positions_for_day,
) -> List[Dict[str, Any]]:
    # Progressed planets and solar arcs move slowly in calendar time. A weekly
    # coarse pass is enough to locate candidate windows; only those candidates
    # are then checked daily, keeping this supplementary calculation bounded.
    position_cache: Dict[date, Dict[str, Optional[float]]] = {}

    def positions(day: date):
        if day not in position_cache:
            position_cache[day] = moving_positions_for_day(day)
        return position_cache[day]

    candidates: Dict[tuple, List[tuple[date, date]]] = {}
    target_map = {item["name"]: item for item in targets}
    day = start
    coarse_margin = 1.5
    while day < end_exclusive:
        moving = positions(day)
        for moving_name, moving_lon in moving.items():
            if moving_lon is None:
                continue
            for target in targets:
                target_name = target["name"]
                for aspect_name, angle in ASPECTS:
                    if _aspect_orb(moving_lon, target["longitude"], angle) <= ORB_LIMIT + coarse_margin:
                        left = max(start, day - timedelta(days=SAMPLE_STEP_DAYS))
                        right = min(end_exclusive - timedelta(days=1), day + timedelta(days=SAMPLE_STEP_DAYS))
                        candidates.setdefault((moving_name, target_name, aspect_name), []).append((left, right))
        day += timedelta(days=SAMPLE_STEP_DAYS)

    def merged_spans(spans):
        result = []
        for left, right in sorted(spans):
            if result and left <= result[-1][1] + timedelta(days=1):
                result[-1] = (result[-1][0], max(result[-1][1], right))
            else:
                result.append((left, right))
        return result

    windows: Dict[tuple, List[Dict[str, Any]]] = {}
    for key, spans in candidates.items():
        moving_name, target_name, aspect_name = key
        target = target_map[target_name]
        angle = dict(ASPECTS)[aspect_name]
        for left, right in merged_spans(spans):
            day = left
            while day <= right:
                moving_lon = positions(day).get(moving_name)
                if moving_lon is not None:
                    orb = _aspect_orb(moving_lon, target["longitude"], angle)
                    if orb <= ORB_LIMIT:
                        records = windows.setdefault(key, [])
                        record = records[-1] if records else None
                        previous_day = date.fromisoformat(record["end_date"]) if record else None
                        if record and previous_day == day - timedelta(days=1):
                            record["end_date"] = day.isoformat()
                        else:
                            record = {
                                "method": method,
                                "moving_point": moving_name,
                                "aspect": aspect_name,
                                "natal_target": target_name,
                                "start_date": day.isoformat(),
                                "end_date": day.isoformat(),
                                "closest_date": day.isoformat(),
                                "orb_degrees": round(orb, 3),
                                "orb_limit_degrees": ORB_LIMIT,
                                "target_houses": target["houses"],
                                "target_references": target["references"],
                                "event_topics": target["event_topics"],
                                "is_midheaven_contact": target["is_midheaven"],
                                "is_career_ruler_contact": target["is_career_ruler"],
                            }
                            records.append(record)
                        if orb < record["orb_degrees"]:
                            record["orb_degrees"] = round(orb, 3)
                            record["closest_date"] = day.isoformat()
                day += timedelta(days=1)

    result = []
    for records in windows.values():
        for record in records:
            identity = "-".join(str(record[key]).lower().replace(" ", "-") for key in ("method", "moving_point", "aspect", "natal_target"))
            record["id"] = "complementary:" + identity + ":" + record["start_date"]
            record["calculation_reference"] = (
                f"{record['moving_point']} {record['aspect']} natal {record['natal_target']}; "
                f"closest daily calculation {record['closest_date']} at {record['orb_degrees']:.3f} deg orb "
                f"(maximum {ORB_LIMIT:.1f} deg)."
            )
            result.append(record)
    result.sort(key=lambda item: (item["start_date"], item["orb_degrees"], item["id"]))
    return result


def _unavailable_method(name: str, reason: str) -> Dict[str, Any]:
    return {
        "status": "unavailable",
        "method": name,
        "contacts": [],
        "evidence_count": 0,
        "unavailable_reason": reason,
    }


def _annual_profection_evidence(
    chart_input: Dict[str, Any], profile: Dict[str, Any], start: date, end_exclusive: date,
) -> Dict[str, Any]:
    """Calculate optional whole-sign annual profection periods for the selected horizon."""
    method = "Traditional annual profections use whole-sign houses, advancing one house at each birthday."
    if not chart_input.get("time_known", True) or not profile.get("house_data_available"):
        return {"status": "unavailable", "method": method, "optional": True, "periods": [], "evidence_count": 0,
                "unavailable_reason": "A known birth time and reliable Ascendant sign are required to calculate annual profections."}
    ascendant_sign = profile.get("ascendant_sign")
    signs = tuple(RULERS)
    if ascendant_sign not in signs:
        return {"status": "unavailable", "method": method, "optional": True, "periods": [], "evidence_count": 0,
                "unavailable_reason": "The calculated Ascendant sign required for annual profections is unavailable."}
    try:
        birth_date = date.fromisoformat(str(chart_input["date"]))
        birth_clock = time.fromisoformat(str(chart_input.get("time") or ""))
        timezone_name = str((chart_input.get("place") or {}).get("tz") or "UTC")
        local_zone = ZoneInfo(timezone_name)
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"status": "unavailable", "method": method, "optional": True, "periods": [], "evidence_count": 0,
                "unavailable_reason": "A valid birth date, time and time zone are required to date the profection years."}

    def birthday(age: int) -> datetime:
        year = birth_date.year + age
        day = min(birth_date.day, monthrange(year, birth_date.month)[1])
        local = datetime.combine(date(year, birth_date.month, day), birth_clock).replace(tzinfo=local_zone)
        return local.astimezone(timezone.utc)

    window_start = datetime.combine(start, time.min, tzinfo=timezone.utc)
    window_end = datetime.combine(end_exclusive, time.min, tzinfo=timezone.utc)
    local_start_date = window_start.astimezone(local_zone).date()
    age = local_start_date.year - birth_date.year
    while birthday(age) > window_start:
        age -= 1
    while birthday(age + 1) <= window_start:
        age += 1

    positions = profile.get("career_planet_positions") or {}
    position_by_name = {str(name).casefold(): value for name, value in positions.items()}
    relevant_houses = {2, 6, 7, 8, 9, 10, 11, 12}
    periods = []
    period_start = birthday(age)
    while period_start < window_end:
        next_start = birthday(age + 1)
        house = age % 12 + 1
        sign = signs[(signs.index(ascendant_sign) + house - 1) % 12]
        ruler = RULERS[sign]
        ruler_position = position_by_name.get(ruler.casefold()) or {}
        periods.append({
            "id": "complementary:annual-profection:" + str(age),
            "age": age,
            "house": house,
            "sign": sign,
            "ruler": ruler,
            "ruler_natal_sign": ruler_position.get("sign"),
            "ruler_natal_house": ruler_position.get("house"),
            "career_relevant": house in relevant_houses or ruler_position.get("house") in relevant_houses,
            "start_utc": period_start.isoformat(),
            "end_utc_exclusive": next_start.isoformat(),
            "start_date": period_start.astimezone(local_zone).date().isoformat(),
            "end_date_exclusive": next_start.astimezone(local_zone).date().isoformat(),
            "calculation_reference": f"Age {age}; whole-sign house {house} in {sign}; annual ruler {ruler}.",
        })
        age += 1
        period_start = next_start
    return {"status": "calculated", "method": method, "optional": True, "periods": periods,
            "evidence_count": len(periods), "timezone": timezone_name}


def _return_jd(year: int, birth_date: date, natal_sun: float) -> Optional[float]:
    month = birth_date.month
    day = min(birth_date.day, monthrange(year, month)[1])
    anniversary = date(year, month, day)
    midpoint = _daily_jd(anniversary)

    def error(jd: float) -> float:
        current = _longitude(positions_ecliptic(jd).get("Sun", {}).get("lon"))
        if current is None:
            raise RuntimeError("The solar-return Sun position is unavailable.")
        return (current - natal_sun + 180.0) % 360.0 - 180.0

    left, right = midpoint - 6.0, midpoint + 6.0
    left_error, right_error = error(left), error(right)
    if left_error == 0:
        return left
    if right_error == 0:
        return right
    if left_error * right_error > 0:
        return None
    for _ in range(55):
        middle = (left + right) / 2.0
        middle_error = error(middle)
        if abs(middle_error) < 1e-8:
            return middle
        if left_error * middle_error <= 0:
            right, right_error = middle, middle_error
        else:
            left, left_error = middle, middle_error
    return (left + right) / 2.0


def _jd_datetime(jd: float) -> datetime:
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(days=jd - 2440587.5)


def _solar_return_evidence(
    chart_input: Dict[str, Any],
    profile: Dict[str, Any],
    chart: Dict[str, Any],
    start: date,
    end_exclusive: date,
    target_points: List[Dict[str, Any]],
) -> Dict[str, Any]:
    place = chart_input.get("place") or {}
    try:
        latitude, longitude = float(place["lat"]), float(place["lon"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return _unavailable_method("Solar returns", "Birthplace coordinates are required to calculate the return-chart angles and houses.")
    birth_date = date.fromisoformat(chart_input["date"])
    birth_time = str(chart_input.get("time") or "12:00:00")
    timezone_name = str(place.get("tz") or "UTC")
    birth_jd = to_jd_utc(chart_input["date"], birth_time, timezone_name)
    natal_positions = positions_ecliptic(birth_jd)
    natal_sun = _longitude(natal_positions.get("Sun", {}).get("lon"))
    if natal_sun is None:
        return _unavailable_method("Solar returns", "The natal Sun longitude required for the return calculation is unavailable.")
    career_ruler = ((_house_section(profile, 10).get("ruler") or {}).get("name"))
    options = chart_input.get("options") or {}
    house_system = str(options.get("house_system") or "placidus").lower()
    returns = []
    for year in range(start.year, end_exclusive.year + 1):
        return_jd = _return_jd(year, birth_date, natal_sun)
        if return_jd is None:
            continue
        return_utc = _jd_datetime(return_jd)
        if not (start <= return_utc.date() < end_exclusive):
            continue
        return_positions = positions_ecliptic(return_jd)
        return_houses = calculate_houses(return_jd, latitude, longitude, house_system)
        return_local = return_utc.astimezone(ZoneInfo(timezone_name))
        cusps = return_houses["cusps"]
        return_mc = _longitude(return_houses.get("mc"))
        ruler_position = return_positions.get(career_ruler) if career_ruler else None
        ruler_lon = _longitude((ruler_position or {}).get("lon"))
        placements = {}
        occupants = {str(house): [] for house in (2, 6, 10, 11)}
        for name, position in return_positions.items():
            longitude_value = _longitude(position.get("lon"))
            if longitude_value is None or name not in DIRECTED_BODIES:
                continue
            house = house_of(longitude_value, cusps)
            placements[name] = {"sign": _sign(longitude_value), "house": house}
            if house in (2, 6, 10, 11):
                occupants[str(house)].append(name)
        natal_contacts = []
        for body in DIRECTED_BODIES:
            return_lon = _longitude(return_positions.get(body, {}).get("lon"))
            if return_lon is None:
                continue
            for target in target_points:
                target_name = target["name"]
                if target_name not in {"Midheaven", career_ruler}:
                    continue
                if target_name == body:
                    continue
                for aspect_name, angle in ASPECTS:
                    orb = _aspect_orb(return_lon, target["longitude"], angle)
                    if orb <= ORB_LIMIT:
                        natal_contacts.append({
                            "return_planet": body,
                            "aspect": aspect_name,
                            "natal_target": target_name,
                            "orb_degrees": round(orb, 3),
                            "orb_limit_degrees": ORB_LIMIT,
                        })
        returns.append({
            "year": year,
            "return_datetime_utc": return_utc.isoformat(),
            "return_datetime_local": return_local.isoformat(),
            "return_datetime_display": return_local.strftime("%d %B %Y, %I:%M %p %Z").replace(" 0", " "),
            "location": "Supplied birth location",
            "house_system": house_system,
            "mc_sign": _sign(return_mc) if return_mc is not None else None,
            "career_ruler": career_ruler,
            "career_ruler_placement": ({"sign": _sign(ruler_lon), "house": house_of(ruler_lon, cusps)} if ruler_lon is not None else None),
            "career_house_occupants": occupants,
            "relevant_planet_placements": placements,
            "natal_career_contacts": sorted(natal_contacts, key=lambda item: item["orb_degrees"]),
        })
    return {
        "status": "calculated" if returns else "calculated_no_return_in_window",
        "method": "Exact annual return of the natal Sun; return-chart angles and houses use the supplied birth location and selected house system.",
        "location_assumption": "The supplied birth location is used because no current solar-return location was provided.",
        "orb_limit_degrees": ORB_LIMIT,
        "returns": returns,
        "evidence_count": len(returns),
    }


def build_career_complementary_timing(
    chart_input: Dict[str, Any],
    profile: Dict[str, Any],
    chart: Dict[str, Any],
    start: date,
    end_exclusive: date,
    targets: Dict[str, Dict[str, Any]],
    events: Dict[str, Any],
) -> Dict[str, Any]:
    """Calculate supplementary methods without changing event assessments."""
    method_names = {
        "secondary_progressions": "Secondary progressions",
        "solar_arcs": "Solar arcs",
        "solar_returns": "Solar returns",
        "annual_profections": "Annual profections",
    }
    if str(chart_input.get("system") or "").casefold() != "western":
        reason = "These complementary methods are enabled for Western tropical career reports."
        return {key: _unavailable_method(value, reason) for key, value in method_names.items()}
    if not chart_input.get("time_known", True) or not profile.get("house_data_available"):
        reason = "A known birth time and reliable career-house data are required for these career-specific comparisons."
        return {key: _unavailable_method(value, reason) for key, value in method_names.items()}

    natal_jd = to_jd_utc(
        str(chart_input["date"]), str(chart_input.get("time") or "12:00:00"),
        str((chart_input.get("place") or {}).get("tz") or "UTC"),
    )
    # Progressed contacts are compared with natal factors used for income,
    # daily work, clients, shared obligations, learning, career, networks and
    # mobility, as well as the Midheaven and 10th-house ruler.
    expanded_targets = {
        name: {**role, "houses": list(role.get("houses") or []), "references": list(role.get("references") or [])}
        for name, role in targets.items()
    }

    def add_target(name: Optional[str], house: int, reference: str) -> None:
        if not name:
            return
        item = expanded_targets.setdefault(name, {"houses": [], "references": [], "rules": []})
        if house not in item["houses"]:
            item["houses"].append(house)
        if reference not in item["references"]:
            item["references"].append(reference)

    for house in (2, 6, 7, 8, 9, 10, 11, 12):
        section = _house_section(profile, house)
        ruler = (section.get("ruler") or {}).get("name")
        add_target(ruler, house, "ruler:" + str(house))
        for name, position in (profile.get("career_planet_positions") or {}).items():
            if position.get("house") == house:
                add_target(name, house, "planet:" + str(name).casefold())

    point_map = _target_points(chart, expanded_targets, events)
    if not point_map:
        reason = "No reliable Midheaven, 10th-house ruler, or event-house target was available."
        annual_profections = _annual_profection_evidence(chart_input, profile, start, end_exclusive)
        return {
            "version": METHOD_VERSION,
            "window_start": start.isoformat(),
            "window_end_exclusive": end_exclusive.isoformat(),
            "orb_limit_degrees": ORB_LIMIT,
            "methods": {
                "secondary_progressions": _unavailable_method("Secondary progressions", reason),
                "solar_arcs": _unavailable_method("Solar arcs", reason),
                "solar_returns": _unavailable_method("Solar returns", reason),
                "annual_profections": annual_profections,
            },
            "interpretation_note": "Annual profections are calculated independently from aspect targets. Other complementary methods require reliable natal factors. None changes transit-based event assessments.",
        }

    place = chart_input.get("place") or {}
    try:
        latitude, birthplace_longitude = float(place["lat"]), float(place["lon"])
        can_calculate_angles = True
    except (KeyError, TypeError, ValueError, OverflowError):
        latitude = birthplace_longitude = 0.0
        can_calculate_angles = False
    house_system = str(((chart_input.get("options") or {}).get("house_system") or "placidus")).lower()

    progressed_cache: Dict[date, Dict[str, Optional[float]]] = {}

    def progressed_positions(day: date):
        if day in progressed_cache:
            return progressed_cache[day]
        sample_jd = _daily_jd(day)
        progressed_jd = _progressed_jd(natal_jd, sample_jd)
        positions = positions_ecliptic(progressed_jd)
        moving = {
            name: _longitude(positions.get(name, {}).get("lon"))
            for name in MOVING_BODIES
        }
        if can_calculate_angles:
            try:
                progressed_houses = calculate_houses(progressed_jd, latitude, birthplace_longitude, house_system)
                progressed_mc = _longitude(progressed_houses.get("mc"))
                progressed_asc = _longitude(progressed_houses.get("asc"))
                if progressed_mc is not None:
                    moving["Progressed Midheaven"] = progressed_mc
                if progressed_asc is not None:
                    moving["Progressed Ascendant"] = progressed_asc
            except (RuntimeError, TypeError, ValueError, OverflowError):
                # Planet contacts remain calculable if a progressed angle fails.
                pass
        progressed_cache[day] = moving
        return moving

    secondary_contacts = _contact_windows(
        "secondary_progressions", start, end_exclusive, point_map, progressed_positions,
    )
    secondary = {
        "status": "calculated" if secondary_contacts else "calculated_no_contacts",
        "method": "Secondary progressions map one mean solar day after birth to each tropical year using 365.2422 days per year. Daily positions use 12:00 UTC. When location data permits, progressed angles are recalculated for the progressed Julian day at the natal birthplace using the selected house system; no later residence is assumed. The Progressed Moon and other progressed planets are checked against natal career factors.",
        "sampling_resolution_days": SAMPLE_STEP_DAYS,
        "contact_refinement_days": 1,
        "orb_limit_degrees": ORB_LIMIT,
        "contacts": secondary_contacts,
        "evidence_count": len(secondary_contacts),
    }

    natal = positions_ecliptic(natal_jd)
    natal_sun = _longitude(natal.get("Sun", {}).get("lon"))
    if natal_sun is None:
        solar_arcs = _unavailable_method("Solar arcs", "The natal and secondary progressed Sun positions are required to calculate the solar arc.")
    else:
        def solar_arc_positions(day: date):
            progressed = progressed_positions(day)
            progressed_sun = progressed.get("Sun")
            if progressed_sun is None:
                return {}
            arc = (progressed_sun - natal_sun) % 360.0
            moving = {
                name: _longitude(value.get("lon"))
                for name, value in natal.items()
                if name in DIRECTED_BODIES and _longitude(value.get("lon")) is not None
            }
            mc = _longitude((chart.get("angles") or {}).get("mc"))
            angles = chart.get("angles") or {}
            asc = _longitude(angles.get("ascendant", angles.get("asc")))
            if mc is not None:
                moving["Directed Midheaven"] = mc
            if asc is not None:
                moving["Directed Ascendant"] = asc
            return {name: (longitude + arc) % 360.0 for name, longitude in moving.items()}

        arc_contacts = _contact_windows("solar_arcs", start, end_exclusive, point_map, solar_arc_positions)
        solar_arcs = {
            "status": "calculated" if arc_contacts else "calculated_no_contacts",
            "method": "The progressed Sun's change in longitude is applied to natal planets and available angles; those directed points are compared with the natal Midheaven and 10th-house ruler.",
            "sampling_resolution_days": SAMPLE_STEP_DAYS,
            "contact_refinement_days": 1,
            "orb_limit_degrees": ORB_LIMIT,
            "contacts": arc_contacts,
            "evidence_count": len(arc_contacts),
        }

    try:
        solar_returns = _solar_return_evidence(chart_input, profile, chart, start, end_exclusive, point_map)
    except (KeyError, RuntimeError, TypeError, ValueError, OverflowError) as exc:
        logger.exception("Career solar-return calculation unavailable")
        solar_returns = _unavailable_method("Solar returns", "The annual return chart could not be calculated from the supplied birth data: " + str(exc))

    annual_profections = _annual_profection_evidence(chart_input, profile, start, end_exclusive)

    return {
        "version": METHOD_VERSION,
        "window_start": start.isoformat(),
        "window_end_exclusive": end_exclusive.isoformat(),
        "orb_limit_degrees": ORB_LIMIT,
        "methods": {
            "secondary_progressions": secondary,
            "solar_arcs": solar_arcs,
            "solar_returns": solar_returns,
            "annual_profections": annual_profections,
        },
        "interpretation_note": "Progressed contacts, solar-arc contacts, annual returns and optional annual profections are separate timing context. They do not change the transit-based promotion, job-change or financial event labels and do not predict outcomes.",
    }
