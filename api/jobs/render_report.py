"""Background worker that builds and renders PDF reports in-process."""

import asyncio
import json
import logging
import re
import threading
import traceback
from dataclasses import dataclass, field
from queue import Empty
from datetime import date, datetime
from pathlib import Path
from time import perf_counter, time as wall_time
from typing import Dict, Any

from ..services.inproc_queue import Q
from ..services.job_store import STORE
from ..services.dynamodb_job_store import ReportJobLeaseLost
from ..services.pdf_renderer import (
    render_career_forecast_pdf,
    render_western_natal_pdf,
    render_viewmodel_pdf,
)
from ..services.forecast_reports import (
    build_yearly_pdf_payload,
    build_monthly_pdf_payload,
    _should_use_s3,
    _report_storage_key,
    _upload_to_s3,
    _resolve_download_url,
)
from ..services.wheel_svg import simple_wheel_svg

from ..routers.charts import compute_chart
from ..schemas import ComputeRequest

import os
from zoneinfo import ZoneInfo
_ASSETS_BASE = Path(
    os.getenv(
        "REPORTS_STORAGE_DIR",
        str(Path(os.getenv("HOME", "/opt/app")) / "data" / "dev-assets" / "reports"),
    )
)
_JOB_HEARTBEAT_SECONDS = 15
_JOB_LEASE_SECONDS = 120
logger = logging.getLogger(__name__)
_timing_logger = logging.getLogger("whathoroscope.timing.western_yearly")
_timing_logger.setLevel(logging.INFO)
_timing_logger.propagate = False
if not _timing_logger.handlers:
    _timing_handler = logging.StreamHandler()
    _timing_handler.setLevel(logging.INFO)
    _timing_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    _timing_logger.addHandler(_timing_handler)


@dataclass
class _ClaimedReportJob:
    report_id: str
    lease_token: str
    receive_count: int
    max_receive_count: int
    completion: threading.Event = field(default_factory=threading.Event)


def _natal_narratives_with_validation_fallback(
    source_fields: list[dict[str, Any]],
    options: dict[str, Any],
    *,
    language: str,
    report_id: str,
) -> tuple[dict[str, dict[str, str]] | None, bool]:
    """Return LLM copy, or signal deterministic-copy fallback for validation failures."""
    from ..services.natal_report_llm import (
        NatalReportNarrativeValidationError,
        generate_natal_report_narratives,
    )
    from ..services.natal_qa_editor import qa_edit_natal_narratives

    try:
        narratives = asyncio.run(
            generate_natal_report_narratives(source_fields, options=options)
        )
    except NatalReportNarrativeValidationError:
        logger.warning(
            "NATAL_REPORT_LLM_VALIDATION_FALLBACK report_id=%s requested_llm=true fallback_llm=false",
            report_id,
        )
        return None, True
    return (
        qa_edit_natal_narratives(narratives, source_fields, language=language),
        False,
    )


def enqueue_claimed_report_job(
    report_id: str,
    *,
    lease_token: str,
    receive_count: int,
    max_receive_count: int = 5,
) -> threading.Event:
    """Submit an already claimed durable job to the shared report renderer."""
    if not re.fullmatch(r"[a-f0-9]{32,64}", lease_token):
        raise ValueError("Invalid durable report lease token.")
    item = _ClaimedReportJob(
        report_id=report_id,
        lease_token=lease_token,
        receive_count=max(1, int(receive_count)),
        max_receive_count=max(1, int(max_receive_count)),
    )
    Q.put(item)
    return item.completion


def _report_pdf_path(
    report_id: str, owner_segment: str | None, lease_token: str | None
) -> Path:
    report_dir = _ASSETS_BASE / owner_segment if owner_segment else _ASSETS_BASE
    if lease_token:
        report_dir = report_dir / "attempts" / lease_token
    report_dir.mkdir(parents=True, exist_ok=True)
    return report_dir / f"{report_id}.pdf"


def _report_attempt_storage_key(
    report_id: str, owner_segment: str | None, lease_token: str | None
) -> str:
    storage_key = _report_storage_key(report_id, owner_segment)
    if not lease_token:
        return storage_key
    parent, filename = storage_key.rsplit("/", 1) if "/" in storage_key else ("", storage_key)
    attempt = f"attempts/{lease_token}/{filename}"
    return f"{parent}/{attempt}" if parent else attempt


