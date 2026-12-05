"""Western yearly forecast builder with advanced detection and scoring.

This module implements the extended yearly pipeline that powers the
``/v1/forecasts/yearly`` endpoint when western/tropical charts are
requested.  The design intentionally mirrors the product spec from the
business requirements so each step is easy to reason about and debug.

The implementation focuses on orchestrating existing ephemeris helpers
while layering new behaviour:

* Orb tables that honour per-body and per-angle overrides.
* Month-level caching for the detection grid so repeated requests are
  inexpensive.
* Enhanced scoring that respects applying/separating status, angle
  weighting, and campaign grouping for retrograde runs.
* A structured output including timeline, thematic clusters, fortunate
  windows, cautions, and raw debug payloads when requested.

Most calculations ultimately rely on :mod:`api.services.transits_engine`
for transit detection.  The western pipeline reshapes and scores those
results, enriches them with calculated progressions and solar returns, and
produces canonical event identifiers for downstream caching.
"""

from __future__ import annotations

import calendar
from copy import deepcopy
import dataclasses
import hashlib
import json
import logging
import math
import os
import random
import threading
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from time import perf_counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from zoneinfo import ZoneInfo

try:  # Swiss ephemeris is optional in some test environments
    from . import houses as houses_svc
except ModuleNotFoundError:  # pragma: no cover - dependency missing fallback
    houses_svc = None  # type: ignore

try:
    from . import progressions as progressions_svc
except ModuleNotFoundError:  # pragma: no cover - dependency missing fallback
    progressions_svc = None  # type: ignore
from . import advanced_transits
from .transits_engine import (
    PLANET_EXPRESSIONS,
    _calculate_exact_hit_time,
    _interpretive_note,
    _severity_score,
    _transit_positions,
    compute_transits,
)
from . import aspects as aspects_svc
from .constants import SIGN_NAMES, sign_index_from_lon, sign_name_from_lon
from .houses import SUPPORTED_HOUSE_SYSTEMS, house_of
from .transit_math import is_applying
from ..yearly_defaults import WESTERN_YEARLY_PROGRESSIONS, WESTERN_YEARLY_TRANSIT_BODIES

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


WESTERN_SYSTEM = "western"
TROPICAL_ZODIAC = "tropical"
# Keep the advanced yearly gate aligned with the house calculator itself.
# The simple fallback in forecast_builders is for non-Western requests; every
# house system implemented by houses.py should retain the advanced Western
# yearly calculations and metadata contract.
SUPPORTED_HOUSES = SUPPORTED_HOUSE_SYSTEMS
_TIMING_LOGGER = logging.getLogger("whathoroscope.timing.western_yearly")


def _start_yearly_timing(
    report_id: str | None,
    stage: str,
    *,
    llm_enabled: bool,
    details: str = "",
) -> None:
    if report_id is None:
        return
    _TIMING_LOGGER.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s event=start llm_enabled=%s%s",
        report_id,
        stage,
        str(llm_enabled).lower(),
        f" {details}" if details else "",
    )


def _log_yearly_timing(
    report_id: str | None,
    stage: str,
    started_at: float,
    *,
    llm_enabled: bool,
    details: str = "",
) -> None:
    if report_id is None:
        return
    _TIMING_LOGGER.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s duration_ms=%.1f llm_enabled=%s%s",
        report_id,
        stage,
        (perf_counter() - started_at) * 1000.0,
        str(llm_enabled).lower(),
        f" {details}" if details else "",
    )


def _normalize_house_system(value: Any) -> str:
    """Normalize supported Western house-system spellings to engine keys."""
    normalized = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "wholesign": "whole_sign",
        "whole_signs": "whole_sign",
        "whole_sign_house": "whole_sign",
        "whole_sign_houses": "whole_sign",
    }
    return aliases.get(normalized, normalized)


def _chart_house_system(chart_input: Dict[str, Any]) -> str:
    """Resolve direct/nested house-system settings and the Western default."""
    selected = chart_input.get("house_system") or (
        (chart_input.get("options") or {}).get("house_system")
    )
    normalized = _normalize_house_system(selected)
    if not normalized and str(chart_input.get("system") or "").casefold() == WESTERN_SYSTEM:
        return "whole_sign"
    return normalized


def is_western_enabled(chart_input: Dict[str, Any]) -> bool:
    """Return ``True`` when the western pipeline should be enabled.

    The API currently stores ``house_system`` in two possible locations
    (top-level ``chart_input`` or the nested ``options`` payload).  The
    gating helper therefore checks both to provide the most forgiving
    behaviour.
    """

    if chart_input.get("system") != WESTERN_SYSTEM:
        return False
    zodiac = str(chart_input.get("zodiac") or TROPICAL_ZODIAC).strip().casefold()
    if zodiac != TROPICAL_ZODIAC:
        return False
    house_system = _chart_house_system(chart_input)
    return house_system in SUPPORTED_HOUSES


# ---------------------------------------------------------------------------
# Configuration structures
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class DetectionConfig:
    scan_step_hours: int = 6
    refine_exact: bool = True
    min_strength: float = 0.6
    window_merge_minutes: int = 20
    group_retrograde_campaigns: bool = False


@dataclass(slots=True)
class ScoringConfig:
    aspect_weight: Dict[str, float] = dataclasses.field(default_factory=lambda: {
        "conjunction": 1.0,
        "opposition": 0.9,
        "square": 0.85,
        "trine": 0.7,
        "sextile": 0.5,
        "quincunx": 0.4,
        # Declination parallels/contra-parallels use the established
        # conjunction/opposition weights unless explicitly overridden.
        "parallel": 1.0,
        "contra_parallel": 0.9,
    })
    planet_weight: Dict[str, float] = dataclasses.field(default_factory=lambda: {
        "luminary": 1.0,
        "inner": 0.7,
        "outer": 1.2,
        "chiron": 0.6,
        "node": 0.8,
        "extras": 0.4,
    })
    angle_bonus: float = 0.3
    angle_weights: Dict[str, float] = dataclasses.field(
        default_factory=lambda: {"ASC": 1.0, "MC": 0.95, "DSC": 0.95, "IC": 0.9}
    )
    house_change_bonus: float = 0.2
    progressed_bonus: float = 0.4
    eclipse_bonus: float = 0.6
    midpoint_bonus: float = 0.25
    declination_bonus: float = 0.2
    applying_bonus: float = 0.08
    separating_penalty: float = -0.04


_SCORING_WEIGHT_LIMITS = {
    "aspect_weight": {key: (0.0, 1.0) for key in ScoringConfig().aspect_weight},
    "planet_weight": {key: (0.0, 1.2) for key in ScoringConfig().planet_weight},
    "angle_weights": {key: (0.0, 1.0) for key in ScoringConfig().angle_weights},
}
_SCORING_BONUS_LIMITS = {
    "angle_bonus": (0.0, 1.0),
    "house_change_bonus": (0.0, 1.0),
    "progressed_bonus": (0.0, 1.0),
    "eclipse_bonus": (0.0, 1.0),
    "midpoint_bonus": (0.0, 1.0),
    "declination_bonus": (0.0, 1.0),
    "applying_bonus": (0.0, 1.0),
    "separating_penalty": (-1.0, 0.0),
}
_SCORING_OPTION_KEYS = set(_SCORING_WEIGHT_LIMITS) | set(_SCORING_BONUS_LIMITS)
_HOUSE_CHANGE_SCORE_FLOOR = 0.6


def _validate_scoring_options(value: Any) -> Dict[str, Any]:
    """Validate optional scoring overrides before they affect event ranking.

    Unknown keys used to be silently merged into dictionaries and then ignored
    by the scorer. Bounded values keep configuration mistakes from dominating
    the capped display score or the uncapped ranking score.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("scoring must be an object")

    unknown = set(value) - _SCORING_OPTION_KEYS
    if unknown:
        names = ", ".join(sorted(str(key) for key in unknown))
        raise ValueError(f"Unknown scoring option(s): {names}")

    validated: Dict[str, Any] = {}
    for map_name, allowed_ranges in _SCORING_WEIGHT_LIMITS.items():
        if map_name not in value:
            continue
        overrides = value.get(map_name)
        if not isinstance(overrides, dict):
            raise ValueError(f"scoring.{map_name} must be an object")
        unknown_weights = set(overrides) - set(allowed_ranges)
        if unknown_weights:
            names = ", ".join(sorted(str(key) for key in unknown_weights))
            raise ValueError(f"Unknown scoring.{map_name} key(s): {names}")
        clean_weights: Dict[str, float] = {}
        for key, raw_value in overrides.items():
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise ValueError(f"scoring.{map_name}.{key} must be a finite number")
            try:
                numeric = float(raw_value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(
                    f"scoring.{map_name}.{key} must be a finite number"
                ) from exc
            lower, upper = allowed_ranges[key]
            if not math.isfinite(numeric) or not lower <= numeric <= upper:
                raise ValueError(
                    f"scoring.{map_name}.{key} must be between {lower:g} and {upper:g}"
                )
            clean_weights[key] = numeric
        validated[map_name] = clean_weights

    for key, (lower, upper) in _SCORING_BONUS_LIMITS.items():
        if key not in value:
            continue
        raw_value = value[key]
        if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
            raise ValueError(f"scoring.{key} must be a finite number")
        try:
            numeric = float(raw_value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"scoring.{key} must be a finite number") from exc
        if not math.isfinite(numeric) or not lower <= numeric <= upper:
            raise ValueError(f"scoring.{key} must be between {lower:g} and {upper:g}")
        validated[key] = numeric

    return validated


@dataclass(slots=True)
class PerformanceConfig:
    early_drop_below_score: float = 0.35
    month_cache_ttl_days: int = 7
    max_grid_points: int = 2000


@dataclass(slots=True)
class OutputConfig:
    sections: Sequence[str] = ("themes", "timeline", "windows", "cautions", "summary")
    max_events_per_month: int = 12
    raw_events: bool = True
    include_calendar_ics: bool = False
    include_pdf: bool = False
    debug: bool = False
    pdf: Dict[str, Any] = dataclasses.field(default_factory=dict)
    s3: Dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclass(slots=True)
class TimeConfig:
    timezone: Optional[str] = None
    tz_resolution: str = "strict"  # "strict" | "heuristic" | "fallback"


@dataclass(slots=True)
class IDConfig:
    canonical_fields: Sequence[str] = (
        "type",
        "p1",
        "p2",
        "aspect",
        "house",
        "deg",
        "ts_minute",
        "system",
        "house_system",
        "loc_key",
    )


@dataclass(slots=True)
class OrbTable:
    default: float
    body: Dict[str, float] = field(default_factory=dict)
    pair: Dict[str, float] = field(default_factory=dict)
    angle: Dict[str, float] = field(default_factory=dict)
    outer: Optional[float] = None

    def resolve(self, transit_body: str, natal_body: Optional[str], angle: Optional[str]) -> float:
        if natal_body and transit_body:
            key = f"{transit_body}|{natal_body}"
            if key in self.pair:
                return self.pair[key]
        if angle and angle in self.angle:
            return self.angle[angle]
        if transit_body in self.body:
            return self.body[transit_body]
        if natal_body in self.body:
            return self.body[natal_body]
        if self.outer is not None and _is_outer(transit_body):
            return self.outer
        return self.default


@dataclass(slots=True)
class YearlyWesternConfig:
    year: int
    timezone: str
    tz_resolution: str
    detection: DetectionConfig
    scoring: ScoringConfig
    performance: PerformanceConfig
    outputs: OutputConfig
    orb_table: OrbTable
    node_type: str
    applying_only: bool
    angle_targets: Sequence[str]
    filters: Dict[str, Any]
    midpoints: Dict[str, Any]
    declination_aspects: Dict[str, Any]
    progressions: Dict[str, Any]
    solar_return: Dict[str, Any]
    houses: Dict[str, Any]
    angles_extra: Sequence[str]
    options_raw: Dict[str, Any]
    versioning: Dict[str, str]
    seed: int
    canonical_ids: IDConfig


# ---------------------------------------------------------------------------
# Internal caches & constants
# ---------------------------------------------------------------------------


_MONTH_CACHE_MAX_ENTRIES = 512
_MONTH_CACHE_LOCK = threading.RLock()
_MONTH_CACHE: OrderedDict[str, Dict[str, Any]] = OrderedDict()


def _prune_month_cache(now: datetime) -> None:
    """Discard expired entries and bound process-local cache memory."""
    with _MONTH_CACHE_LOCK:
        expired = [
            key
            for key, entry in _MONTH_CACHE.items()
            if entry.get("expires") <= now
        ]
        for key in expired:
            _MONTH_CACHE.pop(key, None)
        while len(_MONTH_CACHE) > _MONTH_CACHE_MAX_ENTRIES:
            _MONTH_CACHE.popitem(last=False)


PLANET_CLASS = {
    "Sun": "luminary",
    "Moon": "luminary",
    "Mercury": "inner",
    "Venus": "inner",
    "Mars": "inner",
    "Jupiter": "outer",
    "Saturn": "outer",
    "Uranus": "outer",
    "Neptune": "outer",
    "Pluto": "outer",
    "TrueNode": "node",
    "MeanNode": "node",
    "Chiron": "chiron",
}

MALEFIC_BODIES = {"Mars", "Saturn", "Pluto"}
SUPPORTIVE_ASPECTS = {"trine", "sextile", "conjunction"}
TENSION_ASPECTS = {"square", "opposition"}

ANGLE_NAME_MAP = {
    "Ascendant": "ASC",
    "Midheaven": "MC",
    "Descendant": "DSC",
    "IC": "IC",
}

THEME_TEMPLATES = {
    "conjunction": [
        "{body} aligns closely with natal {target}, spotlighting {theme}.",
        "A fused {body}–{target} focus heightens {theme} for the year.",
    ],
    "trine": [
        "Supportive flow between {body} and {target} opens {theme} doors.",
        "Graceful {body} trine {target} eases growth around {theme}.",
    ],
    "sextile": [
        "{body} sextile {target} sparks collaborative {theme} opportunities.",
        "Fresh chances arise as {body} sextiles {target}, energising {theme}.",
    ],
    "square": [
        "Pressure from {body} square {target} demands work in {theme}.",
        "{body} squares {target}, challenging habits tied to {theme}.",
    ],
    "opposition": [
        "{body} opposing {target} calls for balance across {theme} matters.",
        "Polarised pulls from {body} and {target} test {theme} equilibrium.",
    ],
    "quincunx": [
        "Adjustments surface as {body} quincunx {target} reshapes {theme}.",
        "{body} quincunx {target} nudges creative pivots around {theme}.",
    ],
}

DEFAULT_THEME_TEMPLATE = "{body} {aspect} {target} keeps {theme} in focus."


# ---------------------------------------------------------------------------
# High level builder
# ---------------------------------------------------------------------------


def build_yearly_western_payload(
    chart_input: Dict[str, Any],
    options: Dict[str, Any],
    *,
    report_id: str | None = None,
    llm_enabled: bool = True,
) -> Dict[str, Any]:
    chart_input, options = normalize_yearly_lunar_node_settings(chart_input, options)
    config = _build_config(chart_input, options)
    engine = _WesternYearlyEngine(
        chart_input, config, report_id=report_id, llm_enabled=llm_enabled
    )
    return engine.run()


def normalize_yearly_lunar_node_settings(
    chart_input: Dict[str, Any], options: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Resolve one lunar-node model for natal and yearly calculations.

    An explicit chart setting and an explicit yearly transit setting must agree.
    If only one is supplied, it is copied to the other calculation path; when
    neither is supplied, the historical true-node default is retained.
    """
    from .ephem import normalize_lunar_node

    chart = deepcopy(chart_input or {})
    forecast = deepcopy(options or {})
    chart_options = dict(chart.get("options") or {})
    transits_options = dict(forecast.get("transits") or {})
    chart_value = chart_options.get("lunar_node")
    transit_value = transits_options.get("node_type")
    chart_node = normalize_lunar_node(chart_value) if chart_value is not None else None
    transit_node = normalize_lunar_node(transit_value) if transit_value is not None else None
    if chart_node and transit_node and chart_node != transit_node:
        raise ValueError(
            "Conflicting lunar-node settings: chart_input.options.lunar_node and "
            "options.transits.node_type must match."
        )
    selected = chart_node or transit_node or "true"
    chart_options["lunar_node"] = selected
    transits_options["node_type"] = selected
    chart["options"] = chart_options
    forecast["transits"] = transits_options
    return chart, forecast


