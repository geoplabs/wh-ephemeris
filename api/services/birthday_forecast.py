"""Deterministic general Sun-sign birthday readings and yearly sky events.

This service deliberately accepts no birth year, birth time, or birthplace. Its
planetary data is geocentric and tropical; no natal-chart contacts are inferred.
"""

from __future__ import annotations

import calendar
import copy
import json
import logging
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import swisseph as swe

from ..schemas.birthday_forecast import (
    AnnualOutlook,
    AnnualSummary,
    BirthdayEvent,
    BirthdayForecastMeta,
    BirthdayForecastRequest,
    BirthdayForecastResponse,
    BirthdayPersonality,
    BirthdayProfile,
    BirthdaySign,
    BirthdaySignDetails,
    DailyAspect,
    DailyEphemeris,
    DailyReading,
    KeyPeriod,
    MonthOutlook,
    MoonSummary,
    OutlookSections,
    PlanetaryPosition,
    QuarterOutlook,
    ReadingSections,
)
from . import ephem

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1.0"
CACHE_TTL_SECONDS = 24 * 60 * 60
SUPPORTED_YEAR_MIN = int(os.getenv("BIRTHDAY_FORECAST_YEAR_MIN", "1800"))
SUPPORTED_YEAR_MAX = int(os.getenv("BIRTHDAY_FORECAST_YEAR_MAX", "2399"))

_BODY_CODES = {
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
}
_DAILY_BODIES = tuple(_BODY_CODES)
_ANNUAL_BODIES = tuple(name for name in _BODY_CODES if name != "Moon")
_ASPECTS = (
    ("conjunction", 0.0),
    ("sextile", 60.0),
    ("square", 90.0),
    ("trine", 120.0),
    ("opposition", 180.0),
)
_MONTH_NAMES = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_BIRTHDAY_REFERENCE_PATH = Path(__file__).resolve().parents[2] / "data" / "birthday_sign_profiles.json"
with _BIRTHDAY_REFERENCE_PATH.open("r", encoding="utf-8") as _reference_file:
    _BIRTHDAY_REFERENCE = json.load(_reference_file)

if _BIRTHDAY_REFERENCE.get("zodiac_system") != "western_tropical":
    raise RuntimeError("birthday_sign_profiles.json must use the western_tropical zodiac system")

_BIRTHDAY_REFERENCE_PROFILES: Dict[str, Dict[str, Any]] = _BIRTHDAY_REFERENCE["profiles"]


def _parse_month_day(value: str) -> Tuple[int, int]:
    month_text, day_text = value.split("-", 1)
    return int(month_text), int(day_text)


_SIGN_STARTS = {
    sign: _parse_month_day(profile["start_mm_dd"])
    for sign, profile in _BIRTHDAY_REFERENCE_PROFILES.items()
}
_SIGN_ENDS = {
    sign: _parse_month_day(profile["end_mm_dd"])
    for sign, profile in _BIRTHDAY_REFERENCE_PROFILES.items()
}

# The personality copy is sign-level and intentionally avoids natal-chart claims.
_SIGN_PROFILES: Dict[str, Dict[str, Any]] = {
    "Aries": {
        "quality": "direct initiative",
        "summary": "Aries energy is candid, self-starting, and drawn to challenges that invite action.",
        "strengths": ["Courage", "Initiative", "Enthusiasm"],
        "growth": ["Pause before reacting", "Share the lead", "Finish what you start"],
        "daily": "bold initiative",
    },
    "Taurus": {
        "quality": "steady patience",
        "summary": "Taurus energy is grounded, loyal, and attentive to comfort, quality, and lasting value.",
        "strengths": ["Reliability", "Patience", "Practical judgment"],
        "growth": ["Stay open to change", "Avoid holding on too tightly", "Make room for new ideas"],
        "daily": "steady follow-through",
    },
    "Gemini": {
        "quality": "curious communication",
        "summary": "Gemini energy is curious, adaptable, and energized by ideas and lively exchange.",
        "strengths": ["Curiosity", "Versatility", "Communication"],
        "growth": ["Protect your attention", "Follow through", "Listen before changing direction"],
        "daily": "curious communication",
    },
    "Cancer": {
        "quality": "careful sensitivity",
        "summary": "Cancer energy is protective, perceptive, and responsive to emotional and family bonds.",
        "strengths": ["Empathy", "Loyalty", "Imagination"],
        "growth": ["State your needs directly", "Keep healthy boundaries", "Allow room for change"],
        "daily": "careful sensitivity",
    },
    "Leo": {
        "quality": "warm creativity",
        "summary": "Leo energy is expressive, generous, and motivated by meaningful creative contribution.",
        "strengths": ["Warmth", "Creativity", "Leadership"],
        "growth": ["Make room for others", "Accept useful feedback", "Separate recognition from self-worth"],
        "daily": "warm creativity",
    },
    "Virgo": {
        "quality": "thoughtful precision",
        "summary": "Virgo energy is observant, helpful, and skilled at improving practical systems.",
        "strengths": ["Discernment", "Craft", "Dependability"],
        "growth": ["Soften perfectionism", "Notice progress", "Leave room for uncertainty"],
        "daily": "thoughtful precision",
    },
    "Libra": {
        "quality": "balanced diplomacy",
        "summary": "Libra energy is sociable, fair-minded, and attentive to harmony and shared understanding.",
        "strengths": ["Diplomacy", "Fairness", "Aesthetic sense"],
        "growth": ["Make timely decisions", "Name disagreements clearly", "Keep your own priorities visible"],
        "daily": "balanced diplomacy",
    },
    "Scorpio": {
        "quality": "focused depth",
        "summary": "Scorpio energy is focused, private, and willing to engage with complex emotional truths.",
        "strengths": ["Resilience", "Loyalty", "Insight"],
        "growth": ["Practice trust", "Release all-or-nothing thinking", "Ask directly instead of testing"],
        "daily": "focused depth",
    },
    "Sagittarius": {
        "quality": "open-minded exploration",
        "summary": "Sagittarius energy is adventurous, optimistic, and drawn to learning, candor, and wider horizons.",
        "strengths": ["Optimism", "Curiosity", "Generosity"],
        "growth": ["Balance candor with tact", "Finish long-range plans", "Make room for details"],
        "daily": "open-minded exploration",
    },
    "Capricorn": {
        "quality": "patient ambition",
        "summary": "Capricorn energy is disciplined, strategic, and attentive to responsibility and long-term results.",
        "strengths": ["Persistence", "Planning", "Responsibility"],
        "growth": ["Allow rest", "Delegate when possible", "Value the process as well as the outcome"],
        "daily": "patient ambition",
    },
    "Aquarius": {
        "quality": "independent perspective",
        "summary": "Aquarius energy is independent, future-minded, and interested in ideas that can benefit a wider group.",
        "strengths": ["Originality", "Objectivity", "Social vision"],
        "growth": ["Stay present in close relationships", "Translate ideas into steps", "Make space for emotion"],
        "daily": "independent perspective",
    },
    "Pisces": {
        "quality": "imaginative compassion",
        "summary": "Pisces energy is imaginative, compassionate, and responsive to subtle moods and meaning.",
        "strengths": ["Compassion", "Imagination", "Adaptability"],
        "growth": ["Set clear boundaries", "Check assumptions", "Give practical plans enough structure"],
        "daily": "imaginative compassion",
    },
}

