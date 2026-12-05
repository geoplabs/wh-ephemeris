"""Pipeline for interpreted yearly forecast report generation."""

from __future__ import annotations

import asyncio
import logging
import os
import importlib
import re
import uuid
from copy import deepcopy
from datetime import datetime
from enum import Enum
from pathlib import Path
from time import perf_counter
from typing import Any, Dict
from zoneinfo import ZoneInfo

from .forecast_builders import yearly_payload
from .chart_settings import normalize_yearly_chart_settings
from .forecast_reports import _ensure_storage_path, _owner_segment, _report_storage_key, _resolve_download_url
from .yearly_interpreter import (
    _fallback_western_month_overview,
    _fallback_month_area,
    _monthly_contact_mention_count,
    _monthly_text_mentions_event,
    _monthly_normalize_editorial_artifacts,
    _monthly_event_method,
    _annual_copy_has_unsupported_house_ruler_claim,
    _ensure_annual_life_overviews_are_evidence_bound,
    _fallback_annual_life_area_overview,
    _normalize_annual_aspect_grammar,
    _normalize_annual_life_area_copy,
    _monthly_area_explains_rulership_bridge,
    _monthly_has_grammar_artifact,
    _monthly_has_generic_filler,
    _monthly_has_formulaic_area_bridge,
    interpret_yearly_forecast,
)
from .yearly_interpretation_layer import strip_internal_event_metadata_recursive
from .yearly_qa_editor import qa_edit_yearly_report
from .yearly_pdf_enhanced import render_enhanced_yearly_pdf
from .yearly_natal_data import build_western_natal_section_data
from ..schemas.yearly_forecast_report import (
    AnnualEvidence,
    AnnualLifeAreaForecast,
    EventSummary,
    YearlyForecastReport,
    YearlyForecastReportResponse,
    YearlyForecastRequest,
)

logger = logging.getLogger(__name__)
_timing_logger = logging.getLogger("whathoroscope.timing.western_yearly")
_timing_logger.setLevel(logging.INFO)
_timing_logger.propagate = False
if not _timing_logger.handlers:
    _timing_handler = logging.StreamHandler()
    _timing_handler.setLevel(logging.INFO)
    _timing_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    _timing_logger.addHandler(_timing_handler)

YEARLY_FORECAST_REPORT_PIPELINE_VERSION = "yearly-forecast-report-async-v42"
WESTERN_YEARLY_FORECAST_REPORT_PIPELINE_VERSION = "yearly-forecast-report-western-customer-copy-qa-v24"

_INTERNAL_REPORT_METADATA_KEYS = {
    "canonical_event_id", "canonical_event_key", "source_event_ids",
    "event_id", "event_ids", "ranking_score", "interpretation_record",
}


