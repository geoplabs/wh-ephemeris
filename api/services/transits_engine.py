from datetime import datetime, timedelta, timezone
import math
from typing import Callable, Dict, Any, List, Optional, Sequence
from . import ephem, aspects as aspects_svc, houses as houses_svc
from .transit_math import is_applying
from .constants import sign_name_from_lon
from . import advanced_transits

ASPECT_WEIGHTS = {
    "conjunction": 2,    # Neutral-to-supportive (depends on planet)
    "opposition": 4,     # Friction
    "square": 3,         # Friction
    "trine": -2,         # Supportive (NEGATIVE)
    "sextile": -1,       # Supportive (NEGATIVE)
    "quincunx": 1,       # Minor friction
}
PLANET_WEIGHTS = {"Saturn":3,"Jupiter":2,"Mars":2,"Sun":1,"Venus":1,"Mercury":1,"Moon":0.5,
                  "Uranus":3,"Neptune":3,"Pluto":3,"TrueNode":1,"Chiron":1}

# Fast-moving planets for exact time calculation and prioritization
FAST_MOVING_PLANETS = {"Moon", "Mercury", "Venus", "Sun", "Mars"}
SLOW_MOVING_PLANETS = {"Saturn", "Jupiter", "Uranus", "Neptune", "Pluto", "Chiron", "TrueNode"}
ANGLE_POINTS = {"Ascendant", "Midheaven", "Descendant", "IC"}
_NATAL_ANGLE_ALIASES = {
    "asc": "Ascendant",
    "ascendant": "Ascendant",
    "mc": "Midheaven",
    "midheaven": "Midheaven",
    "dsc": "Descendant",
    "desc": "Descendant",
    "descendant": "Descendant",
    "ic": "IC",
}
_DEFAULT_TRANSIT_ANGLES = ("Ascendant", "Midheaven")
_TIME_DEPENDENT_NATAL_POINTS = {
    "moon", "ascendant", "asc", "midheaven", "mc", "descendant", "desc", "ic",
    "vertex", "partoffortune", "partofspirit",
}


def _canonical_natal_angle(value: Any) -> Optional[str]:
    """Map common angle abbreviations/names to the canonical natal-map key."""
    token = str(value or "").strip().casefold().replace("_", "").replace(" ", "")
    return _NATAL_ANGLE_ALIASES.get(token)


def _requested_transit_angles(aspect_policy: Dict[str, Any]) -> set[str]:
    """Resolve angle targets, preserving the legacy ASC/MC default.

    An explicit empty list disables angle contacts. DSC and IC are valid
    targets when requested; their positions are derived from the calculated
    Ascendant and Midheaven axes.
    """
    configured = aspect_policy.get("to_angles")
    if configured is None:
        return set(_DEFAULT_TRANSIT_ANGLES)
    if isinstance(configured, str):
        configured = [configured]
    if not isinstance(configured, (list, tuple, set)):
        return set()
    return {
        canonical
        for item in configured
        if (canonical := _canonical_natal_angle(item)) is not None
    }


def _canonical_natal_target(value: Any) -> str:
    return _canonical_natal_angle(value) or str(value)

PLANET_EXPRESSIONS: Dict[str, Dict[str, str]] = {
    "Sun": {"descriptor": "Radiant", "theme": "self-expression"},
    "Moon": {"descriptor": "Sensitive", "theme": "emotional rhythms"},
    "Mercury": {"descriptor": "Curious", "theme": "communication"},
    "Venus": {"descriptor": "Harmonizing", "theme": "relationships"},
    "Mars": {"descriptor": "Passionate", "theme": "drive"},
    "Jupiter": {"descriptor": "Expansive", "theme": "growth"},
    "Saturn": {"descriptor": "Disciplined", "theme": "responsibilities"},
    "Uranus": {"descriptor": "Liberating", "theme": "innovation"},
    "Neptune": {"descriptor": "Inspired", "theme": "imagination"},
    "Pluto": {"descriptor": "Transformative", "theme": "personal power"},
    "TrueNode": {"descriptor": "Destined", "theme": "life direction"},
    "Chiron": {"descriptor": "Healing", "theme": "inner growth"},
    "Ascendant": {"descriptor": "Emergent", "theme": "outer persona"},
    "Midheaven": {"descriptor": "Aspirational", "theme": "public ambitions"},
}

ASPECT_PHRASES = {
    "conjunction": "energy in",
    "opposition": "tension to balance within",
    "square": "challenges around",
    "trine": "period for",
    "sextile": "opportunity for",
    "quincunx": "adjustments in",
}

ASPECT_GUIDANCE = {
    "conjunction": "Channel this focus with intention.",
    "opposition": "Find healthy compromise to integrate both sides.",
    "square": "Take decisive steps to work through the friction.",
    "trine": "Trust the momentum and share your gifts.",
    "sextile": "Say yes to supportive openings as they arise.",
    "quincunx": "Make thoughtful adjustments to keep the pieces aligned.",
}