if set(_SIGN_PROFILES) != set(_BIRTHDAY_REFERENCE_PROFILES):
    raise RuntimeError("birthday_sign_profiles.json must define the same 12 signs as the reading service")

_AREA_TRANSIT_BODIES = {
    "love": {"Venus", "Moon", "Mars"},
    "career": {"Sun", "Mars", "Jupiter", "Saturn", "Uranus"},
    "money": {"Venus", "Jupiter", "Saturn", "Pluto"},
    "wellbeing": {"Sun", "Moon", "Mars", "Saturn", "Neptune"},
    "personal_growth": {"Mercury", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"},
}
_AREA_NAMES = {
    "love": "love and connection",
    "career": "work and long-term direction",
    "money": "resources and practical choices",
    "wellbeing": "energy, rest, and sustainable routines",
    "personal_growth": "learning and personal perspective",
}
_PLANET_THEMES = {
    "Sun": "purpose and self-expression",
    "Moon": "moods and daily needs",
    "Mercury": "thinking and communication",
    "Venus": "relationships, values, and resources",
    "Mars": "initiative and effort",
    "Jupiter": "growth and wider perspective",
    "Saturn": "commitments and structure",
    "Uranus": "change and independence",
    "Neptune": "imagination and ideals",
    "Pluto": "deep change and shared power",
}
_ASPECT_TONES = {
    "conjunction": "brings both themes into focus",
    "sextile": "can open a useful opportunity for cooperation",
    "square": "can expose friction that benefits from a practical adjustment",
    "trine": "can make cooperation between the themes feel more natural",
    "opposition": "can call for balance between the two themes",
}


class EphemerisUnavailable(RuntimeError):
    """Raised when the configured ephemeris cannot calculate a requested date."""


class UnsupportedForecastYear(EphemerisUnavailable):
    """Raised when annual planetary data is unavailable for a year."""


class BirthdayEphemeris:
    """Small per-request position cache over the configured Swiss Ephemeris."""

    def __init__(self) -> None:
        configured_path = os.getenv("EPHEMERIS_DIR")
        default_path = Path(__file__).resolve().parents[2] / "data" / "ephemeris"
        ephem_path = configured_path or str(default_path)
        try:
            ephem.init_paths(ephem_path)
        except Exception as exc:  # pragma: no cover - environment-specific setup
            raise EphemerisUnavailable("Unable to initialize the planetary ephemeris.") from exc

        backend = (os.getenv("EPHEMERIS_BACKEND") or "swieph").strip().casefold()
        self.strict_swiss = backend != "moseph"
        self.flags = (swe.FLG_MOSEPH if backend == "moseph" else swe.FLG_SWIEPH) | swe.FLG_SPEED
        self._cache: Dict[float, Dict[str, Dict[str, float]]] = {}

    def positions(self, jd_utc: float) -> Dict[str, Dict[str, float]]:
        cache_key = round(float(jd_utc), 10)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        positions: Dict[str, Dict[str, float]] = {}
        for name, body_code in _BODY_CODES.items():
            try:
                values, returned_flags = swe.calc_ut(float(jd_utc), body_code, self.flags)
            except Exception as exc:
                raise EphemerisUnavailable(
                    f"The configured ephemeris cannot calculate {name} at this date."
                ) from exc
            if self.strict_swiss and not (returned_flags & swe.FLG_SWIEPH):
                raise EphemerisUnavailable(
                    f"Swiss Ephemeris data is unavailable for {name} at this date."
                )
            longitude = float(values[0]) % 360.0
            speed = float(values[3])
            positions[name] = {
                "longitude": longitude,
                "speed": speed,
                "retrograde": speed < 0.0,
            }

        self._cache[cache_key] = positions
        return positions


def _jd_for_datetime(moment: datetime) -> float:
    utc_moment = moment.astimezone(timezone.utc)
    decimal_hour = (
        utc_moment.hour
        + utc_moment.minute / 60.0
        + utc_moment.second / 3600.0
        + utc_moment.microsecond / 3_600_000_000.0
    )
    return swe.julday(
        utc_moment.year,
        utc_moment.month,
        utc_moment.day,
        decimal_hour,
        swe.GREG_CAL,
    )


def _datetime_for_jd(jd_utc: float) -> datetime:
    year, month, day, decimal_hour = swe.revjul(float(jd_utc), swe.GREG_CAL)
    seconds = round(float(decimal_hour) * 3600.0)
    return datetime(year, month, day, tzinfo=timezone.utc) + timedelta(seconds=seconds)


def _longitude_sign(longitude: float) -> str:
    signs = tuple(_SIGN_PROFILES)
    return signs[int((float(longitude) % 360.0) // 30.0)]


def _degree_in_sign(longitude: float) -> float:
    return round(float(longitude) % 30.0, 4)


def _birthday_key(month_day: str) -> int:
    month, day = (int(part) for part in month_day.split("-"))
    return month * 100 + day


def _sun_sign(month_day: str) -> str:
    key = _birthday_key(month_day)
    for sign in _SIGN_PROFILES:
        start_month, start_day = _SIGN_STARTS[sign]
        start = start_month * 100 + start_day
        end_month, end_day = _SIGN_ENDS[sign]
        end = end_month * 100 + end_day
        if start <= end and start <= key <= end:
            return sign
        if start > end and (key >= start or key <= end):
            return sign
    raise ValueError(f"No conventional Sun-sign range is configured for {month_day}.")


def _is_cusp_date(month_day: str) -> bool:
    birthday = date(2000, *map(int, month_day.split("-")))
    birthday_ordinal = birthday.timetuple().tm_yday
    year_days = 366
    for month, day in _SIGN_STARTS.values():
        boundary = date(2000, month, day).timetuple().tm_yday
        distance = abs(birthday_ordinal - boundary)
        if min(distance, year_days - distance) <= 1:
            return True
    return False


def _birthday_profile(month_day: str) -> Tuple[BirthdayProfile, BirthdayPersonality, str]:
    sign = _sun_sign(month_day)
    data = _SIGN_PROFILES[sign]
    reference = _BIRTHDAY_REFERENCE_PROFILES[sign]
    profile = BirthdayProfile(
        birthday_month_day=month_day,
        sun_sign=BirthdaySign(
            name=sign,
            system="western_tropical",
            basis="month_day_range",
            is_cusp_date=_is_cusp_date(month_day),
        ),
        details=BirthdaySignDetails.model_validate(reference["details"]),
    )
    month, day = (int(part) for part in month_day.split("-"))
    date_label = f"{_MONTH_NAMES[month]} {day}"
    personality = BirthdayPersonality(
        summary=f"A {date_label} {sign} birthday carries {data['quality']}. {data['summary']}",
        ruling_planet=reference["details"]["ruling_planet"],
        strengths=list(data["strengths"]),
        growth_areas=list(data["growth"]),
    )
    return profile, personality, sign


def _general_insights(sign: str) -> ReadingSections:
    """Return stable, Sun-sign-based insight copy when LLM generation is disabled."""
    data = _SIGN_PROFILES[sign]
    quality = data["quality"]
    strength_one, strength_two = data["strengths"][:2]
    growth = data["growth"][0]
    return ReadingSections(
        love=(
            f"In close relationships, {sign}'s {quality} can support warmth, curiosity, and honest conversation. "
            f"{strength_one} and {strength_two} can help you encourage people you care about, especially when you "
            "share ideas or experiences. Balance your natural style with the growth theme "
            f"'{growth}', and notice when a need for independence could be read as distance. Ask direct questions, "
            "listen without rushing to solve, and allow for different emotional rhythms. Consistent follow-through "
            "builds trust while leaving room for personal freedom. Small gestures of appreciation can keep affection "
            "present during busy periods. Use these themes as reflection prompts rather than fixed predictions; "
            "individual choices and circumstances matter."
        ),
        career=(
            f"At work, {sign}'s {quality} can suit projects that reward curiosity, communication, and a wider view. "
            f"{strength_one} and {strength_two} can help you see possibilities and energize shared goals. Turn "
            "enthusiasm into progress by choosing one priority, agreeing on a practical next step, and finishing it "
            "before opening too many new paths. The growth theme "
            f"'{growth}' can help when deadlines, details, or team expectations need attention. Seek work that offers "
            "room to learn while giving plans enough structure. Regular check-ins can make collaboration clearer. "
            "Treat this as a general Sun-sign reflection, not a promise about a job, promotion, or specific outcome."
        ),
        money=(
            f"For money matters, {quality} may encourage curiosity about new options, while thoughtful habits can "
            "support steadier choices. Review routine costs, upcoming commitments, and the purpose behind a purchase "
            "before acting on excitement. Your strengths in "
            f"{strength_one.lower()} and {strength_two.lower()} can support confidence; the reminder to '{growth.lower()}' "
            "can help you pause, compare details, and keep plans realistic. Small, consistent decisions often matter "
            "more than dramatic changes. Discuss shared expenses openly and leave room for unexpected needs. This is "
            "a broad reflection prompt, not financial advice or a prediction of income, windfalls, or market results."
        ),
        wellbeing=(
            f"Your wellbeing can benefit from balancing {quality} with routines that support rest, movement, and mental "
            f"space. {strength_one} may make variety enjoyable, while the growth prompt '{growth.lower()}' can remind "
            "you to pace yourself and avoid taking on too much. Notice which habits help you feel steady, and make "
            "changes gradually rather than expecting a perfect routine. Time outdoors, learning, or meaningful "
            "conversation may feel renewing if they suit your needs. This is general wellness reflection, not medical "
            "guidance. Seek professional support for health concerns. Individual bodies and circumstances differ, so "
            "adapt ideas to what works safely for you."
        ),
        personal_growth=(
            f"Personal growth for {sign} can center on using {quality} with intention. {strength_one} and {strength_two} "
            "can encourage learning, generous perspective, and openness to new experiences. Progress becomes more "
            f"lasting when paired with the growth prompt '{growth.lower()}' and attention to ordinary details. Choose "
            "a goal that matters, break it into manageable steps, and revisit it regularly. Listening to people with "
            "different experiences can broaden your view without requiring you to abandon your values. Curiosity is "
            "most useful when it leads to thoughtful action. Treat these themes as prompts for self-reflection, not a "
            "fixed description of who you must become."
        ),
    )


def _ensure_year_supported(calculator: BirthdayEphemeris, year: int, zone: ZoneInfo) -> Tuple[datetime, datetime]:
    if year < SUPPORTED_YEAR_MIN or year > SUPPORTED_YEAR_MAX:
        raise UnsupportedForecastYear(
            f"Annual ephemeris is configured for {SUPPORTED_YEAR_MIN}-{SUPPORTED_YEAR_MAX}; "
            f"{year} is unsupported."
        )
    local_start = datetime(year, 1, 1, tzinfo=zone)
    local_end = datetime(year + 1, 1, 1, tzinfo=zone)
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)
    try:
        calculator.positions(_jd_for_datetime(start_utc))
        calculator.positions(_jd_for_datetime(end_utc - timedelta(seconds=1)))
    except EphemerisUnavailable as exc:
        raise UnsupportedForecastYear(
            f"Annual ephemeris data is unavailable for forecast year {year}."
        ) from exc
    return start_utc, end_utc


def _wrap_degrees(value: float) -> float:
    return (float(value) + 180.0) % 360.0 - 180.0


def _aspect_targets() -> List[Tuple[str, float]]:
    targets: List[Tuple[str, float]] = []
    for name, angle in _ASPECTS:
        targets.append((name, angle))
        if angle not in (0.0, 180.0):
            targets.append((name, 360.0 - angle))
    return targets


def _root_in_interval(
    left_jd: float,
    right_jd: float,
    residual_at: Callable[[float], float],
) -> Optional[float]:
    left_value = residual_at(left_jd)
    right_value = residual_at(right_jd)
    epsilon = 1e-9
    if abs(left_value) <= epsilon:
        return left_jd
    if abs(right_value) <= epsilon:
        return right_jd
    if left_value * right_value > 0.0 or abs(left_value - right_value) >= 180.0:
        return None

    left, right = left_jd, right_jd
    for _ in range(48):
        middle = (left + right) / 2.0
        middle_value = residual_at(middle)
        if abs(middle_value) <= epsilon or (right - left) * 86400.0 <= 0.25:
            return middle
        if left_value * middle_value <= 0.0:
            right = middle
        else:
            left = middle
            left_value = middle_value
    return (left + right) / 2.0


def _event_interpretation(kind: str, event: Dict[str, Any]) -> str:
    if kind == "aspect":
        body1, body2 = event["body1"], event["body2"]
        tone = _ASPECT_TONES[event["aspect"]]
        theme1 = _PLANET_THEMES[body1]
        theme2 = _PLANET_THEMES[body2]
        article = "An" if event["aspect"][0].casefold() in "aeiou" else "A"
        return (
            f"{article} {event['aspect']} between {body1} ({theme1}) and {body2} ({theme2}) {tone}. "
            "Use it as a broad reflection prompt; it is not a contact to a personal natal chart."
        )
    if kind == "ingress":
        return f"{event['body']} enters {event['sign']}, shifting attention toward themes associated with that sign."
    if kind == "station":
        return f"{event['body']} stations {event['motion']}; review this planet's themes before changing pace."
    if kind == "lunar_phase":
        return f"The {event['phase'].lower()} brings a useful point in the lunar cycle for reflection and adjustment."
    return f"A {event['title'].lower()} marks a notable lunation in {event.get('sign') or 'the zodiac'}."


def _make_event(
    kind: str,
    moment_utc: datetime,
    zone: ZoneInfo,
    **fields: Any,
) -> Dict[str, Any]:
    moment_utc = moment_utc.astimezone(timezone.utc)
    event: Dict[str, Any] = {
        "kind": kind,
        "date": moment_utc.astimezone(zone).date().isoformat(),
        "exact_time_utc": moment_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "orb": 0.0 if kind == "aspect" else None,
        **fields,
    }
    event["interpretation"] = _event_interpretation(kind, event)
    return event


def _scan_events(
    calculator: BirthdayEphemeris,
    start_utc: datetime,
    end_utc: datetime,
    zone: ZoneInfo,
    *,
    step_hours: int,
    aspect_bodies: Sequence[str],
    include_ingresses: bool,
    include_stations: bool,
    include_lunar_phases: bool,
) -> List[Dict[str, Any]]:
    start_jd, end_jd = _jd_for_datetime(start_utc), _jd_for_datetime(end_utc)
    aspect_specs: List[Tuple[str, str, str, float]] = []
    for body1, body2 in combinations(aspect_bodies, 2):
        for aspect, target in _aspect_targets():
            aspect_specs.append((body1, body2, aspect, target))

    phase_specs = (("New Moon", 0.0), ("First Quarter", 90.0), ("Full Moon", 180.0), ("Last Quarter", 270.0))
    event_map: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    def add_event(key: Tuple[Any, ...], event: Dict[str, Any]) -> None:
        when = datetime.fromisoformat(event["exact_time_utc"].replace("Z", "+00:00"))
        if start_utc <= when < end_utc:
            event_map[key] = event

    def crossed(previous: float, current: float) -> bool:
        epsilon = 1e-9
        changes_sign = previous * current < 0.0
        lands_on_zero = abs(current) <= epsilon and abs(previous) > epsilon
        return (changes_sign or lands_on_zero) and abs(previous - current) < 180.0

    current_jd = start_jd
    previous_positions = calculator.positions(current_jd)
    previous_aspects = {
        spec: _wrap_degrees(
            previous_positions[spec[0]]["longitude"]
            - previous_positions[spec[1]]["longitude"]
            - spec[3]
        )
        for spec in aspect_specs
    }
    previous_phases = {
        target: _wrap_degrees(
            previous_positions["Moon"]["longitude"]
            - previous_positions["Sun"]["longitude"]
            - target
        )
        for _, target in phase_specs
    }

    while current_jd < end_jd:
        next_jd = min(current_jd + step_hours / 24.0, end_jd)
        current_positions = calculator.positions(next_jd)

        for spec in aspect_specs:
            body1, body2, aspect, target = spec
            residual = _wrap_degrees(
                current_positions[body1]["longitude"]
                - current_positions[body2]["longitude"]
                - target
            )
            previous_residual = previous_aspects[spec]
            if crossed(previous_residual, residual):
                def aspect_residual(jd: float, a: str = body1, b: str = body2, t: float = target) -> float:
                    positions = calculator.positions(jd)
                    return _wrap_degrees(positions[a]["longitude"] - positions[b]["longitude"] - t)

                root_jd = _root_in_interval(current_jd, next_jd, aspect_residual)
                if root_jd is not None:
                    when = _datetime_for_jd(root_jd)
                    event = _make_event(
                        "aspect", when, zone, title=f"{body1} {aspect} {body2}",
                        body1=body1, body2=body2, aspect=aspect, motion="exact",
                    )
                    add_event(("aspect", body1, body2, aspect, event["exact_time_utc"]), event)
            previous_aspects[spec] = residual

        if include_lunar_phases:
            for phase_name, target in phase_specs:
                residual = _wrap_degrees(
                    current_positions["Moon"]["longitude"]
                    - current_positions["Sun"]["longitude"]
                    - target
                )
                previous_residual = previous_phases[target]
                if crossed(previous_residual, residual):
                    def phase_residual(jd: float, t: float = target) -> float:
                        positions = calculator.positions(jd)
                        return _wrap_degrees(
                            positions["Moon"]["longitude"]
                            - positions["Sun"]["longitude"]
                            - t
                        )

                    root_jd = _root_in_interval(current_jd, next_jd, phase_residual)
                    if root_jd is not None:
                        when = _datetime_for_jd(root_jd)
                        moon_sign = _longitude_sign(calculator.positions(root_jd)["Moon"]["longitude"])
                        event = _make_event(
                            "lunar_phase", when, zone,
                            title=f"{phase_name} in {moon_sign}",
                            phase=phase_name, sign=moon_sign,
                        )
                        add_event(("lunar_phase", phase_name, event["exact_time_utc"]), event)
                previous_phases[target] = residual

        if include_ingresses:
            for body in _ANNUAL_BODIES:
                previous_sign = int(previous_positions[body]["longitude"] // 30.0) % 12
                current_sign = int(current_positions[body]["longitude"] // 30.0) % 12
                if previous_sign == current_sign:
                    continue
                if current_sign == (previous_sign + 1) % 12:
                    boundary = current_sign * 30.0
                elif previous_sign == (current_sign + 1) % 12:
                    boundary = previous_sign * 30.0
                else:
                    continue

                def ingress_residual(jd: float, b: str = body, target: float = boundary) -> float:
                    return _wrap_degrees(calculator.positions(jd)[b]["longitude"] - target)

                root_jd = _root_in_interval(current_jd, next_jd, ingress_residual)
                if root_jd is not None:
                    when = _datetime_for_jd(root_jd)
                    target_sign = _longitude_sign(boundary)
                    event = _make_event(
                        "ingress", when, zone,
                        title=f"{body} enters {target_sign}", body=body, sign=target_sign,
                    )
                    add_event(("ingress", body, target_sign, event["exact_time_utc"]), event)

        if include_stations:
            for body in ("Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"):
                previous_speed = previous_positions[body]["speed"]
                current_speed = current_positions[body]["speed"]
                station_crossing = (
                    previous_speed * current_speed < 0.0
                    or (
                        abs(current_speed) <= 1e-12
                        and abs(previous_speed) > 1e-12
                    )
                )
                if not station_crossing:
                    continue

                def speed_at(jd: float, b: str = body) -> float:
                    return calculator.positions(jd)[b]["speed"]

                root_jd = _root_in_interval(current_jd, next_jd, speed_at)
                if root_jd is not None:
                    motion = "retrograde" if current_speed < 0.0 else "direct"
                    when = _datetime_for_jd(root_jd)
                    event = _make_event(
                        "station", when, zone,
                        title=f"{body} stations {motion}", body=body, motion=motion,
                    )
                    add_event(("station", body, motion, event["exact_time_utc"]), event)

        current_jd = next_jd
        previous_positions = current_positions

    return sorted(
        event_map.values(),
        key=lambda event: (event["date"], event["exact_time_utc"], event["kind"], event["title"]),
    )


def _eclipse_events(
    calculator: BirthdayEphemeris,
    start_utc: datetime,
    end_utc: datetime,
    zone: ZoneInfo,
) -> List[Dict[str, Any]]:
    start_jd = _jd_for_datetime(start_utc)
    end_jd = _jd_for_datetime(end_utc)
    flags = swe.FLG_MOSEPH if not calculator.strict_swiss else swe.FLG_SWIEPH
    events: List[Dict[str, Any]] = []
    searches = (
        (swe.sol_eclipse_when_glob, swe.ECL_ALLTYPES_SOLAR, "solar"),
        (swe.lun_eclipse_when, swe.ECL_ALLTYPES_LUNAR, "lunar"),
    )
    for search, eclipse_filter, eclipse_kind in searches:
        cursor = start_jd - 1.0
        for _ in range(20):
            try:
                eclipse_flags, times = search(cursor, flags, eclipse_filter)
                eclipse_jd = float(times[0])
            except Exception as exc:
                raise EphemerisUnavailable("Unable to calculate eclipse events for this year.") from exc
            if not math.isfinite(eclipse_jd) or eclipse_jd >= end_jd:
                break
            if eclipse_jd >= start_jd:
                if eclipse_kind == "solar":
                    if eclipse_flags & swe.ECL_TOTAL:
                        subtype = "total solar eclipse"
                    elif eclipse_flags & swe.ECL_ANNULAR:
                        subtype = "annular solar eclipse"
                    elif eclipse_flags & swe.ECL_PARTIAL:
                        subtype = "partial solar eclipse"
                    else:
                        subtype = "solar eclipse"
                else:
                    if eclipse_flags & swe.ECL_TOTAL:
                        subtype = "total lunar eclipse"
                    elif eclipse_flags & swe.ECL_PARTIAL:
                        subtype = "partial lunar eclipse"
                    elif eclipse_flags & swe.ECL_PENUMBRAL:
                        subtype = "penumbral lunar eclipse"
                    else:
                        subtype = "lunar eclipse"
                position = calculator.positions(eclipse_jd)
                sign = _longitude_sign(position["Sun" if eclipse_kind == "solar" else "Moon"]["longitude"])
                when = _datetime_for_jd(eclipse_jd)
                event = _make_event(
                    "eclipse", when, zone,
                    title=f"{subtype.title()} in {sign}", sign=sign,
                    motion=None,
                )
                events.append(event)
            cursor = eclipse_jd + 1.0
            if cursor >= end_jd:
                break
    return events


def _annual_events(year: int, timezone_name: str) -> List[Dict[str, Any]]:
    zone = ZoneInfo(timezone_name)
    calculator = BirthdayEphemeris()
    start_utc, end_utc = _ensure_year_supported(calculator, year, zone)
    events = _scan_events(
        calculator,
        start_utc,
        end_utc,
        zone,
        step_hours=6,
        aspect_bodies=_ANNUAL_BODIES,
        include_ingresses=True,
        include_stations=True,
        include_lunar_phases=True,
    )
    events.extend(_eclipse_events(calculator, start_utc, end_utc, zone))
    return sorted(events, key=lambda event: (event["date"], event["exact_time_utc"], event["kind"]))


@lru_cache(maxsize=24)
def _cached_annual_events(year: int, timezone_name: str) -> Tuple[Dict[str, Any], ...]:
    return tuple(_annual_events(year, timezone_name))


def _aspect_orb(positions: Dict[str, Dict[str, float]], body1: str, body2: str) -> Tuple[str, float, float]:
    separation = abs(_wrap_degrees(positions[body1]["longitude"] - positions[body2]["longitude"]))
    candidates = [(aspect, abs(separation - angle), angle) for aspect, angle in _ASPECTS]
    aspect, orb, angle = min(candidates, key=lambda item: item[1])
    return aspect, orb, angle


def _daily_aspects(
    calculator: BirthdayEphemeris,
    reference_jd: float,
    active_events: Iterable[Dict[str, Any]],
) -> List[DailyAspect]:
    positions = calculator.positions(reference_jd)
    before = calculator.positions(reference_jd - 1.0 / 24.0)
    after = calculator.positions(reference_jd + 1.0 / 24.0)
    exact_lookup = {
        (event.get("body1"), event.get("body2"), event.get("aspect")): event.get("exact_time_utc")
        for event in active_events
        if event.get("kind") == "aspect"
    }
    result: List[DailyAspect] = []
    for body1, body2 in combinations(_DAILY_BODIES, 2):
        aspect, orb, _target = _aspect_orb(positions, body1, body2)
        if orb > 3.0:
            continue
        if orb <= 0.001:
            motion = "exact"
        else:
            before_orb = _aspect_orb(before, body1, body2)[1]
            after_orb = _aspect_orb(after, body1, body2)[1]
            if abs(before_orb - after_orb) <= 1e-6:
                motion = "stationary"
            else:
                motion = "applying" if before_orb > after_orb else "separating"
        result.append(
            DailyAspect(
                body1=body1,
                body2=body2,
                aspect=aspect,
                orb=round(orb, 3),
                motion=motion,
                exact_time_utc=exact_lookup.get((body1, body2, aspect)),
            )
        )
    return sorted(result, key=lambda aspect: (aspect.orb, aspect.body1, aspect.body2))


def _phase_name(elongation: float) -> str:
    names = (
        "New Moon", "Waxing Crescent", "First Quarter", "Waxing Gibbous",
        "Full Moon", "Waning Gibbous", "Last Quarter", "Waning Crescent",
    )
    return names[int(((float(elongation) + 22.5) % 360.0) // 45.0)]


def _daily_reading(
    request: BirthdayForecastRequest,
    sign: str,
    calculator: Optional[BirthdayEphemeris],
) -> DailyReading:
    zone = ZoneInfo(request.timezone)
    daily_events: List[Dict[str, Any]] = []
    positions: Optional[Dict[str, Dict[str, float]]] = None
    reference_utc: Optional[datetime] = None
    reference_jd: Optional[float] = None
    if request.include_ephemeris:
        if calculator is None:
            raise EphemerisUnavailable("The configured planetary ephemeris is unavailable.")
        local_start = datetime.combine(request.reading_date, time.min, tzinfo=zone)
        local_end = datetime.combine(request.reading_date + timedelta(days=1), time.min, tzinfo=zone)
        start_utc = local_start.astimezone(timezone.utc)
        end_utc = local_end.astimezone(timezone.utc)
        local_reference = datetime.combine(request.reading_date, time(hour=12), tzinfo=zone)
        reference_utc = local_reference.astimezone(timezone.utc)
        reference_jd = _jd_for_datetime(reference_utc)
        positions = calculator.positions(reference_jd)
        daily_events = _scan_events(
            calculator,
            start_utc,
            end_utc,
            zone,
            step_hours=3,
            aspect_bodies=_DAILY_BODIES,
            include_ingresses=True,
            include_stations=True,
            include_lunar_phases=True,
        )
        daily_events.extend(_eclipse_events(calculator, start_utc, end_utc, zone))
        daily_events.sort(key=lambda event: (event["exact_time_utc"], event["kind"], event["title"]))

    event_titles = [event["title"] for event in daily_events[:2]]
    date_label = f"{_MONTH_NAMES[request.reading_date.month]} {request.reading_date.day}"
    data = _SIGN_PROFILES[sign]
    if event_titles:
        event_context = "The day's broad sky includes " + " and ".join(event_titles) + "."
    else:
        event_context = "Use the day's broad sky as a reflective prompt rather than a personal prediction."
    summary = (
        f"For {sign}, {date_label} favors {data['daily']}. {event_context} "
        "This is a general Sun-sign reading, not a natal-chart forecast."
    )
    sections = ReadingSections(
        love=(f"Bring {data['quality']} to close conversations, and ask what the other person needs. "
              f"{event_context}"),
        career=(f"Use {data['daily']} to choose one clear priority and complete a practical next step. "
                f"{event_context}"),
        money=(f"Review costs and commitments before acting on an appealing idea. "
               f"{event_context}"),
        wellbeing=(f"A steady routine can help balance {data['quality']}; make space for rest as well as activity. "
                   f"{event_context}"),
        personal_growth=(f"Let curiosity about new perspectives lead to one useful, manageable action. "
                         f"{event_context}"),
    )

    ephemeris_data: Optional[DailyEphemeris] = None
    if request.include_ephemeris and positions is not None and reference_utc is not None and reference_jd is not None:
        moon_longitude = positions["Moon"]["longitude"]
        sun_longitude = positions["Sun"]["longitude"]
        elongation = (moon_longitude - sun_longitude) % 360.0
        phase = _phase_name(elongation)
        illumination = 50.0 * (1.0 - math.cos(math.radians(elongation)))
        planet_positions = [
            PlanetaryPosition(
                body=body,
                longitude=round(positions[body]["longitude"], 6),
                sign=_longitude_sign(positions[body]["longitude"]),
                degree_in_sign=_degree_in_sign(positions[body]["longitude"]),
                retrograde=positions[body]["retrograde"],
            )
            for body in _DAILY_BODIES
        ]
        ephemeris_data = DailyEphemeris(
            reference_time_utc=reference_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
            planetary_positions=planet_positions,
            moon=MoonSummary(
                phase=phase,
                illumination_percent=round(illumination, 1),
                sign=_longitude_sign(moon_longitude),
            ),
            aspects=_daily_aspects(calculator, reference_jd, daily_events),
            events=[BirthdayEvent.model_validate(event) for event in daily_events],
        )

    return DailyReading(
        reading_date=request.reading_date,
        timezone=request.timezone,
        summary=summary,
        sections=sections,
        ephemeris=ephemeris_data,
    )


def _events_for_area(events: Sequence[Dict[str, Any]], area: str) -> List[Dict[str, Any]]:
    relevant_bodies = _AREA_TRANSIT_BODIES[area]
    selected = []
    for event in events:
        event_bodies = {event.get("body"), event.get("body1"), event.get("body2")}
        event_bodies.discard(None)
        if event_bodies & relevant_bodies:
            selected.append(event)
        elif event.get("kind") in {"eclipse", "lunar_phase"} and area in {"wellbeing", "personal_growth"}:
            selected.append(event)
    return selected


def _dated_event(event: Dict[str, Any]) -> str:
    return f"{event['date']}: {event['title']}"


def _annual_section(
    sign: str,
    year: int,
    area: str,
    events: Sequence[Dict[str, Any]],
    period_label: Optional[str] = None,
) -> str:
    period_label = period_label or str(year)
    data = _SIGN_PROFILES[sign]
    relevant = _events_for_area(events, area)
    if relevant:
        evidence = "; ".join(_dated_event(event) for event in relevant[:2])
        return (
            f"For {sign}, {period_label} invites {data['quality']} in {_AREA_NAMES[area]}. "
            f"The broad sky this period includes {evidence}. Use these dates to review priorities and make deliberate choices."
        )
    return (
        f"For {sign}, {period_label} is a useful period to bring {data['quality']} to {_AREA_NAMES[area]}. "
        "Set practical intentions and revisit them as circumstances develop."
    )


def _event_rank(event: Dict[str, Any]) -> Tuple[int, str, str]:
    rank = {"eclipse": 5, "station": 4, "ingress": 3, "aspect": 2, "lunar_phase": 1}.get(event["kind"], 0)
    if event["kind"] == "aspect" and {event.get("body1"), event.get("body2")} & {"Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"}:
        rank += 1
    return (-rank, event["date"], event["exact_time_utc"])


def _annual_event_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    """Keep annual event dates in the requested local year; daily events carry UTC times."""
    payload = dict(event)
    payload.pop("exact_time_utc", None)
    return payload


def _month_period(year: int, month: int) -> Tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _quarter_period(year: int, quarter: int) -> Tuple[date, date]:
    first_month = (quarter - 1) * 3 + 1
    last_month = first_month + 2
    return (
        date(year, first_month, 1),
        date(year, last_month, calendar.monthrange(year, last_month)[1]),
    )


def _annual_outlook(
    sign: str,
    year: int,
    reading_year: int,
    raw_events: Sequence[Dict[str, Any]],
) -> AnnualOutlook:
    events = [BirthdayEvent.model_validate(_annual_event_payload(event)) for event in raw_events]
    event_dicts = list(raw_events)
    areas = {area: _annual_section(sign, year, area, event_dicts) for area in _AREA_NAMES}
    sections = OutlookSections(**areas)

    highlights = sorted(event_dicts, key=_event_rank)[:3]
    if highlights:
        highlight_text = (
            f"The {year} sky features "
            + "; ".join(_dated_event(event) for event in highlights)
            + f". For {sign}, use these broad cycles as prompts for reflection and planning."
        )
    else:
        highlight_text = f"The {year} outlook for {sign} centers on steady choices, learning, and practical follow-through."
    sign_quality = _SIGN_PROFILES[sign]["quality"]
    mantra = f"I pair {sign_quality} with choices that support steady growth in {year}."
    overview = (
        f"This is a general Western tropical Sun-sign outlook for {sign}. It uses global planetary events from "
        f"January 1 through December 31, {year}; without birth year, time, and place, it does not describe personal natal contacts."
    )

    quarters: List[QuarterOutlook] = []
    for quarter in range(1, 5):
        start_date, end_date = _quarter_period(year, quarter)
        quarter_events = [
            event for event in event_dicts
            if start_date.isoformat() <= event["date"] <= end_date.isoformat()
        ]
        quarter_titles = "; ".join(_dated_event(event) for event in quarter_events[:2])
        quarter_summary = (
            f"{year} {('Q' + str(quarter))} offers a time to apply {sign_quality}. "
            + (f"Notable sky events include {quarter_titles}." if quarter_titles else "Keep plans flexible and review priorities as circumstances develop.")
        )
        quarter_sections = OutlookSections(
            **{
                area: _annual_section(
                    sign, year, area,
                    [event for event in quarter_events if event.get("body") or event.get("body1") or event.get("body2")],
                    period_label=f"{year} Q{quarter}",
                )
                for area in _AREA_NAMES
            }
        )
        quarters.append(
            QuarterOutlook(
                quarter=f"Q{quarter}",
                start_date=start_date,
                end_date=end_date,
                summary=quarter_summary,
                sections=quarter_sections,
                events=[
                    BirthdayEvent.model_validate(_annual_event_payload(event))
                    for event in quarter_events[:8]
                ],
            )
        )

    months: List[MonthOutlook] = []
    for month in range(1, 13):
        start_date, end_date = _month_period(year, month)
        month_events = [
            event for event in event_dicts
            if start_date.isoformat() <= event["date"] <= end_date.isoformat()
        ]
        month_summary = (
            f"The general sky in {_MONTH_NAMES[month]} {year} includes "
            + "; ".join(_dated_event(event) for event in month_events[:2])
            + "."
            if month_events
            else f"In {_MONTH_NAMES[month]} {year}, give {sign_quality} a practical focus and allow time to adjust plans."
        )
        theme = month_events[0]["title"] if month_events else f"Steady progress for {sign}"
        months.append(
            MonthOutlook(
                month=month,
                start_date=start_date,
                end_date=end_date,
                theme=theme,
                summary=month_summary,
                events=[
                    BirthdayEvent.model_validate(_annual_event_payload(event))
                    for event in month_events[:8]
                ],
            )
        )

    key_period_candidates = sorted(event_dicts, key=_event_rank)[:12]
    key_periods = [
        KeyPeriod(
            start_date=date.fromisoformat(event["date"]),
            end_date=date.fromisoformat(event["date"]),
            title=event["title"],
            interpretation=event["interpretation"],
            events=[BirthdayEvent.model_validate(_annual_event_payload(event))],
        )
        for event in sorted(key_period_candidates, key=lambda item: (item["date"], item["exact_time_utc"]))
    ]
    major_transits = [event for event in events if event.kind == "aspect"]

    return AnnualOutlook(
        year=year,
        is_preview=year > reading_year,
        overview=overview,
        summary=AnnualSummary(yearly_highlights=highlight_text, birthday_mantra=mantra),
        sections=sections,
        quarters=quarters,
        months=months,
        key_periods=key_periods,
        major_transits=major_transits,
        events=events,
    )


def generate_birthday_forecast(request: BirthdayForecastRequest) -> BirthdayForecastResponse:
    """Build a stable, schema-versioned response for one birthday reading request."""
    profile, personality, sign = _birthday_profile(request.birthday_month_day)
    calculator = (
        BirthdayEphemeris()
        if request.include_daily_reading and request.include_ephemeris
        else None
    )

    daily: Optional[DailyReading] = None
    annual: Optional[AnnualOutlook] = None
    if request.include_daily_reading:
        try:
            daily = _daily_reading(request, sign, calculator)
        except EphemerisUnavailable as exc:
            raise EphemerisUnavailable(
                f"Daily ephemeris data is unavailable for {request.reading_date.isoformat()}."
            ) from exc

    if request.include_annual_outlook:
        try:
            raw_events = copy.deepcopy(_cached_annual_events(request.forecast_year, request.timezone))
            annual = _annual_outlook(
                sign,
                request.forecast_year,
                request.reading_date.year,
                raw_events,
            )
        except UnsupportedForecastYear:
            raise
        except EphemerisUnavailable as exc:
            raise UnsupportedForecastYear(
                f"Annual ephemeris data is unavailable for forecast year {request.forecast_year}."
            ) from exc

    calculated_at = datetime.now(timezone.utc).replace(microsecond=0)
    valid_until = calculated_at + timedelta(seconds=CACHE_TTL_SECONDS)
    return BirthdayForecastResponse(
        schema_version=SCHEMA_VERSION,
        profile=profile,
        personality=personality,
        general_insights=_general_insights(sign),
        daily_reading=daily,
        annual_outlook=annual,
        meta=BirthdayForecastMeta(
            calculated_at=calculated_at,
            valid_until=valid_until,
            cache_ttl_seconds=CACHE_TTL_SECONDS,
        ),
    )