def _finalize_western_customer_copy(report: Dict[str, Any]) -> None:
    """Run narrow editorial repairs after QA, on the exact text sent to PDF.

    The QA editor can polish Western report fields after the interpreter's
    evidence checks. This final pass removes a few known repetitive joins
    without changing dates, chart facts, or evidence references.
    """
    duplicate_word_pattern = re.compile(
        r"\b(the|a|an|and|or|but|is|are|was|were|be|to|of|in|on|at|for|from|with|by|your|"
        r"need|needs|can|could|should|must|will|this|these|those)\s+\1\b",
        re.IGNORECASE,
    )

    def remove_obvious_duplicate_words(value: str) -> str:
        text = str(value or "")
        while True:
            text, count = duplicate_word_pattern.subn(r"\1", text)
            if not count:
                return text

    def clean_monthly_text(value: str) -> str:
        return remove_obvious_duplicate_words(
            _normalize_annual_aspect_grammar(_monthly_normalize_editorial_artifacts(value))
        )

    forecasts = report.get("annual_life_forecasts") or []
    if isinstance(forecasts, list):
        forecast_models = []
        model_rows = []
        for forecast in forecasts:
            if not isinstance(forecast, dict):
                continue
            try:
                forecast_models.append(AnnualLifeAreaForecast.model_validate(forecast))
                model_rows.append(forecast)
            except Exception:
                logger.warning("western_yearly_section03_model_skip area=%s", forecast.get("area"))
                continue
            natal_basis = forecast.get("natal_basis")
            if not isinstance(natal_basis, list):
                natal_basis = []
            for field in ("overview", "opportunities", "challenges"):
                text = forecast.get(field)
                if isinstance(text, str) and text:
                    forecast[field] = remove_obvious_duplicate_words(
                        _normalize_annual_life_area_copy(text, natal_basis)
                    )
            actions = forecast.get("practical_actions")
            if isinstance(actions, list):
                normalized_actions = []
                for action in actions:
                    if not isinstance(action, str) or not action.strip():
                        normalized_actions.append(action)
                        continue
                    text = remove_obvious_duplicate_words(
                        _normalize_annual_life_area_copy(action, natal_basis)
                    )
                    if text and text[-1] not in ".!?":
                        text += "."
                    normalized_actions.append(text)
                forecast["practical_actions"] = normalized_actions

        # Validate the exact serialized copy that will reach the PDF. This
        # catches prose altered or expanded by a later editorial step without
        # changing the page layout or calculated evidence.
        corrected_models = _ensure_annual_life_overviews_are_evidence_bound(forecast_models)
        natal_chart = report.get("natal_chart") if isinstance(report.get("natal_chart"), dict) else {}
        for row, model in zip(model_rows, corrected_models):
            row["overview"] = model.overview
            periods = row.get("key_periods") or []
            evidence_by_id = {}
            evidence_ids = []
            for index, period in enumerate(periods):
                if not isinstance(period, dict):
                    continue
                try:
                    evidence_id = f"section03-period-{index}"
                    evidence_by_id[evidence_id] = AnnualEvidence.model_validate(period)
                    evidence_ids.append(evidence_id)
                except Exception:
                    continue
            for field in ("overview", "opportunities", "challenges"):
                text = str(row.get(field) or "")
                if not _annual_copy_has_unsupported_house_ruler_claim(
                    text, evidence_ids, evidence_by_id, natal_chart,
                ):
                    continue
                if field == "overview":
                    safe_evidence = next((evidence_by_id[item] for item in evidence_ids), None)
                    replacement = (
                        _fallback_annual_life_area_overview(model.area, safe_evidence)
                        if safe_evidence else ""
                    )
                    if replacement:
                        row[field] = replacement
                    else:
                        basis = next((str(value).strip() for value in model.natal_basis if str(value).strip()), "")
                        row[field] = f"Background reflection: {basis}" if basis else ""
                elif field == "opportunities":
                    action = next((
                        str(value).strip() for value in row.get("practical_actions") or []
                        if str(value).strip()
                    ), "")
                    row[field] = f"Focus to cultivate: {action}" if action else ""
                else:
                    row[field] = ""

    turning_points = report.get("major_turning_points") or []
    if isinstance(turning_points, list):
        for point in turning_points:
            if not isinstance(point, dict):
                continue
            text = point.get("practical_implication")
            if isinstance(text, str) and text:
                point["practical_implication"] = remove_obvious_duplicate_words(
                    _normalize_annual_aspect_grammar(text)
                )

    months = report.get("months") or []
    if not isinstance(months, list):
        return
    legacy_fields = (
        "overview", "career_and_finance", "love_and_romance", "home_and_family",
        "health_and_routines", "growth_and_learning", "inner_work",
        "rituals_and_journal", "reflection_prompt",
    )
    for month in months:
        if not isinstance(month, dict):
            continue
        for field in legacy_fields:
            text = month.get(field)
            if isinstance(text, str) and text:
                month[field] = clean_monthly_text(text)
        month_events = []
        for item in [*(month.get("high_score_days") or []), *(month.get("caution_days") or [])]:
            if not isinstance(item, dict):
                continue
            try:
                month_events.append(EventSummary.model_validate(item))
            except Exception:
                continue
        overview = str(month.get("overview") or "").strip()
        if (
            overview
            and (
                len(overview.split()) > 105
                or _monthly_has_grammar_artifact(overview)
                or _monthly_has_generic_filler(overview)
                or _monthly_has_formulaic_area_bridge(overview)
            )
        ):
            replacement = clean_monthly_text(_fallback_western_month_overview(
                str(month.get("month") or ""), month_events,
            ))
            if replacement:
                logger.warning(
                    "western_month_overview_copy_replaced month=%s words=%s grammar=%s filler=%s bridge=%s",
                    month.get("month"), len(overview.split()),
                    _monthly_has_grammar_artifact(overview),
                    _monthly_has_generic_filler(overview),
                    _monthly_has_formulaic_area_bridge(overview),
                )
                month["overview"] = replacement
        story = month.get("reader_story")
        if not isinstance(story, dict):
            continue
        for field in ("headline", "overview", "opportunity", "area_for_care"):
            if isinstance(story.get(field), str):
                story[field] = clean_monthly_text(story[field])
        if story.get("overview") and month.get("overview"):
            # Both serialized views feed customer-facing components. Keep them
            # on the same checked copy after the editorial fallback runs.
            story["overview"] = month["overview"]
        for collection in ("primary_activations", "secondary_dates"):
            for activation in story.get(collection) or []:
                if not isinstance(activation, dict):
                    continue
                interpretation = clean_monthly_text(activation.get("interpretation") or "")
                activation["interpretation"] = interpretation
                evidence = activation.get("evidence")
                if isinstance(evidence, dict) and evidence.get("interpretation"):
                    evidence["interpretation"] = interpretation
        for reading in story.get("life_areas") or []:
            if not isinstance(reading, dict):
                continue
            for field in ("interpretation", "practical_action"):
                if isinstance(reading.get(field), str):
                    reading[field] = clean_monthly_text(reading[field])

    # Natal-background cards repeat enduring chart facts rather than a new
    # monthly activation. Show an identical background explanation once in
    # the year instead of printing the same paragraph in several chapters.
    # Contact-linked readings are never deduplicated by this pass.
    seen_background_copy: Dict[str, set[str]] = {}
    seen_background_anchors: Dict[str, set[str]] = {}
    seen_unanchored_background_areas: set[str] = set()
    legacy_area_fields = {
        "career and finance": "career_and_finance",
        "love and romance": "love_and_romance",
        "home and family": "home_and_family",
        "health and routines": "health_and_routines",
        "growth and learning": "growth_and_learning",
        "inner work": "inner_work",
        "inner work and innovation": "inner_work",
    }
    planet_sign_pattern = re.compile(
        r"\b(sun|moon|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|chiron|"
        r"north node|south node|true node)\s+in\s+"
        r"(aries|taurus|gemini|cancer|leo|virgo|libra|scorpio|sagittarius|capricorn|aquarius|pisces)\b",
        re.IGNORECASE,
    )
    for month in months:
        if not isinstance(month, dict):
            continue
        story = month.get("reader_story")
        if not isinstance(story, dict) or not isinstance(story.get("life_areas"), list):
            continue
        retained_readings = []
        for reading in story["life_areas"]:
            if not isinstance(reading, dict):
                retained_readings.append(reading)
                continue
            priority = str(reading.get("priority") or "").casefold()
            text = str(reading.get("interpretation") or "")
            area = re.sub(
                r"[\s_]+", " ", str(reading.get("area") or "").casefold(),
            ).strip()
            if not priority.startswith("natal background") or not text.strip():
                retained_readings.append(reading)
                continue
            normalized = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
            prior = seen_background_copy.setdefault(area, set())
            anchors = {
                f"{body.casefold()} in {sign.casefold()}"
                for body, sign in planet_sign_pattern.findall(text)
            }
            known_anchors = seen_background_anchors.setdefault(area, set())
            repeated_chart_basis = bool(anchors) and anchors.issubset(known_anchors)
            repeated_unanchored_background = not anchors and area in seen_unanchored_background_areas
            if normalized in prior or repeated_chart_basis or repeated_unanchored_background:
                legacy_field = legacy_area_fields.get(area)
                if legacy_field and isinstance(month.get(legacy_field), str):
                    # The renderer has both the structured life-area card and
                    # this legacy prose field available as fallbacks. Once the
                    # structured duplicate is omitted, suppress its legacy
                    # counterpart too; editorial normalization may have made
                    # the two strings differ slightly despite sharing the
                    # same source card.
                    month[legacy_field] = ""
                logger.info(
                    "western_month_duplicate_natal_background_omitted month=%s area=%s",
                    month.get("month"), area,
                )
                continue
            prior.add(normalized)
            if anchors:
                known_anchors.update(anchors)
            else:
                seen_unanchored_background_areas.add(area)
            retained_readings.append(reading)
        story["life_areas"] = retained_readings
        for action in story.get("practical_actions") or []:
            if isinstance(action, dict) and isinstance(action.get("text"), str):
                action["text"] = clean_monthly_text(action["text"])

        # Editorial cleanup must not leave a life-area paragraph describing a
        # different contact from the one printed in that card's evidence row.
        story = month.get("reader_story")
        if not isinstance(story, dict):
            continue
        def reference_matches_event(reference: dict, event: EventSummary) -> bool:
            def contact_name(value: Any) -> str:
                normalized = re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())
                return {
                    "truenode": "northnode", "nnode": "northnode",
                    "midheaven": "mc", "ascendant": "asc",
                    "descendant": "dsc", "imumcoeli": "ic",
                }.get(normalized, normalized)

            if (
                contact_name(reference.get("transit_body")) != contact_name(event.transit_body)
                or contact_name(reference.get("natal_body")) != contact_name(event.natal_body)
                or str(reference.get("aspect") or "").casefold() != str(event.aspect or "").casefold()
                or str(reference.get("stream") or "transit").casefold() != str(event.stream or "transit").casefold()
                or str(reference.get("method_label") or "").casefold() != _monthly_event_method(event).casefold()
                or str(reference.get("natal_point_type") or "planet").casefold() != str(event.natal_point_type or "planet").casefold()
                or str(reference.get("midpoint_of") or "").casefold() != str(event.midpoint_of or "").casefold()
                or bool(reference.get("midpoint_axis")) != bool(event.midpoint_axis)
            ):
                return False
            reference_dates = {
                str(value)[:10]
                for value in [
                    reference.get("date"), *(reference.get("related_dates") or []),
                    *(reference.get("exact_pass_dates") or []), *(reference.get("observed_dates") or []),
                ]
                if value
            }
            event_dates = {
                str(value)[:10]
                for value in [event.date.isoformat() if event.date else ""]
                if value
            }
            return not reference_dates or bool(reference_dates & event_dates)

        def text_names_event(text: str, event: EventSummary) -> bool:
            # This is an identity check, not a placement validator. In
            # particular, wording such as "the Moon rules the 6th house" must
            # not be mistaken for a claim that the Moon is placed in house 6.
            if event.natal_body and event.aspect and _monthly_contact_mention_count(text, event):
                return True
            return _monthly_text_mentions_event(text, event)

        # Keep damaged generated contact copy from leaking into a card. The
        # replacement uses the same calculated event record and explicitly
        # preserves the natal target; it does not create dates or placements.
        for collection in ("primary_activations", "secondary_dates"):
            for activation in story.get(collection) or []:
                if not isinstance(activation, dict):
                    continue
                text = str(activation.get("interpretation") or "")
                if not (
                    _monthly_has_grammar_artifact(text)
                    or _monthly_has_generic_filler(text)
                    or _monthly_has_formulaic_area_bridge(text)
                ):
                    continue
                reference = activation.get("evidence")
                if not isinstance(reference, dict):
                    continue
                matched = [
                    event for event in month_events
                    if reference_matches_event(reference, event)
                ]
                if not matched:
                    continue
                event = max(
                    matched,
                    key=lambda item: abs(float(item.ranking_score or item.score or 0)),
                )
                replacement = clean_monthly_text(_fallback_month_area(
                    "this selected contact", [event],
                    month_key=str(month.get("month") or ""),
                    western_reader_friendly=True,
                ))
                activation["interpretation"] = replacement
                reference["interpretation"] = replacement
                logger.warning(
                    "western_month_activation_copy_replaced month=%s contact=%s",
                    month.get("month"), _monthly_contact_mention_count(replacement, event),
                )

        structured_area_legacy_fields = {
            "career_and_finance": ("career_and_finance", "Career and finances"),
            "love_and_romance": ("love_and_romance", "Love and relationships"),
            "home_and_family": ("home_and_family", "Home and family"),
            "health_and_routines": ("health_and_routines", "Health and routines"),
            "growth_and_learning": ("growth_and_learning", "Growth and learning"),
            "inner_work": ("inner_work", "Inner work and innovation"),
        }
        for reading in story.get("life_areas") or []:
            if not isinstance(reading, dict):
                continue
            area = str(reading.get("area") or "")
            legacy = structured_area_legacy_fields.get(area)
            if not legacy:
                continue
            field, title = legacy
            text = str(reading.get("interpretation") or month.get(field) or "")
            references = [
                value for value in reading.get("evidence") or [] if isinstance(value, dict)
            ]
            supported_events = [
                event for event in month_events
                if any(reference_matches_event(reference, event) for reference in references)
            ]
            named_supported_events = [
                event for event in supported_events if text_names_event(text, event)
            ]

            # QA can leave a generic life-area placeholder in place even when
            # the card has a selected personal contact. Replace that gap with
            # a short reading grounded in the card's own evidence; do not pull
            # a different event from elsewhere in the month.
            priority = str(reading.get("priority") or "").casefold()
            selected_supported_event = max(
                supported_events,
                key=lambda event: abs(float(event.ranking_score or event.score or 0)),
                default=None,
            )
            needs_chart_bridge = bool(
                selected_supported_event
                and not _monthly_area_explains_rulership_bridge(
                    text, selected_supported_event, area,
                )
            )
            has_copy_defect = bool(
                _monthly_has_grammar_artifact(text)
                or _monthly_has_generic_filler(text)
                or _monthly_has_formulaic_area_bridge(text)
            )
            if (
                supported_events
                and priority not in {"natal background", "general reflection", "contextual"}
                and (
                    not named_supported_events
                    or has_copy_defect
                    or needs_chart_bridge
                )
            ):
                selected = selected_supported_event or supported_events[0]
                replacement = _fallback_month_area(
                    title, [selected], month_key=str(month.get("month") or ""),
                    western_reader_friendly=True, area_key=area,
                )
                replacement = clean_monthly_text(replacement)
                reading["interpretation"] = replacement
                month[field] = replacement
                logger.warning(
                    "western_month_area_copy_replaced reason=editorial_or_chart_bridge_gap month=%s area=%s grammar=%s filler=%s bridge=%s",
                    month.get("month"), area,
                    _monthly_has_grammar_artifact(replacement),
                    _monthly_has_generic_filler(replacement),
                    needs_chart_bridge,
                )

            named_unreferenced_events = [
                event for event in month_events
                if text_names_event(text, event)
                and not any(reference_matches_event(reference, event) for reference in references)
            ]
            if not named_unreferenced_events:
                continue

            if supported_events:
                selected = max(supported_events, key=lambda event: abs(float(event.score or 0)))
                replacement = _fallback_month_area(
                    title, [selected], month_key=str(month.get("month") or ""),
                    western_reader_friendly=True, area_key=area,
                )
            else:
                # A background-only card has no dated evidence to support a
                # transit claim, so replace the stray contact language with a
                # brief non-predictive reflection.
                replacement = (
                    f"For {title.casefold()}, use current circumstances as the guide. "
                    "Review one practical choice and the support available before deciding what to do next."
                )
            reading["interpretation"] = replacement
            month[field] = replacement
            logger.warning(
                "western_month_area_copy_replaced reason=contact_not_in_card_evidence month=%s area=%s",
                month.get("month"), area,
            )