def _intensity_adverb(score: float) -> str:
    """Return intensity adverb based on absolute score magnitude (polarity-agnostic)."""
    abs_score = abs(score)
    if abs_score >= 8.5:
        return "Powerfully"
    if abs_score >= 7.0:
        return "Strongly"
    if abs_score >= 5.5:
        return "Notably"
    if abs_score >= 3.5:
        return "Gently"
    return "Subtly"

def _interpretive_note(transit_body: str, natal_body: str, aspect: str, score: float) -> str:
    n_expr = PLANET_EXPRESSIONS.get(natal_body, {"descriptor": "core", "theme": "life areas"})
    theme = n_expr["theme"]
    normalized_aspect = str(aspect or "").casefold()
    strength = _intensity_adverb(score).casefold()
    strength = {
        "powerfully": "strong",
        "strongly": "clear",
        "notably": "noticeable",
        "gently": "gentle",
        "subtly": "subtle",
    }.get(strength, "noticeable")
    readings = {
        "conjunction": f"This conjunction may put a {strength} focus on {theme}.",
        "opposition": f"This opposition may bring {strength} tension around {theme}.",
        "square": f"This square may bring {strength} friction around {theme}.",
        "trine": f"This trine may offer {strength} support for {theme}.",
        "sextile": f"This sextile may create a {strength} opening related to {theme}.",
        "quincunx": f"This quincunx may call for {strength} adjustments around {theme}.",
    }
    guidance = {
        "conjunction": "Choose how to direct the combined focus.",
        "opposition": "Compare the needs involved before deciding.",
        "square": "Choose one practical adjustment and review how it works.",
        "trine": "Use supportive conditions to make steady progress.",
        "sextile": "Consider whether an opening fits your priorities.",
        "quincunx": "Make one deliberate adjustment and check the result.",
    }.get(normalized_aspect, "Use the contact as a prompt for reflection, not as a prediction.")
    reading = readings.get(normalized_aspect, f"This contact may bring {theme} into focus.")
    return f"{reading} {guidance}"

def _utc_date(y,m,d,h=12)->datetime:
    return datetime(y,m,d,h,0,0,tzinfo=timezone.utc)

def _parse_scan_boundary_utc(value: str | datetime) -> datetime:
    """Parse a scan boundary, retaining the legacy noon UTC date-only rule."""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value)
        if "T" not in text and " " not in text:
            text = f"{text}T12:00:00+00:00"
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _daterange_utc(
    d0: str | datetime,
    d1: str | datetime,
    step_days: int,
    step_hours: Optional[int] = None,
    *,
    ensure_end: bool = False,
):
    """Yield UTC samples between boundaries at the requested cadence.

    Date-only inputs retain the historical noon UTC interpretation. Callers
    that need calendar-accurate intervals can supply aware ISO datetimes.
    """
    a = _parse_scan_boundary_utc(d0)
    b = _parse_scan_boundary_utc(d1)

    if step_hours and step_hours > 0:
        delta = timedelta(hours=step_hours)
    else:
        delta = timedelta(days=step_days)

    cur = a
    last: Optional[datetime] = None
    while cur <= b:
        yield cur
        last = cur
        cur = cur + delta
    if ensure_end and last != b:
        yield b

def _severity_score(aspect:str, orb:float, orb_limit:float, t_body:str)->float:
    """Calculate score with proper polarity: negative=supportive, positive=friction."""
    aspect_weight = ASPECT_WEIGHTS.get(aspect, 1)
    planet_weight = PLANET_WEIGHTS.get(t_body, 1)
    closeness = max(0.0, 1.0 - (orb / max(0.001, orb_limit)))
    
    # Polarity from aspect (negative = supportive, positive = friction)
    # Magnitude from planet importance and closeness
    polarity = 1 if aspect_weight > 0 else -1 if aspect_weight < 0 else 0
    magnitude = abs(aspect_weight) * planet_weight * closeness
    
    return round(polarity * magnitude * 3.0, 2)

def _natal_positions(chart_input: Dict[str,Any]) -> Dict[str,Dict[str,float]]:
    # compute natal positions (tropical or sidereal based on chart_input.system)
    sidereal = (chart_input["system"] == "vedic")
    options = chart_input.get("options") or {}
    ayan = options.get("ayanamsha","lahiri") if sidereal else None
    lunar_node = ephem.normalize_lunar_node(options.get("lunar_node"))
    jd = ephem.to_jd_utc(chart_input["date"], chart_input["time"], chart_input["place"]["tz"])
    pos = ephem.positions_ecliptic(
        jd, sidereal=sidereal, ayanamsha=ayan, lunar_node=lunar_node
    )
    time_known = chart_input.get("time_known", True) is not False
    out = {
        k: {"lon": v["lon"], "speed_lon": v["speed_lon"]}
        for k, v in pos.items()
        if v.get("calculation_status") != "unavailable"
        and (time_known or str(k).casefold() != "moon")
    }
    # add angles if time known
    if chart_input.get("time_known", True):
        house_system = (
            chart_input.get("house_system")
            or (chart_input.get("options") or {}).get("house_system")
        )
        if not house_system:
            house_system = "WholeSign" if chart_input.get("system") == "vedic" else "Placidus"
        hs_key = house_system.lower().replace("-", "_")
        if hs_key == "wholesign":
            hs_key = "whole_sign"
        hs = houses_svc.houses(
            jd,
            chart_input["place"]["lat"],
            chart_input["place"]["lon"],
            hs_key,
            sidereal=sidereal,
            ayanamsha=ayan or "lahiri",
        )
        out["Ascendant"] = {"lon": hs["asc"], "speed_lon": 0.0}
        out["Midheaven"] = {"lon": hs["mc"],  "speed_lon": 0.0}
        out["Descendant"] = {"lon": (hs["asc"] + 180.0) % 360.0, "speed_lon": 0.0}
        out["IC"] = {"lon": (hs["mc"] + 180.0) % 360.0, "speed_lon": 0.0}
    return out

