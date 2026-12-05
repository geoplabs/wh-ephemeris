"""Secondary progressed and solar-arc positions for dated comparisons."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Sequence, Tuple

from . import ephem


TROPICAL_YEAR_DAYS = 365.2422


def natal_julian_day(chart_input: Dict[str, Any]) -> float:
    """Use the supplied local birth time, or local noon when it is unknown."""
    place = chart_input.get("place") or {}
    birth_time = (
        str(chart_input.get("time") or "12:00:00")
        if chart_input.get("time_known", True) else "12:00:00"
    )
    return ephem.to_jd_utc(
        str(chart_input["date"]), birth_time, str(place.get("tz") or "UTC")
    )


def progressed_julian_day(natal_jd: float, target_jd: float) -> float:
    """Map one mean solar day after birth to one tropical year of life."""
    return natal_jd + (target_jd - natal_jd) / TROPICAL_YEAR_DAYS


def progressed_positions_at(
    chart_input: Dict[str, Any], target_jd: float, *, natal_jd: float | None = None
) -> Dict[str, Dict[str, float]]:
    """Calculate positions at the progressed instant for a forecast instant."""
    birth_jd = natal_julian_day(chart_input) if natal_jd is None else natal_jd
    progressed_jd = progressed_julian_day(birth_jd, target_jd)
    sidereal = str(chart_input.get("system") or "").casefold() == "vedic"
    ayanamsha = (chart_input.get("options") or {}).get("ayanamsha") if sidereal else "lahiri"
    positions = ephem.positions_ecliptic(
        progressed_jd, sidereal=sidereal, ayanamsha=ayanamsha
    )
    return {
        name: {"lon": float(data["lon"]), "speed_lon": float(data.get("speed_lon") or 0.0)}
        for name, data in positions.items()
        if data.get("calculation_status") != "unavailable"
    }


def solar_arc_degrees(natal_sun_lon: float, progressed_sun_lon: float) -> float:
    """Return the directed arc from natal Sun to secondary progressed Sun."""
    return (progressed_sun_lon - natal_sun_lon) % 360.0


def progressed_positions(
    chart_input: Dict[str, Any], target_year: int
) -> Dict[str, Dict[str, float]]:
    """Compatibility helper: positions at noon UTC on January 1 of a year."""
    target_jd = ephem.to_jd_utc(f"{int(target_year):04d}-01-01", "12:00:00", "UTC")
    return progressed_positions_at(chart_input, target_jd)


def datetime_from_julian_day(jd: float) -> datetime:
    """Convert a UTC Julian day to a timezone-aware datetime."""
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(days=jd - 2440587.5)


def _signed_separation(left: float, right: float) -> float:
    return (left - right + 180.0) % 360.0 - 180.0


def scan_direction_contacts(
    start_jd: float,
    end_jd: float,
    moving_names: Sequence[str],
    natal_targets: Mapping[str, float],
    aspects: Sequence[Tuple[str, float]],
    orb_limit: float,
    positions_at: Callable[[float], Mapping[str, float]],
    *,
    skip_self_conjunction: bool = False,
) -> List[Dict[str, Any]]:
    """Find exact passes and closest daily approaches within a calendar year.

    A within-orb run produces each measured exact pass, or one closest daily
    approach if no exact pass occurs. The latter is explicitly marked as an
    approximation, and the calculated active date range is retained.
    """
    sample_jds = [start_jd - 1.0 + index for index in range(int(end_jd - start_jd) + 4)]
    samples = [positions_at(jd) for jd in sample_jds]
    contacts: List[Dict[str, Any]] = []

    for moving_name in moving_names:
        for target_name, target_lon in natal_targets.items():
            for aspect_name, aspect_angle in aspects:
                if skip_self_conjunction and moving_name == target_name and aspect_angle == 0.0:
                    continue
                branches = (aspect_angle,) if aspect_angle in (0.0, 180.0) else (aspect_angle, -aspect_angle)
                for branch in branches:
                    exact_target = (target_lon + branch) % 360.0
                    errors = [
                        _signed_separation(float(sample[moving_name]), exact_target)
                        if moving_name in sample else None
                        for sample in samples
                    ]
                    exact_jds: List[float] = []
                    for index in range(1, len(sample_jds)):
                        before, after = errors[index - 1], errors[index]
                        if before is None or after is None:
                            continue
                        if before == 0.0:
                            root = sample_jds[index - 1]
                        elif after == 0.0:
                            root = sample_jds[index]
                        elif before * after < 0.0 and abs(after - before) < 180.0:
                            left, right = sample_jds[index - 1], sample_jds[index]
                            left_error = before
                            for _ in range(24):
                                middle = (left + right) / 2.0
                                position = positions_at(middle).get(moving_name)
                                if position is None:
                                    break
                                middle_error = _signed_separation(float(position), exact_target)
                                if left_error * middle_error <= 0.0:
                                    right = middle
                                else:
                                    left, left_error = middle, middle_error
                            root = (left + right) / 2.0
                        else:
                            continue
                        if start_jd <= root < end_jd and not any(
                            abs(root - existing) < 1.0 / 1440.0 for existing in exact_jds
                        ):
                            exact_jds.append(root)

                    runs: List[Tuple[int, int]] = []
                    run_start = None
                    for index, error in enumerate(errors):
                        within_orb = error is not None and abs(error) <= orb_limit
                        if within_orb and run_start is None:
                            run_start = index
                        elif not within_orb and run_start is not None:
                            runs.append((run_start, index - 1))
                            run_start = None
                    if run_start is not None:
                        runs.append((run_start, len(errors) - 1))

                    used_roots: set[float] = set()
                    for first, last in runs:
                        window_start = max(start_jd, sample_jds[first])
                        window_end = min(end_jd - 1.0 / 86400.0, sample_jds[last])
                        if window_start > window_end:
                            continue
                        matching_roots = [
                            root for root in exact_jds
                            if sample_jds[max(0, first - 1)] <= root
                            <= sample_jds[min(len(sample_jds) - 1, last + 1)]
                            and root not in used_roots
                        ]
                        if matching_roots:
                            for root in matching_roots:
                                used_roots.add(root)
                                longitude = float(positions_at(root)[moving_name]) % 360.0
                                contacts.append({
                                    "moving_body": moving_name, "natal_body": target_name,
                                    "aspect": aspect_name, "when_jd": root,
                                    "moving_longitude": longitude, "natal_target_longitude": target_lon,
                                    "orb": abs(_signed_separation(longitude, exact_target)),
                                    "orb_limit": orb_limit, "contact_timing": "calculated_exact",
                                    "window_start_jd": window_start, "window_end_jd": window_end,
                                })
                        else:
                            eligible = [
                                index for index in range(first, last + 1)
                                if start_jd <= sample_jds[index] < end_jd
                            ]
                            if not eligible:
                                continue
                            closest = min(eligible, key=lambda index: abs(errors[index]))
                            contacts.append({
                                "moving_body": moving_name, "natal_body": target_name,
                                "aspect": aspect_name, "when_jd": sample_jds[closest],
                                "moving_longitude": float(samples[closest][moving_name]) % 360.0,
                                "natal_target_longitude": target_lon,
                                "orb": abs(errors[closest]), "orb_limit": orb_limit,
                                "contact_timing": "closest_daily_approach",
                                "window_start_jd": window_start, "window_end_jd": window_end,
                            })

                    for root in exact_jds:
                        if root in used_roots:
                            continue
                        longitude = float(positions_at(root)[moving_name]) % 360.0
                        contacts.append({
                            "moving_body": moving_name, "natal_body": target_name,
                            "aspect": aspect_name, "when_jd": root,
                            "moving_longitude": longitude, "natal_target_longitude": target_lon,
                            "orb": abs(_signed_separation(longitude, exact_target)),
                            "orb_limit": orb_limit, "contact_timing": "calculated_exact",
                            "window_start_jd": root, "window_end_jd": root,
                        })

    return sorted(contacts, key=lambda item: (item["when_jd"], item["moving_body"], item["natal_body"]))