def _capture_internal_report_metadata(
    value: Any,
) -> tuple[Dict[tuple[Any, ...], Any], Dict[tuple[Any, ...], Any]]:
    """Capture private model fields and event metadata before editorial QA.

    Public ``model_dump`` intentionally excludes these fields. QA edits prose
    in a public-shaped dictionary, so keep the private calculation state in a
    sidecar and restore it by its structural path afterward.
    """
    excluded_model_fields: Dict[tuple[Any, ...], Any] = {}
    raw_mapping_fields: Dict[tuple[Any, ...], Any] = {}

    def walk(item: Any, path: tuple[Any, ...]) -> None:
        model_fields = getattr(type(item), "model_fields", None)
        if model_fields is not None:
            for name, field in model_fields.items():
                child = getattr(item, name, None)
                if field.exclude:
                    excluded_model_fields[path + (name,)] = deepcopy(child)
                else:
                    walk(child, path + (name,))
            return
        if isinstance(item, dict):
            for key, child in item.items():
                key_text = str(key).casefold()
                if key_text in _INTERNAL_REPORT_METADATA_KEYS:
                    raw_mapping_fields[path + (key,)] = deepcopy(child)
                else:
                    walk(child, path + (key,))
            return
        if isinstance(item, (list, tuple)):
            for index, child in enumerate(item):
                walk(child, path + (index,))

    walk(value, ())
    return excluded_model_fields, raw_mapping_fields


