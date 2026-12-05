"""Swiss Ephemeris helpers used by the Panchang and chart orchestrators."""

from __future__ import annotations

import os
import math
from datetime import datetime, timezone
from threading import Lock, local
from typing import Any, Dict, Sequence
from zoneinfo import ZoneInfo

import swisseph as swe


# Engine version for API responses
try:
    ENGINE_VERSION = f"swisseph-{swe.version}"
except AttributeError:
    ENGINE_VERSION = "swisseph-2.10"  # Fallback if version not available

BODIES: Dict[str, int] = {
    "Sun": swe.SUN,
    "Moon": swe.MOON,
    "Mercury": swe.MERCURY,
    "Venus": swe.VENUS,
    "Mars": swe.MARS,
    "Jupiter": swe.JUPITER,
    "Saturn": swe.SATURN,
    "Uranus": swe.URANUS,
    "Neptune": swe.NEPTUNE,
    "Pluto": swe.PLUTO,
    "TrueNode": swe.TRUE_NODE,
    "Chiron": swe.CHIRON,
}

# Optional asteroids are calculated only when a caller explicitly requests
# them. Keeping them outside BODIES avoids adding unrequested points to the
# natal charts and transit scans used by other products.
EXTRA_BODIES: Dict[str, int] = {
    name: code
    for name, code in (
        ("Ceres", getattr(swe, "CERES", None)),
        ("Pallas", getattr(swe, "PALLAS", None)),
        ("Juno", getattr(swe, "JUNO", None)),
        ("Vesta", getattr(swe, "VESTA", None)),
    )
    if code is not None
}

AYANAMSHA_MAP = {
    "lahiri": swe.SIDM_LAHIRI,
    "krishnamurti": swe.SIDM_KRISHNAMURTI,
    "raman": swe.SIDM_RAMAN,
}


_ephemeris_path_lock = Lock()
_ephemeris_path_state = local()


def _reset_path_state_after_fork() -> None:
    """A child must not inherit a locked mutex or a parent's path marker."""
    global _ephemeris_path_lock, _ephemeris_path_state
    _ephemeris_path_lock = Lock()
    _ephemeris_path_state = local()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_path_state_after_fork)


def normalize_ayanamsha(ayanamsha: str | None) -> str:
    """Resolve a sidereal mode, defaulting absent values to Lahiri and rejecting typos."""
    normalized = str(ayanamsha or "lahiri").strip().casefold()
    if normalized not in AYANAMSHA_MAP:
        supported = ", ".join(sorted(AYANAMSHA_MAP))
        raise ValueError(
            f"Unsupported ayanamsha '{ayanamsha}'. Supported values: {supported}."
        )
    return normalized


def _backend_name() -> str:
    """Return the configured backend name, defaulting to Swiss Ephemeris."""

    raw_backend = os.getenv("EPHEMERIS_BACKEND")
    return "moseph" if raw_backend and raw_backend.strip().lower() == "moseph" else "swieph"


def _backend_flag() -> int:
    """Return the Swiss Ephemeris backend flag based on environment configuration."""

    return swe.FLG_MOSEPH if _backend_name() == "moseph" else swe.FLG_SWIEPH


def init_paths(ephe_dir: str | os.PathLike[str] | None) -> None:
    """Configure the Swiss Ephemeris path once per thread and directory."""

    if not ephe_dir:
        return

    path = os.path.abspath(os.fspath(ephe_dir))
    if not os.path.isdir(path):
        raise FileNotFoundError(f"EPHEMERIS_DIR does not exist or is not a directory: {path}")
    configured = (os.getpid(), os.path.normcase(path))
    if getattr(_ephemeris_path_state, "configured_path", None) != configured:
        with _ephemeris_path_lock:
            # Swiss Ephemeris keeps its configured path in thread-local state.
            # Configure every API worker thread before its first calculation.
            if getattr(_ephemeris_path_state, "configured_path", None) != configured:
                swe.set_ephe_path(path)
                _ephemeris_path_state.configured_path = configured