def _natal_point_type(natal_name: str) -> str:
    """Determine if natal point is planet, angle, or house cusp."""
    if natal_name in ANGLE_POINTS or natal_name in {"Ascendant", "Midheaven"}:
        return "angle"
    if natal_name.startswith("House"):
        return "house_cusp"
    return "planet"

def _calculate_exact_hit_time(
    transit_lon: float,
    transit_speed: float,
    natal_lon: float,
    aspect_angle: float,
    base_date: datetime,
    position_at: Optional[Callable[[datetime], Optional[float]]] = None,
) -> Optional[str]:
    """Find a verified aspect crossing near ``base_date``.

    A linear speed estimate cannot reliably distinguish aspect branches or
    applying from separating contacts. Require a position callback and bracket
    a crossing using actual ephemeris positions. ``None`` means that no crossing
    was verified within the search interval.
    """
    if position_at is None:
        return None
    try:
        speed = float(transit_speed)
        natal = float(natal_lon) % 360.0
        angle = float(aspect_angle)
        sampled_transit = float(transit_lon) % 360.0
    except (TypeError, ValueError, OverflowError):
        return None
    if (
        not all(math.isfinite(value) for value in (speed, natal, angle, sampled_transit))
        or abs(speed) < 1e-5
        or not 0.0 <= angle <= 180.0
    ):
        return None

    base_utc = (
        base_date.astimezone(timezone.utc)
        if base_date.tzinfo is not None
        else base_date.replace(tzinfo=timezone.utc)
    )
    start = base_utc - timedelta(hours=72)
    end = base_utc + timedelta(hours=72)
    # Align with the yearly scanner's usual six-hour cadence so its existing
    # precise-position cache can reuse the surrounding grid.
    step = timedelta(hours=6)
    targets = [natal + angle]
    if angle not in (0.0, 180.0):
        targets.append(natal - angle)

    def residual_at(when: datetime, target: float) -> Optional[float]:
        try:
            longitude = position_at(when)
            if longitude is None:
                return None
            value = float(longitude)
        except (TypeError, ValueError, OverflowError, ArithmeticError):
            return None
        if not math.isfinite(value):
            return None
        # Signed distance to a specific branch; the other side of a square,
        # trine, or sextile is solved as a separate target.
        return (value - target + 180.0) % 360.0 - 180.0

    candidates: List[datetime] = []
    for target in targets:
        previous_time: Optional[datetime] = None
        previous_residual: Optional[float] = None
        when = start
        while when <= end:
            residual = residual_at(when, target)
            if residual is None:
                previous_time = None
                previous_residual = None
                when += step
                continue
            if abs(residual) <= 1e-9:
                candidates.append(when)
                previous_time = when
                previous_residual = residual
                when += step
                continue
            if (
                previous_time is not None
                and previous_residual is not None
                and previous_residual * residual < 0.0
                and abs(previous_residual - residual) < 180.0
            ):
                left, right = previous_time, when
                left_residual = previous_residual
                valid_bracket = True
                for _ in range(40):
                    middle = left + (right - left) / 2
                    middle_residual = residual_at(middle, target)
                    if middle_residual is None:
                        valid_bracket = False
                        break
                    if abs(middle_residual) <= 1e-9 or (right - left).total_seconds() <= 1.0:
                        left = right = middle
                        break
                    if left_residual * middle_residual <= 0.0:
                        right = middle
                    else:
                        left = middle
                        left_residual = middle_residual
                if valid_bracket:
                    candidate = left + (right - left) / 2
                    final_residual = residual_at(candidate, target)
                    if final_residual is not None and abs(final_residual) <= 1e-4:
                        candidates.append(candidate)
            previous_time = when
            previous_residual = residual
            when += step

    if not candidates:
        return None
    exact_time = min(
        candidates,
        key=lambda candidate: abs((candidate - base_utc).total_seconds()),
    )
    return exact_time.isoformat().replace("+00:00", "Z")

