"""Canonical chart-setting resolution shared by chart entry points."""

from __future__ import annotations

import re
from typing import Any, Dict

from .ephem import normalize_ayanamsha
from .houses import SUPPORTED_HOUSE_SYSTEMS


def _canonical(key: str, value: Any) -> str:
    text = re.sub(r"[\s-]+", "_", str(value or "").strip().casefold())
    if key == "house_system":
        aliases = {
            "wholesign": "whole_sign",
            "whole_signs": "whole_sign",
            "whole_sign_house": "whole_sign",
            "whole_sign_houses": "whole_sign",
        }
        text = aliases.get(text, text)
    elif key == "zodiac":
        aliases = {"tropic": "tropical", "sidereal_zodiac": "sidereal"}
        text = aliases.get(text, text)
    return text


def normalize_chart_settings(chart_input: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve top-level and nested zodiac/house settings without silent conflicts.

    Western charts retain the existing Placidus default and Vedic charts retain
    Whole Sign. The system determines tropical versus sidereal calculations.
    """
    chart = dict(chart_input or {})
    options = dict(chart.get("options") or {})
    system = str(chart.get("system") or "").strip().casefold()
    if system not in {"western", "vedic"}:
        raise ValueError("system must be either 'western' or 'vedic'.")

    expected_zodiac = "sidereal" if system == "vedic" else "tropical"
    for key in ("zodiac", "house_system"):
        direct = _canonical(key, chart.get(key)) if chart.get(key) is not None else ""
        nested = _canonical(key, options.get(key)) if options.get(key) is not None else ""
        if direct and nested and direct != nested:
            raise ValueError(
                f"Conflicting chart setting for {key}: top-level and options values differ."
            )
        selected = direct or nested
        if key == "zodiac":
            if selected and selected != expected_zodiac:
                raise ValueError(
                    f"{system} charts use the {expected_zodiac} zodiac; received '{selected}'."
                )
            selected = expected_zodiac
        else:
            selected = selected or ("whole_sign" if system == "vedic" else "placidus")
            if selected not in SUPPORTED_HOUSE_SYSTEMS:
                supported = ", ".join(sorted(SUPPORTED_HOUSE_SYSTEMS))
                raise ValueError(
                    f"Unsupported house_system '{selected}'. Supported values: {supported}."
                )
        chart[key] = selected
        options[key] = selected

    if system == "vedic":
        options["ayanamsha"] = normalize_ayanamsha(options.get("ayanamsha"))

    chart["options"] = options
    return chart


def normalize_yearly_chart_settings(chart_input: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize chart settings using the yearly product's historical default.

    General chart calculations default Western charts to Placidus. Yearly
    forecasts have historically defaulted to Whole Sign; resolve that before
    the chart reaches transit calculations so metadata, cache keys, natal
    houses, and house-change tracking all use the same system.
    """
    chart = dict(chart_input or {})
    options = dict(chart.get("options") or {})
    has_house_system = (
        chart.get("house_system") is not None
        or options.get("house_system") is not None
    )
    if (
        str(chart.get("system") or "").strip().casefold() == "western"
        and not has_house_system
    ):
        chart["house_system"] = "whole_sign"
    chart["options"] = options
    return normalize_chart_settings(chart)