def _restore_internal_report_metadata(
    target: Dict[str, Any], captured: Dict[tuple[Any, ...], Any]
) -> int:
    """Restore captured values into a QA-edited report dictionary."""
    restored = 0
    for path, value in captured.items():
        if not path:
            continue
        parent: Any = target
        try:
            for part in path[:-1]:
                parent = parent[part]
            parent[path[-1]] = deepcopy(value)
        except (KeyError, IndexError, TypeError):
            logger.warning("yearly_report_internal_metadata_path_missing path=%s", path)
            continue
        restored += 1
    return restored


def _strip_private_mapping_metadata(value: Any) -> Any:
    """Remove private keys from flexible raw dictionaries before model rebuild."""
    if isinstance(value, list):
        return [_strip_private_mapping_metadata(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_strip_private_mapping_metadata(item) for item in value)
    if isinstance(value, dict):
        return {
            key: _strip_private_mapping_metadata(item)
            for key, item in value.items()
            if str(key).casefold() not in _INTERNAL_REPORT_METADATA_KEYS
        }
    return value


def _dump_report_for_internal_planner(value: Any) -> Any:
    """Return a JSON-safe private copy for planner decisions inside the PDF renderer."""
    model_fields = getattr(type(value), "model_fields", None)
    if model_fields is not None:
        return {
            name: _dump_report_for_internal_planner(getattr(value, name, None))
            for name in model_fields
        }
    if isinstance(value, dict):
        return {key: _dump_report_for_internal_planner(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_dump_report_for_internal_planner(item) for item in value]
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if hasattr(value, "isoformat") and callable(value.isoformat):
        try:
            return value.isoformat()
        except (TypeError, ValueError):
            pass
    if isinstance(value, Enum):
        return value.value
    return value


def _planner_internal_report_dump(report: YearlyForecastReport) -> Dict[str, Any]:
    """Build a planner-only payload without adding private keys to API output."""
    dumped = _dump_report_for_internal_planner(report)
    _restore_internal_report_metadata(
        dumped, getattr(report, "_planner_internal_metadata", {})
    )
    return dumped


def _log_western_yearly_stage(
    report_id: str | None,
    stage: str,
    started_at: float,
    *,
    llm_enabled: bool,
) -> None:
    if report_id is None:
        return
    _timing_logger.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s duration_ms=%.1f llm_enabled=%s",
        report_id,
        stage,
        (perf_counter() - started_at) * 1000.0,
        str(llm_enabled).lower(),
    )


def _start_western_yearly_stage(
    report_id: str | None,
    stage: str,
    *,
    llm_enabled: bool,
) -> None:
    if report_id is None:
        return
    _timing_logger.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s event=start llm_enabled=%s",
        report_id,
        stage,
        str(llm_enabled).lower(),
    )