def _natal_birth_time_label(chart_input: Dict[str, Any]) -> str:
    if chart_input.get("time_known") is False:
        return "Birth time unknown"
    raw_time = str(chart_input.get("time") or "").strip()
    place = chart_input.get("place") or {}
    timezone_name = str(place.get("tz") or "").strip()
    try:
        local = datetime.fromisoformat(f"{chart_input['date']}T{raw_time}")
        if timezone_name:
            local = local.replace(tzinfo=ZoneInfo(timezone_name))
            return local.strftime("%H:%M:%S %Z")
        return local.strftime("%H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return raw_time or "Birth time not provided"


def _validate_rendered_pdf(path: Path) -> None:
    """Refuse to mark a report complete unless a PDF was actually written."""
    if not path.is_file():
        raise FileNotFoundError("PDF renderer returned without creating the output file")
    size = path.stat().st_size
    if size < 16:
        raise ValueError("PDF renderer created an empty or incomplete output file")
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("PDF renderer output has no PDF file signature")
        stream.seek(max(0, size - 2048))
        if b"%%EOF" not in stream.read():
            raise ValueError("PDF renderer output is missing its end marker")


def _log_western_yearly_timing(
    report_id: str,
    stage: str,
    duration_ms: float,
    *,
    llm_enabled: bool,
    details: str = "",
) -> None:
    _timing_logger.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s duration_ms=%.1f llm_enabled=%s%s",
        report_id,
        stage,
        duration_ms,
        str(llm_enabled).lower(),
        f" {details}" if details else "",
    )


def _emit_report_worker_metrics(
    report_id: str,
    product: str,
    outcome: str,
    duration_ms: float,
) -> None:
    """Emit low-cardinality CloudWatch Embedded Metric Format for durable jobs."""
    safe_product = re.sub(r"[^A-Za-z0-9_.-]", "_", product or "unknown")[:64]
    safe_outcome = (
        outcome
        if outcome in {"completed", "failed", "retry", "stale_lease"}
        else "failed"
    )
    namespace = os.getenv(
        "REPORT_WORKER_METRIC_NAMESPACE", "WhatHoroscope/ReportWorker"
    )
    event = {
        "_aws": {
            "Timestamp": int(wall_time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [[], ["Product", "Outcome"]],
                    "Metrics": [
                        {"Name": "ReportJobDurationMs", "Unit": "Milliseconds"},
                        {"Name": "TerminalReportFailures", "Unit": "Count"},
                        {"Name": "RetryableReportFailures", "Unit": "Count"},
                    ],
                }
            ],
        },
        "event": "REPORT_JOB_METRICS",
        "report_id": report_id,
        "Product": safe_product,
        "Outcome": safe_outcome,
        "ReportJobDurationMs": max(0.0, float(duration_ms)),
        "TerminalReportFailures": 1 if safe_outcome == "failed" else 0,
        "RetryableReportFailures": 1 if safe_outcome == "retry" else 0,
    }
    # EMF must be a standalone JSON log event; logging's timestamp/level prefix
    # would prevent CloudWatch from extracting the metrics.
    print(json.dumps(event, separators=(",", ":")), flush=True)


def _start_western_yearly_timing(
    report_id: str,
    stage: str,
    *,
    llm_enabled: bool,
) -> None:
    _timing_logger.info(
        "WESTERN_YEARLY_TIMING report_id=%s stage=%s event=start llm_enabled=%s",
        report_id,
        stage,
        str(llm_enabled).lower(),
    )


def _start_job_heartbeat(
    rid: str, lease_token: str | None = None
) -> tuple[threading.Event, threading.Thread]:
    """Keep a processing lease alive while calculations, LLM, or rendering run."""
    stop = threading.Event()

    def pulse() -> None:
        while not stop.wait(_JOB_HEARTBEAT_SECONDS):
            try:
                still_owned = STORE.heartbeat(rid, lease_token=lease_token)
                if not still_owned:
                    logger.error("REPORT_JOB_LEASE_LOST report_id=%s", rid)
                    return
            except Exception:
                # A transient metadata-store error should not terminate the
                # report worker; the next pulse retries the lease refresh.
                logger.exception("REPORT_JOB_HEARTBEAT_FAILED report_id=%s", rid)
                continue

    thread = threading.Thread(target=pulse, name=f"report-heartbeat-{rid}", daemon=True)
    thread.start()
    return stop, thread