def to_utc_datetime(date_str: str, time_str: str, tz: str) -> datetime:
    """Convert an unambiguous local wall time in an IANA zone to UTC.

    ZoneInfo's default ``fold=0`` silently chooses one side of a repeated
    daylight-saving hour. That is unsafe for a birth chart: callers must give
    an unambiguous local time (or its equivalent UTC time). Nonexistent wall
    times during a clock jump are rejected as well.
    """
    try:
        local_naive = datetime.fromisoformat(f"{date_str}T{time_str}")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid local date or time {date_str} {time_str}: {exc}") from exc
    if local_naive.tzinfo is not None:
        raise ValueError("Birth time must be local wall time without an embedded UTC offset; use the place timezone.")

    try:
        zone = ZoneInfo(tz)
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"Unknown IANA timezone: {tz}") from exc

    candidate_0 = local_naive.replace(tzinfo=zone, fold=0)
    candidate_1 = local_naive.replace(tzinfo=zone, fold=1)
    utc_0 = candidate_0.astimezone(timezone.utc)
    utc_1 = candidate_1.astimezone(timezone.utc)
    back_0 = utc_0.astimezone(zone).replace(tzinfo=None)
    back_1 = utc_1.astimezone(zone).replace(tzinfo=None)
    valid_0 = back_0 == local_naive
    valid_1 = back_1 == local_naive

    if not valid_0 and not valid_1:
        raise ValueError(f"Local time {date_str} {time_str} does not exist in timezone {tz} because of a clock transition.")
    if valid_0 and valid_1 and utc_0 != utc_1:
        raise ValueError(f"Local time {date_str} {time_str} is ambiguous in timezone {tz}; provide an unambiguous time or UTC.")
    return utc_0 if valid_0 else utc_1


def to_jd_utc(date_str: str, time_str: str, tz: str) -> float:
    """Convert a local date/time to a Julian day in UTC."""
    dt_utc = to_utc_datetime(date_str, time_str, tz)
    year, month, day = dt_utc.year, dt_utc.month, dt_utc.day
    hour = (
        dt_utc.hour
        + dt_utc.minute / 60
        + dt_utc.second / 3600
        + dt_utc.microsecond / 3_600_000_000
    )
    return swe.julday(year, month, day, hour, swe.GREG_CAL)