def _normalize_chart_settings(chart: Dict[str, Any]) -> Dict[str, Any]:
    """Compatibility wrapper for the shared yearly chart normalizer."""
    return normalize_yearly_chart_settings(chart)


def _options_for_yearly_report_calculation(
    options: Dict[str, Any], chart_system: str,
) -> Dict[str, Any]:
    """Retain complete Western events for report-level cross-section ranking."""
    result = dict(options or {})
    if str(chart_system or "").casefold() == "western":
        outputs = dict(result.get("outputs") or {})
        outputs["raw_events"] = True
        result["outputs"] = outputs
    return result


async def compute_yearly_forecast(
    chart_input: Dict[str, Any],
    options: Dict[str, Any],
    *,
    report_id: str | None = None,
    llm_enabled: bool = True,
) -> Dict[str, Any]:
    """Compute the raw yearly forecast using the existing payload builder."""

    return await asyncio.to_thread(
        yearly_payload,
        chart_input,
        options,
        report_id=report_id,
        llm_enabled=llm_enabled,
    )


def _custom_upload(local_path: Path, storage_key: str, s3_options: Dict[str, Any]) -> bool:
    bucket = s3_options.get("bucket")
    if not bucket:
        return False

    if not importlib.util.find_spec("boto3"):
        logger.error("yearly_report_custom_upload_import_missing")
        return False

    import boto3  # type: ignore  # pragma: no cover - optional dependency

    client = boto3.client(
        "s3",
        endpoint_url=os.getenv("AWS_ENDPOINT_URL") or os.getenv("S3_ENDPOINT_URL"),
        region_name=os.getenv("AWS_REGION", "us-east-1"),
    )
    extra = {"ContentType": "application/pdf"}
    if s3_options.get("public"):
        extra["ACL"] = "public-read"
    try:
        client.upload_file(str(local_path), bucket, storage_key, ExtraArgs=extra)
        return True
    except Exception:
        logger.exception("yearly_report_custom_upload_failed", extra={"key": storage_key})
        return False