def _build_payload(chart_req: Dict[str, Any]) -> Dict[str, Any]:
    """Build payload for PDF renderer by computing chart data."""

    res = compute_chart(ComputeRequest(**chart_req["chart_input"]))
    data = res.model_dump() if hasattr(res, "model_dump") else res
    data["chart_input"] = chart_req["chart_input"]
    data["wheel_svg"] = simple_wheel_svg(data.get("bodies", []))
    return data


def worker_loop() -> None:
    while True:
        try:
            queue_item = Q.get(timeout=2)
        except Empty:
            # Queues are process-local, while SQLite is shared. Polling lets
            # any live worker pick up a job if the API process that enqueued it
            # exits before its local queue is consumed.
            if (os.getenv("REPORT_JOB_STORE_BACKEND") or "sqlite").strip().casefold() != "dynamodb":
                for stale_id in STORE.requeue_stale_processing(_JOB_LEASE_SECONDS):
                    Q.put(stale_id)
                for pending_id in STORE.queued_ids():
                    Q.put(pending_id)
            continue
        external_job = queue_item if isinstance(queue_item, _ClaimedReportJob) else None
        rid = external_job.report_id if external_job else str(queue_item)
        lease_token = external_job.lease_token if external_job else None
        receive_count = external_job.receive_count if external_job else None
        heartbeat_stop = None
        heartbeat_thread = None
        worker_started_at = None
        queue_wait_ms = None
        western_yearly_timing = False
        yearly_llm_enabled = False
        current_stage = "claim"
        product_name = "unknown"
        job_outcome = "failed"
        completion_warnings: list[str] = []
        try:
            # Multiple API workers may restore the same queued ID at startup.
            # Claiming in the shared store ensures only one renders it.
            if external_job:
                state = STORE.get_worker_state(rid)
                if (
                    not state
                    or state.get("status") != "processing"
                    or state.get("lease_token") != lease_token
                ):
                    continue
            elif not STORE.claim(rid):
                continue
            worker_started_at = perf_counter()
            heartbeat_stop, heartbeat_thread = _start_job_heartbeat(rid, lease_token)
            job = STORE.get(rid)
            if not job:
                continue
            payload = job["payload"]
            product = payload["product"]
            product_name = str(product)
            yearly_request_data = payload.get("yearly_forecast_request") or {}
            yearly_chart_data = yearly_request_data.get("chart_input") or {}
            western_yearly_timing = (
                product == "yearly_forecast_report_pdf"
                and str(yearly_chart_data.get("system") or "western").casefold()
                == "western"
            )
            yearly_llm_enabled = bool(yearly_request_data.get("llm", True))
            if western_yearly_timing:
                created_at = job.get("created_at")
                if created_at is not None:
                    try:
                        queue_wait_ms = max(0.0, (wall_time() - float(created_at)) * 1000.0)
                    except (TypeError, ValueError, OverflowError):
                        queue_wait_ms = None
                if queue_wait_ms is not None:
                    _log_western_yearly_timing(
                        rid,
                        "queue_wait",
                        queue_wait_ms,
                        llm_enabled=yearly_llm_enabled,
                        details="from_request_creation_to_worker_claim",
                    )
            ci = payload.get("chart_input")
            brand = payload.get("branding") or {}
            options = payload.get("options") or {}
            out = _report_pdf_path(rid, payload.get("owner_segment"), lease_token)
            if product == "western_natal_pdf":
                data = _build_payload(payload)
                render_western_natal_pdf(data, str(out), branding=brand)
            elif product == "advanced_natal_pdf":
                from ..services.narratives.assembler import interpret_natal

                data = interpret_natal(ci, payload.get("options") or {})
                render_western_natal_pdf(
                    data, str(out), branding=brand, template_name="advanced_natal.html.j2"
                )
            elif product == "transit_forecast_pdf":
                from ..services.narratives.assembler import interpret_transits

                window = payload.get(
                    "window", {"from": "2025-01-01", "to": "2025-01-31"}
                )
                data = interpret_transits(ci, window, payload.get("options") or {})
                render_western_natal_pdf(
                    data,
                    str(out),
                    branding=brand,
                    template_name="transit_forecast.html.j2",
                )
            elif product == "yearly_forecast_pdf":
                from ..services.forecast_builders import yearly_payload
                payload_opts = options or {"year": 2025}
                data = yearly_payload(ci, payload_opts)
                context = build_yearly_pdf_payload(ci, payload_opts, data)
                render_western_natal_pdf(
                    context,
                    str(out),
                    branding=brand,
                    template_name="yearly_forecast.html.j2",
                )
            elif product == "monthly_horoscope_pdf":
                from ..services.forecast_builders import monthly_payload
                payload_opts = options or {"year": 2025, "month": 8}
                data = monthly_payload(ci, payload_opts)
                context = build_monthly_pdf_payload(ci, payload_opts, data)
                render_western_natal_pdf(
                    context,
                    str(out),
                    branding=brand,
                    template_name="monthly_horoscope.html.j2",
                )
            elif product == "numerology_report_pdf":
                request_data = payload.get("numerology_report_request")
                if not request_data:
                    raise ValueError(
                        "numerology_report_pdf requires 'numerology_report_request'"
                    )
                from ..services.numerology import build_numerology_report
                from ..services.numerology.pdf import render_numerology_report_pdf

                report_json = build_numerology_report(
                    birth_date=date.fromisoformat(request_data["birth_date"]),
                    full_birth_name=request_data["full_birth_name"],
                    forecast_year=int(request_data["forecast_year"]),
                    as_of_date=date.fromisoformat(request_data["prepared_date"]),
                )
                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                render_numerology_report_pdf(
                    report_json,
                    out,
                    branding=brand,
                )
            elif product == "compatibility_pdf":
                from ..services.narratives.assembler import interpret_compatibility

                other = payload.get("partner_chart_input") or {}
                data = interpret_compatibility(ci, other, payload.get("options") or {})
                render_western_natal_pdf(
                    data,
                    str(out),
                    branding=brand,
                    template_name="compatibility_detailed.html.j2",
                )
            elif product == "remedies_pdf":
                from ..services.remedies_engine import compute_remedies
                data = {"items": compute_remedies(ci, allow_gemstones=True)}
                render_western_natal_pdf(
                    data,
                    str(out),
                    branding=brand,
                    template_name="remedies.html.j2",
                )
            elif product == "full_natal_pdf":
                vm = payload.get("viewmodel")
                if not vm:
                    raise ValueError("full_natal_pdf requires 'viewmodel' in payload")
                render_viewmodel_pdf(
                    vm, str(out), branding=brand, template_name="full_natal.html.j2"
                )
            elif product == "natal_full_report_pdf":
                request_data = payload.get("natal_report_request")
                if not request_data:
                    raise ValueError(
                        "natal_full_report_pdf requires 'natal_report_request'"
                    )
                from ..schemas.natal_report import NatalReportRequest
                from ..services.orchestrators.natal_full import build_viewmodel
                from ..services.natal_report_pdf import render_natal_report_pdf

                natal_request = NatalReportRequest.model_validate(request_data)
                chart_input = natal_request.chart_input.model_dump(mode="json")
                vm = build_viewmodel(
                    chart_input,
                    name=natal_request.name,
                    place_label=natal_request.place_label,
                    include_interpretation=natal_request.include_interpretation,
                    include_remedies=natal_request.include_remedies,
                    include_dasha=natal_request.include_dasha,
                    interpretation_options=natal_request.options.model_dump(
                        exclude_none=True
                    ),
                )
                place = chart_input.get("place") or {}
                vm["header"].update(
                    {
                        "birth_date": chart_input.get("date"),
                        "birth_time": chart_input.get("time"),
                        "birth_time_label": _natal_birth_time_label(chart_input),
                        "timezone": place.get("tz"),
                        "time_known": chart_input.get("time_known", True),
                        "birth_time_precision": chart_input.get("birth_time_precision"),
                        "birth_time_uncertainty_minutes": chart_input.get("birth_time_uncertainty_minutes"),
                        "include_dasha": natal_request.include_dasha,
                    }
                )
                if natal_request.llm:
                    from ..services.natal_report_pdf import build_natal_llm_source_fields

                    source_fields = build_natal_llm_source_fields(vm)
                    narrative_options = natal_request.options.model_dump(exclude_none=True)
                    narrative_options["chart_system"] = str(chart_input.get("system") or "western").casefold()
                    narratives, used_fallback = _natal_narratives_with_validation_fallback(
                        source_fields,
                        narrative_options,
                        language=natal_request.options.language,
                        report_id=rid,
                    )
                    if used_fallback:
                        vm["llm_enabled"] = False
                        completion_warnings.append(
                            "LLM narrative validation failed; standard non-LLM report copy was used."
                        )
                    else:
                        vm["llm_enabled"] = True
                        vm["llm_narratives"] = narratives
                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                render_natal_report_pdf(vm, out, branding=brand)
            elif product == "career_forecast_pdf":
                career_forecast = payload.get("career_forecast")
                if not career_forecast:
                    request_data = payload.get("career_report_request")
                    if not request_data:
                        raise ValueError(
                            "career_forecast_pdf requires a report request payload"
                        )
                    from ..services.career_report_preparation import prepare_career_report

                    as_of_value = payload.get("as_of_date")
                    if not as_of_value:
                        raise ValueError(
                            "career_forecast_pdf requires 'as_of_date' in payload"
                        )
                    career_forecast = asyncio.run(
                        prepare_career_report(
                            request_data,
                            as_of_date=date.fromisoformat(as_of_value),
                        )
                    )
                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                report_json = (
                    (career_forecast.get("report_content") or {}).get("l3_contract")
                )
                if isinstance(report_json, dict):
                    # Keep the validated JSON endpoint usable without retaining
                    # the full chart, forecast, and interpretation payload in
                    # frequently polled job metadata.
                    STORE.store_career_report_json(
                        rid, report_json, lease_token=lease_token
                    )
                render_career_forecast_pdf(
                    career_forecast, str(out), branding=brand
                )
            elif product == "yearly_forecast_report_pdf":
                request_data = payload.get("yearly_forecast_request")
                if not request_data:
                    raise ValueError(
                        "yearly_forecast_report_pdf requires 'yearly_forecast_request'"
                    )
                from ..schemas.yearly_forecast_report import YearlyForecastRequest
                from ..services.yearly_forecast_report import (
                    build_interpreted_yearly_report,
                    render_yearly_report_to_path,
                )

                yearly_request = YearlyForecastRequest.model_validate(request_data)
                current_stage = "yearly_report_build"
                yearly_build_started = perf_counter()
                if western_yearly_timing:
                    _start_western_yearly_timing(
                        rid, "report_build_total", llm_enabled=yearly_llm_enabled
                    )
                try:
                    yearly_report = asyncio.run(
                        build_interpreted_yearly_report(
                            yearly_request,
                            report_id=rid if western_yearly_timing else None,
                        )
                    )
                finally:
                    if western_yearly_timing:
                        _log_western_yearly_timing(
                            rid,
                            "report_build_total",
                            (perf_counter() - yearly_build_started) * 1000.0,
                            llm_enabled=yearly_llm_enabled,
                        )
                current_stage = "report_json_storage"
                report_store_started = perf_counter()
                if western_yearly_timing:
                    _start_western_yearly_timing(
                        rid, "report_json_storage", llm_enabled=yearly_llm_enabled
                    )
                STORE.store_report_output(
                    rid,
                    "yearly_forecast",
                    yearly_report.model_dump(mode="json"),
                    lease_token=lease_token,
                )
                if western_yearly_timing:
                    _log_western_yearly_timing(
                        rid,
                        "report_json_storage",
                        (perf_counter() - report_store_started) * 1000.0,
                        llm_enabled=yearly_llm_enabled,
                    )
                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                render_options = dict(request_data.get("options") or {})
                if request_data.get("name"):
                    render_options["name"] = request_data["name"]
                if request_data.get("place_label"):
                    render_options["place_label"] = request_data["place_label"]
                current_stage = "pdf_render"
                pdf_render_started = perf_counter()
                if western_yearly_timing:
                    _start_western_yearly_timing(
                        rid, "pdf_render", llm_enabled=yearly_llm_enabled
                    )
                try:
                    render_yearly_report_to_path(
                        yearly_report,
                        out,
                        branding=brand,
                        chart_input=request_data.get("chart_input") or {},
                        options=render_options,
                    )
                finally:
                    if western_yearly_timing:
                        _log_western_yearly_timing(
                            rid,
                            "pdf_render",
                            (perf_counter() - pdf_render_started) * 1000.0,
                            llm_enabled=yearly_llm_enabled,
                        )
            elif product == "monthly_forecast_report_pdf":
                request_data = payload.get("monthly_forecast_request")
                if not request_data:
                    raise ValueError(
                        "monthly_forecast_report_pdf requires 'monthly_forecast_request'"
                    )
                from ..services.monthly_forecast_report import (
                    build_monthly_forecast_report,
                )

                chart_input = request_data.get("chart_input") or {}
                monthly_options = request_data.get("options") or {}
                report_json, pdf_context = asyncio.run(
                    build_monthly_forecast_report(
                        chart_input,
                        monthly_options,
                        name=request_data.get("name"),
                        place_label=request_data.get("place_label"),
                        llm=bool(request_data.get("llm")),
                    )
                )
                report_json["pdf_download_url"] = f"/v1/reports/{rid}/download"
                STORE.store_report_output(
                    rid,
                    "monthly_forecast",
                    report_json,
                    lease_token=lease_token,
                )

                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                from ..services.monthly_horoscope_pdf import render_monthly_horoscope_pdf

                render_monthly_horoscope_pdf(
                    pdf_context,
                    out,
                    chart_input=chart_input,
                    options=monthly_options,
                    name=request_data.get("name"),
                    place_label=request_data.get("place_label"),
                    branding=brand,
                )
            elif product == "transit_timeline_report_pdf":
                request_data = payload.get("transit_report_request")
                if not request_data:
                    raise ValueError(
                        "transit_timeline_report_pdf requires 'transit_report_request'"
                    )
                from ..services.transit_report import build_transit_report

                chart_input = request_data.get("chart_input") or {}
                report_json = asyncio.run(
                    build_transit_report(
                        chart_input,
                        request_data.get("window") or {},
                        request_data.get("options") or {},
                        name=request_data.get("name"),
                        place_label=request_data.get("place_label"),
                        llm=bool(request_data.get("llm", True)),
                    )
                )
                report_json["pdf_download_url"] = f"/v1/reports/{rid}/download"
                STORE.store_report_output(
                    rid,
                    "transit_timeline",
                    report_json,
                    lease_token=lease_token,
                )

                owner_segment = payload.get("owner_segment")
                out = _report_pdf_path(rid, owner_segment, lease_token)
                from ..services.transit_report_pdf import render_transit_report_pdf

                render_transit_report_pdf(report_json, out, branding=brand)
            elif product == "full_yearly_pdf":
                vm = payload.get("viewmodel")
                if not vm:
                    request_data = payload.get("yearly_full_request")
                    if not request_data:
                        raise ValueError(
                            "full_yearly_pdf requires a viewmodel or yearly_full_request"
                        )
                    from ..services.orchestrators.yearly_full import build_viewmodel

                    vm = build_viewmodel(
                        request_data.get("chart_input") or {},
                        request_data.get("options") or {},
                        name=request_data.get("name"),
                        place_label=request_data.get("place_label"),
                        include_interpretation=bool(
                            request_data.get("include_interpretation", True)
                        ),
                        include_dasha=bool(request_data.get("include_dasha", True)),
                    )
                if not vm:
                    raise ValueError("full_yearly_pdf could not build its viewmodel")
                render_viewmodel_pdf(
                    vm, str(out), branding=brand, template_name="full_yearly.html.j2"
                )
            elif product == "full_monthly_pdf":
                vm = payload.get("viewmodel")
                if not vm:
                    request_data = payload.get("monthly_full_request")
                    if not request_data:
                        raise ValueError(
                            "full_monthly_pdf requires a viewmodel or monthly_full_request"
                        )
                    from ..services.orchestrators.monthly_full import build_viewmodel

                    vm = build_viewmodel(
                        request_data.get("chart_input") or {},
                        request_data.get("options") or {},
                        name=request_data.get("name"),
                        place_label=request_data.get("place_label"),
                        include_interpretation=bool(
                            request_data.get("include_interpretation", True)
                        ),
                        include_dasha=bool(request_data.get("include_dasha", True)),
                    )
                    primary = brand.get("primary_hex")
                    if primary:
                        year = vm["header"]["year"]
                        month = vm["header"]["month"]
                        marked = [
                            int(item["date"].split("-")[2])
                            for item in vm["key_dates"]
                        ]
                        from ..services.mini_calendar_svg import mini_calendar_svg

                        vm["assets"]["mini_calendar_svg"] = mini_calendar_svg(
                            year, month, marked, primary=primary
                        )
                if not vm:
                    raise ValueError("full_monthly_pdf could not build its viewmodel")
                render_viewmodel_pdf(
                    vm, str(out), branding=brand, template_name="full_monthly.html.j2"
                )
            elif product == "spiritual_mission_pdf":
                data = {
                    "themes": [
                        "Growth via service and learning",
                        "Letting go of past attachments",
                    ],
                    "notes": [],
                }
                render_western_natal_pdf(
                    data,
                    str(out),
                    branding=brand,
                    template_name="spiritual_mission.html.j2",
                )
            else:
                raise ValueError("UNKNOWN_PRODUCT")
            current_stage = "pdf_validation"
            pdf_validation_started = perf_counter()
            if western_yearly_timing:
                _start_western_yearly_timing(
                    rid, "pdf_validation", llm_enabled=yearly_llm_enabled
                )
            try:
                _validate_rendered_pdf(out)
            finally:
                if western_yearly_timing:
                    _log_western_yearly_timing(
                        rid,
                        "pdf_validation",
                        (perf_counter() - pdf_validation_started) * 1000.0,
                        llm_enabled=yearly_llm_enabled,
                    )
            # The rendered PDF and status are sufficient after completion; do
            # not retain the full birth-chart/report payload indefinitely.
            completed = {"status": "done", "file_path": str(out), "payload": None}
            if completion_warnings:
                completed["warnings"] = completion_warnings
            if product in {
                "career_forecast_pdf",
                "natal_full_report_pdf",
                "yearly_forecast_report_pdf",
                "monthly_forecast_report_pdf",
                "transit_timeline_report_pdf",
                "numerology_report_pdf",
            }:
                owner_segment = payload.get("owner_segment")
                storage_key = _report_attempt_storage_key(
                    rid, owner_segment, lease_token
                )
                current_stage = "report_storage_upload"
                upload_started = perf_counter()
                if western_yearly_timing:
                    _start_western_yearly_timing(
                        rid,
                        "report_storage_upload_and_url",
                        llm_enabled=yearly_llm_enabled,
                    )
                try:
                    uploaded = _upload_to_s3(out, storage_key)
                    if _should_use_s3() and not uploaded:
                        logger.error("REPORT_S3_UPLOAD_FAILED report_id=%s", rid)
                        raise RuntimeError("Report artifact upload did not complete.")
                    completed["download_url"] = _resolve_download_url(
                        rid, owner_segment, storage_key if uploaded else None
                    )
                    completed["storage_key"] = storage_key if uploaded else None
                    completed["owner_segment"] = owner_segment
                finally:
                    if western_yearly_timing:
                        _log_western_yearly_timing(
                            rid,
                            "report_storage_upload_and_url",
                            (perf_counter() - upload_started) * 1000.0,
                            llm_enabled=yearly_llm_enabled,
                        )
            current_stage = "job_completion_update"
            STORE.update(rid, lease_token=lease_token, **completed)
            job_outcome = "completed"
            current_stage = None
        except Exception as exc:
            if western_yearly_timing:
                _timing_logger.error(
                    "WESTERN_YEARLY_TIMING report_id=%s stage_failed=%s error_type=%s",
                    rid,
                    current_stage or "unknown",
                    type(exc).__name__,
                )
            traceback.print_exc()
            error = "RENDER_FAILED"
            app_env = (os.getenv("APP_ENV") or "development").strip().lower()
            if app_env in {"dev", "development", "local"}:
                detail = str(exc).strip().replace("\r", " ").replace("\n", " ")
                error = f"RENDER_FAILED: {type(exc).__name__}"
                if detail:
                    error += f": {detail[:300]}"
            if lease_token:
                logger.error(
                    "REPORT_JOB_ATTEMPT_FAILED report_id=%s product=%s stage=%s error_type=%s",
                    rid,
                    product_name,
                    current_stage or "unknown",
                    type(exc).__name__,
                )
                max_receive_count = (
                    external_job.max_receive_count
                    if external_job
                    else max(1, int(os.getenv("REPORT_QUEUE_MAX_RECEIVE_COUNT", "5")))
                )
                try:
                    STORE.fail_attempt(
                        rid,
                        lease_token=lease_token,
                        error=error,
                        terminal=(receive_count or 1) >= max_receive_count,
                        max_attempts=max_receive_count,
                    )
                except ReportJobLeaseLost:
                    job_outcome = "stale_lease"
                    logger.warning(
                        "REPORT_JOB_FAILURE_IGNORED_STALE_LEASE report_id=%s", rid
                    )
                except Exception:
                    logger.exception("REPORT_JOB_FAILURE_PERSIST_FAILED report_id=%s", rid)
                else:
                    try:
                        failure_state = STORE.get_worker_state(rid)
                    except Exception:
                        logger.exception(
                            "REPORT_JOB_FAILURE_STATE_READ_FAILED report_id=%s", rid
                        )
                        failure_state = None
                    if failure_state and failure_state.get("status") == "queued":
                        job_outcome = "retry"
                    else:
                        job_outcome = "failed"
                        if failure_state and failure_state.get("status") == "error":
                            logger.error(
                                "REPORT_JOB_TERMINAL_FAILURE report_id=%s product=%s",
                                rid,
                                product_name,
                            )
            else:
                STORE.update(rid, status="error", error=error, payload=None)
        finally:
            if heartbeat_stop is not None:
                heartbeat_stop.set()
            if heartbeat_thread is not None:
                heartbeat_thread.join(timeout=1)
            if western_yearly_timing and worker_started_at is not None:
                worker_duration_ms = (perf_counter() - worker_started_at) * 1000.0
                details = f"queue_wait_ms={queue_wait_ms:.1f}" if queue_wait_ms is not None else ""
                if queue_wait_ms is not None:
                    details += f" end_to_end_ms={queue_wait_ms + worker_duration_ms:.1f}"
                _log_western_yearly_timing(
                    rid,
                    "worker_total",
                    worker_duration_ms,
                    llm_enabled=yearly_llm_enabled,
                    details=details,
                )
            if external_job and worker_started_at is not None:
                try:
                    _emit_report_worker_metrics(
                        rid,
                        product_name,
                        job_outcome,
                        (perf_counter() - worker_started_at) * 1000.0,
                    )
                except Exception:
                    logger.exception("REPORT_WORKER_METRIC_EMIT_FAILED report_id=%s", rid)
            if external_job:
                external_job.completion.set()
            Q.task_done()


