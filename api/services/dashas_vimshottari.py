"""Vimshottari Dasha periods calculated from the shared sidereal ephemeris."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from . import ephem

# Vimshottari sequence and nominal years.
DASHA_ORDER = ["Ketu", "Venus", "Sun", "Moon", "Mars", "Rahu", "Jupiter", "Saturn", "Mercury"]
YEARS = [7, 20, 6, 10, 7, 18, 16, 19, 17]
SIDEREAL_YEAR_DAYS = 365.25636
TOTAL_YEARS = float(sum(YEARS))
VIMSHOTTARI_METHOD_VERSION = "vimshottari-periods-1.1.0"
VIMSHOTTARI_SOURCE_REFERENCE_IDS = ["bphs_bhavas_grahas", "library_method"]
_NAKSHATRA_SIZE = 360.0 / 27.0


def _lord_for_nakshatra_idx(idx: int) -> str:
    return DASHA_ORDER[idx % 9]


def _years_for_lord(lord: str) -> float:
    return float(YEARS[DASHA_ORDER.index(lord)])


def _to_jd_and_moon_sidereal(chart_input: Dict[str, Any], ayanamsha: str) -> Tuple[float, float]:
    jd = ephem.to_jd_utc(chart_input["date"], chart_input["time"], chart_input["place"]["tz"])
    pos = ephem.positions_ecliptic(jd, sidereal=True, ayanamsha=ayanamsha)
    return jd, pos["Moon"]["lon"]


def _to_dt(date_str: str, time_str: str, tz: str) -> datetime:
    return ephem.to_utc_datetime(date_str, time_str, tz)


def _period(level: int, lord: str, start: datetime, end: datetime, **hierarchy: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "level": level,
        "lord": lord,
        "start": start.date().isoformat(),
        "end": end.date().isoformat(),
        # Date-only fields remain for API compatibility. Exact UTC boundaries
        # are half-open [start_utc, end_utc) and support non-overlap checks.
        "start_utc": start.astimezone(timezone.utc).isoformat(),
        "end_utc": end.astimezone(timezone.utc).isoformat(),
        "parent": hierarchy.get("parent"),
    }
    for key in (
        "mahadasha", "antardasha", "pratyantardasha",
        "mahadasha_start", "antardasha_start", "pratyantardasha_start",
    ):
        if hierarchy.get(key) is not None:
            result[key] = hierarchy[key]
    return result


def _nested_periods(
    parent_lord: str,
    start: datetime,
    end: datetime,
    level: int,
    hierarchy: Dict[str, Any],
    max_level: int,
) -> List[Dict[str, Any]]:
    """Build the next Vimshottari layer, rotating from its parent lord."""
    parent_days = (end - start).total_seconds()
    if parent_days <= 0:
        return []
    first_index = DASHA_ORDER.index(parent_lord)
    output: List[Dict[str, Any]] = []
    cursor = start
    for offset in range(9):
        lord = DASHA_ORDER[(first_index + offset) % 9]
        duration_seconds = parent_days * (_years_for_lord(lord) / TOTAL_YEARS)
        child_end = end if offset == 8 else cursor + timedelta(seconds=duration_seconds)
        child_hierarchy = dict(hierarchy)
        child_hierarchy["parent"] = parent_lord
        if level == 2:
            child_hierarchy.update({
                "mahadasha": hierarchy["mahadasha"], "antardasha": lord,
                "mahadasha_start": hierarchy.get("mahadasha_start"),
                "antardasha_start": cursor.date().isoformat(),
            })
        elif level == 3:
            child_hierarchy.update({
                "mahadasha": hierarchy["mahadasha"],
                "antardasha": hierarchy["antardasha"],
                "pratyantardasha": lord,
                "mahadasha_start": hierarchy.get("mahadasha_start"),
                "antardasha_start": hierarchy.get("antardasha_start"),
                "pratyantardasha_start": cursor.date().isoformat(),
            })
        output.append(_period(level, lord, cursor, child_end, **child_hierarchy))
        if level < max_level:
            output.extend(_nested_periods(lord, cursor, child_end, level + 1, child_hierarchy, max_level))
        cursor = child_end
    return output


def compute_vimshottari(
    chart_input: Dict[str, Any], levels: int = 2, ayanamsha: str = "lahiri"
) -> List[Dict[str, Any]]:
    """Return Maha, Antar and optionally Pratyantar periods.

    The birth Mahadasha is reconstructed from the Moon's traversed fraction of
    its nakshatra. Nested cycles begin with their parent lord (Maha -> Antar ->
    Pratyantar), and each level uses its proportional Vimshottari duration.
    Dates are ISO calendar dates for backwards compatibility with the API.
    """
    dt_birth = _to_dt(chart_input["date"], chart_input["time"], chart_input["place"]["tz"])
    _, moon_lon_sid = _to_jd_and_moon_sidereal(chart_input, ayanamsha)
    moon_lon_sid %= 360.0
    nakshatra_idx = int(moon_lon_sid // _NAKSHATRA_SIZE) % 27
    fraction_elapsed = (moon_lon_sid % _NAKSHATRA_SIZE) / _NAKSHATRA_SIZE
    birth_lord = _lord_for_nakshatra_idx(nakshatra_idx)

    # Balance at birth is the remainder of a Mahadasha that began before birth.
    first_maha_start = dt_birth - timedelta(
        days=fraction_elapsed * _years_for_lord(birth_lord) * SIDEREAL_YEAR_DAYS
    )
    levels = max(1, min(int(levels or 1), 3))
    maha_periods: List[Tuple[str, datetime, datetime]] = []
    cursor = first_maha_start
    first_index = DASHA_ORDER.index(birth_lord)
    # Two complete cycles cover the lifespan and horizons typically requested.
    for offset in range(18):
        lord = DASHA_ORDER[(first_index + offset) % 9]
        end = cursor + timedelta(days=_years_for_lord(lord) * SIDEREAL_YEAR_DAYS)
        maha_periods.append((lord, cursor, end))
        cursor = end

    result: List[Dict[str, Any]] = []
    for lord, start, end in maha_periods:
        result.append(_period(1, lord, start, end, parent=None, mahadasha=lord))
    if levels >= 2:
        for maha_lord, start, end in maha_periods:
            maha_hierarchy = {"mahadasha": maha_lord, "mahadasha_start": start.date().isoformat()}
            result.extend(_nested_periods(maha_lord, start, end, 2, maha_hierarchy, levels))
    return result