async def build_interpreted_yearly_report(
    req: YearlyForecastRequest, *, report_id: str | None = None
) -> YearlyForecastReport:
    """Build interpreted yearly report with QA editing applied."""
    chart = _normalize_chart_settings(req.chart_input.model_dump(mode="json"))
    chart_options = chart.get("options") or {}
    chart_system = str(chart.get("system") or "").lower()
    if chart_system == "western" and chart.get("time_known", True) is False:
        # Unknown times use one explicit date-only reference consistently in
        # both natal placements and transit-to-natal calculations.
        chart["time"] = "12:00:00"
    forecast_options = _options_for_yearly_report_calculation(
        req.options.model_dump(), chart_system,
    )
    if chart_system == "western":
        from .yearly_western import normalize_yearly_lunar_node_settings

        # The report performs its own cross-section ranking from the full
        # annual event pool. Keep the public month buckets capped as before,
        # but retain raw events internally so report sections do not inherit
        # omissions caused by that API presentation cap.
        chart, forecast_options = normalize_yearly_lunar_node_settings(
            chart, forecast_options
        )
        chart_options = chart.get("options") or {}
        # Section 04 combines station dates with major transit contacts. Keep
        # the caller's transit settings, while ensuring station events exist
        # in the raw calculated timeline used by this report.
        transits = dict(forecast_options.get("transits") or {})
        transits.setdefault("include_stations", True)
        forecast_options["transits"] = transits
    calculation_started = perf_counter()
    if chart_system == "western":
        _start_western_yearly_stage(
            report_id, "forecast_calculation", llm_enabled=bool(req.llm)
        )
    try:
        raw = await compute_yearly_forecast(
            chart, forecast_options,
            report_id=report_id if chart_system == "western" else None,
            llm_enabled=bool(req.llm),
        )
    finally:
        if chart_system == "western":
            _log_western_yearly_stage(
                report_id,
                "forecast_calculation",
                calculation_started,
                llm_enabled=bool(req.llm),
            )

    chart_context = {
        "system": chart_system,
        "zodiac": chart_options.get(
            "zodiac", "sidereal" if chart_system == "vedic" else "tropical"
        ),
        "house_system": chart_options.get("house_system") or (
            "whole_sign" if chart_system == "western" else None
        ),
        "ayanamsha": chart_options.get("ayanamsha") or chart_options.get("ayanamsa"),
    }
    raw_meta = raw.setdefault("meta", {})
    natal_reference_started = perf_counter()
    if chart_system == "western":
        _start_western_yearly_stage(
            report_id, "natal_reference_calculation", llm_enabled=bool(req.llm)
        )
    try:
        if chart_system == "western":
            raw_meta["system"] = chart_system
            raw_meta["chart_context"] = chart_context
            # Reuse the natal chart engine for the reference section. With an
            # unknown clock time, calculate date-level positions at local noon and
            # let the section data builder omit angles and house assignments.
            from .orchestrators.natal_full import _compute_core

            natal_core = _compute_core(chart)
            activation_events = raw.get("raw_events") or [
                event
                for month_events in (raw.get("months") or {}).values()
                for event in month_events
            ]
            raw["natal_chart"] = build_western_natal_section_data(
                chart,
                natal_core,
                activation_events,
                target_year=forecast_options.get("year"),
            )
    finally:
        if chart_system == "western":
            _log_western_yearly_stage(
                report_id,
                "natal_reference_calculation",
                natal_reference_started,
                llm_enabled=bool(req.llm),
            )
    
    # Interpret with the requested narrative mode. llm=false is propagated as
    # a hard no-model-call setting; deterministic interpretation fallbacks remain.
    interpretation_started = perf_counter()
    if chart_system == "western":
        _start_western_yearly_stage(
            report_id,
            "llm_interpretation" if req.llm else "non_llm_interpretation",
            llm_enabled=bool(req.llm),
        )
    try:
        report = await interpret_yearly_forecast(
            raw,
            include_western_synthesis=bool(req.llm) and chart_system == "western",
            llm_enabled=bool(req.llm),
        )
    finally:
        if chart_system == "western":
            _log_western_yearly_stage(
                report_id,
                "llm_interpretation" if req.llm else "non_llm_interpretation",
                interpretation_started,
                llm_enabled=bool(req.llm),
            )
    
    # Apply QA editing to polish narratives
    logger.info("Applying QA editor to yearly forecast narratives")
    editorial_qa_started = perf_counter()
    if chart_system == "western":
        _start_western_yearly_stage(
            report_id, "editorial_qa", llm_enabled=bool(req.llm)
        )
    try:
        excluded_model_fields, raw_mapping_fields = _capture_internal_report_metadata(report)
        edited_report_dict = qa_edit_yearly_report(report.model_dump())
        if chart_system == "western":
            # The final copy audit checks each monthly paragraph against the
            # calculated natal-house/rulership links on its source events.
            # Restore those private fields for that audit, then strip them
            # before rebuilding the public report model below.
            _restore_internal_report_metadata(edited_report_dict, excluded_model_fields)
            _restore_internal_report_metadata(edited_report_dict, raw_mapping_fields)
            _finalize_western_customer_copy(edited_report_dict)
        edited_report_dict = strip_internal_event_metadata_recursive(edited_report_dict)
        edited_report_dict = _strip_private_mapping_metadata(edited_report_dict)
        restored_count = _restore_internal_report_metadata(
            edited_report_dict, excluded_model_fields
        )
        logger.info(
            "yearly_report_internal_metadata_restored fields=%s",
            restored_count,
        )
    finally:
        if chart_system == "western":
            _log_western_yearly_stage(
                report_id,
                "editorial_qa",
                editorial_qa_started,
                llm_enabled=bool(req.llm),
            )
    
    # Convert back to Pydantic model
    from ..schemas.yearly_forecast_report import YearlyForecastReport as ReportModel
    model_validation_started = perf_counter()
    if chart_system == "western":
        _start_western_yearly_stage(
            report_id, "report_model_validation", llm_enabled=bool(req.llm)
        )
    try:
        yearly_report = ReportModel(**edited_report_dict)
        yearly_report._planner_internal_metadata = raw_mapping_fields
    finally:
        if chart_system == "western":
            _log_western_yearly_stage(
                report_id,
                "report_model_validation",
                model_validation_started,
                llm_enabled=bool(req.llm),
            )
    return yearly_report