def _transit_positions_for_node(
    dt: datetime,
    system: str,
    ayan: Optional[str],
    lunar_node: str,
    *,
    include_declination: bool = False,
    extra_bodies: Sequence[str] = (),
) -> Dict[str, Dict[str, float]]:
    """Calculate positions with the report's node model.

    Preserve the legacy call shape for true-node calculations; this keeps
    existing integrations and test doubles compatible while mean-node reports
    explicitly select the alternate ephemeris result.
    """
    extra_options = {"extra_bodies": extra_bodies} if extra_bodies else {}
    if str(lunar_node).casefold() == "mean":
        return _transit_positions(
            dt,
            system,
            ayan,
            include_declination=include_declination,
            lunar_node="mean",
            **extra_options,
        )
    if include_declination:
        return _transit_positions(dt, system, ayan, True, **extra_options)
    if extra_options:
        return _transit_positions(dt, system, ayan, **extra_options)
    return _transit_positions(dt, system, ayan)


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _build_config(chart_input: Dict[str, Any], options: Dict[str, Any]) -> YearlyWesternConfig:
    chart_input, options = normalize_yearly_lunar_node_settings(chart_input, options)
    year = int(options["year"])
    options_raw = json.loads(json.dumps(options))  # deep copy for debug/meta
    detection_opts = options.get("detection") or {}
    scoring_opts = _validate_scoring_options(options.get("scoring"))
    performance_opts = options.get("performance") or {}
    outputs_opts = options.get("outputs") or {}
    time_opts = options.get("time") or {}
    ids_opts = options.get("ids") or {}
    aspects_raw = options.get("aspects") or {}
    aspects_opts = dict(aspects_raw) if isinstance(aspects_raw, dict) else {}
    progressions_raw = options.get("progressions")
    progressions_were_supplied = isinstance(progressions_raw, dict)
    progressions_opts = dict(progressions_raw) if progressions_were_supplied else {}
    legacy_include_progressions = options.get("include_progressions")
    if (
        str(chart_input.get("system") or "").casefold() == "western"
        and not progressions_were_supplied
    ):
        if legacy_include_progressions is None:
            progressions_opts = dict(WESTERN_YEARLY_PROGRESSIONS)
        else:
            # The legacy flag has always controlled secondary progressions only.
            # Keep that behavior and avoid silently turning solar arcs on.
            progressions_opts = {
                "secondary": bool(legacy_include_progressions),
                "solar_arc": False,
            }
    if legacy_include_progressions is not None and "secondary" not in progressions_opts:
        # Backward-compatible switch: it controls secondary progressions only.
        # Explicit nested technique settings take precedence.
        progressions_opts["secondary"] = bool(legacy_include_progressions)
    if str(chart_input.get("system") or "").casefold() == "western":
        options_raw["progressions"] = dict(progressions_opts)
        transits_raw = options_raw.get("transits") or {}
        nested_bodies = transits_raw.get("bodies") if isinstance(transits_raw, dict) else None
        if not nested_bodies and not options_raw.get("transit_bodies"):
            options_raw["transit_bodies"] = list(WESTERN_YEARLY_TRANSIT_BODIES)
    solar_return_opts = options.get("solar_return") or {}
    filters_opts = options.get("filters") or {}
    midpoints_opts = options.get("midpoints") or {}
    declination_value = options.get("declination_aspects") or {}
    declination_opts = dict(declination_value) if isinstance(declination_value, dict) else {}
    try:
        raw_declination_orb = declination_opts.get("orb_deg", 1.0)
        if raw_declination_orb is None:
            raw_declination_orb = 1.0
        declination_orb = float(raw_declination_orb)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("declination_aspects.orb_deg must be a finite positive number") from exc
    if not math.isfinite(declination_orb) or declination_orb <= 0:
        raise ValueError("declination_aspects.orb_deg must be a finite positive number")
    declination_opts["orb_deg"] = declination_orb
    options_raw["declination_aspects"] = dict(declination_opts)
    houses_opts = options.get("houses") or {}
    angles_extra = options.get("angles_extra") or []
    if isinstance(angles_extra, str):
        angles_extra = [angles_extra]
    if not isinstance(angles_extra, (list, tuple, set)):
        raise ValueError("options.angles_extra must be a list of supported point names.")
    angle_aliases = {
        "asc": "ASC", "ascendant": "ASC",
        "mc": "MC", "midheaven": "MC",
        "dsc": "DSC", "desc": "DSC", "descendant": "DSC",
        "ic": "IC",
    }

    def normalize_angle_targets(raw_targets: Any, option_name: str) -> List[str]:
        if isinstance(raw_targets, str):
            raw_targets = [raw_targets]
        if not isinstance(raw_targets, (list, tuple, set)):
            raise ValueError(f"{option_name} must be a list of supported point names.")
        normalized: List[str] = []
        unsupported: List[str] = []
        for point in raw_targets:
            token = str(point or "").strip().casefold().replace("_", "").replace(" ", "")
            canonical = angle_aliases.get(token)
            if canonical is None:
                unsupported.append(str(point))
            elif canonical not in normalized:
                normalized.append(canonical)
        if unsupported:
            requested_points = ", ".join(unsupported)
            raise ValueError(
                f"{option_name} contains unsupported point(s): {requested_points}. "
                "Supported angles are ASC/Ascendant, MC/Midheaven, "
                "DSC/Descendant, and IC."
            )
        return normalized

    configured_angles = aspects_opts.get("to_angles")
    # Match transits_engine's legacy default exactly. An explicitly empty
    # list continues to disable angle contacts.
    if configured_angles is None:
        configured_angles = ["ASC", "MC"]
    normalized_targets = normalize_angle_targets(configured_angles, "options.aspects.to_angles")
    normalized_extras = normalize_angle_targets(angles_extra, "options.angles_extra")
    for point in normalized_extras:
        if point not in normalized_targets:
            normalized_targets.append(point)
    aspects_opts["to_angles"] = normalized_targets
    options_raw["aspects"] = dict(aspects_opts)
    versioning_opts = options.get("versioning") or {}

    detection = DetectionConfig(
        scan_step_hours=int(detection_opts.get("scan_step_hours", 6)),
        refine_exact=bool(detection_opts.get("refine_exact", True)),
        min_strength=float(detection_opts.get("min_strength", 0.6)),
        window_merge_minutes=int(detection_opts.get("window_merge_minutes", 20)),
        group_retrograde_campaigns=bool(detection_opts.get("group_retrograde_campaigns", False)),
    )

    scoring = ScoringConfig()
    scoring.aspect_weight.update(scoring_opts.get("aspect_weight", {}))
    scoring.planet_weight.update(scoring_opts.get("planet_weight", {}))
    scoring.angle_bonus = float(scoring_opts.get("angle_bonus", scoring.angle_bonus))
    scoring.house_change_bonus = float(
        scoring_opts.get("house_change_bonus", scoring.house_change_bonus)
    )
    scoring.progressed_bonus = float(
        scoring_opts.get("progressed_bonus", scoring.progressed_bonus)
    )
    scoring.eclipse_bonus = float(scoring_opts.get("eclipse_bonus", scoring.eclipse_bonus))
    scoring.midpoint_bonus = float(scoring_opts.get("midpoint_bonus", scoring.midpoint_bonus))
    scoring.declination_bonus = float(
        scoring_opts.get("declination_bonus", scoring.declination_bonus)
    )
    scoring.applying_bonus = float(scoring_opts.get("applying_bonus", scoring.applying_bonus))
    scoring.separating_penalty = float(
        scoring_opts.get("separating_penalty", scoring.separating_penalty)
    )
    scoring.angle_weights.update(scoring_opts.get("angle_weights", {}))

    performance = PerformanceConfig(
        early_drop_below_score=float(
            performance_opts.get("early_drop_below_score", 0.35)
        ),
        month_cache_ttl_days=int(performance_opts.get("month_cache_ttl_days", 7)),
        max_grid_points=int(performance_opts.get("max_grid_points", 2000)),
    )

    default_output_sections = OutputConfig().sections
    outputs = OutputConfig(
        sections=tuple(outputs_opts.get("sections", default_output_sections)),
        max_events_per_month=int(outputs_opts.get("max_events_per_month", 12)),
        raw_events=bool(outputs_opts.get("raw_events", True)),
        include_calendar_ics=bool(outputs_opts.get("include_calendar_ics", False)),
        include_pdf=bool(outputs_opts.get("include_pdf", False)),
        debug=bool(outputs_opts.get("debug", False)),
        pdf=outputs_opts.get("pdf", {}),
        s3=outputs_opts.get("s3", {}),
    )

    timezone = (
        time_opts.get("timezone")
        or options.get("timezone")
        or chart_input["place"].get("tz")
    )
    tz_resolution = time_opts.get("tz_resolution", "strict")

    canonical_fields = ids_opts.get("canonical_fields") or (
        "type",
        "p1",
        "p2",
        "aspect",
        "house",
        "deg",
        "ts_minute",
        "system",
        "house_system",
        "loc_key",
    )

    orb_table = _compile_orb_table(aspects_opts)
    node_type = (options.get("transits") or {}).get("node_type", "true")
    applying_only = bool(aspects_opts.get("applying_only", False))
    angle_targets = tuple((aspects_opts.get("to_angles") or []))

    seed = _seed_for(chart_input, year)

    return YearlyWesternConfig(
        year=year,
        timezone=timezone,
        tz_resolution=tz_resolution,
        detection=detection,
        scoring=scoring,
        performance=performance,
        outputs=outputs,
        orb_table=orb_table,
        node_type=node_type,
        applying_only=applying_only,
        angle_targets=angle_targets,
        filters=filters_opts,
        midpoints=midpoints_opts,
        declination_aspects=declination_opts,
        progressions=progressions_opts,
        solar_return=solar_return_opts,
        houses=houses_opts,
        angles_extra=tuple(angles_extra),
        options_raw=options_raw,
        versioning=versioning_opts,
        seed=seed,
        canonical_ids=IDConfig(tuple(canonical_fields)),
    )


def _compile_orb_table(aspects_opts: Dict[str, Any]) -> OrbTable:
    orb = aspects_opts.get("orb") or {}
    default = float(orb.get("default", aspects_opts.get("orb_deg", 3.0)))
    body_overrides = {k: float(v) for k, v in orb.items() if k not in {"default", "outer"}}
    pair_overrides = {
        k: float(v)
        for k, v in (aspects_opts.get("pair_overrides") or {}).items()
    }
    angle_orbs = {k: float(v) for k, v in (aspects_opts.get("angle_orbs") or {}).items()}
    outer = orb.get("outer")
    outer_val = float(outer) if outer is not None else None
    return OrbTable(
        default=default,
        body=body_overrides,
        pair=pair_overrides,
        angle=angle_orbs,
        outer=outer_val,
    )