_worker_thread = None


def ensure_worker_started(*, allow_durable_backend: bool = False) -> None:
    """Ensure a worker thread is running for rendering jobs."""

    global _worker_thread
    # A DynamoDB/SQS API deployment must remain a lightweight submission and
    # polling service. Its renderer runs in the separate worker service.
    if (
        not allow_durable_backend
        and (os.getenv("REPORT_JOB_STORE_BACKEND") or "sqlite").strip().casefold()
        == "dynamodb"
    ):
        return
    if _worker_thread and _worker_thread.is_alive():
        return

    _ASSETS_BASE.mkdir(parents=True, exist_ok=True)
    if (os.getenv("REPORT_JOB_STORE_BACKEND") or "sqlite").strip().casefold() != "dynamodb":
        for stale_id in STORE.requeue_stale_processing(_JOB_LEASE_SECONDS):
            Q.put(stale_id)
        # Recover jobs that were persisted as queued before a process restart.
        # Duplicate IDs across API workers are safe because worker_loop claims them
        # atomically through the shared SQLite store.
        for rid in STORE.queued_ids():
            Q.put(rid)
    _worker_thread = threading.Thread(target=worker_loop, daemon=True)
    _worker_thread.start()


if __name__ == "__main__":
    ensure_worker_started()
    # Keep the main process alive so the daemon thread can run
    import time
    while True:
        time.sleep(60)