def _transit_positions(
    dt: datetime,
    system: str,
    ayan: str | None,
    include_declination: bool = False,
    *,
    lunar_node: str = "true",
    extra_bodies: Optional[Sequence[str]] = None,
) -> Dict[str, Dict[str, float]]:
    # compute positions at the provided UTC timestamp
    dt_utc = dt.astimezone(timezone.utc)
    jd = ephem.to_jd_utc(
        dt_utc.date().isoformat(),
        dt_utc.time().isoformat(timespec="seconds"),
        "UTC",
    )
    sidereal = (system == "vedic")
    node_model = ephem.normalize_lunar_node(lunar_node)
    if include_declination and extra_bodies:
        pos = ephem.positions_ecliptic(
            jd,
            sidereal=sidereal,
            ayanamsha=(ayan or "lahiri"),
            lunar_node=node_model,
            include_declination=True,
            extra_bodies=extra_bodies,
        )
    elif include_declination:
        pos = ephem.positions_ecliptic(
            jd,
            sidereal=sidereal,
            ayanamsha=(ayan or "lahiri"),
            lunar_node=node_model,
            include_declination=True,
        )
    elif extra_bodies:
        pos = ephem.positions_ecliptic(
            jd,
            sidereal=sidereal,
            ayanamsha=(ayan or "lahiri"),
            lunar_node=node_model,
            extra_bodies=extra_bodies,
        )
    else:
        pos = ephem.positions_ecliptic(
            jd, sidereal=sidereal, ayanamsha=(ayan or "lahiri"),
            lunar_node=node_model,
        )
    # Include latitude for eclipse detection
    positions: Dict[str, Dict[str, float]] = {}
    for key, value in pos.items():
        if value.get("calculation_status") == "unavailable":
            continue
        position = {
            "lon": value["lon"],
            "speed_lon": value["speed_lon"],
            "lat": value.get("lat", 0),
        }
        if include_declination and value.get("decl") is not None:
            position["decl"] = value["decl"]
        positions[key] = position
    return positions

