"""Load and validate the small design-token set consumed by the yearly PDF renderer."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_YEARLY_DESIGN: dict[str, Any] = {
    "version": "1.0",
    "typography": {
        "chart_table_header_pt": 8.0,
        "chart_placement_body_pt": 8.0,
        "chart_aspect_body_pt": 8.0,
        "chart_activation_body_pt": 8.1,
        "chart_table_leading_pt": 9.7,
        "house_heading_pt": 8.4,
        "house_active_pt": 7.5,
        "house_theme_pt": 8.0,
        "house_body_pt": 7.8,
        "house_leading_pt": 9.3,
        "planner_table_header_pt": 8.0,
        "planner_table_body_pt": 8.0,
        "planner_table_leading_pt": 9.6,
    },
    "spacing": {
        "table_cell_padding_x_pt": 4.6,
        "table_cell_padding_y_pt": 3.1,
        "house_column_gap_pt": 10.0,
        "house_card_horizontal_padding_pt": 7.1,
        "house_card_vertical_gap_pt": 5.0,
        "planner_table_padding_x_pt": 3.8,
        "planner_table_padding_y_pt": 3.0,
        "monthly_story_heading_to_content_pt": 20.0,
        "monthly_story_section_gap_pt": 10.0,
        "monthly_story_card_gap_pt": 8.0,
        "monthly_story_compact_heading_to_content_pt": 14.7,
        "monthly_story_compact_section_gap_pt": 5.7,
        "monthly_story_compact_card_gap_pt": 5.7,
        "monthly_story_bottom_limit_pt": 56.7,
        "monthly_story_target_bottom_space_pt": 12.0,
        "monthly_story_max_extra_gap_pt": 12.0,
    },
    "quality": {
        "small_text_warning_pt": 7.0,
        "page_bounds_tolerance_pt": 1.0,
    },
}

_RANGES = {
    "typography.chart_table_header_pt": (6.0, 14.0),
    "typography.chart_placement_body_pt": (6.0, 14.0),
    "typography.chart_aspect_body_pt": (6.0, 14.0),
    "typography.chart_activation_body_pt": (6.0, 14.0),
    "typography.chart_table_leading_pt": (7.0, 20.0),
    "typography.house_heading_pt": (6.0, 14.0),
    "typography.house_active_pt": (6.0, 14.0),
    "typography.house_theme_pt": (6.0, 14.0),
    "typography.house_body_pt": (6.0, 14.0),
    "typography.house_leading_pt": (7.0, 20.0),
    "typography.planner_table_header_pt": (6.0, 14.0),
    "typography.planner_table_body_pt": (6.0, 14.0),
    "typography.planner_table_leading_pt": (7.0, 20.0),
    "spacing.table_cell_padding_x_pt": (1.0, 12.0),
    "spacing.table_cell_padding_y_pt": (1.0, 10.0),
    "spacing.house_column_gap_pt": (2.0, 24.0),
    "spacing.house_card_horizontal_padding_pt": (2.0, 18.0),
    "spacing.house_card_vertical_gap_pt": (1.0, 16.0),
    "spacing.planner_table_padding_x_pt": (1.0, 12.0),
    "spacing.planner_table_padding_y_pt": (1.0, 10.0),
    "spacing.monthly_story_heading_to_content_pt": (12.0, 30.0),
    "spacing.monthly_story_section_gap_pt": (6.0, 22.0),
    "spacing.monthly_story_card_gap_pt": (4.0, 16.0),
    "spacing.monthly_story_compact_heading_to_content_pt": (10.0, 22.0),
    "spacing.monthly_story_compact_section_gap_pt": (3.0, 12.0),
    "spacing.monthly_story_compact_card_gap_pt": (3.0, 12.0),
    "spacing.monthly_story_bottom_limit_pt": (42.0, 78.0),
    "spacing.monthly_story_target_bottom_space_pt": (0.0, 36.0),
    "spacing.monthly_story_max_extra_gap_pt": (0.0, 18.0),
    "quality.small_text_warning_pt": (4.0, 12.0),
    "quality.page_bounds_tolerance_pt": (0.0, 5.0),
}


def _flatten(value: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flattened: dict[str, Any] = {}
    for key, item in value.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            flattened.update(_flatten(item, path))
        else:
            flattened[path] = item
    return flattened


def _assign_path(target: dict[str, Any], path: str, value: Any) -> None:
    parent = target
    parts = path.split(".")
    for part in parts[:-1]:
        parent = parent[part]
    parent[parts[-1]] = value


def load_yearly_pdf_design(
    path: str | Path | None = None,
    *,
    overrides: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Return validated tokens plus diagnostics; invalid/missing values use safe defaults.

    Unknown keys and missing expected fields are reported rather than silently
    accepted. Overrides are useful for local rendering experiments and pass
    through the same type and range checks as the JSON file.
    """
    design_path = Path(path) if path is not None else Path(__file__).with_name("yearly_report_design.json")
    diagnostics: list[str] = []
    loaded: Any = {}
    try:
        loaded = json.loads(design_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            diagnostics.append("Design root must be a JSON object; defaults were used.")
            loaded = {}
    except FileNotFoundError:
        diagnostics.append(f"Design file is missing ({design_path}); defaults were used.")
    except (OSError, json.JSONDecodeError) as exc:
        diagnostics.append(f"Design file could not be read ({type(exc).__name__}); defaults were used.")

    if overrides is not None:
        if isinstance(overrides, dict):
            loaded = _deep_merge(loaded, overrides)
        else:
            diagnostics.append("Overrides must be a JSON object; they were ignored.")

    defaults_flat = _flatten(DEFAULT_YEARLY_DESIGN)
    loaded_flat = _flatten(loaded)
    result = deepcopy(DEFAULT_YEARLY_DESIGN)
    for key in sorted(set(loaded_flat) - set(defaults_flat)):
        diagnostics.append(f"Unknown design field '{key}' was ignored.")
    for key in sorted(set(defaults_flat) - set(loaded_flat)):
        diagnostics.append(f"Missing design field '{key}'; default used.")

    for key, default in defaults_flat.items():
        if key not in loaded_flat:
            continue
        value = loaded_flat[key]
        if key == "version":
            if isinstance(value, str) and value.strip():
                _assign_path(result, key, value.strip())
            else:
                diagnostics.append("Design field 'version' must be a non-empty string; default used.")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            diagnostics.append(f"Design field '{key}' must be numeric; default used.")
            continue
        lower, upper = _RANGES[key]
        numeric = float(value)
        if not lower <= numeric <= upper:
            diagnostics.append(f"Design field '{key}' is outside {lower:g}..{upper:g}; default used.")
            continue
        _assign_path(result, key, numeric)
    return result, diagnostics


def _deep_merge(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged

