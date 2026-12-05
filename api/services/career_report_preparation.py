"""Build the validated career-report payload inside a background worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any, Dict

from starlette.concurrency import run_in_threadpool

from ..schemas.products import CareerForecastReportRequest
from .career_report_content import build_career_report_content
from .career_report_integrity import (
    CareerReportIntegrityError,
    build_career_report_v1,
)
from .career_report_llm import (
    apply_career_coaching,
    apply_career_report_narrative,
    generate_career_coaching,
    generate_career_report_narrative,
)
from .career_event_narrative import enrich_career_event_forecast
from .career_field_narrative import (
    enrich_western_career_fields,
    enrich_western_career_identity,
)
from .llm_client import LLMUnavailableError
from .orchestrators.career_forecast import build_career_forecast

logger = logging.getLogger(__name__)


def _professional_context(req: CareerForecastReportRequest) -> Dict[str, Any] | None:
    if req.professional_context is None:
        return None
    return req.professional_context.model_dump(
        mode="json", exclude_none=True, exclude_unset=True
    ) or None


async def _enrich_report_events(
    career_forecast: Dict[str, Any], *, full_narrative_requested: bool
) -> str | None:
    """Use validated event prose when available, retaining deterministic copy on failure."""
    report = career_forecast.get("report_content") or {}
    events = report.get("event_forecast")
    if not isinstance(events, dict):
        return None
    event_model = None
    try:
        event_model = await enrich_career_event_forecast(
            events, career_forecast.get("career_profile") or {}
        )
    except LLMUnavailableError as exc:
        logger.warning("CAREER_EVENT_NARRATIVE_FALLBACK: %s", exc)

    # Keep JSON, the PDF, and the validated report envelope on one reading.
    career_forecast["event_forecast"] = events
    if event_model and not full_narrative_requested:
        career_forecast["llm_used"] = True
        career_forecast["llm_model"] = event_model
        report.setdefault("calculation", {})["narrative_model"] = event_model
    return event_model


async def _enrich_western_reader_copy(
    career_forecast: Dict[str, Any], report_content: Dict[str, Any]
) -> tuple[str | None, str | None]:
    """Run independent field and identity copy requests together."""
    field_task = enrich_western_career_fields(career_forecast, report_content)
    identity_task = enrich_western_career_identity(career_forecast, report_content)
    results = await asyncio.gather(field_task, identity_task, return_exceptions=True)

    field_model: str | None = None
    identity_model: str | None = None
    field_result, identity_result = results
    if isinstance(field_result, BaseException):
        if isinstance(field_result, LLMUnavailableError):
            logger.warning("CAREER_FIELD_NARRATIVE_FALLBACK: %s", field_result)
        else:
            raise field_result
    else:
        field_model = field_result
        if field_model:
            report_content["reader_content"]["fields"]["llm_model"] = field_model

    if isinstance(identity_result, BaseException):
        if isinstance(identity_result, LLMUnavailableError):
            logger.warning("CAREER_IDENTITY_NARRATIVE_FALLBACK: %s", identity_result)
        else:
            raise identity_result
    else:
        identity_model = identity_result
        if identity_model:
            report_content["career_inferences"]["llm_identity_model"] = identity_model
    return field_model, identity_model


async def prepare_career_report(
    request_data: Dict[str, Any], *, as_of_date: date
) -> Dict[str, Any]:
    """Calculate, interpret, validate, and return the data needed for PDF rendering.

    This function runs from the background report worker, after the API has
    durably queued the validated request. LLM tasks that consume the same
    calculated source independently are run concurrently to reduce total job
    time; narrative stages that depend on enriched content remain ordered.
    """
    req = CareerForecastReportRequest.model_validate(request_data)
    chart_input = req.chart_input.model_dump()
    professional_context = _professional_context(req)
    forecast = await run_in_threadpool(
        build_career_forecast,
        chart_input,
        name=req.name,
        place_label=req.place_label,
        include_dasha=req.include_dasha,
        include_remedies=req.include_remedies,
        options=req.options.model_dump(),
        professional_context=professional_context,
        as_of_date=as_of_date,
    )
    forecast["llm_interpretation"] = None
    forecast["llm_used"] = False
    forecast["llm_model"] = None
    forecast["report_content"] = await run_in_threadpool(
        build_career_report_content,
        forecast,
        chart_input,
        professional_context=professional_context,
        include_dasha=req.include_dasha,
        include_remedies=req.include_remedies,
        report_options=req.options.model_dump(),
        as_of_date=as_of_date,
    )

    model: str | None = None
    if req.llm:
        # Both enrichments read the same calculated report and mutate distinct
        # sections, so overlap the network wait while preserving their output.
        await _enrich_western_reader_copy(forecast, forecast["report_content"])
        generated_narrative, model = await generate_career_report_narrative(
            forecast,
            forecast["report_content"],
            professional_context=professional_context,
            options=req.options.model_dump(),
        )
        await run_in_threadpool(
            apply_career_report_narrative,
            forecast["report_content"],
            generated_narrative,
            model,
        )

        # Coaching and event explanations are independent after the main
        # narrative has been applied. Run their network waits concurrently.
        tasks = [_enrich_report_events(forecast, full_narrative_requested=True)]
        if professional_context:
            tasks.append(
                generate_career_coaching(
                    forecast["report_content"], professional_context
                )
            )
        results = await asyncio.gather(*tasks, return_exceptions=True)
        event_result = results[0]
        if isinstance(event_result, BaseException):
            if isinstance(event_result, LLMUnavailableError):
                logger.warning("CAREER_EVENT_NARRATIVE_FALLBACK: %s", event_result)
            else:
                raise event_result

        if professional_context:
            coaching_result = results[1]
            if isinstance(coaching_result, BaseException):
                if isinstance(coaching_result, LLMUnavailableError):
                    logger.warning("CAREER_FORECAST_COACHING_FALLBACK: %s", coaching_result)
                else:
                    raise coaching_result
            else:
                await run_in_threadpool(
                    apply_career_coaching,
                    forecast["report_content"],
                    coaching_result,
                )

        forecast["llm_interpretation"] = generated_narrative["executive_summary"]
        forecast["llm_used"] = True
        forecast["llm_model"] = model
        forecast["report_content"]["calculation"]["narrative_model"] = model

    event_model = None
    if req.llm:
        event_model = event_result if isinstance(event_result, str) else None
    narrative_model = model if req.llm else event_model
    if narrative_model:
        forecast["report_content"]["calculation"]["narrative_model"] = narrative_model

    try:
        forecast["report_content"]["l3_contract"] = await run_in_threadpool(
            build_career_report_v1,
            forecast,
            forecast["report_content"],
            chart_input,
            professional_context=professional_context,
            narrative_model=narrative_model,
            narrative_temperature=0.7 if narrative_model else None,
        )
    except CareerReportIntegrityError as exc:
        raise LLMUnavailableError(
            "Generated career report failed integrity validation"
        ) from exc

    return forecast