def _resolve_storage(report_id: str, chart_input: Dict[str, Any], options: Dict[str, Any]) -> tuple[Path, str]:
    owner = _owner_segment(chart_input, options)
    return _ensure_storage_path(report_id, owner), _report_storage_key(report_id, owner)


async def render_yearly_report_pdf(
    report: YearlyForecastReport, chart_input: Dict[str, Any], options: Dict[str, Any]
) -> str:
    """Render the interpreted report to PDF with enhanced formatting and return a download URL."""

    report_id = f"yrf_story_{options.get('year')}_{uuid.uuid4().hex[:8]}"
    out_path, default_key = _resolve_storage(report_id, chart_input, options)
    render_yearly_report_to_path(
        report,
        out_path,
        chart_input=chart_input,
        options=options,
    )

    outputs = options.get("outputs") or {}
    s3_options = outputs.get("s3") if isinstance(outputs, dict) else {}
    storage_key = default_key
    uploaded = False
    if s3_options:
        prefix = s3_options.get("prefix") or ""
        storage_key = f"{prefix.rstrip('/')}/{out_path.name}" if prefix else out_path.name
        uploaded = _custom_upload(out_path, storage_key, s3_options)

    if not uploaded:
        try:
            uploaded = await asyncio.to_thread(os.replace, out_path, out_path)
        except Exception:
            logger.debug("noop_replace_after_render", exc_info=True)

    base_url = options.get("base_url") if isinstance(options, dict) else None
    if uploaded and s3_options.get("public") and s3_options.get("bucket"):
        bucket = s3_options.get("bucket")
        return f"https://{bucket}.s3.amazonaws.com/{storage_key}"
    if base_url:
        return f"{base_url.rstrip('/')}/{storage_key}"
    return _resolve_download_url(report_id, _owner_segment(chart_input, options), storage_key if uploaded else None)