def positions_ecliptic(
    jd_utc: float,
    sidereal: bool = False,
    ayanamsha: str = "lahiri",
    lunar_node: str = "true",
    include_declination: bool = False,
    extra_bodies: Sequence[str] | None = None,
) -> Dict[str, Dict[str, Any]]:
    """Return ecliptic positions and speed for supported bodies.

    When requested, also include equatorial declination in degrees. The
    ``lat`` field remains ecliptic latitude and must not be used as
    declination.
    """

    node_model = normalize_lunar_node(lunar_node)

    backend = _backend_name()
    if backend == "swieph":
        # Ensure this calculation's thread has the configured path. Direct
        # callers (including report workers) may not have called the chart
        # HTTP route, and another thread's Swiss path setup does not carry over.
        init_paths(os.getenv("EPHEMERIS_DIR"))

    flag = _backend_flag() | swe.FLG_SPEED
    if sidereal:
        ayanamsha = normalize_ayanamsha(ayanamsha)
        mode = AYANAMSHA_MAP[ayanamsha]
        swe.set_sid_mode(mode)
        flag |= swe.FLG_SIDEREAL

    obliquity = None
    if include_declination:
        # Declination is an equatorial coordinate. Convert the calculated
        # ecliptic longitude/latitude using the true obliquity for this date.
        # Sidereal longitudes are first restored to tropical longitude; the
        # zodiac choice must not change a body's equatorial declination.
        ecl_nut, ecl_nut_flag = swe.calc_ut(jd_utc, swe.ECL_NUT, _backend_flag())
        if backend == "swieph" and not (ecl_nut_flag & swe.FLG_SWIEPH):
            raise RuntimeError(
                "Swiss Ephemeris was requested for obliquity, but calculation "
                "fell back to Moshier. Check EPHEMERIS_DIR and its .se1 files."
            )
        obliquity = float(ecl_nut[0])

    bodies: Dict[str, Dict[str, Any]] = {}
    for name, configured_code in BODIES.items():
        code = swe.MEAN_NODE if name == "TrueNode" and node_model == "mean" else configured_code
        output_name = "MeanNode" if name == "TrueNode" and node_model == "mean" else name
        try:
            values, returned_flag = swe.calc_ut(jd_utc, code, flag)
        except Exception as exc:
            if backend == "swieph":
                raise RuntimeError(
                    f"Swiss Ephemeris calculation failed for {output_name}. "
                    "Check EPHEMERIS_DIR and its .se1 files."
                ) from exc
            # Bodies such as Chiron require the Swiss ephemeris files; if unavailable
            # fall back to a neutral value so the caller can still render a response.
            bodies[output_name] = {
                "lon": 0.0, "lat": 0.0, "speed_lon": 0.0, "retro": False,
                "calculation_status": "unavailable",
                "unavailable_reason": "The configured ephemeris could not calculate this body.",
            }
            continue

        if backend == "swieph" and not (returned_flag & swe.FLG_SWIEPH):
            raise RuntimeError(
                f"Swiss Ephemeris was requested for {output_name}, but calculation "
                "fell back to Moshier. Check EPHEMERIS_DIR and its .se1 files."
            )

        lon, _lat, _dist, lon_speed, _lat_speed, _dist_speed = values
        body_position = {
            "lon": lon % 360.0,
            "lat": _lat,  # Ecliptic latitude (needed for eclipse detection)
            "speed_lon": lon_speed,
            "retro": lon_speed < 0,
        }
        declination_lon = lon
        declination_lat = _lat
        if include_declination and sidereal:
            # Recalculate only sidereal requests in tropical ecliptic
            # coordinates. Applying an ayanamsha offset to a sidereal
            # longitude is not exact because Swiss Ephemeris' sidereal
            # transform can also alter ecliptic latitude slightly.
            tropical_values, tropical_flag = swe.calc_ut(
                jd_utc,
                code,
                _backend_flag() | swe.FLG_SPEED,
            )
            if backend == "swieph" and not (tropical_flag & swe.FLG_SWIEPH):
                raise RuntimeError(
                    f"Swiss Ephemeris was requested for {output_name}, but tropical "
                    "declination input fell back to Moshier. Check EPHEMERIS_DIR "
                    "and its .se1 files."
                )
            declination_lon, declination_lat = tropical_values[0], tropical_values[1]
        if include_declination and obliquity is not None:
            body_position["decl"] = _declination_from_ecliptic(
                declination_lon % 360.0,
                declination_lat,
                obliquity,
            )
        bodies[output_name] = body_position

    if extra_bodies:
        aliases = {name.casefold(): name for name in EXTRA_BODIES}
        requested: list[str] = []
        for raw_name in extra_bodies:
            normalized = aliases.get(str(raw_name or "").strip().casefold())
            if normalized is None:
                supported = ", ".join(sorted(EXTRA_BODIES)) or "none available"
                raise ValueError(
                    f"Unsupported optional ephemeris body '{raw_name}'. "
                    f"Supported optional bodies: {supported}."
                )
            if normalized not in requested:
                requested.append(normalized)

        for name in requested:
            code = EXTRA_BODIES[name]
            try:
                values, returned_flag = swe.calc_ut(jd_utc, code, flag)
            except Exception as exc:
                backend_hint = (
                    " Check that the required asteroid ephemeris files are installed."
                    if backend == "swieph"
                    else " The selected Moshier backend does not provide this asteroid."
                )
                raise RuntimeError(
                    f"The configured ephemeris could not calculate requested {name}."
                    f"{backend_hint}"
                ) from exc

            if backend == "swieph" and not (returned_flag & swe.FLG_SWIEPH):
                raise RuntimeError(
                    f"Swiss Ephemeris was requested for {name}, but calculation "
                    "fell back to Moshier. Check the asteroid ephemeris files."
                )

            lon, latitude, _distance, lon_speed, _lat_speed, _dist_speed = values
            body_position = {
                "lon": lon % 360.0,
                "lat": latitude,
                "speed_lon": lon_speed,
                "retro": lon_speed < 0,
            }
            declination_lon = lon
            declination_lat = latitude
            if include_declination and sidereal:
                tropical_values, tropical_flag = swe.calc_ut(
                    jd_utc, code, _backend_flag() | swe.FLG_SPEED
                )
                if backend == "swieph" and not (tropical_flag & swe.FLG_SWIEPH):
                    raise RuntimeError(
                        f"Swiss Ephemeris was requested for tropical {name} "
                        "declination input, but calculation fell back to Moshier."
                    )
                declination_lon, declination_lat = tropical_values[0], tropical_values[1]
            if include_declination and obliquity is not None:
                body_position["decl"] = _declination_from_ecliptic(
                    declination_lon % 360.0, declination_lat, obliquity
                )
            bodies[name] = body_position

    return bodies


def normalize_lunar_node(value: Any = None) -> str:
    """Return the canonical lunar-node model accepted by the ephemeris.

    Public request paths use both short forms (``true``/``mean``) and display
    names (``TrueNode``/``MeanNode``). Normalize them at calculation
    boundaries so natal and forecast positions use the same node model.
    """
    token = str(value or "true").strip().casefold().replace("_", "").replace(" ", "")
    if token in {"true", "truenode"}:
        return "true"
    if token in {"mean", "meannode"}:
        return "mean"
    raise ValueError("lunar_node must be either 'true' or 'mean'.")


def _declination_from_ecliptic(longitude: float, latitude: float, obliquity: float) -> float:
    """Convert ecliptic coordinates to true equatorial declination (degrees)."""
    lon_rad = math.radians(longitude)
    lat_rad = math.radians(latitude)
    eps_rad = math.radians(obliquity)
    sin_declination = (
        math.sin(lat_rad) * math.cos(eps_rad)
        + math.cos(lat_rad) * math.sin(eps_rad) * math.sin(lon_rad)
    )
    return math.degrees(math.asin(max(-1.0, min(1.0, sin_declination))))

