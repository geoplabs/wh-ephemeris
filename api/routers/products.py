import hashlib
import json
import logging
import os
from datetime import date, datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException
from starlette.concurrency import run_in_threadpool

from ..jobs.queue import enqueue_report_job
from ..schemas.products import (
    CareerForecastRequest,
    CareerForecastReportRequest,
    CareerForecastResponse,
    KarmaPastLifeRequest,
    KarmaPastLifeResponse,
    SpiritualGrowthRequest,
    SpiritualGrowthResponse,
)
from ..schemas.yearly_forecast_report import YearlyForecastQueuedReportRequest
from ..schemas.monthly_forecast_report import MonthlyForecastQueuedReportRequest
from ..schemas.natal_report import NatalReportRequest
from ..schemas.transit_report import TransitReportRequest
from ..schemas.numerology_report import NumerologyReportRequest
from ..schemas.reports import ReportStatus
from ..services.career_forecast_llm import generate_career_forecast_interpretation
from ..services.career_event_narrative import enrich_career_event_forecast
from ..services.job_store import STORE
from ..services.llm_client import LLMUnavailableError
from ..services.orchestrators.career_forecast import build_career_forecast
from ..services.orchestrators.karma_pastlife import build_karma_pastlife
from ..services.orchestrators.spiritual_growth import build_spiritual_growth
from ..services.forecast_reports import _owner_segment
from ..services.chart_settings import normalize_chart_settings
from ..services.numerology import NUMEROLOGY_METHOD_VERSION, NUMEROLOGY_REPORT_VERSION

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/products", tags=["products"])


def _find_existing_report_id(fingerprint: str) -> str | None:
    return STORE.find_by_fingerprint(fingerprint)


def _career_forecast_as_of() -> date:
    """Use UTC because forecast transit intervals and boundaries are UTC-based."""
    return datetime.now(timezone.utc).date()


def _professional_context(req: CareerForecastRequest) -> Dict[str, Any] | None:
    if req.professional_context is None:
        return None
    return req.professional_context.model_dump(
        mode="json", exclude_none=True, exclude_unset=True
    ) or None


def _career_report_fingerprint(req: CareerForecastReportRequest, as_of: date) -> str:
    request_data = req.model_dump(mode="json", exclude_none=True)
    professional_context = _professional_context(req)
    if professional_context is None:
        request_data.pop("professional_context", None)
    else:
        request_data["professional_context"] = professional_context
    identity = {
        "product": "career_forecast_pdf",
        "request": request_data,
    }
    # Version every PDF output, including keyed requests. A retained
    # idempotency key must not pin a customer to an obsolete report layout or
    # interpretation pipeline after a release.
    from ..services.career_event_forecast import CAREER_EVENT_VERSION
    from ..services.career_event_narrative import EVENT_NARRATIVE_VERSION
    from ..services.career_inferences import CAREER_INFERENCE_VERSION
    from ..services.career_monthly_forecast import (
        MONTHLY_CAREER_VERSION,
        MONTHLY_LABEL_VERSION,
    )
    from ..services.career_monthly_remedies import MONTHLY_REMEDY_VERSION
    from ..services.career_reader_content import CAREER_READER_VERSION
    from ..services.career_pdf_layout import CAREER_PDF_LAYOUT_VERSION
    from ..services.career_aptitude import CAREER_APTITUDE_VERSION
    from ..services.career_yogas import CAREER_YOGA_RULE_VERSION
    from ..services.career_story import CAREER_STORY_VERSION
    from ..services.career_report_integrity import CAREER_REPORT_PROMPT_VERSION
    from ..schemas.career_report_v1 import CAREER_REPORT_GENERATOR_VERSION
    from ..services.pdf_renderer import get_career_pdf_renderer

    identity["report_versions"] = {
        "event_forecast": CAREER_EVENT_VERSION,
        "event_narrative": EVENT_NARRATIVE_VERSION,
        "inferences": CAREER_INFERENCE_VERSION,
        "layout": CAREER_PDF_LAYOUT_VERSION,
        "monthly_forecast": MONTHLY_CAREER_VERSION,
        "monthly_labels": MONTHLY_LABEL_VERSION,
        "monthly_remedies": MONTHLY_REMEDY_VERSION,
        "reader": CAREER_READER_VERSION,
        "report_generator": CAREER_REPORT_GENERATOR_VERSION,
        "report_prompt": CAREER_REPORT_PROMPT_VERSION,
        "story": CAREER_STORY_VERSION,
        "aptitude": CAREER_APTITUDE_VERSION,
        "yogas": CAREER_YOGA_RULE_VERSION,
    }
    # Keep cached reports distinct when operations switch rendering engines.
    identity["pdf_renderer"] = get_career_pdf_renderer()
    # A keyed retry keeps its original report, including across UTC midnight.
    # Unkeyed requests may refresh the date-dependent forecast on a new day.
    if req.idempotency_key is None:
        identity["as_of_date"] = as_of.isoformat()
    encoded = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "career-forecast-request-v2:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _career_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued career report metadata is unavailable")
    status = job["status"]
    error = None
    if status == "error":
        app_env = (os.getenv("APP_ENV") or "development").strip().lower()
        if app_env in {"dev", "development", "local"}:
            error = job.get("error") or "REPORT_RENDER_FAILED"
        else:
            error = "REPORT_RENDER_FAILED"
    return ReportStatus(
        report_id=report_id,
        status=status,
        download_url=f"/v1/reports/{report_id}/download" if status != "error" else None,
        error=error,
    )