def _seed_for(chart_input: Dict[str, Any], year: int) -> int:
    place = chart_input.get("place", {})
    lat = place.get("lat")
    lon = place.get("lon")
    system = chart_input.get("system", "")
    house_system = _chart_house_system(chart_input)
    payload = f"{chart_input.get('user_id','')}|{year}|{lat}|{lon}|{system}|{house_system}"
    digest = hashlib.blake2b(payload.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big", signed=False)


# ---------------------------------------------------------------------------
# Engine implementation
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Event:
    stream: str
    type: str
    timestamp: datetime
    transit_body: str
    natal_body: Optional[str]
    aspect: str
    orb: float
    orb_limit: float
    score: float
    applying: bool
    tags: set
    info: Dict[str, Any]
    house: Optional[str] = None
    angle: Optional[str] = None
    house_change: bool = False
    canonical: Dict[str, Any] = dataclasses.field(default_factory=dict)
    event_id: Optional[str] = None

    @property
    def raw_score(self) -> float:
        """Uncapped event strength used internally to break ranking ties."""
        return float(self.info.get("raw_score", self.score))

    @property
    def ranking_score(self) -> float:
        """Internal ranking value; the public score remains capped."""
        return float(self.info.get("ranking_score", self.raw_score))

    def for_month_bucket(self) -> Dict[str, Any]:
        """Return a JSON-ready payload for legacy ``months`` output."""

        # Month buckets are keyed in the configured forecast timezone. Keep
        # each displayed event date in that same local calendar as well.
        date_str = self.timestamp.date().isoformat()
        note = self.info.get("note")
        if self.tags:
            tag_line = ", ".join(sorted(self.tags))
            note = f"{note} [{tag_line}]" if note else f"[{tag_line}]"
        payload = {
            "date": date_str,
            "event_type": self.type,
            "stream": self.stream,
            "transit_body": self.transit_body,
            "natal_body": self.natal_body or "—",
            "aspect": self.aspect,
            "orb": round(self.orb, 2),
            "orb_limit": self.info.get("orb_limit", self.orb_limit),
            "transit_longitude": self.info.get("transit_longitude"),
            "natal_target_longitude": self.info.get("natal_target_longitude"),
            "score": round(self.score, 4),
            "ranking_score": round(self.ranking_score, 6),
            "score_kind": self.info.get("score_kind"),
            "note": note,
            "transit_sign": self.info.get("transit_sign"),
            "natal_sign": self.info.get("natal_sign"),
            "zodiac": self.info.get("zodiac"),
            "exact_hit_time_utc": self.info.get("exact_hit_time_utc"),
            "sample_time_utc": self.info.get("sample_time_utc"),
            "timing_method": self.info.get("resolved_timing_method") or self.info.get("timing_method"),
            "date_basis": self.info.get("resolved_date_basis") or self.info.get("date_basis"),
            "exact_contact_verified": bool(self.info.get("exact_contact_verified", False)),
            "retrograde_campaign": self.info.get("retrograde_campaign"),
            "orb_units": self.info.get("orb_units"),
            "transit_motion": self.info.get("transit_motion"),
            "natal_point_type": self.info.get("natal_point_type"),
            "midpoint_of": self.info.get("midpoint_of"),
            "midpoint_axis": bool(self.info.get("midpoint_axis", False)),
            "ingress_info": self.info.get("ingress_info"),
            "event_id": self.event_id,
        }
        if self.angle:
            payload["angle"] = self.angle
        if self.house:
            payload["house"] = self.house
        return payload

    def for_timeline(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "timestamp": self.timestamp.isoformat(),
            "stream": self.stream,
            "event_kind": self.stream,
            "type": self.type,
            "score": round(self.score, 4),
            "ranking_score": round(self.ranking_score, 6),
            "score_kind": self.info.get("score_kind"),
            "transit_body": self.transit_body,
            "natal_body": self.natal_body,
            "aspect": self.aspect,
            "orb": round(self.orb, 2),
            "timing_method": self.info.get("resolved_timing_method") or self.info.get("timing_method"),
            "date_basis": self.info.get("resolved_date_basis") or self.info.get("date_basis"),
            "exact_contact_verified": bool(self.info.get("exact_contact_verified", False)),
            "orb_limit": self.info.get("orb_limit", self.orb_limit),
            "transit_longitude": self.info.get("transit_longitude"),
            "natal_target_longitude": self.info.get("natal_target_longitude"),
            "tags": sorted(self.tags),
            "details": self.info,
            "retrograde_campaign": self.info.get("retrograde_campaign"),
            "angle": self.angle,
            "house": self.house,
        }


class _WesternYearlyEngine:
    def __init__(
        self,
        chart_input: Dict[str, Any],
        config: YearlyWesternConfig,
        *,
        report_id: str | None = None,
        llm_enabled: bool = True,
    ) -> None:
        self.chart_input = deepcopy(chart_input)
        self.chart_input["options"] = {
            **(self.chart_input.get("options") or {}),
            "lunar_node": config.node_type,
        }
        self.config = config
        self.report_id = report_id
        self.llm_enabled = llm_enabled
        self._meta_warnings: List[str] = []
        self._tzinfo: ZoneInfo = _resolve_timezone(
            config.timezone, config.tz_resolution, self._meta_warnings
        )
        self._retrograde_tracker: Dict[str, str] = {}
        self._retrograde_windows: Dict[str, Dict[str, Any]] = {}
        self._natal_cache: Optional[Dict[str, Dict[str, float]]] = None
        self._natal_decl_cache: Optional[Dict[str, float]] = None
        self._precise_position_cache: Dict[str, Dict[str, Dict[str, float]]] = {}
        self._birth_time_spread_cache: Optional[Dict[str, float]] = None
        if self._tzinfo is None:
            # Fall back to UTC while tracking warning.
            self._meta_warnings.append("timezone_resolved_to_utc")
            self._tzinfo = ZoneInfo("UTC")
        
        # Apply GPU acceleration if enabled (dev only)
        self._apply_gpu_acceleration()

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------

    def run(self) -> Dict[str, Any]:
        started = perf_counter()
        _start_yearly_timing(
            self.report_id, "transit_collection", llm_enabled=self.llm_enabled
        )
        try:
            transits = self._collect_transits()
        finally:
            _log_yearly_timing(
                self.report_id, "transit_collection", started,
                llm_enabled=self.llm_enabled,
                details=f"months=12 events={len(locals().get('transits', []))}",
            )
        started = perf_counter()
        _start_yearly_timing(
            self.report_id, "progression_events", llm_enabled=self.llm_enabled
        )
        try:
            progressed = self._build_progressions()
        finally:
            _log_yearly_timing(
                self.report_id, "progression_events", started,
                llm_enabled=self.llm_enabled,
                details=f"events={len(locals().get('progressed', []))}",
            )
        started = perf_counter()
        _start_yearly_timing(
            self.report_id, "solar_return_events", llm_enabled=self.llm_enabled
        )
        try:
            solar = self._build_solar_return()
        finally:
            _log_yearly_timing(
                self.report_id, "solar_return_events", started,
                llm_enabled=self.llm_enabled,
                details=f"events={len(locals().get('solar', []))}",
            )
        started = perf_counter()
        _start_yearly_timing(
            self.report_id, "house_tracking", llm_enabled=self.llm_enabled
        )
        try:
            house_events = self._house_contours()
        finally:
            _log_yearly_timing(
                self.report_id, "house_tracking", started,
                llm_enabled=self.llm_enabled,
                details=(
                    f"enabled={bool(self.config.houses.get('track_entries') or self.config.houses.get('track_exits'))} "
                    f"events={len(locals().get('house_events', []))}"
                ),
            )

        started = perf_counter()
        _start_yearly_timing(
            self.report_id, "event_aggregation_and_payload", llm_enabled=self.llm_enabled
        )
        events = transits + progressed + solar + house_events

        if self.config.detection.group_retrograde_campaigns:
            events = self._group_retrograde_campaigns(events)

        events = self._deduplicate(events)
        events.sort(key=lambda ev: (ev.timestamp, -ev.ranking_score, ev.event_id or ""))

        months, top_events = self._build_month_index(events)
        sections = self._synthesise_sections(events)

        payload: Dict[str, Any] = {
            "months": months,
            "top_events": top_events,
            "timeline": sections.get("timeline", []),
            "themes": sections.get("themes", []),
            "windows": sections.get("windows", []),
            "cautions": sections.get("cautions", []),
            "summary": sections.get("summary"),
        }

        meta = self._build_meta(len(events))
        payload["meta"] = meta

        if self.config.outputs.raw_events:
            raw_events = [ev.for_timeline() for ev in events]
            payload["raw_events"] = raw_events
            stream_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for item in raw_events:
                stream_map[item["stream"]].append(item)
            payload["raw_events_by_stream"] = {
                stream: entries for stream, entries in stream_map.items()
            }
            if stream_map.get("progressed"):
                payload["progressions"] = list(stream_map["progressed"])

        if self.config.outputs.debug:
            payload["debug"] = self._debug_payload(events)

        _log_yearly_timing(
            self.report_id, "event_aggregation_and_payload", started,
            llm_enabled=self.llm_enabled,
            details=f"events={len(events)}",
        )
        return payload

    # ------------------------------------------------------------------
    # Data collection helpers
    # ------------------------------------------------------------------

    def _collect_transits(self) -> List[_Event]:
        year = self.config.year
        result: List[_Event] = []
        _prune_month_cache(datetime.now(tz=UTC))
        scan_step_hours = max(1, self.config.detection.scan_step_hours)
        node_name = "TrueNode" if self.config.node_type.lower() == "true" else "MeanNode"

        bodies = self._transit_bodies(node_name)
        natal_targets = None  # default behaviour from engine

        for month in range(1, 13):
            _start_yearly_timing(
                self.report_id,
                f"transit_month_{month:02d}",
                llm_enabled=self.llm_enabled,
            )
            cache_lookup_started = perf_counter()
            cache_key = _month_cache_key(
                self.chart_input,
                self.config,
                month,
                bodies,
                scan_step_hours,
            )
            now = datetime.now(tz=UTC)
            with _MONTH_CACHE_LOCK:
                cached = _MONTH_CACHE.get(cache_key)
                if cached and cached["expires"] > now:
                    _MONTH_CACHE.move_to_end(cache_key)
                else:
                    cached = None
                    _MONTH_CACHE.pop(cache_key, None)
            if cached:
                month_events = cached["events"]
                _log_yearly_timing(
                    self.report_id,
                    f"transit_month_{month:02d}",
                    cache_lookup_started,
                    llm_enabled=self.llm_enabled,
                    details=f"cache_hit=true events={len(month_events)}",
                )
            else:
                detection_started = perf_counter()
                _start_yearly_timing(
                    self.report_id,
                    f"transit_detection_month_{month:02d}",
                    llm_enabled=self.llm_enabled,
                )
                month_events = self._compute_month(
                    month, scan_step_hours, bodies, natal_targets
                )
                _log_yearly_timing(
                    self.report_id,
                    f"transit_detection_month_{month:02d}",
                    detection_started,
                    llm_enabled=self.llm_enabled,
                    details=f"events={len(month_events)} cache_hit=false",
                )
                augmentation_started = perf_counter()
                _start_yearly_timing(
                    self.report_id,
                    f"transit_augmentation_month_{month:02d}",
                    llm_enabled=self.llm_enabled,
                )
                month_events = self._augment_transit_events(
                    month_events, month, scan_step_hours, bodies
                )
                _log_yearly_timing(
                    self.report_id,
                    f"transit_augmentation_month_{month:02d}",
                    augmentation_started,
                    llm_enabled=self.llm_enabled,
                    details=f"events={len(month_events)} cache_hit=false",
                )
                entry = {
                    "events": month_events,
                    "expires": now + timedelta(days=self.config.performance.month_cache_ttl_days),
                }
                with _MONTH_CACHE_LOCK:
                    # Another request may have completed this exact calculation
                    # while this thread was scanning. Prefer its fresh entry.
                    existing = _MONTH_CACHE.get(cache_key)
                    if existing and existing["expires"] > datetime.now(tz=UTC):
                        month_events = existing["events"]
                        _MONTH_CACHE.move_to_end(cache_key)
                    else:
                        _MONTH_CACHE[cache_key] = entry
                        _MONTH_CACHE.move_to_end(cache_key)
                        _prune_month_cache(datetime.now(tz=UTC))

            for raw_event in month_events:
                evt = self._transform_transit(raw_event)
                if evt:
                    result.append(evt)

        return result

    def _month_bounds_utc(self, month: int) -> Tuple[datetime, datetime]:
        """Return local calendar-month boundaries converted to UTC."""
        start_local = datetime(self.config.year, month, 1, tzinfo=self._tzinfo)
        if month == 12:
            end_local = datetime(self.config.year + 1, 1, 1, tzinfo=self._tzinfo)
        else:
            end_local = datetime(self.config.year, month + 1, 1, tzinfo=self._tzinfo)
        return start_local.astimezone(UTC), end_local.astimezone(UTC)

    def _compute_month(
        self,
        month: int,
        step_hours: int,
        bodies: Sequence[str],
        natal_targets: Optional[Sequence[str]],
    ) -> List[Dict[str, Any]]:
        start, end = self._month_bounds_utc(month)

        aspect_options = _month_scan_aspect_options(self.config)

        opts = {
            # Keep legacy keys for instrumentation and test doubles, while
            # supplying exact UTC boundaries for the actual ephemeris scan.
            "from_date": start.date().isoformat(),
            "to_date": end.date().isoformat(),
            "from_datetime_utc": start.isoformat(),
            "to_datetime_utc": end.isoformat(),
            "ensure_end_sample": True,
            "step_days": max(1, step_hours // 24),
            "step_hours": step_hours,
            "transit_bodies": list(bodies),
            "aspects": aspect_options,
            "lunar_node": self.config.node_type,
        }
        from . import ephem as ephem_svc
        if any(body in ephem_svc.EXTRA_BODIES for body in bodies):
            # Requested asteroids must not silently disappear if their
            # ephemeris files are unavailable in the configured backend.
            opts["require_complete_positions"] = True
        if natal_targets:
            opts["natal_targets"] = list(natal_targets)

        # Guard against enormous grids (performance fail-safe #18).
        total_hours = max(
            1,
            int(((end - start).total_seconds() / 3600) + step_hours),
        )
        grid_points = max(1, total_hours // step_hours) * max(1, len(bodies))
        if grid_points > self.config.performance.max_grid_points:
            self._meta_warnings.append("grid_points_capped")
            ratio = max(1, round(grid_points / self.config.performance.max_grid_points))
            step_hours = max(step_hours, step_hours * ratio)
            opts["step_hours"] = step_hours
            opts["step_days"] = max(1, step_hours // 24)

        events = compute_transits(self.chart_input, opts)
        return events

    def _augment_transit_events(
        self,
        month_events: List[Dict[str, Any]],
        month: int,
        step_hours: int,
        bodies: Sequence[str],
    ) -> List[Dict[str, Any]]:
        transits_cfg = self.config.options_raw.get("transits") or {}
        include_ingresses = bool(transits_cfg.get("include_ingresses", False))
        include_retrogrades = bool(transits_cfg.get("include_retrogrades", False))
        include_stations = bool(transits_cfg.get("include_stations", False))
        declination_cfg = self.config.declination_aspects or {}
        include_declination = bool(
            declination_cfg.get("parallels") or declination_cfg.get("contraparallels")
        )

        if not (
            include_ingresses or include_retrogrades or include_stations
            or (self.config.midpoints or {}).get("enabled")
            or include_declination
        ):
            return month_events

        start, end = self._month_bounds_utc(month)

        ayan = None
        if self.chart_input.get("system") == "vedic":
            ayan = (self.chart_input.get("options") or {}).get("ayanamsha")

        from . import ephem as ephem_svc
        extra_bodies = tuple(body for body in bodies if body in ephem_svc.EXTRA_BODIES)

        timeline: List[Tuple[datetime, Dict[str, Dict[str, float]]]] = []
        dt = start
        step = timedelta(hours=step_hours)
        while dt <= end:
            if include_declination:
                positions = _transit_positions_for_node(
                    dt,
                    self.chart_input.get("system", "western"),
                    ayan,
                    self.config.node_type,
                    include_declination=True,
                    extra_bodies=extra_bodies,
                )
            else:
                positions = _transit_positions_for_node(
                    dt, self.chart_input.get("system", "western"), ayan,
                    self.config.node_type,
                    extra_bodies=extra_bodies,
                )
            timeline.append((dt, positions))
            dt += step
        if not timeline or timeline[-1][0] < end:
            if include_declination:
                positions = _transit_positions_for_node(
                    end,
                    self.chart_input.get("system", "western"),
                    ayan,
                    self.config.node_type,
                    include_declination=True,
                    extra_bodies=extra_bodies,
                )
            else:
                positions = _transit_positions_for_node(
                    end, self.chart_input.get("system", "western"), ayan,
                    self.config.node_type,
                    extra_bodies=extra_bodies,
                )
            timeline.append((end, positions))

        for body in bodies:
            prev_sign: Optional[int] = None
            prev_motion: Optional[str] = None
            prev_dt: Optional[datetime] = None
            prev_pos: Optional[Dict[str, float]] = None
            for ts, pos_map in timeline:
                pos = pos_map.get(body)
                if not pos:
                    continue
                sign_idx = sign_index_from_lon(pos["lon"])
                motion = "retrograde" if pos.get("speed_lon", 0.0) < 0 else "direct"

                if (
                    include_ingresses
                    and prev_sign is not None
                    and sign_idx != prev_sign
                    and prev_pos is not None
                    and prev_dt is not None
                ):
                    # Direct motion crosses the new sign's first degree;
                    # retrograde motion crosses the old sign's first degree.
                    movement = _signed_angle_diff(pos["lon"], prev_pos["lon"])
                    boundary = (prev_sign if movement < 0 else sign_idx) * 30.0
                    ingress_ts = _interpolate_longitude_crossing(
                        prev_pos["lon"], pos["lon"], prev_dt, ts, boundary
                    )
                    month_events.append(
                        {
                            "event_type": "ingress",
                            "transit_body": body,
                            "aspect": "ingress",
                            "orb": 0.0,
                            "date": ingress_ts.date().isoformat(),
                            "exact_hit_time_utc": ingress_ts.isoformat().replace("+00:00", "Z"),
                            "ingress_info": {
                                "from_sign": SIGN_NAMES[prev_sign],
                                "to_sign": SIGN_NAMES[sign_idx],
                            },
                            "note": f"{body} enters {SIGN_NAMES[sign_idx]}",
                        }
                    )

                if (
                    include_stations
                    and prev_motion is not None
                    and motion != prev_motion
                    and prev_pos is not None
                    and prev_dt is not None
                ):
                    station_ts = _interpolate_station(
                        prev_pos.get("speed_lon", 0.0), pos.get("speed_lon", 0.0), prev_dt, ts
                    )
                    station_position = (
                        _transit_positions_for_node(
                            station_ts, self.chart_input.get("system", "western"),
                            ayan, self.config.node_type,
                        ).get(body)
                        or pos
                    )
                    month_events.append(
                        {
                            "event_type": "station",
                            "transit_body": body,
                            "aspect": "station",
                            "orb": 0.0,
                            "date": station_ts.date().isoformat(),
                            "exact_hit_time_utc": station_ts.isoformat().replace("+00:00", "Z"),
                            "transit_sign": SIGN_NAMES[sign_index_from_lon(station_position["lon"])],
                            "transit_longitude": float(station_position["lon"]) % 360.0,
                            "station_phase": "station_retrograde"
                            if motion == "retrograde"
                            else "station_direct",
                            "note": f"{body} station {'retrograde' if motion == 'retrograde' else 'direct'}",
                        }
                    )

                if include_retrogrades:
                    state = self._retrograde_tracker.get(body, "direct")
                    if motion == "retrograde" and state != "retrograde":
                        self._retrograde_tracker[body] = "retrograde"
                        self._retrograde_windows[body] = {
                            "start": ts,
                            "phase": "retrograde",
                        }
                    elif motion == "direct" and state == "retrograde":
                        self._retrograde_tracker[body] = "direct"
                        window = self._retrograde_windows.get(body)
                        if window:
                            window["end"] = ts

                prev_sign = sign_idx
                prev_motion = motion
                prev_dt = ts
                prev_pos = pos

        month_events.extend(
            self._detect_midpoint_events(timeline, bodies, step)
        )
        month_events.extend(self._detect_declination_events(timeline, bodies, step))

        return month_events

    def _detect_midpoint_events(
        self,
        timeline: List[Tuple[datetime, Dict[str, Dict[str, float]]]],
        bodies: Sequence[str],
        step: timedelta,
    ) -> List[Dict[str, Any]]:
        cfg = self.config.midpoints or {}
        if not cfg.get("enabled"):
            return []
        pairs = cfg.get("pairs") or []
        if not pairs:
            return []
        natal_positions = self._natal_positions_cached()
        midpoint_orb = float(cfg.get("orb", 1.5))
        midpoints: Dict[str, float] = {}
        for raw_pair in pairs:
            if not isinstance(raw_pair, str):
                continue
            try:
                left, right = raw_pair.split("/")
            except ValueError:
                continue
            if {left.strip().casefold(), right.strip().casefold()} & {"moon"}:
                # A midpoint inherits half of the Moon's birth-time longitude
                # uncertainty. Do not use a local-noon Moon as a precise
                # target; with a supplied interval, admit it only when the
                # midpoint spread remains within half of its configured orb.
                moon_spread = self._birth_time_longitude_spreads().get("Moon", math.inf)
                if not math.isfinite(moon_spread) or moon_spread > midpoint_orb:
                    continue
            left_pos = natal_positions.get(left)
            right_pos = natal_positions.get(right)
            if not left_pos or not right_pos:
                continue
            midpoints[raw_pair] = _midpoint_longitude(left_pos["lon"], right_pos["lon"])

        if not midpoints:
            return []

        events: List[Dict[str, Any]] = []
        last_emit: Dict[Tuple[str, str], datetime] = {}

        def contact_event(
            body: str, pair: str, midpoint: float, axis_target: float,
            longitude: float, orb: float, when: datetime, *, exact: bool,
        ) -> Dict[str, Any]:
            event = {
                "event_type": "midpoint",
                "transit_body": body,
                "natal_body": pair,
                "aspect": "conjunction",
                "orb": round(orb, 2),
                "date": when.date().isoformat(),
                "note": f"{body} activates {pair} midpoint",
                "midpoint_of": pair,
                "natal_point_type": "midpoint",
                "midpoint_axis": True,
                "midpoint_longitude": midpoint,
                "contacted_axis_point": axis_target,
                "transit_longitude": longitude % 360.0,
                "natal_target_longitude": axis_target % 360.0,
                "orb_limit": midpoint_orb,
                "zodiac": TROPICAL_ZODIAC,
                "exact_contact_verified": exact,
                "timing_method": "verified_exact_geometry" if exact else "sampled_within_orb",
                "date_basis": "verified_exact_midpoint_contact" if exact else "sampled_position_within_orb",
            }
            if exact:
                event["exact_hit_time_utc"] = when.isoformat().replace("+00:00", "Z")
            else:
                event["contact_timing"] = "sampled_within_orb"
                event["sample_time_utc"] = when.isoformat().replace("+00:00", "Z")
            return event

        for body in bodies:
            state: Dict[str, Optional[float]] = {pair: None for pair in midpoints}
            prev_lon: Dict[str, Optional[float]] = {pair: None for pair in midpoints}
            prev_dt: Dict[str, Optional[datetime]] = {pair: None for pair in midpoints}
            prev_axis_target: Dict[str, Optional[float]] = {pair: None for pair in midpoints}
            for ts, positions in timeline:
                pos = positions.get(body)
                if not pos:
                    continue
                for pair, midpoint in midpoints.items():
                    # A midpoint axis has two equivalent points 180 degrees
                    # apart. Measure to whichever is nearer so the pair is
                    # independent of the order in which its planets were sent.
                    axis_targets = (midpoint, (midpoint + 180.0) % 360.0)
                    axis_target = min(
                        axis_targets,
                        key=lambda target: abs((pos["lon"] - target + 180.0) % 360.0 - 180.0),
                    )
                    # Keep signed separation to distinguish a crossing from a
                    # near approach and from the +/-180-degree wrap boundary.
                    diff = (pos["lon"] - axis_target + 180.0) % 360.0 - 180.0
                    previous = state[pair]
                    if previous is None:
                        if abs(diff) <= midpoint_orb:
                            events.append(contact_event(
                                body, pair, midpoint, axis_target,
                                float(pos["lon"]), abs(diff), ts,
                                exact=abs(diff) <= 1e-8,
                            ))
                        state[pair] = diff
                        prev_lon[pair] = pos["lon"]
                        prev_dt[pair] = ts
                        prev_axis_target[pair] = axis_target
                        continue

                    # _angle_diff wraps at +/-180 degrees. A sign change across
                    # that discontinuity is opposition, not a conjunction to
                    # the midpoint, so only treat a small angular step through
                    # zero as an exact midpoint crossing.
                    crossed = (
                        (previous < 0 <= diff or previous > 0 >= diff)
                        and abs(diff - previous) < 180.0
                        and prev_axis_target[pair] is not None
                        and math.isclose(
                            float(prev_axis_target[pair]), axis_target,
                            rel_tol=0.0, abs_tol=1e-9,
                        )
                    )
                    within_orb = abs(diff) <= midpoint_orb
                    if crossed or within_orb:
                        start_dt = prev_dt[pair] or ts
                        start_lon = prev_lon[pair] if prev_lon[pair] is not None else pos["lon"]
                        hit_dt = (
                            _interpolate_longitude_crossing(
                                start_lon,
                                pos["lon"],
                                start_dt,
                                ts,
                                axis_target,
                            )
                            if crossed else ts
                        )
                        last_key = (body, pair)
                        last_time = last_emit.get(last_key)
                        if last_time and abs((hit_dt - last_time).total_seconds()) < step.total_seconds() / 2:
                            state[pair] = diff
                            prev_lon[pair] = pos["lon"]
                            prev_dt[pair] = ts
                            prev_axis_target[pair] = axis_target
                            continue

                        contact_orb = abs(diff)
                        contact_longitude = float(pos.get("lon", 0.0)) % 360.0
                        if crossed:
                            # The scan sample that brackets an exact hit is not
                            # the hit itself. Recalculate the transit longitude
                            # at the interpolated instant before reporting its
                            # orb. Interpolation alone cannot establish an
                            # exact contact, and missing positions cannot
                            # justify a fabricated zero orb.
                            hit_utc = hit_dt.astimezone(UTC) if hit_dt.tzinfo else hit_dt.replace(tzinfo=UTC)
                            hit_positions = self._positions_at(hit_utc)
                            hit_position = hit_positions.get(body) if hit_positions else None
                            if hit_position and hit_position.get("lon") is not None:
                                contact_longitude = float(hit_position["lon"]) % 360.0
                                contact_orb = abs(aspects_svc._angle_diff(contact_longitude, axis_target))
                            else:
                                # Retain the real scan sample and its measured
                                # geometry when the estimated instant cannot
                                # be calculated.
                                hit_dt = ts

                        if math.isfinite(contact_orb) and contact_orb <= midpoint_orb:
                            events.append(contact_event(
                                body, pair, midpoint, axis_target,
                                contact_longitude, contact_orb, hit_dt,
                                exact=contact_orb <= 1e-8,
                            ))
                            last_emit[last_key] = hit_dt
                    state[pair] = diff
                    prev_lon[pair] = pos["lon"]
                    prev_dt[pair] = ts
                    prev_axis_target[pair] = axis_target

        return _collapse_midpoint_samples(events, step)

    def _detect_declination_events(
        self,
        timeline: List[Tuple[datetime, Dict[str, Dict[str, float]]]],
        bodies: Sequence[str],
        step: Optional[timedelta] = None,
    ) -> List[Dict[str, Any]]:
        cfg = self.config.declination_aspects or {}
        include_parallels = bool(cfg.get("parallels", False))
        include_contraparallels = bool(cfg.get("contraparallels", False))
        if not (include_parallels or include_contraparallels):
            return []

        natal_dec = self._natal_declinations()
        if not natal_dec:
            return []

        if step is None:
            intervals = [
                (right[0] - left[0])
                for left, right in zip(timeline, timeline[1:])
                if right[0] > left[0]
            ]
            step = min(intervals) if intervals else timedelta(hours=6)
        separation = step * 1.5
        orb_limit = float(cfg.get("orb_deg", 1.0))
        sampled: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

        for ts, positions in timeline:
            for body in bodies:
                pos = positions.get(body)
                if not pos:
                    continue
                # Ecliptic latitude (``lat``) is not equatorial declination.
                # Only accept the explicitly calculated declination field.
                decl = pos.get("decl")
                if decl is None:
                    decl = pos.get("declination")
                if decl is None:
                    continue
                info = advanced_transits.calculate_declination_parallel(
                    decl,
                    natal_dec.get("Sun"),
                    natal_dec.get("Moon"),
                    orb_deg=orb_limit,
                )
                if not info.get("has_declination_aspect"):
                    continue
                for aspect in info.get("aspects", []):
                    if aspect["type"] == "parallel" and not include_parallels:
                        continue
                    if aspect["type"] == "contra_parallel" and not include_contraparallels:
                        continue
                    key = (body, str(aspect.get("to") or ""), str(aspect.get("type") or ""))
                    sampled[key].append({
                        "timestamp": ts,
                        "orb": float(aspect.get("orb", 0.0)),
                        "transit_declination": float(decl),
                        "natal_declination": float(natal_dec.get(str(aspect.get("to")), 0.0)),
                        "bias": aspect.get("bias"),
                    })

        def serialize_time(value: datetime) -> str:
            return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

        events: List[Dict[str, Any]] = []
        for (body, natal_body, aspect_type), samples in sampled.items():
            samples.sort(key=lambda item: item["timestamp"])
            clusters: List[List[Dict[str, Any]]] = []
            cluster: List[Dict[str, Any]] = []
            previous_time: Optional[datetime] = None
            for sample in samples:
                sample_time = sample["timestamp"]
                if previous_time is not None and sample_time - previous_time > separation:
                    if cluster:
                        clusters.append(cluster)
                    cluster = []
                cluster.append(sample)
                previous_time = sample_time
            if cluster:
                clusters.append(cluster)

            for cluster in clusters:
                closest = min(cluster, key=lambda item: (abs(item["orb"]), item["timestamp"]))
                closest_time = closest["timestamp"]
                event = {
                    "event_type": "declination_aspect",
                    "transit_body": body,
                    "natal_body": natal_body,
                    "aspect": aspect_type,
                    "orb": round(abs(closest["orb"]), 4),
                    "orb_limit": orb_limit,
                    "orb_units": "equatorial_declination_degrees",
                    # This is the closest scanned observation, not a claimed
                    # exact crossing; exact declination contacts are not yet
                    # root-refined by the detector.
                    "sample_time_utc": serialize_time(closest_time),
                    "timing_method": "closest_scanned_approach",
                    "date_basis": "sampled_position_within_declination_orb",
                    "date": closest_time.date().isoformat(),
                    "declination_window": {
                        "start": serialize_time(cluster[0]["timestamp"]),
                        "end": serialize_time(cluster[-1]["timestamp"]),
                        "basis": "sampled_positions_within_orb",
                    },
                    "sample_step_hours": step.total_seconds() / 3600.0,
                    "transit_declination": closest["transit_declination"],
                    "natal_declination": closest["natal_declination"],
                    "note": f"{body} {aspect_type.replace('_', ' ')} natal {natal_body}",
                    "declination_bias": closest["bias"],
                }
                events.append(event)
        return events

    def _transform_transit(self, raw_event: Dict[str, Any]) -> Optional[_Event]:
        # Timestamp refinement attaches provenance to this local copy only;
        # keep cached scan records immutable across reports.
        raw_event = dict(raw_event)
        # Filtering toggles
        transits_cfg = self.config.options_raw.get("transits") or {}
        if (
            self.config.filters.get("exclude_void_moon_windows")
            and raw_event.get("aspect") == "void_of_course"
        ):
            return None
        if (
            raw_event.get("event_type") == "lunar_phase"
            and transits_cfg.get("include_lunations", True) is False
        ):
            return None
        if raw_event.get("event_type") == "eclipse" and not transits_cfg.get(
            "include_eclipses", True
        ):
            return None
        if raw_event.get("event_type") == "station" and not transits_cfg.get(
            "include_stations", False
        ):
            return None
        if raw_event.get("event_type") == "ingress" and not transits_cfg.get(
            "include_ingresses", False
        ):
            return None

        if not self._can_meet_transit_strength_floor(raw_event):
            return None

        # Determine timestamp (refine if available)
        ts = self._timestamp_for(raw_event)
        if raw_event.get("event_type") in {"lunar_phase", "eclipse"}:
            return self._transform_contextual_sky_event(raw_event, ts)
        if raw_event.get("event_type") == "ingress":
            return self._transform_sign_ingress(raw_event, ts)

        declination_aspect = raw_event.get("event_type") == "declination_aspect"
        midpoint = raw_event.get("event_type") == "midpoint" or bool(raw_event.get("midpoint_of"))
        if declination_aspect:
            orb_limit = float(
                raw_event.get(
                    "orb_limit",
                    (self.config.declination_aspects or {}).get("orb_deg", 1.0),
                )
            )
        elif midpoint:
            orb_limit = float(
                raw_event.get("orb_limit", (self.config.midpoints or {}).get("orb", 1.5))
            )
        else:
            orb_limit = self.config.orb_table.resolve(
                raw_event.get("transit_body", ""),
                raw_event.get("natal_body"),
                _angle_name(raw_event.get("natal_body")),
            )
        if not math.isfinite(orb_limit) or orb_limit <= 0:
            return None
        orb = float(raw_event.get("orb", 0.0))
        applying = bool(raw_event.get("applying"))

        info = dict(raw_event)
        info["orb_limit"] = orb_limit
        zodiac_value = info.get("zodiac")
        if not zodiac_value:
            info["zodiac"] = (
                self.chart_input.get("zodiac", TROPICAL_ZODIAC) or TROPICAL_ZODIAC
            )

        precise = None if declination_aspect else self._precise_transit_geometry(raw_event, ts)
        measured_orb = None
        if precise:
            measured_orb = float(precise["orb"])
            orb = round(measured_orb, 2)
            if orb > orb_limit:
                return None
            applying = precise["applying"]
            info["phase"] = precise["phase"]
            info["transit_sign"] = precise["transit_sign"]
            info["natal_sign"] = precise["natal_sign"]
            info["transit_motion"] = precise["transit_motion"]
            info["orb"] = orb
            info["orb_limit"] = orb_limit
            info["transit_longitude"] = precise["transit_longitude"]
            info["natal_target_longitude"] = precise["natal_target_longitude"]
            info["applying"] = applying

            canonical_aspect = (
                aspects_svc.canonical_aspect(raw_event.get("aspect", ""))
                or raw_event.get("aspect", "")
            )
            base_score = _severity_score(
                canonical_aspect,
                orb,
                orb_limit,
                raw_event.get("transit_body", ""),
            )
            info["base_score"] = base_score
            if self._should_refresh_transit_note(raw_event):
                transit_body = raw_event.get("transit_body", "")
                natal_body = raw_event.get("natal_body", "")
                info["note"] = self._format_transit_note(
                    transit_body,
                    natal_body,
                    canonical_aspect,
                    orb,
                    applying,
                    info.get("zodiac", TROPICAL_ZODIAC),
                    precise["transit_sign"],
                    precise["natal_sign"],
                    base_score,
                )
        elif orb > orb_limit:
            # The raw scan uses the widest configured orb so it can discover
            # contacts with per-body and per-angle overrides. Some targets
            # (notably natal angles) cannot use the planet-only precision
            # helper above, so enforce their resolved limit here as well.
            return None

        # The option applies to measured transit-to-natal aspects. A source
        # phase is insufficient when the precise geometry could not be
        # checked, and an exact hit is retained regardless of which side of
        # the root a floating-point calculation lands on.
        if (
            self.config.applying_only
            and raw_event.get("event_type") in (None, "transit")
            and (precise is None or (not applying and measured_orb > 0.02))
        ):
            return None

        orb_strength = max(0.0, 1.0 - min(orb / max(orb_limit, 1e-6), 1.0))
        if orb_strength < float(self.config.filters.get("min_orb_strength", 0.0)):
            return None

        event = _Event(
            stream="transit",
            type=raw_event.get("event_type", "transit"),
            timestamp=ts,
            transit_body=raw_event.get("transit_body", ""),
            natal_body=raw_event.get("natal_body"),
            aspect=raw_event.get("aspect", ""),
            orb=orb,
            orb_limit=orb_limit,
            score=0.0,  # filled below
            applying=applying,
            tags=set(),
            info=info,
        )

        event.angle = _angle_name(event.natal_body)
        event.house_change = False

        motion_state = info.get("transit_motion") or raw_event.get("transit_motion")
        if motion_state:
            event.info["transit_motion"] = motion_state

        if event.type == "eclipse":
            event.tags.add("eclipse")
        if motion_state == "retrograde":
            event.tags.add("retrograde")
        if raw_event.get("midpoint_of"):
            event.tags.add("midpoint")
            event.info.setdefault("natal_point_type", "midpoint")
        if raw_event.get("event_type") == "declination_aspect":
            event.tags.add("declination")
        if event.house_change:
            event.tags.add("house_change")
        if event.angle:
            event.tags.add("angle")
        if raw_event.get("event_type") == "station":
            event.tags.add("station")
            if raw_event.get("station_phase") == "station_retrograde":
                event.tags.add("retrograde")
            event.info.setdefault("station_phase", raw_event.get("station_phase"))
        if raw_event.get("event_type") == "lunar_phase":
            event.tags.add(raw_event.get("phase_name", "lunar_phase"))

        score = self._score_event(event)
        if event.type == "station":
            # Station records are exact astronomical direction changes, not
            # orb-based aspects. Preserve them at the configured inclusion
            # floor so yearly reports can present the calculated station date.
            score = max(
                score,
                self.config.detection.min_strength,
                self.config.performance.early_drop_below_score,
            )
        if score < self.config.performance.early_drop_below_score:
            return None

        event.score = score
        event.canonical = self._canonical_payload(event)
        event.event_id = _build_event_id(event.canonical)

        return event

    def _transform_sign_ingress(
        self, raw_event: Dict[str, Any], ts: datetime
    ) -> Optional[_Event]:
        """A sign crossing is calendar context, not a natal or house contact."""
        ingress_info = raw_event.get("ingress_info") or {}
        info = dict(raw_event)
        info["natal_body"] = None
        info["natal_activation"] = False
        info["score_kind"] = "calendar_event_prominence"
        info["transit_sign"] = ingress_info.get("to_sign")
        info.setdefault("zodiac", self.chart_input.get("zodiac", TROPICAL_ZODIAC))
        event = _Event(
            stream="transit",
            type="ingress",
            timestamp=ts,
            transit_body=str(raw_event.get("transit_body") or ""),
            natal_body=None,
            aspect="ingress",
            orb=0.0,
            orb_limit=1.0,
            score=0.0,
            applying=False,
            tags=set(),
            info=info,
        )
        event.score = self._score_event(event)
        if event.score < self.config.performance.early_drop_below_score:
            return None
        event.canonical = self._canonical_payload(event)
        event.event_id = _build_event_id(event.canonical)
        return event

    def _transform_contextual_sky_event(
        self, raw_event: Dict[str, Any], ts: datetime
    ) -> Optional[_Event]:
        """Keep a lunation or eclipse separate from natal aspect scoring."""
        event_type = str(raw_event.get("event_type") or "")
        if event_type not in {"lunar_phase", "eclipse"}:
            return None
        info = dict(raw_event)
        info["natal_body"] = None
        info["natal_point_type"] = "event"
        info["natal_activation"] = False
        info["score_kind"] = "calendar_event_prominence"
        info.setdefault(
            "zodiac", self.chart_input.get("zodiac", TROPICAL_ZODIAC)
        )
        orb = float(raw_event.get("orb") or 0.0)
        if event_type == "lunar_phase":
            phase_info = raw_event.get("lunar_phase_info") or {}
            # These are the detection windows in detect_lunar_phase; unlike a
            # natal aspect orb, this is distance from the Sun-Moon phase.
            phase_name = str(raw_event.get("phase_name") or phase_info.get("phase_name") or "")
            orb_limit = 8.0 if phase_name in {"new_moon", "full_moon"} else 6.0
            if orb < 0 or orb > orb_limit:
                return None
            info["phase_orb_limit"] = orb_limit
            tags = {"calendar_context", "lunar_phase", phase_name or "lunar_phase"}
        else:
            orb = 0.0
            orb_limit = 1.0
            tags = {"calendar_context", "eclipse"}
        event = _Event(
            stream="transit",
            type=event_type,
            timestamp=ts,
            transit_body=str(raw_event.get("transit_body") or "Moon"),
            natal_body=None,
            aspect=str(raw_event.get("aspect") or event_type),
            orb=orb,
            orb_limit=orb_limit,
            score=0.0,
            applying=False,
            tags=tags,
            info=info,
        )
        event.score = self._score_event(event)
        if event.score < self.config.performance.early_drop_below_score:
            return None
        event.canonical = self._canonical_payload(event)
        event.event_id = _build_event_id(event.canonical)
        return event

    def _can_meet_transit_strength_floor(self, raw_event: Dict[str, Any]) -> bool:
        """Skip ordinary contacts whose best possible score is still too low.

        Orb and phase are deliberately treated as perfect here. A sampled
        contact may become exact during refinement, so its sampled orb alone
        cannot safely rule it out. Specialized events have separate score
        bonuses and continue through the normal calculation.
        """
        if (
            raw_event.get("event_type") not in (None, "transit")
            or raw_event.get("midpoint_of")
            or raw_event.get("natal_point_type") == "midpoint"
        ):
            return True

        scoring = self.config.scoring
        aspect_weight = scoring.aspect_weight.get(raw_event.get("aspect"), 0.5)
        planet_class = PLANET_CLASS.get(raw_event.get("transit_body"), "extras")
        planet_weight = scoring.planet_weight.get(planet_class, 0.4)
        angle = _angle_name(raw_event.get("natal_body"))
        angle_in_scope = bool(angle and angle in self.config.angle_targets)
        angle_bonus = scoring.angle_bonus if angle_in_scope else 0.0
        angle_weight = scoring.angle_weights.get(angle, 1.0) if angle_in_scope else 1.0
        try:
            factors = (
                aspect_weight,
                planet_weight,
                angle_bonus,
                angle_weight,
                scoring.applying_bonus,
                scoring.separating_penalty,
                self.config.detection.min_strength,
                self.config.performance.early_drop_below_score,
            )
            if not all(math.isfinite(value) for value in factors) or angle_weight < 0:
                return True
            phase_bonus = max(
                0.0,
                scoring.applying_bonus,
                scoring.separating_penalty if not self.config.applying_only else 0.0,
            )
            maximum_score = (
                max(0.0, aspect_weight * planet_weight)
                + max(0.0, angle_bonus)
            ) * angle_weight + phase_bonus
            if not math.isfinite(maximum_score):
                return True
        except (TypeError, ValueError, OverflowError):
            return True

        score_floor = max(
            self.config.detection.min_strength,
            self.config.performance.early_drop_below_score,
        )
        return maximum_score >= score_floor

    def _transit_bodies(self, node_name: str) -> Sequence[str]:
        from . import ephem as ephem_svc

        transits_cfg = self.config.options_raw.get("transits") or {}
        # The public yearly request exposes ``transit_bodies`` at the top
        # level, while advanced callers may supply ``transits.bodies``.
        # Honor both, with the advanced nested setting taking precedence.
        raw_bodies = (
            transits_cfg.get("bodies")
            or self.config.options_raw.get("transit_bodies")
            or list(WESTERN_YEARLY_TRANSIT_BODIES)
        )
        bodies = [raw_bodies] if isinstance(raw_bodies, str) else list(raw_bodies)
        node_aliases = {"truenode", "meannode"}
        supported = {
            name.casefold(): name
            for name in (*ephem_svc.BODIES.keys(), *ephem_svc.EXTRA_BODIES.keys(), "MeanNode")
        }

        def canonical_body(name: Any) -> str:
            raw = str(name or "").strip()
            token = raw.casefold().replace("_", "").replace(" ", "")
            if token in node_aliases:
                return node_name
            canonical = supported.get(raw.casefold())
            if canonical is None:
                valid = ", ".join(sorted(supported.values()))
                raise ValueError(
                    f"Unsupported yearly transit body '{raw}'. Supported bodies: {valid}."
                )
            return canonical

        bodies = [canonical_body(name) for name in bodies]
        raw_bodies_extras = transits_cfg.get("bodies_extras") or []
        if isinstance(raw_bodies_extras, str):
            raw_bodies_extras = [raw_bodies_extras]
        bodies_extras = [canonical_body(name) for name in raw_bodies_extras]
        if node_name and node_name not in bodies:
            bodies.append(node_name)
        resolved = []
        for name in bodies + bodies_extras:
            if name and name not in resolved:
                resolved.append(name)

        transits_cfg = self.config.options_raw.setdefault("transits", {})
        transits_cfg["bodies"] = list(resolved)
        transits_cfg["bodies_resolved"] = list(resolved)
        if bodies_extras:
            transits_cfg["bodies_extras_resolved"] = list(bodies_extras)

        return resolved

    def _natal_positions_cached(self) -> Dict[str, Dict[str, float]]:
        if self._natal_cache is None:
            try:
                self._natal_cache = _natal_positions(self.chart_input)
            except ModuleNotFoundError:
                self._meta_warnings.append("ephem_unavailable")
                self._natal_cache = {}
        return self._natal_cache

    def _birth_time_longitude_spreads(self) -> Dict[str, float]:
        cached = getattr(self, "_birth_time_spread_cache", None)
        if cached is None:
            cached = _birth_time_longitude_spreads(self.chart_input)
            self._birth_time_spread_cache = cached
        return cached

    def _natal_declinations(self) -> Dict[str, float]:
        if self._natal_decl_cache is None:
            from . import ephem as ephem_svc

            sidereal = self.chart_input.get("system") == "vedic"
            ayanamsha = (
                (self.chart_input.get("options") or {}).get("ayanamsha")
                if sidereal else None
            )
            natal = ephem_svc.positions_ecliptic(
                _jd_for_birth(self.chart_input),
                sidereal=sidereal,
                ayanamsha=ayanamsha or "lahiri",
                lunar_node=self.config.node_type,
                include_declination=True,
            )
            self._natal_decl_cache = {
                body: float(values["decl"])
                for body, values in natal.items()
                if values is not None
                and values.get("decl") is not None
                and math.isfinite(float(values["decl"]))
            }
        return self._natal_decl_cache

    def _timestamp_for(self, raw_event: Dict[str, Any]) -> datetime:
        event_type = str(raw_event.get("event_type") or "").casefold()
        exact = raw_event.get("exact_hit_time_utc")

        def mark(method: str, basis: str, *, exact_contact: bool = False) -> None:
            raw_event["resolved_timing_method"] = method
            raw_event["resolved_date_basis"] = basis
            raw_event["exact_contact_verified"] = exact_contact

        # Ordinary transit aspect times are accepted only when the scanner
        # explicitly marks a root solved from ephemeris positions. Older
        # cached values may contain the former linear estimate, so recompute
        # those rather than trusting the presence of the timestamp alone.
        if exact and event_type in {"", "transit"} and (
            raw_event.get("timing_method") == "verified_exact_crossing"
            and raw_event.get("date_basis") == "verified_exact_aspect_crossing"
        ):
            try:
                dt = datetime.fromisoformat(exact.replace("Z", "+00:00"))
                if dt.tzinfo is not None and dt.utcoffset() is not None:
                    geometry = self._precise_transit_geometry(raw_event, dt)
                    if geometry and math.isfinite(geometry["orb"]) and geometry["orb"] <= 1e-4:
                        mark("verified_exact_crossing", "verified_exact_aspect_crossing", exact_contact=True)
                        return dt.astimezone(self._tzinfo)
            except (AttributeError, TypeError, ValueError):
                pass

        # Midpoint records mark a hit exact only when the sampled geometry was
        # already within numerical tolerance. Other event streams have their
        # own calculated timestamps (eclipse peak, station, ingress), but they
        # are not transit-to-natal exact contacts for Section 04's wording.
        if exact and event_type == "midpoint" and raw_event.get("contact_timing") != "sampled_within_orb":
            try:
                dt = datetime.fromisoformat(exact.replace("Z", "+00:00"))
                target = float(raw_event.get("natal_target_longitude"))
                if dt.tzinfo is not None and dt.utcoffset() is not None and math.isfinite(target):
                    position = self._positions_at(dt.astimezone(UTC)).get(raw_event.get("transit_body"))
                    if position and position.get("lon") is not None:
                        separation = aspects_svc._angle_diff(float(position["lon"]), target)
                        if math.isfinite(separation) and separation <= 1e-4:
                            mark("verified_exact_geometry", "verified_exact_midpoint_contact", exact_contact=True)
                            return dt.astimezone(self._tzinfo)
            except (AttributeError, TypeError, ValueError):
                pass
        if exact and event_type not in {"", "transit", "midpoint"}:
            try:
                dt = datetime.fromisoformat(exact.replace("Z", "+00:00"))
                mark("calculated_event_timestamp", "calculated_event_time")
                return dt.astimezone(self._tzinfo)
            except (AttributeError, TypeError, ValueError):
                pass

        if self.config.detection.refine_exact and event_type in {"", "transit"}:
            refined = self._refine_exact_timestamp(raw_event)
            if refined is not None:
                raw_event["exact_hit_time_utc"] = refined.astimezone(UTC).isoformat().replace("+00:00", "Z")
                raw_event["timing_method"] = "verified_exact_crossing"
                raw_event["date_basis"] = "verified_exact_aspect_crossing"
                mark("verified_exact_crossing", "verified_exact_aspect_crossing", exact_contact=True)
                return refined

        if event_type in {"", "transit", "midpoint"}:
            # Do not let a legacy, unverified estimate survive in the
            # month-bucket payload or be consumed by another section.
            raw_event.pop("exact_hit_time_utc", None)
        sampled = raw_event.get("sample_time_utc")
        if sampled:
            try:
                dt = datetime.fromisoformat(sampled.replace("Z", "+00:00"))
                mark("sampled_within_orb", "sampled_position_within_orb")
                return dt.astimezone(self._tzinfo)
            except ValueError:
                pass
        date_str = raw_event.get("date")
        if date_str:
            dt = datetime.fromisoformat(f"{date_str}T12:00:00+00:00")
        else:
            dt = datetime(self.config.year, 1, 1, tzinfo=UTC)
        mark("sampled_within_orb", "sampled_date_fallback")
        return dt.astimezone(self._tzinfo)

    def _refine_exact_timestamp(self, raw_event: Dict[str, Any]) -> Optional[datetime]:
        transit_body = raw_event.get("transit_body")
        natal_body = raw_event.get("natal_body")
        aspect_name = raw_event.get("aspect")
        date_str = raw_event.get("date")
        if not (transit_body and aspect_name and date_str):
            return None
        canonical_aspect = aspects_svc.canonical_aspect(aspect_name)
        aspect_angle = aspects_svc.MAJOR.get(canonical_aspect)
        if aspect_angle is None:
            return None
        natal_positions = self._natal_positions_cached()
        if natal_body:
            natal = natal_positions.get(natal_body)
        else:
            natal = None
        if natal is None and _angle_name(natal_body):
            # The natal cache contains planetary longitudes, not chart angles.
            # Transit records carry the angle longitude calculated from the
            # supplied birth chart; use that fixed target to solve the actual
            # crossing instead of leaving angle contacts as daily samples.
            target_longitude = raw_event.get("natal_target_longitude")
            try:
                target_longitude = float(target_longitude)
            except (TypeError, ValueError, OverflowError):
                target_longitude = None
            if target_longitude is not None and math.isfinite(target_longitude):
                natal = {"lon": target_longitude % 360.0}
        if natal is None:
            return None
        sampled = raw_event.get("sample_time_utc")
        if sampled:
            try:
                approx = datetime.fromisoformat(sampled.replace("Z", "+00:00")).astimezone(UTC)
            except (AttributeError, TypeError, ValueError):
                approx = datetime.fromisoformat(f"{date_str}T12:00:00+00:00")
        else:
            approx = datetime.fromisoformat(f"{date_str}T12:00:00+00:00")
        positions = self._positions_at(approx)
        transit = positions.get(transit_body)
        if not transit:
            return None

        def longitude_at(when: datetime) -> Optional[float]:
            position = self._positions_at(when).get(transit_body)
            return float(position["lon"]) if position else None

        exact_iso = _calculate_exact_hit_time(
            transit.get("lon", 0.0),
            transit.get("speed_lon", 0.0),
            natal.get("lon", 0.0),
            aspect_angle,
            approx,
            position_at=longitude_at,
        )
        if not exact_iso:
            return None
        try:
            dt = datetime.fromisoformat(exact_iso.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt.astimezone(self._tzinfo)

    def _precise_transit_geometry(
        self, raw_event: Dict[str, Any], ts_local: datetime
    ) -> Optional[Dict[str, Any]]:
        if raw_event.get("event_type") not in (None, "transit"):
            return None
        transit_body = raw_event.get("transit_body")
        natal_body = raw_event.get("natal_body")
        if not transit_body or not natal_body or natal_body == "—":
            return None
        canonical_aspect = aspects_svc.canonical_aspect(raw_event.get("aspect", ""))
        aspect_angle = aspects_svc.MAJOR.get(canonical_aspect)
        if aspect_angle is None:
            return None
        natal_positions = self._natal_positions_cached()
        natal = natal_positions.get(natal_body)
        if natal is None and _angle_name(natal_body):
            # The transit scanner includes the calculated natal angle
            # longitude on each contact. The planet-only natal cache does
            # not include angles, but applying_only must still be able to
            # classify these measured contacts.
            target_lon = raw_event.get("natal_target_longitude")
            if isinstance(target_lon, (int, float)) and math.isfinite(target_lon):
                natal = {"lon": float(target_lon)}
        if not natal:
            return None
        dt_utc = ts_local.astimezone(UTC)
        positions = self._positions_at(dt_utc)
        transit = positions.get(transit_body)
        if not transit:
            return None
        diff = aspects_svc._angle_diff(transit.get("lon", 0.0), natal.get("lon", 0.0))
        orb = abs(diff - aspect_angle)
        transit_lon = float(transit.get("lon", 0.0))
        natal_lon = float(natal.get("lon", 0.0))
        # The natal target is fixed. For two-sided aspects, choose the branch
        # actually approached by the transiting body (e.g. 90 or 270 degrees).
        directed_angle = aspect_angle
        if aspect_angle not in (0.0, 180.0):
            forward = abs(_signed_angle_diff(transit_lon, natal_lon + aspect_angle))
            reverse = abs(_signed_angle_diff(transit_lon, natal_lon - aspect_angle))
            if reverse < forward:
                directed_angle = (360.0 - aspect_angle) % 360.0
        applying = is_applying(
            transit_lon,
            float(transit.get("speed_lon", 0.0)),
            natal_lon,
            0.0,
            directed_angle,
        )
        return {
            "orb": orb,
            "applying": applying,
            "phase": "applying" if applying else "separating",
            "transit_sign": sign_name_from_lon(transit.get("lon", 0.0)),
            "natal_sign": sign_name_from_lon(natal.get("lon", 0.0)),
            "transit_motion": "retrograde"
            if transit.get("speed_lon", 0.0) < 0
            else "direct",
            "transit_longitude": float(transit.get("lon", 0.0)) % 360.0,
            "natal_target_longitude": float(natal.get("lon", 0.0)) % 360.0,
        }

    def _positions_at(self, dt_utc: datetime) -> Dict[str, Dict[str, float]]:
        key = dt_utc.isoformat()
        cached = self._precise_position_cache.get(key)
        if cached is None:
            ayan = None
            if self.chart_input.get("system") == "vedic":
                ayan = (self.chart_input.get("options") or {}).get("ayanamsha")
            from . import ephem as ephem_svc
            transits_cfg = self.config.options_raw.get("transits") or {}
            configured_bodies = (
                transits_cfg.get("bodies_resolved")
                or transits_cfg.get("bodies")
                or self.config.options_raw.get("transit_bodies")
                or []
            )
            extra_bodies = tuple(
                body for body in configured_bodies
                if body in ephem_svc.EXTRA_BODIES
            )
            cached = _transit_positions_for_node(
                dt_utc, self.chart_input.get("system", "western"),
                ayan, self.config.node_type, extra_bodies=extra_bodies,
            )
            self._precise_position_cache[key] = cached
        return cached

    @staticmethod
    def _should_refresh_transit_note(raw_event: Dict[str, Any]) -> bool:
        if raw_event.get("event_type") not in (None, "transit"):
            return False
        natal_body = raw_event.get("natal_body")
        transit_body = raw_event.get("transit_body")
        return bool(natal_body and transit_body and natal_body != "—")

    @staticmethod
    def _format_transit_note(
        transit_body: str,
        natal_body: str,
        aspect_name: str,
        orb: float,
        applying: bool,
        zodiac: str,
        transit_sign: str,
        natal_sign: str,
        base_score: float,
    ) -> str:
        interpretive = _interpretive_note(
            transit_body,
            natal_body,
            aspect_name,
            base_score,
        )
        phase_label = "applying" if applying else "separating"
        return (
            f"{interpretive} The aspect is {phase_label}, with an orb of {orb:.2f} degrees. "
            f"Transit {transit_body} is in {transit_sign} ({zodiac}); "
            f"natal {natal_body} is in {natal_sign} ({zodiac})."
        )

    # ------------------------------------------------------------------
    # Additional streams
    # ------------------------------------------------------------------

    def _build_progressions(self) -> List[_Event]:
        secondary_enabled = bool(self.config.progressions.get("secondary"))
        solar_arc_enabled = bool(self.config.progressions.get("solar_arc"))
        if not (secondary_enabled or solar_arc_enabled):
            return []
        if progressions_svc is None:
            self._meta_warnings.append("progressions_unavailable")
            return []
        from . import ephem as ephem_svc

        natal_jd = progressions_svc.natal_julian_day(self.chart_input)
        natal_raw = ephem_svc.positions_ecliptic(
            natal_jd, lunar_node=self.config.node_type
        )
        planet_names = (
            "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
            "Uranus", "Neptune", "Pluto",
        )
        natal_positions = {
            name: float(natal_raw[name]["lon"])
            for name in planet_names if name in natal_raw
        }
        precision = str(self.chart_input.get("birth_time_precision") or "not_specified").casefold()

        def orb_setting(key: str) -> float:
            value = float(self.config.progressions.get(key, 1.0))
            if not math.isfinite(value) or not 0.0 < value <= 3.0:
                raise ValueError(f"progressions.{key} must be greater than 0 and at most 3 degrees")
            return value

        secondary_orb = orb_setting("orb_deg") if secondary_enabled else None
        solar_orb = orb_setting("solar_arc_orb_deg") if solar_arc_enabled else None
        time_spreads = self._birth_time_longitude_spreads()

        def time_sensitive_point_reliable(name: str, orb_limit: float) -> bool:
            spread = time_spreads.get(name, math.inf)
            return math.isfinite(spread) and spread <= (orb_limit / 2.0) + 1e-9

        def targets_for_orb(orb_limit: float) -> Dict[str, float]:
            targets = {
                name: longitude for name, longitude in natal_positions.items()
                if name != "Moon"
            }
            if "Moon" in natal_positions and time_sensitive_point_reliable("Moon", orb_limit):
                targets["Moon"] = natal_positions["Moon"]
            if houses_svc is not None and self.config.angle_targets:
                try:
                    place = self.chart_input.get("place") or {}
                    natal_houses = houses_svc.houses(
                        natal_jd, float(place["lat"]), float(place["lon"]),
                        _chart_house_system(self.chart_input),
                    )
                    asc = float(natal_houses["asc"]) % 360.0
                    mc = float(natal_houses["mc"]) % 360.0
                    # Opposite ends of each axis describe the same crossing;
                    # retain one requested end if its birth-time spread fits
                    # within half the progression orb.
                    requested_angles = set(self.config.angle_targets)
                    if "ASC" in requested_angles and time_sensitive_point_reliable("Ascendant", orb_limit):
                        targets["Ascendant"] = asc
                    elif "DSC" in requested_angles and time_sensitive_point_reliable("Ascendant", orb_limit):
                        targets["Descendant"] = (asc + 180.0) % 360.0
                    if "MC" in requested_angles and time_sensitive_point_reliable("Midheaven", orb_limit):
                        targets["Midheaven"] = mc
                    elif "IC" in requested_angles and time_sensitive_point_reliable("Midheaven", orb_limit):
                        targets["IC"] = (mc + 180.0) % 360.0
                except (KeyError, RuntimeError, TypeError, ValueError, OverflowError):
                    self._meta_warnings.append("progressed_angles_unavailable")
            return targets

        secondary_targets = targets_for_orb(secondary_orb) if secondary_orb is not None else {}
        solar_targets = targets_for_orb(solar_orb) if solar_orb is not None else {}

        requested_aspects = (self.config.options_raw.get("aspects") or {}).get("types")
        if requested_aspects is None:
            requested_aspects = ("conjunction", "opposition", "square", "trine", "sextile")
        aspects = []
        for requested in requested_aspects:
            canonical = aspects_svc.canonical_aspect(requested)
            angle = aspects_svc.MAJOR.get(canonical)
            if angle is not None and canonical not in {name for name, _ in aspects}:
                aspects.append((canonical, float(angle)))
        if not aspects or not (secondary_targets or solar_targets):
            return []

        # Year boundaries and displayed windows use the report's timezone.
        start_jd = ephem_svc.to_jd_utc(
            f"{self.config.year:04d}-01-01", "00:00:00", self._tzinfo.key
        )
        end_jd = ephem_svc.to_jd_utc(
            f"{self.config.year + 1:04d}-01-01", "00:00:00", self._tzinfo.key
        )
        progressed_cache: Dict[float, Dict[str, Dict[str, float]]] = {}

        def progressed_at(jd: float) -> Dict[str, Dict[str, float]]:
            if jd not in progressed_cache:
                progressed_cache[jd] = progressions_svc.progressed_positions_at(
                    self.chart_input, jd, natal_jd=natal_jd,
                )
            return progressed_cache[jd]

        events: List[_Event] = []

        def add_contacts(method: str, contacts: List[Dict[str, Any]], orb_limit: float) -> None:
            for contact in contacts:
                when_utc = progressions_svc.datetime_from_julian_day(contact["when_jd"])
                moving = contact["moving_body"]
                target = contact["natal_body"]
                exact = contact["contact_timing"] == "calculated_exact"
                info = {
                    "note": (
                        f"{'Secondary progressed' if method == 'progression' else 'Solar arc directed'} "
                        f"{moving} {contact['aspect']} natal {target}; "
                        f"{'calculated exact contact' if exact else 'closest daily approach within the selected orb'}"
                    ),
                    "method": "secondary_progression" if method == "progression" else "solar_arc_direction",
                    "contact_timing": contact["contact_timing"],
                    "phase": "exact" if exact else "closest_approach",
                    "window_start_date": progressions_svc.datetime_from_julian_day(
                        contact["window_start_jd"]
                    ).astimezone(self._tzinfo).date().isoformat(),
                    "window_end_date": progressions_svc.datetime_from_julian_day(
                        contact["window_end_jd"]
                    ).astimezone(self._tzinfo).date().isoformat(),
                    "transit_longitude": contact["moving_longitude"],
                    "natal_target_longitude": contact["natal_target_longitude"],
                    "orb_limit": orb_limit,
                    "natal_point_type": "angle" if _angle_name(target) else "planet",
                    "birth_time_precision": precision,
                    "natal_julian_day": natal_jd,
                    "progressed_julian_day": progressions_svc.progressed_julian_day(
                        natal_jd, contact["when_jd"]
                    ),
                    "zodiac": TROPICAL_ZODIAC,
                }
                if exact:
                    info["exact_hit_time_utc"] = when_utc.isoformat().replace("+00:00", "Z")
                if method == "solar_arc":
                    sun = progressed_at(contact["when_jd"]).get("Sun")
                    if sun is None:
                        continue
                    info["solar_arc_degrees"] = progressions_svc.solar_arc_degrees(
                        solar_targets["Sun"], sun["lon"]
                    )
                event = _Event(
                    stream="progressed", type=method,
                    timestamp=when_utc.astimezone(self._tzinfo),
                    transit_body=moving, natal_body=target,
                    aspect=contact["aspect"], orb=round(float(contact["orb"]), 3),
                    orb_limit=orb_limit, score=0.0, applying=False,
                    tags={"progressed"} | ({"solar_arc"} if method == "solar_arc" else set()),
                    info=info,
                    angle=_angle_name(target),
                )
                event.score = self._score_event(event)
                if event.score < self.config.performance.early_drop_below_score:
                    continue
                event.canonical = self._canonical_payload(event)
                event.event_id = _build_event_id(event.canonical)
                events.append(event)

        if secondary_enabled and secondary_targets and secondary_orb is not None:
            secondary_bodies = (
                "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
            )
            if not time_sensitive_point_reliable("Moon", secondary_orb):
                secondary_bodies = tuple(body for body in secondary_bodies if body != "Moon")
            def secondary_positions(jd: float) -> Dict[str, float]:
                positions = progressed_at(jd)
                return {body: positions[body]["lon"] for body in secondary_bodies if body in positions}
            contacts = progressions_svc.scan_direction_contacts(
                start_jd, end_jd, secondary_bodies, secondary_targets, aspects,
                secondary_orb, secondary_positions, skip_self_conjunction=True,
            )
            add_contacts("progression", contacts, secondary_orb)

        if solar_arc_enabled and solar_orb is not None and "Sun" in solar_targets:
            directed_natal = {
                name: longitude for name, longitude in solar_targets.items()
                if name in planet_names or _angle_name(name)
            }
            def solar_arc_positions(jd: float) -> Dict[str, float]:
                sun = progressed_at(jd).get("Sun")
                if sun is None:
                    return {}
                arc = progressions_svc.solar_arc_degrees(solar_targets["Sun"], sun["lon"])
                return {name: (longitude + arc) % 360.0 for name, longitude in directed_natal.items()}
            contacts = progressions_svc.scan_direction_contacts(
                start_jd, end_jd, tuple(directed_natal), solar_targets, aspects,
                solar_orb, solar_arc_positions, skip_self_conjunction=True,
            )
            add_contacts("solar_arc", contacts, solar_orb)

        return events

    def _build_solar_return(self) -> List[_Event]:
        if not self.config.solar_return.get("enabled"):
            return []
        loc = self.config.solar_return.get("location") or self.chart_input.get("place", {})
        natal_positions = self._natal_positions_cached()
        sun_natal = natal_positions.get("Sun")
        if not sun_natal:
            return []

        sr_dt = self._solve_solar_return_time(sun_natal["lon"], loc)
        if sr_dt is None:
            return []

        location_tz = _resolve_timezone(
            loc.get("tz"), self.config.tz_resolution, self._meta_warnings
        ) or self._tzinfo
        sr_local = sr_dt.astimezone(location_tz)
        sr_display = sr_local.astimezone(self._tzinfo)

        info = {
            "note": "Solar return snapshot",
            "location": loc,
            "exact_local": sr_local.isoformat(),
            "zodiac": self.chart_input.get("zodiac", TROPICAL_ZODIAC) or TROPICAL_ZODIAC,
        }

        events: List[_Event] = []
        main_event = _Event(
            stream="solar_return",
            type="solar_return",
            timestamp=sr_display,
            transit_body="Sun",
            natal_body="Sun",
            aspect="solar_return",
            orb=0.0,
            orb_limit=1.0,
            score=0.85,
            applying=True,
            tags={"solar_return"},
            info=info,
        )
        main_event.score = self._score_event(main_event)
        main_event.canonical = self._canonical_payload(main_event)
        main_event.event_id = _build_event_id(main_event.canonical)
        events.append(main_event)

        aspects_cfg = self.config.options_raw.get("aspects") or {}
        aspect_types = aspects_cfg.get("types") or list(aspects_svc.MAJOR.keys())
        ayan = None
        if self.chart_input.get("system") == "vedic":
            ayan = (self.chart_input.get("options") or {}).get("ayanamsha")
        sr_positions = _transit_positions_for_node(
            sr_dt.astimezone(UTC), self.chart_input.get("system", "western"),
            ayan, self.config.node_type,
        )

        for body, pos in sr_positions.items():
            for natal_body, natal in natal_positions.items():
                for aspect_name in aspect_types:
                    canonical = aspects_svc.canonical_aspect(aspect_name)
                    aspect_angle = aspects_svc.MAJOR.get(canonical)
                    if aspect_angle is None:
                        continue
                    orb_limit = self.config.orb_table.resolve(
                        body, natal_body, _angle_name(natal_body)
                    )
                    diff = aspects_svc._angle_diff(pos["lon"], natal["lon"])
                    orb = abs(diff - aspect_angle)
                    if orb > orb_limit:
                        continue
                    ev = _Event(
                        stream="solar_return",
                        type="solar_return_aspect",
                        timestamp=sr_display,
                        transit_body=body,
                        natal_body=natal_body,
                        aspect=canonical,
                        orb=round(orb, 2),
                        orb_limit=orb_limit,
                        score=0.0,
                        applying=pos.get("speed_lon", 0.0) >= natal.get("speed_lon", 0.0),
                        tags={"solar_return"},
                        info={
                            "note": f"Solar return {body} {canonical} {natal_body}",
                            "orb": round(orb, 2),
                        },
                    )
                    ev.score = self._score_event(ev)
                    if ev.score < self.config.performance.early_drop_below_score:
                        continue
                    ev.canonical = self._canonical_payload(ev)
                    ev.event_id = _build_event_id(ev.canonical)
                    events.append(ev)

        return events

    def _solve_solar_return_time(
        self, target_lon: float, location: Dict[str, Any]
    ) -> Optional[datetime]:
        """Return a solar return only after bracketing and solving its crossing."""
        birth_date = self.chart_input.get("date")
        if not birth_date:
            return None
        try:
            year = self.config.year
            month = int(birth_date.split("-")[1])
            day = int(birth_date.split("-")[2])
            anchor_day = min(day, calendar.monthrange(year, month)[1])
            target_longitude = float(target_lon) % 360.0
        except (ValueError, IndexError, TypeError, OverflowError):
            return None
        if not math.isfinite(target_longitude):
            return None
        tz_name = (
            location.get("tz")
            or self.config.timezone
            or self.chart_input.get("place", {}).get("tz", "UTC")
        )
        tz = _resolve_timezone(tz_name, self.config.tz_resolution) or ZoneInfo("UTC")
        anniversary = datetime(year, month, anchor_day, 0, tzinfo=tz)
        # The return can precede or follow the local calendar anniversary by
        # about a day because the natal longitude is an instant, not a date.
        start = (anniversary - timedelta(days=3)).astimezone(UTC)
        end = (anniversary + timedelta(days=4)).astimezone(UTC)
        system = self.chart_input.get("system", "western")
        ayan = None
        if system == "vedic":
            ayan = (self.chart_input.get("options") or {}).get("ayanamsha")

        def diff_at(dt: datetime) -> Optional[float]:
            sun_pos = _transit_positions_for_node(
                dt, system, ayan, self.config.node_type,
            ).get("Sun")
            if not sun_pos:
                return None
            difference = _signed_angle_diff(float(sun_pos["lon"]), target_longitude)
            return difference if math.isfinite(difference) else None

        step = timedelta(hours=6)
        previous_dt: Optional[datetime] = None
        previous_diff: Optional[float] = None
        bracket: Optional[Tuple[datetime, datetime, float]] = None
        dt = start
        while dt <= end:
            current_diff = diff_at(dt)
            if current_diff is None:
                previous_dt = None
                previous_diff = None
                dt += step
                continue
            if abs(current_diff) <= 1e-9:
                return dt
            if (
                previous_dt is not None
                and previous_diff is not None
                and previous_diff * current_diff < 0.0
                and abs(previous_diff - current_diff) < 180.0
            ):
                bracket = (previous_dt, dt, previous_diff)
                break
            previous_dt = dt
            previous_diff = current_diff
            dt += step

        if bracket is None:
            self._meta_warnings.append("solar_return_crossing_not_found")
            return None

        left, right, diff_left = bracket
        for _ in range(40):
            middle = left + (right - left) / 2
            diff_middle = diff_at(middle)
            if diff_middle is None:
                self._meta_warnings.append("solar_return_crossing_unavailable")
                return None
            if abs(diff_middle) <= 1e-8:
                return middle
            if (right - left).total_seconds() <= 1.0:
                if abs(diff_middle) <= 1e-4:
                    return middle
                self._meta_warnings.append("solar_return_crossing_not_verified")
                return None
            if diff_left * diff_middle < 0.0:
                right = middle
            else:
                left = middle
                diff_left = diff_middle

        candidate = left + (right - left) / 2
        residual = diff_at(candidate)
        if residual is not None and abs(residual) <= 1e-4:
            return candidate
        self._meta_warnings.append("solar_return_crossing_not_verified")
        return None

    def _house_contours(self) -> List[_Event]:
        if not self.config.houses.get("track_entries") and not self.config.houses.get("track_exits"):
            return []
        if not self.chart_input.get("time_known", True):
            return []
        if houses_svc is None:
            self._meta_warnings.append("houses_unavailable")
            return []

        house_system = _chart_house_system(self.chart_input)
        if house_system not in SUPPORTED_HOUSES:
            return []

        try:
            jd = _jd_for_birth(self.chart_input)
        except ModuleNotFoundError:
            self._meta_warnings.append("ephem_unavailable")
            return []
        houses_data = houses_svc.houses(
            jd,
            self.chart_input["place"]["lat"],
            self.chart_input["place"]["lon"],
            house_system,
        )
        cusp_values = list(houses_data.get("cusps", []))
        events: List[_Event] = []

        # Build simple entry snapshot for metadata purposes.
        info = {
            "note": "House blueprint established",
            "cusps": houses_data,
            "zodiac": self.chart_input.get("zodiac", TROPICAL_ZODIAC) or TROPICAL_ZODIAC,
        }
        ts = datetime(self.config.year, 1, 1, tzinfo=UTC).astimezone(self._tzinfo)
        blueprint = _Event(
            stream="houses",
            type="house_blueprint",
            timestamp=ts,
            transit_body="Ascendant",
            natal_body=None,
            aspect="house_setup",
            orb=0.0,
            orb_limit=1.0,
            # This is a static chart-structure reference, not a timed
            # transition. It must not inherit the house-change event bonus.
            score=0.0,
            applying=True,
            tags={"houses"},
            info={**info, "score_kind": "structural_context", "raw_score": 0.0,
                  "ranking_score": 0.0},
        )
        blueprint.canonical = self._canonical_payload(blueprint)
        blueprint.event_id = _build_event_id(blueprint.canonical)
        events.append(blueprint)

        track_entries = bool(self.config.houses.get("track_entries"))
        track_exits = bool(self.config.houses.get("track_exits"))
        if not (track_entries or track_exits):
            return events

        step_hours = max(1, self.config.detection.scan_step_hours)
        ayan = None
        if self.chart_input.get("system") == "vedic":
            ayan = (self.chart_input.get("options") or {}).get("ayanamsha")

        node_name = "TrueNode" if self.config.node_type == "true" else "MeanNode"
        bodies = self._transit_bodies(node_name)
        start = datetime(self.config.year, 1, 1, tzinfo=UTC)
        end = datetime(self.config.year + 1, 1, 1, tzinfo=UTC)
        step = timedelta(hours=step_hours)
        system = self.chart_input.get("system", "western")
        # Keep this cache inside one house-tracking calculation. Each timestamp's
        # position map covers every tracked body, but no other report can reuse it.
        position_cache: Dict[datetime, Dict[str, Dict[str, float]]] = {}

        for body in bodies:
            prev_house: Optional[int] = None
            prev_dt: Optional[datetime] = None
            dt = start
            while dt <= end:
                positions = position_cache.get(dt)
                if positions is None:
                    positions = _transit_positions_for_node(
                        dt, system, ayan, self.config.node_type,
                    )
                    position_cache[dt] = positions
                pos = positions.get(body)
                if not pos:
                    dt += step
                    continue
                house_num = house_of(pos["lon"], cusp_values)
                if prev_house is None:
                    prev_house = house_num
                    prev_dt = dt
                    dt += step
                    continue
                if house_num != prev_house and prev_dt is not None:
                    change_dt = _refine_house_crossing(
                        prev_dt,
                        dt,
                        body,
                        house_num,
                        cusp_values,
                        system,
                        ayan,
                        lunar_node=self.config.node_type,
                    ).astimezone(self._tzinfo)
                    info = {
                        "note": f"{body} moves from house {prev_house} to {house_num}",
                        "from_house": prev_house,
                        "to_house": house_num,
                        "zodiac": self.chart_input.get("zodiac", TROPICAL_ZODIAC)
                        or TROPICAL_ZODIAC,
                    }
                    event = _Event(
                        stream="houses",
                        type="house_change",
                        timestamp=change_dt,
                        transit_body=body,
                        natal_body=None,
                        aspect="house_change",
                        orb=0.0,
                        orb_limit=1.0,
                        score=0.0,
                        applying=True,
                        tags={"houses", "house_change"},
                        info=info,
                        house=str(house_num),
                        house_change=True,
                    )
                    event.score = self._score_event(event)
                    if event.score >= self.config.performance.early_drop_below_score:
                        event.canonical = self._canonical_payload(event)
                        event.event_id = _build_event_id(event.canonical)
                        events.append(event)
                    prev_house = house_num
                    prev_dt = dt
                else:
                    prev_house = house_num
                    prev_dt = dt
                dt += step

        return events

    # ------------------------------------------------------------------
    # Scoring & canonical payloads
    # ------------------------------------------------------------------

    def _score_event(self, event: _Event) -> float:
        if event.type == "house_blueprint":
            # Structural house metadata has no event strength and should not
            # enter dated-event ranking or receive a transition bonus/floor.
            event.score = 0.0
            event.info["score_kind"] = "structural_context"
            event.info["raw_score"] = 0.0
            event.info["ranking_score"] = 0.0
            event.info["score_breakdown"] = {"score_kind": "structural_context"}
            return 0.0
        if event.type == "ingress":
            # A sign ingress has no aspect orb or natal target. Its modest
            # prominence is independent of the separate house-entry bonus.
            try:
                weight = float(self.config.scoring.planet_weight.get(
                    PLANET_CLASS.get(event.transit_body, "extras"), 0.4
                ))
            except (TypeError, ValueError, OverflowError):
                weight = 0.0
            if not math.isfinite(weight):
                weight = 0.0
            normalized = min(1.0, max(0.0, weight) / 1.2)
            score = round(0.35 + 0.20 * normalized, 4)
            event.info["score_breakdown"] = {
                "score_kind": "calendar_event_prominence",
                "planet_weight": weight,
                "contextual_score": score,
            }
            event.info["raw_score"] = score
            event.info["ranking_score"] = score
            return score
        if event.type in {"lunar_phase", "eclipse"} and event.natal_body is None:
            # A phase or eclipse without a verified natal aspect is calendar
            # context. Its detector weight ranks such events among themselves;
            # it is not a personal transit strength and gets no eclipse bonus.
            source_key = "eclipse_info" if event.type == "eclipse" else "lunar_phase_info"
            source = event.info.get(source_key) or {}
            try:
                weight = float(source.get("base_weight", 0.0))
            except (TypeError, ValueError, OverflowError):
                weight = 0.0
            if not math.isfinite(weight):
                weight = 0.0
            normalized = min(1.0, max(0.0, weight) / (2.2 if event.type == "eclipse" else 1.0))
            score = round(0.35 + 0.20 * normalized, 4)
            event.info["score_breakdown"] = {
                "score_kind": "calendar_event_prominence",
                "detector_base_weight": round(weight, 4),
                "contextual_score": score,
            }
            event.info["raw_score"] = score
            event.info["ranking_score"] = score
            return score

        scoring = self.config.scoring
        aspect_weight = scoring.aspect_weight.get(event.aspect, 0.5)
        planet_class = PLANET_CLASS.get(event.transit_body, "extras")
        planet_weight = scoring.planet_weight.get(planet_class, 0.4)

        orb_limit = max(event.orb_limit, 1e-6)
        orb_ratio = min(abs(event.orb) / orb_limit, 1.0)
        orb_factor = max(0.0, 1.0 - orb_ratio)
        base_weight = aspect_weight * planet_weight
        base = base_weight * orb_factor
        breakdown = {
            "base": round(base, 4),
            "orb_factor": round(orb_factor, 4),
            "base_weight": round(base_weight, 4),
            "aspect_weight": round(aspect_weight, 4),
            "planet_weight": round(planet_weight, 4),
            "orb_limit": round(orb_limit, 4),
        }

        additive_bonus = 0.0
        multiplier = 1.0

        if event.angle and event.angle in self.config.angle_targets:
            additive_bonus += scoring.angle_bonus
            multiplier *= scoring.angle_weights.get(event.angle, 1.0)
            breakdown["angle_bonus"] = scoring.angle_bonus
            breakdown["angle_weight"] = round(
                scoring.angle_weights.get(event.angle, 1.0), 4
            )

        if event.type == "house_change":
            additive_bonus += scoring.house_change_bonus
            breakdown["house_change_bonus"] = scoring.house_change_bonus

        if "progressed" in event.tags:
            additive_bonus += scoring.progressed_bonus
            breakdown["progressed_bonus"] = scoring.progressed_bonus

        if "eclipse" in event.tags:
            additive_bonus += scoring.eclipse_bonus
            breakdown["eclipse_bonus"] = scoring.eclipse_bonus

        if "midpoint" in event.tags:
            additive_bonus += scoring.midpoint_bonus
            breakdown["midpoint_bonus"] = scoring.midpoint_bonus

        if "declination" in event.tags:
            additive_bonus += scoring.declination_bonus
            breakdown["declination_bonus"] = scoring.declination_bonus

        raw_score = (base + additive_bonus) * multiplier

        if "solar_return" in event.tags:
            raw_score = max(raw_score, 0.75)
            breakdown["solar_return_floor"] = 0.75

        if event.type == "house_change":
            # The minimum keeps sparse house-crossing events visible. It is
            # independent from house_change_bonus, which is additive only.
            floor = _HOUSE_CHANGE_SCORE_FLOOR
            score_before_floor = raw_score
            raw_score = max(raw_score, floor)
            breakdown["house_change_score_floor"] = floor
            breakdown["house_change_score_before_floor"] = round(score_before_floor, 6)
            breakdown["house_change_floor_applied"] = score_before_floor < floor

        verified_exact_transit = (
            event.stream == "transit"
            and event.type in (None, "", "transit")
            and event.info.get("exact_contact_verified") is True
        )
        if event.type in {"midpoint", "declination_aspect"} or event.stream == "progressed":
            # Midpoint and directed contacts are reported at a crossing or
            # closest approach; transit applying/separating bonuses do not
            # describe their phase.
            breakdown["contact_phase"] = event.info.get("phase", "unassigned")
        elif verified_exact_transit:
            # At the verified crossing, an aspect is neither applying nor
            # separating. Applying a separating penalty at that instant can
            # push an otherwise qualifying exact contact below min_strength
            # (for example, an exact outer-planet sextile at the default
            # score floor).
            breakdown["contact_phase"] = "exact"
            breakdown["exact_contact_phase_adjustment"] = 0.0
        elif event.applying:
            raw_score += scoring.applying_bonus
            breakdown["applying_bonus"] = scoring.applying_bonus
        elif not self.config.applying_only:
            raw_score += scoring.separating_penalty
            breakdown["separating_penalty"] = scoring.separating_penalty

        cap = 0.98
        if abs(event.orb) <= 0.02 and base_weight >= 0.9:
            cap = 1.0
        raw_score = max(0.0, raw_score)
        display_score = min(cap, raw_score)
        breakdown["cap"] = cap
        breakdown["raw_score"] = round(raw_score, 6)

        if display_score < self.config.detection.min_strength:
            return 0.0
        event.info["raw_score"] = raw_score
        event.info["ranking_score"] = raw_score
        event.info.setdefault("score_breakdown", breakdown)
        return display_score

    def _canonical_payload(self, event: _Event) -> Dict[str, Any]:
        place = self.chart_input.get("place", {})
        loc_key = f"{round(place.get('lat', 0.0), 3)},{round(place.get('lon', 0.0), 3)}"
        ts_minute = event.timestamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")
        payload = {
            "type": event.type,
            "p1": event.transit_body,
            "p2": event.natal_body or "",
            "aspect": event.aspect,
            "house": event.house or "",
            "deg": round(event.orb_limit - event.orb, 2),
            "ts_minute": ts_minute,
            "system": self.chart_input.get("system"),
            "house_system": _chart_house_system(self.chart_input),
            "loc_key": loc_key,
        }
        ordered = {
            key: payload.get(key, "")
            for key in self.config.canonical_ids.canonical_fields
        }
        return ordered

    # ------------------------------------------------------------------
    # Post processing helpers
    # ------------------------------------------------------------------

    def _group_retrograde_campaigns(self, events: List[_Event]) -> List[_Event]:
        """Annotate real contacts that form a verified multi-pass campaign.

        The scan may contain many within-orb samples for a single aspect pass.
        A campaign is therefore metadata on the actual contacts, never a
        synthetic zero-orb event or a phase inferred from sample ordering.
        """
        buckets: Dict[Tuple[str, str, str], List[_Event]] = defaultdict(list)
        for ev in events:
            # A campaign is specifically a repeated transit-to-natal aspect.
            # Stations, ingresses, midpoint contacts, and the other calculation
            # streams must retain their own event identities.
            if (
                ev.stream != "transit"
                or ev.type != "transit"
                or not ev.natal_body
                or ev.aspect not in aspects_svc.MAJOR
            ):
                continue
            buckets[(ev.transit_body, ev.natal_body or "", ev.aspect)].append(ev)

        for key, bucket in buckets.items():
            retrograde_observations = [ev for ev in bucket if "retrograde" in ev.tags]
            if not retrograde_observations:
                continue

            # The detector emits one observation for each sampled point inside
            # an aspect orb. Count only verified ephemeris roots, and collapse
            # roots within 12 hours so alternate scan samples of the same pass
            # cannot manufacture a multi-pass campaign.
            exact_contacts = sorted(
                (
                    (crossing, ev) for ev in bucket
                    if (crossing := _verified_transit_crossing_time(ev)) is not None
                ),
                key=lambda item: item[0],
            )
            distinct_passes: List[_Event] = []
            for candidate_time, candidate in exact_contacts:
                if (
                    distinct_passes
                    and candidate_time - distinct_passes[-1].timestamp.astimezone(UTC)
                    <= timedelta(hours=12)
                ):
                    previous = distinct_passes[-1]
                    if (abs(candidate.orb), -candidate.ranking_score) < (
                        abs(previous.orb), -previous.ranking_score
                    ):
                        distinct_passes[-1] = candidate
                    continue
                distinct_passes.append(candidate)

            if len(distinct_passes) < 3:
                continue

            first_pass = distinct_passes[0].timestamp.astimezone(UTC)
            last_pass = distinct_passes[-1].timestamp.astimezone(UTC)
            retrograde_between_passes = any(
                "retrograde" in ev.tags
                and first_pass <= ev.timestamp.astimezone(UTC) <= last_pass
                for ev in bucket
            )
            if not retrograde_between_passes:
                continue

            start = distinct_passes[0].timestamp
            end = distinct_passes[-1].timestamp
            campaign_info = {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "basis": "distinct_verified_exact_aspect_crossings",
                "verified_pass_count": len(distinct_passes),
                "verified_pass_dates": [
                    ev.timestamp.astimezone(self._tzinfo).date().isoformat()
                    for ev in distinct_passes
                ],
            }
            for exact_pass in distinct_passes:
                exact_pass.info["retrograde_campaign"] = dict(campaign_info)

        # Preserve the measured transit records and their individual orbs,
        # dates, and verified status. Deduplication later collapses repeated
        # scan samples within a pass without replacing distinct passes.
        return events

    def _deduplicate(self, events: List[_Event]) -> List[_Event]:
        deduped: List[_Event] = []
        tolerance = timedelta(hours=120)

        for ev in events:
            placed = False
            for existing in deduped:
                if not _events_compatible(existing, ev, tolerance):
                    continue
                placed = True
                ranking_score = max(existing.ranking_score, ev.ranking_score)

                # Maintain a running window of activity around clustered hits.
                window_data = existing.info.get("window")
                start_candidates = [existing.timestamp, ev.timestamp]
                end_candidates = [existing.timestamp, ev.timestamp]
                if window_data:
                    try:
                        start_candidates.append(datetime.fromisoformat(window_data["start"]))
                        end_candidates.append(datetime.fromisoformat(window_data["end"]))
                    except (KeyError, ValueError):
                        pass
                if ev.info.get("window"):
                    try:
                        start_candidates.append(datetime.fromisoformat(ev.info["window"]["start"]))
                        end_candidates.append(datetime.fromisoformat(ev.info["window"]["end"]))
                    except (KeyError, ValueError):
                        pass

                window_start = min(start_candidates)
                window_end = max(end_candidates)
                window_payload = {
                    "start": window_start.isoformat(),
                    "end": window_end.isoformat(),
                }

                declination_window = None
                if existing.type == "declination_aspect" and ev.type == "declination_aspect":
                    window_candidates = [
                        event.info.get("declination_window")
                        for event in (existing, ev)
                        if isinstance(event.info.get("declination_window"), dict)
                    ]
                    if window_candidates:
                        starts = [
                            datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
                            for item in window_candidates if item.get("start")
                        ]
                        ends = [
                            datetime.fromisoformat(item["end"].replace("Z", "+00:00"))
                            for item in window_candidates if item.get("end")
                        ]
                        if starts and ends:
                            declination_window = {
                                "start": min(starts).astimezone(UTC).isoformat().replace("+00:00", "Z"),
                                "end": max(ends).astimezone(UTC).isoformat().replace("+00:00", "Z"),
                                "basis": "sampled_positions_within_orb",
                            }

                preserved_sources = list(existing.info.get("sources", []))

                primary, secondary = (ev, existing) if _prefer_event(ev, existing) else (existing, ev)

                existing.timestamp = primary.timestamp
                existing.orb = primary.orb
                existing.orb_limit = primary.orb_limit
                existing.applying = primary.applying
                existing.info.pop("score_breakdown", None)
                existing.info = {**secondary.info, **primary.info}
                existing.info["window"] = window_payload
                if declination_window:
                    existing.info["declination_window"] = declination_window
                    existing.info["sample_step_hours"] = max(
                        float(existing.info.get("sample_step_hours", 0.0) or 0.0),
                        float(ev.info.get("sample_step_hours", 0.0) or 0.0),
                    )
                existing.event_id = primary.event_id
                existing.canonical = primary.canonical
                existing.tags |= ev.tags
                sources = existing.info.setdefault("sources", [])
                if preserved_sources:
                    for item in preserved_sources:
                        if item not in sources:
                            sources.append(item)
                sources.append(ev.for_timeline())
                recomputed_score = self._score_event(existing)
                existing.info["raw_score"] = ranking_score
                existing.info["ranking_score"] = ranking_score
                if isinstance(existing.info.get("score_breakdown"), dict):
                    existing.info["score_breakdown"]["raw_score"] = round(ranking_score, 6)
                existing.score = max(existing.score, ev.score, recomputed_score)
                break
            if not placed:
                deduped.append(ev)

        return deduped

    def _build_month_index(self, events: List[_Event]) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
        months: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        month_event_map: Dict[str, List[_Event]] = defaultdict(list)
        transits_only = [ev for ev in events if ev.stream == "transit"]
        for ev in transits_only:
            bucket_key = ev.timestamp.strftime("%Y-%m")
            months[bucket_key].append(ev.for_month_bucket())
            month_event_map[bucket_key].append(ev)

        for month in range(1, 13):
            key = f"{self.config.year}-{month:02d}"
            months.setdefault(key, [])

        limit = self.config.outputs.max_events_per_month
        def _intensity_key(value: Dict[str, Any]) -> tuple[float, float, str]:
            score = value.get("ranking_score", value.get("score"))
            score_val = float(score) if isinstance(score, (int, float)) else 0.0
            magnitude = abs(score_val)
            orb = value.get("orb")
            if isinstance(orb, (int, float)):
                orb_key = -abs(float(orb))
            else:
                orb_key = float("-inf")
            date_key = value.get("date") or ""
            return (magnitude, orb_key, date_key)

        def _chronological_key(value: Dict[str, Any]) -> tuple[str, float]:
            date_key = value.get("date") or ""
            score = value.get("ranking_score", value.get("score"))
            magnitude = abs(float(score)) if isinstance(score, (int, float)) else 0.0
            return (date_key, -magnitude)

        for key, evs in list(months.items()):
            ranked = sorted(evs, key=_intensity_key, reverse=True)
            if limit and len(ranked) > limit:
                ranked = ranked[:limit]
            ranked.sort(key=_chronological_key)
            months[key] = ranked

        def _event_intensity(ev: _Event) -> tuple[float, float, datetime]:
            score_val = ev.ranking_score
            magnitude = abs(score_val)
            if isinstance(ev.orb, (int, float)):
                orb_key = -abs(float(ev.orb))
            else:
                orb_key = float("-inf")
            return (magnitude, orb_key, ev.timestamp)

        def _month_best(ev_list: Sequence[_Event]) -> Optional[_Event]:
            if not ev_list:
                return None

            def _month_score(ev: _Event) -> Tuple[int, float, float, datetime]:
                magnitude, orb_key, ts = _event_intensity(ev)
                personal_contact = int(
                    ev.natal_body is not None
                    and ev.type not in {"eclipse", "lunar_phase", "ingress", "station"}
                )
                return (personal_contact, magnitude, orb_key, ts)

            return max(ev_list, key=_month_score)

        def _event_key(ev: _Event) -> str:
            return ev.event_id or f"{ev.transit_body}|{ev.natal_body}|{ev.aspect}|{ev.timestamp.isoformat()}"

        forced: List[_Event] = []
        for month_key in sorted(month_event_map.keys()):
            candidate = _month_best(month_event_map[month_key])
            if candidate:
                forced.append(candidate)

        # Keep the separately labelled calendar eclipses available to report
        # sections without allowing one to replace a personal monthly lead.
        forced.extend(ev for ev in transits_only if ev.type == "eclipse")

        seen: Set[str] = set()
        top_event_objs: List[_Event] = []

        def _register(ev: _Event) -> None:
            key = _event_key(ev)
            if key in seen:
                return
            seen.add(key)
            top_event_objs.append(ev)

        for ev in sorted(forced, key=lambda item: item.timestamp):
            _register(ev)

        ranked_top = sorted(transits_only, key=_event_intensity, reverse=True)
        for ev in ranked_top:
            if len(top_event_objs) >= 20:
                break
            _register(ev)

        top_event_objs.sort(key=lambda ev: ev.timestamp)
        return dict(months), [ev.for_month_bucket() for ev in top_event_objs]

    def _synthesise_sections(self, events: List[_Event]) -> Dict[str, Any]:
        sections: Dict[str, Any] = {}
        # The house blueprint is retained in raw_events as chart structure,
        # but is not a dated forecast event and must not become a theme,
        # timeline item, window, caution, or counted alignment.
        forecast_events = [
            event for event in events
            if event.type != "house_blueprint"
            and event.info.get("score_kind") != "structural_context"
        ]

        if "timeline" in self.config.outputs.sections:
            sections["timeline"] = [ev.for_timeline() for ev in forecast_events]

        if "themes" in self.config.outputs.sections:
            grouped: Dict[Tuple[str, str, str], List[_Event]] = defaultdict(list)
            for ev in forecast_events:
                target = ev.natal_body or ev.angle or ev.house or ""
                grouped[(ev.transit_body, ev.aspect, target)].append(ev)

            theme_entries: List[Dict[str, Any]] = []
            for (body, aspect_name, target), bucket in grouped.items():
                if not bucket:
                    continue
                avg_score = sum(ev.score for ev in bucket) / max(len(bucket), 1)
                avg_ranking_score = sum(ev.ranking_score for ev in bucket) / max(len(bucket), 1)
                aspect_key = aspect_name or "conjunction"
                templates = THEME_TEMPLATES.get(aspect_key, [DEFAULT_THEME_TEMPLATE])
                seed_material = f"{body}|{aspect_key}|{target}|{self.config.seed}"
                rng_seed = int(
                    hashlib.blake2b(seed_material.encode("utf-8"), digest_size=4).hexdigest(),
                    16,
                )
                rng = random.Random(rng_seed)
                template = rng.choice(templates)
                target_theme = _theme_keyword(target)
                summary = template.format(
                    body=_pretty_name(body),
                    target=_pretty_name(target or "natal focus"),
                    theme=target_theme,
                    aspect=aspect_key.replace("_", " "),
                )
                theme_entries.append(
                    {
                        "key": f"{body}:{aspect_key}:{target}",
                        "score": round(avg_score, 4),
                        "ranking_score": round(avg_ranking_score, 6),
                        "summary": summary,
                    }
                )

            ranked_themes = sorted(
                theme_entries, key=lambda item: (-item["ranking_score"], item["key"])
            )
            sections["themes"] = [
                {key: value for key, value in item.items() if key != "ranking_score"}
                for item in ranked_themes
            ]

        if "windows" in self.config.outputs.sections:
            sections["windows"] = _build_windows(forecast_events, threshold=0.65)

        if "cautions" in self.config.outputs.sections:
            sections["cautions"] = _build_cautions(forecast_events)

        if "summary" in self.config.outputs.sections:
            sections["summary"] = _build_summary(forecast_events)

        return sections

    def _build_meta(self, total_events: int) -> Dict[str, Any]:
        meta = {
            "year": self.config.year,
            "timezone": {
                "resolved": str(self._tzinfo.key if hasattr(self._tzinfo, "key") else self._tzinfo),
                "input": self.config.timezone,
                "resolution": self.config.tz_resolution,
                "offset_minutes": int(
                    (self._tzinfo.utcoffset(datetime.now(UTC)) or timedelta(0)).total_seconds()
                    / 60
                ),
            },
            "western_enabled": True,
            "lunar_node": self.config.node_type,
            "zodiac": str(self.chart_input.get("zodiac") or TROPICAL_ZODIAC).casefold(),
            "house_system": _chart_house_system(self.chart_input),
            "versioning": self.config.versioning,
            "options": self.config.options_raw,
            "warnings": self._meta_warnings,
            "event_count": total_events,
        }
        if self.config.progressions.get("secondary") or self.config.progressions.get("solar_arc"):
            meta["progression_method"] = {
                "secondary": "one mean solar day after birth per tropical year of life",
                "solar_arc": "secondary progressed Sun's advance applied to natal longitudes",
                "secondary_orb_deg": float(self.config.progressions.get("orb_deg", 1.0)),
                "solar_arc_orb_deg": float(self.config.progressions.get("solar_arc_orb_deg", 1.0)),
                "secondary_angles": "progressed planets to selected natal angles; progressed axes are not calculated",
                "solar_arc_angles": "selected natal angles are shifted by the Sun's arc",
                "birth_time_policy": (
                    "Moon and angle contacts require a known birth time; when an uncertainty "
                    "interval is supplied, the sampled longitude spread must not exceed half "
                    "the method orb. Approximate or unknown precision without an interval is omitted."
                ),
                "date_policy": "exact degree crossing or explicitly labeled closest daily approach",
            }
        return meta

    def _apply_gpu_acceleration(self) -> None:
        """Apply GPU acceleration if enabled (dev only)"""
        import os
        if os.getenv("USE_GPU_ACCELERATION", "false").lower() not in ("true", "1", "yes"):
            return
        
        try:
            from .yearly_western_gpu import apply_gpu_acceleration
            apply_gpu_acceleration(self)
        except ImportError:
            pass  # GPU module not available, continue without acceleration
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"GPU acceleration failed: {e}")

    def _debug_payload(self, events: List[_Event]) -> Dict[str, Any]:
        return {
            "config": dataclasses.asdict(self.config),
            "events": [ev.for_timeline() for ev in events],
            "cache_size": len(_MONTH_CACHE),
            "retrograde_windows": {
                body: {
                    k: (v.isoformat() if isinstance(v, datetime) else v)
                    for k, v in window.items()
                }
                for body, window in self._retrograde_windows.items()
            },
            "warnings": list(self._meta_warnings),
        }


# ---------------------------------------------------------------------------
# Standalone helpers
# ---------------------------------------------------------------------------


def _angle_name(natal_body: Optional[str]) -> Optional[str]:
    if not natal_body:
        return None
    return ANGLE_NAME_MAP.get(natal_body)


def _is_outer(body: str) -> bool:
    return PLANET_CLASS.get(body) == "outer"


def _build_event_id(canonical: Dict[str, Any]) -> str:
    blob = json.dumps(canonical, sort_keys=True).encode("utf-8")
    return hashlib.blake2b(blob, digest_size=6).hexdigest()


def _pretty_name(name: str) -> str:
    return name.replace("_", " ").replace("/", " / ") if name else "general"


def _theme_keyword(target: str) -> str:
    if not target:
        return "core priorities"
    expr = PLANET_EXPRESSIONS.get(target)
    if expr:
        return expr.get("theme", "core priorities")
    upper = target.upper()
    if upper in {"ASC", "DSC", "MC", "IC"}:
        mapping = {
            "ASC": "self-expression",
            "DSC": "partnership dynamics",
            "MC": "public ambitions",
            "IC": "foundational roots",
        }
        return mapping.get(upper, "core priorities")
    lower = target.lower()
    if lower.startswith("house"):
        return f"house {lower.replace('house', '').strip()} matters"
    return target.replace("_", " ").lower()


def _interpolate_longitude_crossing(
    prev_lon: float,
    current_lon: float,
    prev_dt: datetime,
    current_dt: datetime,
    boundary: float,
) -> datetime:
    # Unwrap the small movement between samples in its actual direction.
    # This also handles a retrograde crossing from 1° to 359° through 0°.
    movement = _signed_angle_diff(current_lon, prev_lon)
    if abs(movement) < 1e-6:
        return current_dt
    distance = _signed_angle_diff(boundary, prev_lon)
    if movement > 0 and distance < 0:
        distance += 360.0
    elif movement < 0 and distance > 0:
        distance -= 360.0
    ratio = distance / movement
    ratio = max(0.0, min(1.0, ratio))
    delta = current_dt - prev_dt
    return prev_dt + timedelta(seconds=delta.total_seconds() * ratio)


def _midpoint_longitude(a: float, b: float) -> float:
    # Use the midpoint along the shorter zodiacal arc. The opposite point is
    # the other end of the same midpoint axis and is handled by the detector.
    diff = (b - a + 180.0) % 360.0 - 180.0
    return (a + diff / 2.0) % 360.0


def _collapse_midpoint_samples(
    events: List[Dict[str, Any]], step: timedelta
) -> List[Dict[str, Any]]:
    """Keep exact passes, or one closest sample per continuous near pass."""
    if not events:
        return []

    def event_time(event: Dict[str, Any]) -> datetime:
        value = event.get("exact_hit_time_utc") or event.get("sample_time_utc")
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    def selected(cluster: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        exact = [event for event in cluster if event.get("exact_hit_time_utc")]
        if exact:
            return exact
        return [min(cluster, key=lambda event: (abs(float(event["orb"])), event_time(event)))]

    grouped: Dict[Tuple[str, str, float], List[Dict[str, Any]]] = defaultdict(list)
    for event in events:
        key = (
            str(event.get("transit_body") or ""),
            str(event.get("midpoint_of") or ""),
            float(event.get("contacted_axis_point") or 0.0),
        )
        grouped[key].append(event)

    collapsed: List[Dict[str, Any]] = []
    for group in grouped.values():
        group.sort(key=event_time)
        cluster: List[Dict[str, Any]] = []
        previous_time: Optional[datetime] = None
        for event in group:
            timestamp = event_time(event)
            if previous_time is not None and timestamp - previous_time > step * 1.5:
                collapsed.extend(selected(cluster))
                cluster = []
            cluster.append(event)
            previous_time = timestamp
        if cluster:
            collapsed.extend(selected(cluster))
    return sorted(collapsed, key=event_time)


def _interpolate_station(
    prev_speed: float,
    current_speed: float,
    prev_dt: datetime,
    current_dt: datetime,
) -> datetime:
    denom = (abs(prev_speed) + abs(current_speed))
    if denom == 0:
        return current_dt
    ratio = abs(prev_speed) / denom
    ratio = max(0.0, min(1.0, ratio))
    delta = current_dt - prev_dt
    return prev_dt + timedelta(seconds=delta.total_seconds() * ratio)


def _refine_house_crossing(
    start: datetime,
    end: datetime,
    body: str,
    target_house: int,
    cusps: Sequence[float],
    system: str,
    ayan: Optional[str],
    *,
    lunar_node: str = "true",
) -> datetime:
    left = start
    right = end
    for _ in range(8):
        mid = left + (right - left) / 2
        if (right - left).total_seconds() <= 60:
            break
        pos = _transit_positions_for_node(mid, system, ayan, lunar_node).get(body)
        if not pos:
            break
        house = house_of(pos["lon"], cusps)
        if house == target_house:
            right = mid
        else:
            left = mid
    return right


def _verified_transit_crossing_time(event: _Event) -> Optional[datetime]:
    """Read a verified transit root, rejecting mismatched sampled timestamps."""
    if (
        event.stream != "transit" or event.type != "transit"
        or event.info.get("exact_contact_verified") is not True
        or event.info.get("resolved_timing_method") != "verified_exact_crossing"
    ):
        return None
    try:
        raw_root = event.info.get("exact_hit_time_utc")
        root = datetime.fromisoformat(str(raw_root or "").replace("Z", "+00:00"))
        if root.tzinfo is None or event.timestamp.tzinfo is None:
            return None
        root = root.astimezone(UTC)
        if abs((root - event.timestamp.astimezone(UTC)).total_seconds()) > 1.0:
            return None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    return root


def _events_compatible(a: _Event, b: _Event, tolerance: timedelta) -> bool:
    if a.stream != b.stream or a.type != b.type:
        return False
    if a.transit_body != b.transit_body:
        return False
    if (a.natal_body or "") != (b.natal_body or ""):
        return False
    if a.aspect != b.aspect:
        return False
    if a.house and b.house and a.house != b.house:
        return False
    if a.angle and b.angle and a.angle != b.angle:
        return False
    # Preserve the distinct roots counted by campaign grouping. The broader
    # observation window must not merge verified passes back into one event.
    left_root = _verified_transit_crossing_time(a)
    right_root = _verified_transit_crossing_time(b)
    if left_root is not None and right_root is not None and abs(right_root - left_root) > timedelta(hours=12):
        return False
    if a.type == "declination_aspect" and b.type == "declination_aspect":
        left_window = a.info.get("declination_window") or {}
        right_window = b.info.get("declination_window") or {}
        try:
            left_start = datetime.fromisoformat(left_window["start"].replace("Z", "+00:00"))
            left_end = datetime.fromisoformat(left_window["end"].replace("Z", "+00:00"))
            right_start = datetime.fromisoformat(right_window["start"].replace("Z", "+00:00"))
            right_end = datetime.fromisoformat(right_window["end"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            delta = abs((a.timestamp - b.timestamp).total_seconds())
            return delta <= tolerance.total_seconds()
        gap = max(
            0.0,
            (max(left_start, right_start) - min(left_end, right_end)).total_seconds(),
        )
        max_step_hours = max(
            float(a.info.get("sample_step_hours", 6.0) or 6.0),
            float(b.info.get("sample_step_hours", 6.0) or 6.0),
        )
        return gap <= max_step_hours * 1.5 * 3600.0
    delta = abs((a.timestamp - b.timestamp).total_seconds())
    if delta > tolerance.total_seconds():
        return False
    return True


def _prefer_event(candidate: _Event, current: _Event) -> bool:
    candidate_verified = _verified_transit_crossing_time(candidate) is not None
    current_verified = _verified_transit_crossing_time(current) is not None
    if candidate_verified != current_verified:
        return candidate_verified
    if candidate.ranking_score != current.ranking_score:
        return candidate.ranking_score > current.ranking_score
    candidate_orb = abs(candidate.orb)
    current_orb = abs(current.orb)
    if candidate_orb != current_orb:
        return candidate_orb < current_orb
    return candidate.timestamp < current.timestamp


def _finalise_caution_window(window: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "start": window["start_dt"].isoformat(),
        "end": window["end_dt"].isoformat(),
        "score": round(window["score"], 4),
        "events": window["events"],
        "notes": sorted(window["notes"]),
    }


def _is_supportive_window_event(event: _Event) -> bool:
    # A house crossing or midpoint-axis hit identifies emphasis. Its score
    # measures importance, not favorable symbolism. Any cooperative natal
    # aspect must qualify separately through its own calculated event.
    if event.type in {"midpoint", "house_change"}:
        return False
    if event.aspect in SUPPORTIVE_ASPECTS:
        return True
    if "solar_return" in event.tags:
        return True
    return False


def _is_red_flag_event(event: _Event) -> bool:
    if event.aspect in TENSION_ASPECTS and (
        event.transit_body in MALEFIC_BODIES or "retrograde" in event.tags
    ):
        return True
    if "station" in event.tags:
        return True
    if event.type == "retrograde_campaign":
        return True
    if "eclipse" in event.tags and event.score >= 0.6:
        return True
    if event.aspect == "contra_parallel":
        return True
    return False


def _signed_angle_diff(a: float, b: float) -> float:
    return ((a - b + 180.0) % 360.0) - 180.0


def _parse_utc_offset(value: str) -> Optional[timedelta]:
    text = value.strip().upper()
    if text.startswith("UTC") or text.startswith("GMT"):
        text = text[3:]
    if not text:
        return timedelta(0)
    if text[0] not in {"+", "-"}:
        return None
    sign = 1 if text[0] == "+" else -1
    text = text[1:]
    if ":" in text:
        hours_part, minutes_part = text.split(":", 1)
    else:
        hours_part = text[:2]
        minutes_part = text[2:] if len(text) > 2 else "0"
    try:
        hours = int(hours_part or "0")
        minutes = int(minutes_part or "0")
    except ValueError:
        return None
    return timedelta(hours=sign * hours, minutes=sign * minutes)


def _month_scan_aspect_options(config: YearlyWesternConfig) -> Dict[str, Any]:
    """Return the exact aspect options used by the monthly transit scan."""
    raw_options = config.options_raw.get("aspects") or {}
    aspect_options = dict(raw_options) if isinstance(raw_options, dict) else {}
    configured_orbs = [config.orb_table.default]
    configured_orbs.extend(config.orb_table.body.values())
    configured_orbs.extend(config.orb_table.pair.values())
    configured_orbs.extend(config.orb_table.angle.values())
    if config.orb_table.outer is not None:
        configured_orbs.append(config.orb_table.outer)
    try:
        base_scan_orb = float(aspect_options.get("orb_deg", 3.0))
    except (TypeError, ValueError, OverflowError):
        base_scan_orb = 3.0
    if not math.isfinite(base_scan_orb):
        base_scan_orb = 3.0
    valid_orbs = [value for value in configured_orbs if math.isfinite(value) and value >= 0]
    aspect_options["orb_deg"] = max([base_scan_orb, *valid_orbs])
    return aspect_options


def _month_cache_key(
    chart_input: Dict[str, Any],
    config: YearlyWesternConfig,
    month: int,
    bodies: Sequence[str],
    step_hours: int,
) -> str:
    # Cached events include transit-to-natal contacts, so the entire natal
    # input matters (birth date/time/timezone, coordinates, angles, system,
    # and chart options). The prior partial key could reuse another chart's
    # events when its location and forecast settings happened to match.
    # Key only on calculation inputs. Customer IDs, names, LLM flags, and PDF
    # options do not affect these raw transit events and should not fragment
    # the astronomy cache across otherwise identical requests.
    transits = config.options_raw.get("transits") or {}
    key_payload = {
        "cache_schema": 9,
        "year": config.year,
        "month": month,
        "forecast_timezone": config.timezone,
        "chart_input": chart_input,
        "bodies": list(bodies),
        "scan_step_hours": step_hours,
        "max_grid_points": config.performance.max_grid_points,
        "aspect_options": _month_scan_aspect_options(config),
        "transit_event_options": {
            "include_ingresses": bool(transits.get("include_ingresses", False)),
            "include_retrogrades": bool(transits.get("include_retrogrades", False)),
            "include_stations": bool(transits.get("include_stations", False)),
            "include_lunations": bool(transits.get("include_lunations", True)),
            "include_eclipses": bool(transits.get("include_eclipses", True)),
        },
        "midpoints": config.midpoints,
        "declination_aspects": config.declination_aspects,
        "ephemeris": {
            "backend": os.getenv("EPHEMERIS_BACKEND", "swieph").strip().lower(),
            "directory": os.getenv("EPHEMERIS_DIR", ""),
        },
    }
    blob = json.dumps(
        key_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.blake2b(blob, digest_size=32).hexdigest()


def _resolve_timezone(
    tz: Optional[str], mode: str, warnings: Optional[List[str]] = None
) -> Optional[ZoneInfo]:
    if not tz:
        return ZoneInfo("UTC")

    candidates = [tz]
    if " " in tz:
        candidates.append(tz.replace(" ", "_"))
    if "-" in tz:
        candidates.append(tz.replace("-", "/"))
    if tz.upper() != tz:
        candidates.append(tz.upper())

    for candidate in candidates:
        try:
            return ZoneInfo(candidate)
        except Exception:
            continue

    if warnings is not None:
        warnings.append("timezone_fallback")

    if mode == "strict":
        return None

    offset = _parse_utc_offset(tz)
    if offset is not None:
        return timezone(offset)

    if mode in {"heuristic", "fallback"}:
        return ZoneInfo("UTC")

    return None


def _birth_time_longitude_spreads(chart_input: Dict[str, Any]) -> Dict[str, float]:
    """Estimate how far Moon and angle longitudes move within the stated interval.

    Returned values are maximum circular deviations from the supplied-time
    chart. A missing interval retains the established policy: caller-marked
    approximate/unknown times are not used for Moon or angle progressions.
    """
    unreliable = {"Moon": math.inf, "Ascendant": math.inf, "Midheaven": math.inf}
    if chart_input.get("time_known", True) is False:
        return unreliable

    precision = str(chart_input.get("birth_time_precision") or "not_specified").casefold()
    raw_uncertainty = chart_input.get("birth_time_uncertainty_minutes")
    if raw_uncertainty is None:
        if precision in {"approximate", "unknown"}:
            return unreliable
        return {"Moon": 0.0, "Ascendant": 0.0, "Midheaven": 0.0}

    try:
        uncertainty_minutes = float(raw_uncertainty)
    except (TypeError, ValueError, OverflowError):
        return unreliable
    if not math.isfinite(uncertainty_minutes) or uncertainty_minutes < 0:
        return unreliable
    if uncertainty_minutes == 0:
        return {"Moon": 0.0, "Ascendant": 0.0, "Midheaven": 0.0}

    try:
        from . import ephem as ephem_svc

        center_jd = _jd_for_birth(chart_input)
        place = chart_input.get("place") or {}
        latitude = float(place["lat"])
        longitude = float(place["lon"])
        house_system = _chart_house_system(chart_input)
        center_positions = ephem_svc.positions_ecliptic(center_jd)
        center_houses = houses_svc.houses(
            center_jd, latitude, longitude, house_system
        ) if houses_svc is not None else None
        centers: Dict[str, float] = {}
        if center_positions.get("Moon", {}).get("calculation_status") != "unavailable":
            centers["Moon"] = float(center_positions["Moon"]["lon"]) % 360.0
        if center_houses:
            centers["Ascendant"] = float(center_houses["asc"]) % 360.0
            centers["Midheaven"] = float(center_houses["mc"]) % 360.0
        if not centers:
            return unreliable

        sample_steps = max(1, int(math.ceil((2.0 * uncertainty_minutes) / 15.0)))
        offsets = {
            -uncertainty_minutes + (2.0 * uncertainty_minutes * index / sample_steps)
            for index in range(sample_steps + 1)
        }
        offsets.add(0.0)
        maximum_deviation = {name: 0.0 for name in centers}
        for offset_minutes in offsets:
            jd = center_jd + (offset_minutes / 1440.0)
            if "Moon" in centers:
                positions = ephem_svc.positions_ecliptic(jd)
                moon = positions.get("Moon")
                if not moon or moon.get("calculation_status") == "unavailable":
                    return unreliable
                longitude_value = float(moon["lon"]) % 360.0
                delta = abs((longitude_value - centers["Moon"] + 180.0) % 360.0 - 180.0)
                maximum_deviation["Moon"] = max(maximum_deviation["Moon"], delta)
            angle_names = {name for name in centers if name in {"Ascendant", "Midheaven"}}
            if angle_names:
                house_values = houses_svc.houses(
                    jd, latitude, longitude, house_system
                ) if houses_svc is not None else None
                if not house_values:
                    for name in angle_names:
                        maximum_deviation[name] = math.inf
                    continue
                for name, key in (("Ascendant", "asc"), ("Midheaven", "mc")):
                    if name not in angle_names:
                        continue
                    longitude_value = float(house_values[key]) % 360.0
                    delta = abs((longitude_value - centers[name] + 180.0) % 360.0 - 180.0)
                    maximum_deviation[name] = max(maximum_deviation[name], delta)
        return {**unreliable, **maximum_deviation}
    except (KeyError, ModuleNotFoundError, RuntimeError, TypeError, ValueError, OverflowError):
        return unreliable


def _natal_positions(chart_input: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    from . import ephem

    jd = _jd_for_birth(chart_input)
    sidereal = chart_input.get("system") == "vedic"
    ayan = (chart_input.get("options") or {}).get("ayanamsha") if sidereal else None
    lunar_node = (chart_input.get("options") or {}).get("lunar_node", "true")
    positions = ephem.positions_ecliptic(
        jd, sidereal=sidereal, ayanamsha=ayan, lunar_node=lunar_node
    )
    return {
        k: {
            "lon": v["lon"],
            "speed_lon": v.get("speed_lon", 0.0),
            "lat": v.get("lat", 0.0),
        }
        for k, v in positions.items()
    }


def _jd_for_birth(chart_input: Dict[str, Any]) -> float:
    from . import ephem

    place = chart_input.get("place", {})
    return ephem.to_jd_utc(
        chart_input.get("date"),
        chart_input.get("time", "12:00:00"),
        place.get("tz", "UTC"),
    )


def _build_windows(events: List[_Event], threshold: float) -> List[Dict[str, Any]]:
    windows: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    last_ts: Optional[datetime] = None
    max_event_gap = timedelta(hours=24)
    ordered_events = sorted(events, key=lambda ev: (ev.timestamp, -ev.ranking_score, ev.event_id or ""))
    for ev in ordered_events:
        if _is_red_flag_event(ev):
            if current:
                current["end"] = current["events"][-1]["timestamp"]
                windows.append(current)
                current = None
            last_ts = None
            continue
        if not _is_supportive_window_event(ev) or ev.score < threshold:
            if (
                current
                and last_ts
                and (ev.timestamp - last_ts) > max_event_gap
            ):
                current["end"] = current["events"][-1]["timestamp"]
                windows.append(current)
                current = None
            continue
        # Do not imply an uninterrupted supportive period merely because two
        # unrelated contacts qualify. Close a window before adding a later
        # event when no qualifying supportive contact bridges the 24-hour gap.
        if current and last_ts and (ev.timestamp - last_ts) > max_event_gap:
            current["end"] = current["events"][-1]["timestamp"]
            windows.append(current)
            current = None
        payload = ev.for_timeline()
        if not current:
            current = {
                "start": ev.timestamp.isoformat(),
                "score": round(ev.score, 4),
                "events": [payload],
            }
        else:
            current["score"] = max(current["score"], round(ev.score, 4))
            current.setdefault("events", []).append(payload)
        last_ts = ev.timestamp
    if current:
        current["end"] = current["events"][-1]["timestamp"]
        windows.append(current)
    return windows


def _build_cautions(events: List[_Event]) -> List[Dict[str, Any]]:
    cautions: List[Dict[str, Any]] = []
    window: Optional[Dict[str, Any]] = None
    for ev in events:
        if not _is_red_flag_event(ev):
            continue
        entry = ev.for_timeline()
        if window and (ev.timestamp - window["end_dt"]) <= timedelta(hours=24):
            window["events"].append(entry)
            window["end_dt"] = ev.timestamp
            window["score"] = max(window["score"], round(ev.score, 4))
            if entry.get("details", {}).get("note"):
                window["notes"].add(entry["details"]["note"])
            continue
        if window:
            cautions.append(_finalise_caution_window(window))
        notes = set()
        note = entry.get("details", {}).get("note")
        if note:
            notes.add(note)
        window = {
            "start_dt": ev.timestamp,
            "end_dt": ev.timestamp,
            "score": round(ev.score, 4),
            "events": [entry],
            "notes": notes,
        }
    if window:
        cautions.append(_finalise_caution_window(window))
    return cautions


def _build_summary(events: List[_Event]) -> str:
    if not events:
        return "A quiet year with minimal notable alignments."
    high = sum(1 for ev in events if ev.score >= 0.75)
    support = sum(1 for ev in events if ev.aspect in {"trine", "sextile"})
    tension = sum(1 for ev in events if ev.aspect in {"square", "opposition"})
    return (
        f"{len(events)} notable alignments detected. "
        f"{high} peak moments, {support} supportive influences, "
        f"and {tension} tension checkpoints."
    )