def compute_transits(chart_input: Dict[str,Any], opts: Dict[str,Any]) -> List[Dict[str,Any]]:
    # options
    obs_from = opts.get("from_datetime_utc") or opts["from_date"]
    obs_to = opts.get("to_datetime_utc") or opts["to_date"]
    ensure_end_sample = bool(opts.get("ensure_end_sample", False))
    step_hours = int(opts.get("step_hours", 0) or 0)
    step = int(opts.get("step_days",1))
    chart_options = chart_input.get("options") or {}
    chart_node_value = chart_options.get("lunar_node")
    requested_node_value = opts.get("lunar_node")
    chart_node = ephem.normalize_lunar_node(chart_node_value)
    requested_node = (
        ephem.normalize_lunar_node(requested_node_value)
        if requested_node_value is not None else None
    )
    if chart_node_value is not None and requested_node is not None and chart_node != requested_node:
        raise ValueError(
            "Conflicting lunar-node settings: chart_input.options.lunar_node and "
            "lunar_node must match."
        )
    lunar_node = chart_node if chart_node_value is not None else (requested_node or chart_node)

    # Default: prioritize fast-moving planets for better caution window calculation
    default_bodies = ["Moon", "Mercury", "Venus", "Sun", "Mars", "Jupiter", "Saturn"]
    configured_bodies = opts.get("transit_bodies") or default_bodies
    selected_node_name = "MeanNode" if lunar_node == "mean" else "TrueNode"
    node_aliases = {"truenode", "meannode", "rahu", "northnode", "northlunarnode"}
    south_node_aliases = {"ketu", "southnode", "southlunarnode"}

    def _node_token(value: Any) -> str:
        return str(value or "").strip().casefold().replace("_", "").replace("-", "").replace(" ", "")

    transit_bodies = set()
    for body in configured_bodies:
        token = _node_token(body)
        if token in node_aliases:
            transit_bodies.add(selected_node_name)
        elif token in south_node_aliases:
            transit_bodies.add("Ketu")
        else:
            transit_bodies.add(body)
    policy = opts.get("aspects") or {}
    orb_limit = float(policy.get("orb_deg", 3.0))
    aspect_types = policy.get(
        "types",
        ["conjunction", "opposition", "square", "trine", "sextile", "quincunx"],
    )
    requested_aspects = {
        aspects_svc.canonical_aspect(name)
        for name in aspect_types
        if aspects_svc.canonical_aspect(name) in aspects_svc.MAJOR
    }

    calculation_chart = chart_input
    if chart_node_value is None and requested_node is not None:
        calculation_chart = dict(chart_input)
        calculation_chart["options"] = {**chart_options, "lunar_node": lunar_node}
    natal_map = _natal_positions(calculation_chart)
    configured_natal_targets = opts.get("natal_targets")
    requested_ketu_target = (
        any(_node_token(target) in south_node_aliases for target in configured_natal_targets)
        if isinstance(configured_natal_targets, (list, tuple, set))
        else _node_token(configured_natal_targets) in south_node_aliases
    )
    if requested_ketu_target:
        node_position = natal_map.get(selected_node_name) or natal_map.get("TrueNode") or natal_map.get("MeanNode")
        if node_position is not None:
            natal_map["Ketu"] = {
                **node_position,
                "lon": (float(node_position["lon"]) + 180.0) % 360.0,
            }
    requested_angles = _requested_transit_angles(policy)
    if configured_natal_targets is None:
        natal_targets = [
            target
            for target in natal_map
            if target not in ANGLE_POINTS or target in requested_angles
        ]
    elif isinstance(configured_natal_targets, (list, tuple, set)):
        natal_targets = [_canonical_natal_target(target) for target in configured_natal_targets]
        natal_targets = [
            selected_node_name
            if _node_token(target) in node_aliases
            else "Ketu" if _node_token(target) in south_node_aliases
            else target
            for target in natal_targets
        ]
    else:
        target = _canonical_natal_target(configured_natal_targets)
        if _node_token(target) in node_aliases:
            target = selected_node_name
        elif _node_token(target) in south_node_aliases:
            target = "Ketu"
        natal_targets = [target]
    # An explicit angle policy is also an upper bound when callers provide a
    # separate natal_targets list. This prevents to_angles from appearing to
    # request one axis while an independently selected opposite axis is still
    # scanned. With no explicit angle policy, explicit natal_targets retain
    # their historical authority.
    if "to_angles" in policy and policy.get("to_angles") is not None:
        natal_targets = [
            target
            for target in natal_targets
            if target not in ANGLE_POINTS or target in requested_angles
        ]
    if chart_input.get("time_known", True) is False:
        natal_targets = [
            target for target in natal_targets
            if str(target or "").replace(" ", "").casefold() not in _TIME_DEPENDENT_NATAL_POINTS
            and not str(target or "").replace(" ", "").casefold().startswith("house")
        ]
    if opts.get("require_complete_positions") and set(natal_targets) - set(natal_map):
        raise ValueError("A requested natal timing target has no calculated position.")

    sidereal = (chart_input["system"] == "vedic")
    ayan = (chart_input.get("options") or {}).get("ayanamsha","lahiri") if sidereal else None
    requested_extra_bodies = tuple(
        body for body in transit_bodies if body in ephem.EXTRA_BODIES
    )

    events: List[Dict[str,Any]] = []
    precise_cache: Dict[str, Dict[str, Dict[str, float]]] = {}

    def _calculate_positions_at(dt: datetime, *, include_declination: bool = False):
        extra_options = (
            {"extra_bodies": requested_extra_bodies}
            if requested_extra_bodies else {}
        )
        if lunar_node == "mean":
            return _transit_positions(
                dt, chart_input["system"], ayan,
                include_declination=include_declination,
                lunar_node=lunar_node,
                **extra_options,
            )
        if include_declination:
            return _transit_positions(
                dt, chart_input["system"], ayan, True, **extra_options
            )
        if extra_options:
            return _transit_positions(
                dt, chart_input["system"], ayan, **extra_options
            )
        return _transit_positions(dt, chart_input["system"], ayan)

    def _positions_at(dt: datetime) -> Dict[str, Dict[str, float]]:
        key = dt.isoformat()
        cached = precise_cache.get(key)
        if cached is None:
            cached = _calculate_positions_at(dt)
            precise_cache[key] = cached
        return cached

    for dt in _daterange_utc(
        obs_from, obs_to, step, step_hours if step_hours > 0 else None,
        ensure_end=ensure_end_sample,
    ):
        tr = _positions_at(dt)
        if "Ketu" in transit_bodies:
            node_position = tr.get(selected_node_name) or tr.get("TrueNode") or tr.get("MeanNode")
            if node_position is not None:
                tr["Ketu"] = {
                    **node_position,
                    "lon": (float(node_position["lon"]) + 180.0) % 360.0,
                }
        if opts.get("require_complete_positions") and transit_bodies - set(tr):
            raise ValueError("A requested transit body has no calculated position.")
        # restrict to transit_bodies
        T = {k:v for k,v in tr.items() if k in transit_bodies}
        for t_name, t_pos in T.items():
            for n_name in natal_targets:
                if n_name not in natal_map: 
                    continue
                n_pos = natal_map[n_name]
                d = aspects_svc._angle_diff(t_pos["lon"], n_pos["lon"])
                # find best aspect match
                for a_name, a_exact in aspects_svc.MAJOR.items():
                    if a_name not in requested_aspects:
                        continue
                    raw_orb = abs(d - a_exact)
                    if raw_orb <= orb_limit:
                        orb = round(raw_orb, 2)
                        score = _severity_score(a_name, orb, orb_limit, t_name)
                        applying = is_applying(
                            t_pos["lon"],
                            t_pos["speed_lon"],
                            n_pos["lon"],
                            n_pos["speed_lon"],
                            a_exact,
                        )
                        phase = "applying" if applying else "separating"
                        phase_cap = "Applying" if applying else "Separating"
                        transit_sign = sign_name_from_lon(t_pos["lon"])
                        natal_sign = sign_name_from_lon(n_pos["lon"])
                        zodiac_mode = "sidereal" if sidereal else "tropical"
                        
                        # Calculate exact hit time for fast-moving planets
                        exact_hit_time_utc = None
                        event_position = t_pos
                        event_time = dt
                        event_positions = tr
                        event_transit_longitude = float(t_pos["lon"]) % 360.0
                        if t_name in FAST_MOVING_PLANETS and abs(t_pos["speed_lon"]) > 0.01:
                            exact_hit_time_utc = _calculate_exact_hit_time(
                                t_pos["lon"],
                                t_pos["speed_lon"],
                                n_pos["lon"],
                                a_exact,
                                dt,
                                position_at=lambda when, body=t_name: (
                                    _positions_at(when).get(body, {}).get("lon")
                                ),
                            )
                            if exact_hit_time_utc:
                                try:
                                    exact_dt = datetime.fromisoformat(
                                        exact_hit_time_utc.replace("Z", "+00:00")
                                    )
                                except ValueError:
                                    exact_dt = None
                                if exact_dt:
                                    exact_positions = _positions_at(exact_dt)
                                    exact_transit = exact_positions.get(t_name)
                                    if exact_transit:
                                        # Use the verified crossing geometry for
                                        # the event's displayed sign, motion and
                                        # prose as well as its timestamp/orb.
                                        # Keep t_pos at the observation time:
                                        # other natal targets are scanned there.
                                        event_position = exact_transit
                                        event_time = exact_dt
                                        event_positions = exact_positions
                                        event_transit_longitude = float(exact_transit["lon"]) % 360.0
                                        transit_sign = sign_name_from_lon(event_transit_longitude)
                                        precise_diff = aspects_svc._angle_diff(
                                            exact_transit["lon"], n_pos["lon"]
                                        )
                                        orb = round(abs(precise_diff - a_exact), 2)
                                        score = _severity_score(
                                            a_name, orb, orb_limit, t_name
                                        )
                                        applying = is_applying(
                                            exact_transit["lon"],
                                            exact_transit["speed_lon"],
                                            n_pos["lon"],
                                            n_pos["speed_lon"],
                                            a_exact,
                                        )
                                        phase = "applying" if applying else "separating"
                                        phase_cap = (
                                            "Applying" if applying else "Separating"
                                        )

                        # The scan-time observation may be hours from the
                        # crossing. Keep explanatory orb/phase/sign text tied
                        # to whichever geometry is recorded on the event.
                        note = (
                            f"{_interpretive_note(t_name, n_name, a_name, score)} "
                            f"{phase_cap} {a_name} at {orb:.2f}° orb. "
                            f"{t_name} (transit, {zodiac_mode}) in {transit_sign}; "
                            f"{n_name} (natal, {zodiac_mode}) in {natal_sign}."
                        )
                        
                        # Determine transit motion (retrograde/direct)
                        transit_motion = "retrograde" if event_position["speed_lon"] < 0 else "direct"
                        is_retrograde = event_position["speed_lon"] < 0
                        
                        # Determine natal point type
                        natal_point_type = _natal_point_type(n_name)
                        
                        # ===== ADVANCED FEATURES DETECTION =====
                        
                        # 1. Station Detection
                        station_info = advanced_transits.detect_station(
                            t_name,
                            event_position["speed_lon"],
                            event_time,
                            datetime.fromisoformat(chart_input["date"])
                        )
                        station_score = 0.0
                        if station_info:
                            station_score = advanced_transits.calculate_station_score(
                                station_info, a_name, n_name, t_name
                            )
                        
                        # 2. Retrograde Category Bias
                        retrograde_bias = advanced_transits.get_retrograde_bias(
                            t_name,
                            is_retrograde,
                            station_info is not None
                        )
                        
                        # 3. Sign Change (Ingress) Detection
                        ingress_info = advanced_transits.detect_ingress(
                            t_name,
                            event_position["lon"],
                            event_time,
                            {k: v["lon"] for k, v in natal_map.items()}
                        )
                        
                        # 4. Solar Relationship (for planets other than Sun)
                        solar_relationship = None
                        if t_name != "Sun" and "Sun" in T:
                            solar_relationship = advanced_transits.calculate_solar_relationship(
                                event_position["lon"],
                                event_positions["Sun"]["lon"]
                            )
                        
                        # 5. Enhanced Outer-Planet Window Duration
                        # (This will be used by caution_windows.py)
                        enhanced_window_hours = advanced_transits.calculate_enhanced_window(
                            t_name,
                            a_name,
                            n_name,
                            0  # Standard window (will be calculated later)
                        )
                        
                        # 6. Outer-Planet Score Boost
                        outer_planet_boost = advanced_transits.calculate_outer_planet_score_boost(
                            t_name,
                            a_name,
                            n_name,
                            score
                        )
                        
                        # Apply advanced modifiers to base score
                        adjusted_score = score
                        adjusted_score += station_score
                        if retrograde_bias["has_bias"]:
                            adjusted_score += retrograde_bias["modifier"]
                        if ingress_info and ingress_info["boost"] > 0:
                            adjusted_score += ingress_info["boost"]
                        if solar_relationship and solar_relationship["has_solar_relationship"]:
                            adjusted_score += solar_relationship["score_modifier"]
                        # Replace with outer planet boosted score if applicable
                        if outer_planet_boost != score:
                            adjusted_score = outer_planet_boost
                        
                        # ===== VEDIC-SPECIFIC FEATURES =====
                        
                        # 7. Nodal Contacts (Rahu/Ketu to luminaries/angles)
                        nodal_contact = advanced_transits.detect_nodal_contact(
                            t_name,
                            n_name,
                            orb,
                            a_name
                        )
                        if nodal_contact:
                            # Apply nodal contact score modifier
                            adjusted_score += nodal_contact["score_modifier"]
                        
                        # Note: Panchang influence (Tithi/Nakshatra/Yoga/Karana) 
                        # should be calculated at the daily forecast level, not per-event.
                        # It will be available in render.py for microcopy integration.
                        
                        # Note: Declination parallels require declination data from Swiss Ephemeris.
                        # This is an advanced optional feature that can be added later
                        # when declination calculation is integrated into ephem.py
                        
                        # Build event dict
                        event = {
                            "date": dt.date().isoformat(),
                            "transit_body": t_name,
                            "natal_body": n_name,
                            "aspect": a_name,
                            "orb": orb,
                            "applying": applying,
                            "phase": phase,  # lowercase for caution window compatibility
                            "score": adjusted_score,  # Use adjusted score
                            "base_score": score,  # Keep original for reference
                            "note": note,
                            "transit_sign": transit_sign,
                            "natal_sign": natal_sign,
                            # Keep the calculated geometry with each event so
                            # downstream report sections can validate contact
                            # identity and orb without reconstructing it from
                            # prose or sampling a different timestamp.
                            "transit_longitude": event_transit_longitude,
                            "natal_target_longitude": float(n_pos["lon"]) % 360.0,
                            "zodiac": zodiac_mode,
                            "sample_time_utc": dt.isoformat().replace("+00:00", "Z"),
                            "timing_method": (
                                "verified_exact_crossing"
                                if exact_hit_time_utc else "sampled_within_orb"
                            ),
                            "date_basis": (
                                "verified_exact_aspect_crossing"
                                if exact_hit_time_utc else "sampled_position_within_orb"
                            ),
                            "exact_contact_verified": bool(exact_hit_time_utc),
                            "transit_motion": transit_motion,
                            "natal_point_type": natal_point_type,
                            # Advanced features
                            "station_info": station_info,
                            "retrograde_bias": retrograde_bias,
                            "ingress_info": ingress_info,
                            "solar_relationship": solar_relationship,
                            "enhanced_window_hours": enhanced_window_hours,
                            # Vedic features
                            "nodal_contact": nodal_contact,
                        }
                        
                        # Add exact_hit_time_utc if calculated
                        if exact_hit_time_utc:
                            event["exact_hit_time_utc"] = exact_hit_time_utc
                        
                        events.append(event)
    
    # ===== SPECIAL SKY EVENTS (LUNAR CYCLE & ECLIPSES) =====
    # Add these after regular transit aspects
    for dt in _daterange_utc(
        obs_from, obs_to, step, step_hours if step_hours > 0 else None,
        ensure_end=ensure_end_sample,
    ):
        tr = _positions_at(dt)
        
        if "Moon" in tr and "Sun" in tr:
            moon = tr["Moon"]
            sun = tr["Sun"]
            
            # 1. Lunar Phase Detection
            lunar_phase = advanced_transits.detect_lunar_phase(
                moon["lon"],
                sun["lon"],
                dt
            )
            
            special_moon = None

            if lunar_phase:
                # Attempt to enhance lunar scoring with special moon data when available
                moon_distance = (
                    moon.get("distance_km")
                    or moon.get("distance")
                    or moon.get("distance_au")
                )

                # Normalize AU distance to km if necessary
                if isinstance(moon_distance, (int, float)) and moon_distance < 10:
                    # Assume Astronomical Units if the value is small
                    moon_distance = moon_distance * 149_597_870.7

                if isinstance(moon_distance, (int, float)):
                    special_moon = advanced_transits.detect_supermoon_micromoon(
                        moon_distance, lunar_phase
                    )

                phase_score = advanced_transits.calculate_lunar_phase_score(
                    lunar_phase,
                    special_moon=special_moon,
                )

                # Create a special event for the lunar phase
                phase_event = {
                    "date": dt.date().isoformat(),
                    "transit_body": "Moon",
                    "natal_body": "Sun",  # Conceptual
                    "aspect": "lunar_phase",
                    "phase_name": lunar_phase["phase_name"],
                    "orb": lunar_phase["orb_from_exact"],
                    "score": phase_score,
                    "note": f"{lunar_phase['phase_name'].replace('_', ' ').title()}: {lunar_phase['description']}",
                    "lunar_phase_info": lunar_phase,
                    "event_type": "lunar_phase",
                    "banner": lunar_phase.get("banner"),
                    "tone_line": lunar_phase.get("tone_line"),
                    "impact_level": lunar_phase.get("impact_level"),
                }

                if special_moon:
                    phase_event["special_moon"] = special_moon

                events.append(phase_event)
            
            # 2. Void-of-Course Moon
            voc_moon = advanced_transits.detect_void_of_course_moon(
                moon["lon"],
                moon["speed_lon"],
                dt
            )
            
            if voc_moon:
                voc_event = {
                    "date": dt.date().isoformat(),
                    "transit_body": "Moon",
                    "natal_body": "—",  # Special event, not a transit
                    "aspect": "void_of_course",
                    "orb": 0.0,  # Not applicable for VoC
                    "score": voc_moon["score_modifier"],
                    "note": voc_moon["effect"],
                    "voc_info": voc_moon,
                    "event_type": "void_of_course",
                }
                events.append(voc_event)
            
            # 3. Supermoon / Micromoon handled during lunar phase scoring when
            #    distance data is available. No additional event needed here.
            
            # 4. Out-of-Bounds Moon (requires declination data)
            moon_dec = tr["Moon"].get("dec")
            if moon_dec is not None:
                oob_moon = advanced_transits.detect_out_of_bounds_moon(moon_dec)
                
                if oob_moon:
                    oob_event = {
                        "date": dt.date().isoformat(),
                        "transit_body": "Moon",
                        "natal_body": "—",  # Special event, not a transit
                        "aspect": "out_of_bounds",
                        "orb": 0.0,  # Not applicable for OOB
                        "score": oob_moon["caution_modifier"],
                        "note": oob_moon["description"],
                        "oob_info": oob_moon,
                        "event_type": "out_of_bounds",
                    }
                    events.append(oob_event)
            
            # 5. Eclipse Detection (requires Moon latitude)
            moon_lat = tr["Moon"].get("lat", 0)  # Ecliptic latitude
            natal_lons = {k: v["lon"] for k, v in natal_map.items() if k in natal_targets}
            
            node_lon = None
            node = tr.get("TrueNode") or tr.get("MeanNode")
            if node:
                node_lon = node.get("lon")

            eclipse = advanced_transits.detect_eclipse(
                moon["lon"],
                sun["lon"],
                moon_lat,
                dt,
                natal_lons,
                node_lon=node_lon,
            )

            if eclipse:
                peak_dt_utc = None
                peak_iso = eclipse.get("peak_datetime_utc")
                if isinstance(peak_iso, str):
                    try:
                        parsed_peak = datetime.fromisoformat(peak_iso.replace("Z", "+00:00"))
                        if parsed_peak.tzinfo is not None and parsed_peak.utcoffset() is not None:
                            peak_dt_utc = parsed_peak.astimezone(timezone.utc)
                    except (TypeError, ValueError, OverflowError):
                        peak_dt_utc = None

                eclipse_dt = peak_dt_utc or dt
                exact_hit_time_utc = None
                if peak_dt_utc is not None:
                    exact_hit_time_utc = peak_dt_utc.isoformat().replace("+00:00", "Z")

                # Recalculate the eclipse-point longitude at the authoritative
                # maximum before assigning any natal-personalization boost.
                # The current scan sample may be several hours from peak.
                eclipse_positions = _positions_at(eclipse_dt)
                eclipse_body = "Moon" if eclipse["eclipse_category"] == "lunar" else "Sun"
                peak_point = eclipse_positions.get(eclipse_body) or {}
                eclipse = advanced_transits.apply_eclipse_peak_personalization(
                    eclipse,
                    peak_point.get("lon") if peak_dt_utc is not None and peak_point else None,
                    natal_lons,
                )
                eclipse_score = advanced_transits.calculate_eclipse_score(eclipse)

                eclipse_event = {
                    "date": eclipse_dt.date().isoformat(),
                    "transit_body": eclipse_body,
                    "natal_body": "—",  # Special event, not a transit
                    "aspect": "eclipse",
                    "orb": 0.0,  # Exact by definition
                    "eclipse_type": eclipse["eclipse_type"],
                    "eclipse_category": eclipse["eclipse_category"],
                    "score": eclipse_score,
                    "note": eclipse["description"],
                    "eclipse_info": eclipse,
                    "event_type": "eclipse",
                    "zodiac": chart_input.get("zodiac", "tropical"),
                }

                if exact_hit_time_utc:
                    eclipse_event["exact_hit_time_utc"] = exact_hit_time_utc

                # A missing peak position must not be filled with scan-time
                # coordinates alongside an authoritative maximum timestamp.
                eclipse_lon = peak_point.get("lon") if peak_dt_utc is not None else None
                if isinstance(eclipse_lon, (int, float)) and math.isfinite(float(eclipse_lon)):
                    eclipse_event["transit_sign"] = sign_name_from_lon(eclipse_lon)
                    eclipse_event["transit_longitude"] = float(eclipse_lon) % 360.0
                events.append(eclipse_event)
    
    # Sort: Prioritize fast-moving planets, then by date, then by score
    # Priority order: fast planets with exact_hit_time > fast planets without > slow planets
    def _sort_key(e: Dict[str, Any]) -> tuple:
        is_fast = e["transit_body"] in FAST_MOVING_PLANETS
        has_exact_time = "exact_hit_time_utc" in e
        # Priority: fast with time (0), fast without time (1), slow (2)
        priority = 0 if (is_fast and has_exact_time) else (1 if is_fast else 2)
        return (e["date"], priority, -e["score"])
    
    events.sort(key=_sort_key)
    return events