def _existing_career_report(
    request_fingerprint: str
) -> ReportStatus | None:
    report_id = _find_existing_report_id(request_fingerprint)
    if not report_id:
        return None
    job = STORE.get(report_id)
    if job and job.get("status") == "error":
        # Let the request rebuild its render payload. STORE.create will reset
        # this failed fingerprint to queued when enqueue_report_job saves it.
        return None
    return _career_report_status(report_id)


async def _enrich_career_pdf_events(
    career_forecast: Dict[str, Any], *, full_narrative_requested: bool
) -> str | None:
    """Use validated event prose when available, retaining deterministic cards on failure."""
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

    # Keep the JSON event reading, PDF and validated report envelope on the
    # same structured interpretation.
    career_forecast["event_forecast"] = events
    if event_model and not full_narrative_requested:
        career_forecast["llm_used"] = True
        career_forecast["llm_model"] = event_model
        report.setdefault("calculation", {})["narrative_model"] = event_model
    return event_model


async def _build_career_forecast_response(
    req: CareerForecastRequest,
    llm_options: Dict[str, Any] | None = None,
    run_llm: bool = True,
    *,
    as_of_date: date | None = None,
) -> Dict[str, Any]:
    """Build deterministic chart results, then optionally add an LLM interpretation."""
    as_of = as_of_date or _career_forecast_as_of()
    professional_context = _professional_context(req)
    forecast = await run_in_threadpool(
        build_career_forecast,
        req.chart_input.model_dump(),
        name=req.name,
        place_label=req.place_label,
        include_dasha=req.include_dasha,
        include_remedies=req.include_remedies,
        options=req.options.model_dump(),
        professional_context=professional_context,
        as_of_date=as_of,
    )
    forecast["llm_interpretation"] = None
    forecast["llm_used"] = False
    forecast["llm_model"] = None

    if req.llm and run_llm:
        interpretation, model = await generate_career_forecast_interpretation(
            forecast,
            professional_context=professional_context,
            options=llm_options if llm_options is not None else req.options.model_dump(),
        )
        await enrich_career_event_forecast(forecast["event_forecast"], forecast["career_profile"])
        forecast["llm_interpretation"] = interpretation
        forecast["llm_used"] = True
        forecast["llm_model"] = model

    return forecast


@router.post(
    "/career-forecast",
    response_model=CareerForecastResponse,
    summary="Create a career profile and 24-month forecast",
)
async def career_forecast(req: CareerForecastRequest = Body(...)):
    """
    Create a natal career profile from vocation, work-style, discipline,
    income, and work-routine indicators.

    The 10th house and Midheaven are the primary vocation indicators; the
    10th-house ruler contextualizes them. Sun and Saturn provide supporting
    direction and sustained-effort themes. The 2nd and 6th houses add income
    and routine context; no single placement determines an occupation.

    For Vedic charts with a known birth time, ``include_dasha`` adds
    Vimshottari periods overlapping the next three years as timing context.
    ``monthly_forecast`` adds 24 consecutive monthly periods using calculated
    Saturn/Jupiter contacts (and the selected outer planets for modern Western
    charts). Transit calculation is independent of ``include_dasha``. Each
    monthly period includes its dated evidence and any Dasha changes; these
    are symbolic themes, not predictions of specific career events.
    With an unknown birth time, house and angle career indicators, house
    occupants, and dasha timing are omitted. The response explains this in
    ``limitations`` and also reports ``header.time_known``.

    Set ``llm`` to true to add a personalized interpretation from the configured
    LLM. The calculated chart fields remain the source of truth; if LLM generation
    fails, the endpoint returns 502 instead of silently returning without it.
    """
    try:
        forecast = await _build_career_forecast_response(req)
        return CareerForecastResponse.model_validate(forecast)
    except HTTPException:
        raise
    except LLMUnavailableError as exc:
        logger.exception("CAREER_FORECAST_LLM_ERROR")
        raise HTTPException(
            status_code=502,
            detail="Career interpretation is unavailable. Please retry later.",
        ) from exc
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("CAREER_FORECAST_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to generate career forecast."
        ) from exc