def _cover_metadata(
    report: YearlyForecastReport,
    chart_input: Dict[str, Any] | None,
    options: Dict[str, Any] | None,
    branding: Dict[str, Any] | None,
) -> Dict[str, Any]:
    """Add supplied identity and chart conventions to the PDF cover metadata."""
    rendered = report.model_dump(mode="json")
    meta = dict(rendered.get("meta") or {})
    chart = chart_input or {}
    chart_options = chart.get("options") or {}
    options = options or {}
    system = str(chart.get("system") or meta.get("system") or "").strip().lower()

    profile_name = options.get("profile_name") or options.get("name")
    if profile_name:
        meta["profile_name"] = profile_name
    if options.get("year") is not None:
        meta["target_year"] = options["year"]

    birth = dict(meta.get("birth_info") or {})
    if chart.get("date"):
        try:
            birth["date"] = datetime.strptime(str(chart["date"]), "%Y-%m-%d").strftime("%d %B %Y")
        except ValueError:
            birth["date"] = str(chart["date"])
    known_time = chart.get("time_known", True)
    meta["time_known"] = bool(known_time)
    if known_time and chart.get("time"):
        raw_time = str(chart["time"])
        try:
            time_value = datetime.fromisoformat(
                f"{chart.get('date', '2000-01-01')}T{raw_time}"
            )
            timezone_name = (chart.get("place") or {}).get("tz")
            if timezone_name:
                time_value = time_value.replace(tzinfo=ZoneInfo(str(timezone_name)))
                timezone_abbreviation = time_value.tzname()
            else:
                timezone_abbreviation = None
            formatted_time = time_value.strftime("%H:%M:%S")
            birth["time"] = (
                f"{formatted_time} {timezone_abbreviation}"
                if timezone_abbreviation else formatted_time
            )
        except (ValueError, TypeError, KeyError):
            birth["time"] = raw_time
    elif known_time is False:
        birth["time"] = "Birth time unknown"

    place = chart.get("place") or {}
    place_label = options.get("place_label")
    if place_label:
        birth["place"] = str(place_label)
        meta["birth_place_label"] = str(place_label)
    elif place.get("query"):
        birth["place"] = place["query"]
    elif place.get("lat") is not None and place.get("lon") is not None:
        if not birth.get("place"):
            birth["place"] = f"{place['lat']}, {place['lon']}"
            meta["birth_place_is_coordinates"] = True
    if birth:
        meta["birth_info"] = birth

    zodiac = chart_options.get("zodiac") or meta.get("zodiac") or (
        "sidereal" if system == "vedic" else "tropical" if system == "western" else ""
    )
    house_system = chart_options.get("house_system") or meta.get("house_system")
    if system == "western" and not house_system:
        house_system = "whole_sign"
    ayanamsha = (
        chart_options.get("ayanamsha") or chart_options.get("ayanamsa")
        or meta.get("ayanamsha") or meta.get("ayanamsha_used")
    )
    convention_parts = []
    if system:
        convention_parts.append(f"{system.title()} Astrology")
    if zodiac:
        convention_parts.append(f"{str(zodiac).replace('_', ' ').title()} Zodiac")
    if ayanamsha:
        convention_parts.append(f"{str(ayanamsha).replace('_', ' ').title()} Ayanamsha")
    if house_system:
        house_label = str(house_system)
        if system == "western":
            house_label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", house_label)
        convention_parts.append(f"{house_label.replace('_', ' ').title()} Houses")
    if convention_parts:
        separator = " | " if system == "western" else " · "
        meta["chart_convention"] = separator.join(convention_parts)
    if system:
        meta["system"] = system
    if zodiac:
        meta["zodiac"] = zodiac
    if house_system:
        meta["house_system"] = house_system
    if ayanamsha:
        meta["ayanamsha"] = ayanamsha

    birth_time_precision = chart.get("birth_time_precision")
    if birth_time_precision:
        meta["birth_time_precision"] = birth_time_precision
    uncertainty_minutes = chart.get("birth_time_uncertainty_minutes")
    if uncertainty_minutes is not None:
        meta["birth_time_uncertainty_minutes"] = uncertainty_minutes
    if place.get("lat") is not None and place.get("lon") is not None:
        meta["birth_coordinates"] = {
            "latitude": place.get("lat"),
            "longitude": place.get("lon"),
        }
    if place.get("tz"):
        meta["birth_timezone"] = place["tz"]
    if chart_options:
        # Retain all caller-supplied chart options in metadata, while the cover
        # presents the standard convention in a concise reader-facing form.
        meta["chart_settings"] = dict(chart_options)
    if place_label:
        meta["birth_place_label"] = str(place_label)
    elif place.get("query"):
        meta["birth_place_label"] = place["query"]
    if branding:
        meta["branding"] = dict(branding)

    rendered["meta"] = meta
    return rendered


def render_yearly_report_to_path(
    report: YearlyForecastReport,
    out_path: str | Path,
    *,
    branding: Dict[str, Any] | None = None,
    chart_input: Dict[str, Any] | None = None,
    options: Dict[str, Any] | None = None,
) -> str:
    """Render an interpreted yearly report to a caller-selected PDF path."""

    context = {
        "report": _cover_metadata(report, chart_input, options, branding),
        # Keep excluded calculation fields available only to the PDF planner.
        # The public report and its customer-facing PDF content use the normal
        # model dump, which continues to omit these values.
        "_planner_internal_report": _planner_internal_report_dump(report),
        "generated_at": datetime.utcnow().isoformat(),
    }
    output_path = Path(out_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    logger.info("Rendering enhanced yearly PDF with improved formatting")
    try:
        render_enhanced_yearly_pdf(context, str(output_path))
    except Exception:
        logger.exception("Enhanced yearly PDF rendering failed")
        raise
    return str(output_path)


async def generate_yearly_forecast_with_pdf(req: YearlyForecastRequest) -> YearlyForecastReportResponse:
    report = await build_interpreted_yearly_report(req)
    render_options = req.options.model_dump()
    if req.name:
        render_options["name"] = req.name
    if req.place_label:
        render_options["place_label"] = req.place_label
    pdf_url = await render_yearly_report_pdf(
        report, req.chart_input.model_dump(), render_options
    )
    return YearlyForecastReportResponse(report=report, pdf_download_url=pdf_url)