@router.post(
    "/career-forecast/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue a downloadable career forecast PDF",
)
async def career_forecast_report(
    req: CareerForecastReportRequest = Body(...)
) -> ReportStatus:
    """Persist a career-report request and queue all report work in the background.

    Identical retries reuse saved output for the current report version and
    return the current job status. A report-version update creates a refreshed
    PDF; without an idempotency key, the forecast also refreshes on the next
    UTC calendar day. Forecast calculation, interpretation, and PDF rendering
    happen in the report worker after this endpoint returns.
    """
    try:
        as_of = _career_forecast_as_of()
        request_fingerprint = _career_report_fingerprint(req, as_of)
        existing = await run_in_threadpool(
            _existing_career_report,
            request_fingerprint,
        )
        if existing is not None:
            return existing
        chart_input = req.chart_input.model_dump()
        storage_options = req.options.model_dump()
        if req.customer_id:
            storage_options["customer_id"] = req.customer_id
        owner_segment = _owner_segment(chart_input, storage_options)

        request_data = req.model_dump(
            mode="json",
            exclude_none=True,
            exclude={"idempotency_key", "branding"},
        )
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "career_forecast_pdf",
                "career_report_request": request_data,
                "as_of_date": as_of.isoformat(),
                "branding": req.branding.model_dump() if req.branding else None,
                "owner_segment": owner_segment,
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        status = await run_in_threadpool(_career_report_status, report_id)
        return status
    except HTTPException:
        raise
    except LLMUnavailableError as exc:
        logger.exception("CAREER_FORECAST_REPORT_LLM_ERROR")
        raise HTTPException(
            status_code=502,
            detail="Career report interpretation is unavailable. Please retry later.",
        ) from exc
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("CAREER_FORECAST_REPORT_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue career forecast report."
        ) from exc


def _yearly_forecast_report_fingerprint(req: YearlyForecastQueuedReportRequest) -> str:
    from ..services.yearly_forecast_report import (
        YEARLY_FORECAST_REPORT_PIPELINE_VERSION,
        WESTERN_YEARLY_FORECAST_REPORT_PIPELINE_VERSION,
    )

    request_data = req.model_dump(mode="json", exclude_none=True)
    system = str(getattr(req.chart_input, "system", "western") or "western").casefold()
    identity = {
        "product": "yearly_forecast_report_pdf",
        "pipeline_version": (
            WESTERN_YEARLY_FORECAST_REPORT_PIPELINE_VERSION
            if system == "western"
            else YEARLY_FORECAST_REPORT_PIPELINE_VERSION
        ),
        "request": request_data,
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "yearly-forecast-report-request-v1:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _yearly_forecast_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued yearly report metadata is unavailable")
    return ReportStatus(
        report_id=report_id,
        status=job["status"],
        download_url=(
            f"/v1/reports/{report_id}/download"
            if job["status"] != "error"
            else None
        ),
        error=job.get("error"),
    )


@router.post(
    "/yearly-forecast/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue an interpreted yearly forecast PDF",
)
async def yearly_forecast_report_pdf(
    req: YearlyForecastQueuedReportRequest = Body(...),
) -> ReportStatus:
    """Queue the existing yearly forecast interpretation and PDF pipeline."""

    try:
        request_fingerprint = _yearly_forecast_report_fingerprint(req)
        from ..services.yearly_forecast_report import _normalize_chart_settings

        chart_input = _normalize_chart_settings(
            req.chart_input.model_dump(mode="json")
        )
        options = req.options.model_dump(mode="json", exclude_none=True)
        if req.customer_id:
            options["customer_id"] = req.customer_id
        request_data = {
            "chart_input": chart_input,
            "options": options,
            "llm": req.llm,
            "name": req.name,
            "place_label": req.place_label,
        }
        owner_segment = _owner_segment(chart_input, options)
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "yearly_forecast_report_pdf",
                "yearly_forecast_request": request_data,
                "owner_segment": owner_segment,
                "branding": req.branding.model_dump(exclude_none=True) if req.branding else {},
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        status = await run_in_threadpool(_yearly_forecast_report_status, report_id)
        return status
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("YEARLY_FORECAST_REPORT_QUEUE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue yearly forecast report."
        ) from exc


def _monthly_forecast_report_fingerprint(req: MonthlyForecastQueuedReportRequest) -> str:
    from ..services.monthly_forecast_report import (
        MONTHLY_FORECAST_REPORT_PIPELINE_VERSION,
        VEDIC_MONTHLY_FORECAST_REPORT_PIPELINE_VERSION,
    )

    system = str(getattr(req.chart_input, "system", "western")).casefold()
    identity = {
        "product": "monthly_forecast_report_pdf",
        "pipeline_version": (
            VEDIC_MONTHLY_FORECAST_REPORT_PIPELINE_VERSION
            if system == "vedic"
            else MONTHLY_FORECAST_REPORT_PIPELINE_VERSION
        ),
        "request": req.model_dump(mode="json", exclude_none=True),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "monthly-forecast-report-request-v1:" + hashlib.sha256(
        encoded.encode("utf-8")
    ).hexdigest()


def _monthly_forecast_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued monthly report metadata is unavailable")
    return ReportStatus(
        report_id=report_id,
        status=job["status"],
        download_url=(
            f"/v1/reports/{report_id}/download"
            if job["status"] != "error"
            else None
        ),
        error=job.get("error"),
    )


def _natal_report_fingerprint(
    req: NatalReportRequest, chart_input: Dict[str, Any] | None = None
) -> str:
    request_data = req.model_dump(mode="json", exclude_none=True)
    if chart_input is not None:
        request_data["chart_input"] = chart_input
    system = str((chart_input or {}).get("system") or req.chart_input.system).casefold()
    fingerprint_chart = request_data.get("chart_input") or {}
    chart_options = fingerprint_chart.get("options") or {}
    house_system = str(
        fingerprint_chart.get("house_system")
        or chart_options.get("house_system")
        or "placidus"
    ).casefold().replace("-", "_").replace(" ", "_")
    pipeline_version = (
        "natal-full-report-68-vedic-dasha-period-roles-appendix"
        if system == "vedic" else
        "natal-full-report-44-section01-editorial-length-margin"
        if house_system == "placidus" else
        "natal-full-report-39-section01-editorial-length-margin"
    )
    identity = {
        "product": "natal_full_report_pdf",
        "pipeline_version": pipeline_version,
        "request": request_data,
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "natal-full-report-request-v1:" + hashlib.sha256(
        encoded.encode("utf-8")
    ).hexdigest()


def _natal_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued natal report metadata is unavailable")
    return ReportStatus(
        report_id=report_id,
        status=job["status"],
        download_url=(
            f"/v1/reports/{report_id}/download"
            if job["status"] != "error"
            else None
        ),
        error=job.get("error"),
        warnings=job.get("warnings"),
    )


def _existing_natal_report(
    request_fingerprint: str
) -> ReportStatus | None:
    report_id = _find_existing_report_id(request_fingerprint)
    if not report_id:
        return None
    job = STORE.get(report_id)
    if job and job.get("status") == "error":
        return None
    return _natal_report_status(report_id)


@router.post(
    "/natal/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue a natal birth chart PDF",
)
async def natal_report_pdf(req: NatalReportRequest) -> ReportStatus:
    """Queue natal chart calculation and PDF rendering in the shared report worker."""
    try:
        chart_input = normalize_chart_settings(
            req.chart_input.model_dump(mode="json", exclude_none=True)
        )
        request_fingerprint = _natal_report_fingerprint(req, chart_input)
        existing = await run_in_threadpool(
            _existing_natal_report, request_fingerprint
        )
        if existing is not None:
            return existing

        storage_options = {"customer_id": req.customer_id} if req.customer_id else {}
        owner_segment = _owner_segment(chart_input, storage_options)
        request_data = req.model_dump(mode="json", exclude_none=True)
        request_data["chart_input"] = chart_input
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "natal_full_report_pdf",
                "natal_report_request": request_data,
                "owner_segment": owner_segment,
                "branding": (
                    req.branding.model_dump(mode="json", exclude_none=True)
                    if req.branding
                    else {}
                ),
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        status = await run_in_threadpool(_natal_report_status, report_id)
        return status
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("NATAL_REPORT_QUEUE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue natal chart report."
        ) from exc


def _existing_monthly_forecast_report(
    request_fingerprint: str
) -> ReportStatus | None:
    report_id = _find_existing_report_id(request_fingerprint)
    if not report_id:
        return None
    job = STORE.get(report_id)
    if job and job.get("status") == "error":
        return None
    return _monthly_forecast_report_status(report_id)


def _transit_report_fingerprint(req: TransitReportRequest) -> str:
    from ..services.transit_report import TRANSIT_REPORT_PIPELINE_VERSION

    identity = {
        "product": "transit_timeline_report_pdf",
        "pipeline_version": TRANSIT_REPORT_PIPELINE_VERSION,
        "request": req.model_dump(mode="json", exclude_none=True),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "transit-timeline-report-request-v1:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _transit_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued transit report metadata is unavailable")
    return ReportStatus(
        report_id=report_id,
        status=job["status"],
        download_url=(
            f"/v1/reports/{report_id}/download" if job["status"] != "error" else None
        ),
        error=job.get("error"),
    )


def _existing_transit_report(request_fingerprint: str) -> ReportStatus | None:
    report_id = _find_existing_report_id(request_fingerprint)
    if not report_id:
        return None
    job = STORE.get(report_id)
    if job and job.get("status") == "error":
        return None
    return _transit_report_status(report_id)


@router.post(
    "/transit/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue a Western or Vedic transit timeline PDF",
)
async def transit_timeline_report_pdf(req: TransitReportRequest = Body(...)) -> ReportStatus:
    """Queue a detailed six-month-or-longer transit timeline PDF."""
    try:
        request_fingerprint = _transit_report_fingerprint(req)
        existing = await run_in_threadpool(
            _existing_transit_report,
            request_fingerprint,
        )
        if existing is not None:
            return existing

        chart_input = normalize_chart_settings(
            req.chart_input.model_dump(mode="json", exclude_none=True)
        )
        options = req.options.model_dump(mode="json", exclude_none=True)
        if req.customer_id:
            options["customer_id"] = req.customer_id
        owner_segment = _owner_segment(chart_input, options)
        request_data = {
            "chart_input": chart_input,
            "window": {"from": req.window.start.isoformat(), "to": req.window.end.isoformat()},
            "options": req.options.model_dump(mode="json", exclude_none=True),
            "name": req.name,
            "place_label": req.place_label,
            "llm": req.llm,
        }
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "transit_timeline_report_pdf",
                "transit_report_request": request_data,
                "owner_segment": owner_segment,
                "branding": (
                    req.branding.model_dump(mode="json", exclude_none=True)
                    if req.branding
                    else {}
                ),
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        return await run_in_threadpool(_transit_report_status, report_id)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("TRANSIT_REPORT_QUEUE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue transit timeline report."
        ) from exc


def _numerology_report_fingerprint(
    req: NumerologyReportRequest, prepared_date: date
) -> str:
    identity = {
        "product": "numerology_report_pdf",
        "pipeline_version": NUMEROLOGY_REPORT_VERSION,
        "method_version": NUMEROLOGY_METHOD_VERSION,
        "request": req.model_dump(mode="json", exclude_none=True),
    }
    # The prepared date controls the displayed report date and current age/
    # Pinnacle stage. Match the career report policy: unkeyed requests refresh
    # when that date changes; an explicit idempotency key keeps its original
    # report identity stable.
    if req.idempotency_key is None:
        identity["as_of_date"] = prepared_date.isoformat()
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "numerology-report-request-v1:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _numerology_report_status(report_id: str) -> ReportStatus:
    job = STORE.get(report_id)
    if job is None:
        raise RuntimeError("Queued numerology report metadata is unavailable")
    return ReportStatus(
        report_id=report_id,
        status=job["status"],
        download_url=(f"/v1/reports/{report_id}/download" if job["status"] != "error" else None),
        error=job.get("error"),
    )


def _existing_numerology_report(request_fingerprint: str) -> ReportStatus | None:
    report_id = _find_existing_report_id(request_fingerprint)
    if not report_id:
        return None
    job = STORE.get(report_id)
    if job and job.get("status") == "error":
        return None
    return _numerology_report_status(report_id)


@router.post(
    "/numerology/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue a detailed Pythagorean numerology PDF",
)
async def numerology_report_pdf(req: NumerologyReportRequest = Body(...)) -> ReportStatus:
    """Queue the fixed-structure numerology report in the shared PDF worker."""
    try:
        prepared_date = datetime.now(timezone.utc).date()
        if req.birth_date > prepared_date:
            raise HTTPException(status_code=422, detail="birth_date cannot be in the future.")
        request_fingerprint = _numerology_report_fingerprint(req, prepared_date)
        existing = await run_in_threadpool(
            _existing_numerology_report,
            request_fingerprint,
        )
        if existing is not None:
            return existing

        owner_segment = _owner_segment(
            {}, {"customer_id": req.customer_id} if req.customer_id else {}
        )
        request_data = {
            "birth_date": req.birth_date.isoformat(),
            "full_birth_name": req.full_birth_name,
            "forecast_year": req.forecast_year,
            "prepared_date": prepared_date.isoformat(),
        }
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "numerology_report_pdf",
                "numerology_report_request": request_data,
                "owner_segment": owner_segment,
                "branding": (
                    req.branding.model_dump(mode="json", exclude_none=True)
                    if req.branding
                    else {}
                ),
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        return await run_in_threadpool(_numerology_report_status, report_id)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("NUMEROLOGY_REPORT_QUEUE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue numerology report."
        ) from exc


@router.post(
    "/monthly-forecast/report",
    response_model=ReportStatus,
    status_code=202,
    summary="Queue a personalized monthly horoscope PDF",
)
async def monthly_forecast_report_pdf(
    req: MonthlyForecastQueuedReportRequest = Body(...),
) -> ReportStatus:
    """Queue the existing monthly calculations and render an interpreted Sections 00-07 report."""

    try:
        request_fingerprint = _monthly_forecast_report_fingerprint(req)
        existing = await run_in_threadpool(
            _existing_monthly_forecast_report,
            request_fingerprint,
        )
        if existing is not None:
            return existing

        chart_input = req.chart_input.model_dump(mode="json")
        options = req.options.model_dump(mode="json")
        if req.customer_id:
            options["customer_id"] = req.customer_id
        owner_segment = _owner_segment(chart_input, options)
        request_data = {
            "chart_input": chart_input,
            "options": options,
            "name": req.name,
            "place_label": req.place_label,
            "llm": req.llm,
        }
        report_id = await run_in_threadpool(
            enqueue_report_job,
            {
                "product": "monthly_forecast_report_pdf",
                "monthly_forecast_request": request_data,
                "branding": (
                    req.branding.model_dump(mode="json", exclude_none=True)
                    if req.branding
                    else {}
                ),
                "owner_segment": owner_segment,
                "idempotency_key": req.idempotency_key,
            },
            request_fingerprint=request_fingerprint,
        )
        status = await run_in_threadpool(_monthly_forecast_report_status, report_id)
        return status
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("MONTHLY_FORECAST_REPORT_QUEUE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to queue monthly forecast report."
        ) from exc


@router.post("/karma-pastlife", response_model=KarmaPastLifeResponse)
def karma_pastlife(req: KarmaPastLifeRequest = Body(...)):
    """
    Dedicated karma / past-life report: Rahu/Ketu nodes, 12th-house carryover
    and Saturn karmic themes composed into a single payload.
    """
    try:
        return build_karma_pastlife(
            req.chart_input.model_dump(),
            name=req.name,
            place_label=req.place_label,
            include_remedies=req.include_remedies,
        )
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("KARMA_PASTLIFE_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to generate karma past-life report."
        ) from exc


@router.post("/spiritual-growth", response_model=SpiritualGrowthResponse)
def spiritual_growth(req: SpiritualGrowthRequest = Body(...)):
    """
    Dedicated spiritual-growth report: 9th/12th house, Jupiter and node axis
    themes with suggested practices composed into a single payload.
    """
    try:
        return build_spiritual_growth(
            req.chart_input.model_dump(),
            name=req.name,
            place_label=req.place_label,
            include_remedies=req.include_remedies,
        )
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover - unexpected runtime
        logger.exception("SPIRITUAL_GROWTH_ERROR")
        raise HTTPException(
            status_code=500, detail="Failed to generate spiritual growth report."
        ) from exc
