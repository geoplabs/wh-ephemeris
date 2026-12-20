"""Endpoints for report generation and status retrieval."""

import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Body
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

from ..schemas import ReportCreateRequest, ReportStatus
from ..jobs.queue import enqueue_report_job
from ..services.job_store import STORE
from ..services.forecast_reports import _resolve_download_url
from ..services.dynamodb_job_store import DynamoDBReportJobStore


router = APIRouter(prefix="/v1/reports", tags=["reports"])
_REPORT_ID_RE = re.compile(r"^rpt_[a-f0-9]{18}$")


def _get_report_job(rid: str) -> dict | None:
    """Read shared job state and recover older local PDFs if needed."""
    job = STORE.get(rid)
    if job:
        return job
    if not _REPORT_ID_RE.fullmatch(rid):
        return None

    # Before the persistent job index was added, completed PDFs could outlive
    # the in-memory metadata after a restart. Re-index only an exact report-ID
    # filename under the configured local report directory.
    reports_dir = Path(os.getenv("HOME", "/opt/app")) / "data" / "dev-assets" / "reports"
    candidates = [reports_dir / f"{rid}.pdf"]
    if reports_dir.is_dir():
        candidates.extend(
            folder / f"{rid}.pdf"
            for folder in reports_dir.iterdir()
            if folder.is_dir()
        )
    for candidate in candidates:
        try:
            candidate.resolve().relative_to(reports_dir.resolve())
        except (OSError, ValueError):
            continue
        recovered = STORE.restore_completed_file(rid, str(candidate))
        if recovered:
            return recovered
    return None


VALID_PRODUCTS = {
    "western_natal_pdf",
    "advanced_natal_pdf",
    "transit_forecast_pdf",
    "vedic_natal_pdf",
    "yearly_forecast_pdf",
    "monthly_forecast_report_pdf",
    "monthly_horoscope_pdf",
    "compatibility_pdf",
    "remedies_pdf",
    "spiritual_mission_pdf",
}


@router.post("", response_model=ReportStatus, status_code=202)
def create_report(
    req: ReportCreateRequest = Body(
        ...,
        example={
            "product": "western_natal_pdf",
            "chart_input": {
                "system": "western",
                "date": "1990-08-18",
                "time": "14:32:00",
                "time_known": True,
                "place": {"lat": 17.385, "lon": 78.4867, "tz": "Asia/Kolkata"},
            },
        },
    ),
) -> ReportStatus:
    """Enqueue a PDF report for rendering."""
    if req.product not in VALID_PRODUCTS:
        raise HTTPException(status_code=400, detail="Invalid product_id")

    rid = enqueue_report_job(req.model_dump())
    return ReportStatus(
        report_id=rid,
        status="queued",
        download_url=f"/v1/reports/{rid}/download",
    )


@router.get("/{rid}", response_model=ReportStatus)
def get_report(rid: str) -> ReportStatus:
    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")

    url = _report_download_url(rid, job)

    return ReportStatus(
        report_id=rid,
        status=job["status"],
        download_url=url,
        error=job.get("error"),
        warnings=job.get("warnings"),
    )


def _report_download_url(rid: str, job: dict) -> str | None:
    """Return the stable API download endpoint for every non-error report."""
    if job.get("status") in {"queued", "processing", "done"}:
        return f"/v1/reports/{rid}/download"

    return None


def _resolve_report_asset_url(rid: str, job: dict) -> str | None:
    """Resolve the finished report's actual local or object-storage URL."""
    if job.get("status") != "done":
        return None
    if job.get("storage_key"):
        return _resolve_download_url(
            rid, job.get("owner_segment"), job["storage_key"]
        )
    stored_url = job.get("download_url")
    if stored_url and stored_url != f"/v1/reports/{rid}/download":
        return stored_url
    if job.get("file_path"):
        # Preserve customer-scoped subdirectories when serving local PDFs.
        dev_assets_dir = Path(os.getenv("HOME", "/opt/app")) / "data" / "dev-assets"
        try:
            relative_path = Path(job["file_path"]).resolve().relative_to(
                dev_assets_dir.resolve()
            )
        except (OSError, ValueError):
            return None
        return f"/dev-assets/{relative_path.as_posix()}"
    return None


@router.get("/{rid}/download")
def download_report(rid: str):
    """Resolve a stable report link after its asynchronous render completes."""
    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if job.get("status") in {"queued", "processing"}:
        raise HTTPException(status_code=409, detail="REPORT_NOT_READY")
    if job.get("status") == "error":
        raise HTTPException(
            status_code=410,
            detail=job.get("error") or "REPORT_RENDER_FAILED",
        )

    if isinstance(STORE, DynamoDBReportJobStore):
        artifact = STORE.get_report_artifact(rid)
        if not artifact:
            raise HTTPException(status_code=404, detail="REPORT_FILE_NOT_FOUND")

        def stream_object():
            body = artifact["body"]
            try:
                yield from body.iter_chunks(chunk_size=64 * 1024)
            finally:
                body.close()

        headers = {
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'inline; filename="report.pdf"',
            "X-Content-Type-Options": "nosniff",
        }
        if artifact.get("content_length") is not None:
            headers["Content-Length"] = str(artifact["content_length"])
        return StreamingResponse(
            stream_object(),
            media_type="application/pdf",
            headers=headers,
        )

    url = _resolve_report_asset_url(rid, job)
    if not url:
        raise HTTPException(status_code=404, detail="REPORT_FILE_NOT_FOUND")
    return RedirectResponse(url=url, status_code=307)


@router.get("/{rid}/career-report.json")
def download_career_report_json(rid: str):
    """Return the exact validated career-report-v1 JSON used for the PDF."""

    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")

    payload = job.get("payload") or {}
    report_json = STORE.get_career_report_json(rid)
    if payload.get("product") != "career_forecast_pdf" and not isinstance(report_json, dict):
        raise HTTPException(status_code=404, detail="CAREER_REPORT_JSON_NOT_FOUND")

    if not isinstance(report_json, dict):
        # Backward compatibility for completed jobs created before report
        # preparation moved into the worker.
        forecast = payload.get("career_forecast") or {}
        report_content = forecast.get("report_content") or {}
        report_json = report_content.get("l3_contract")
    if not isinstance(report_json, dict):
        raise HTTPException(status_code=409, detail="CAREER_REPORT_JSON_NOT_AVAILABLE")

    return JSONResponse(
        content=report_json,
        headers={
            "Cache-Control": "private, no-store",
            "X-Report-Id": rid,
            "X-Report-Status": str(job.get("status", "unknown")),
        },
    )


@router.get("/{rid}/yearly-forecast.json")
def download_yearly_forecast_json(rid: str):
    """Return the interpreted yearly forecast JSON generated for the PDF."""

    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if job.get("product") != "yearly_forecast_report_pdf":
        raise HTTPException(status_code=404, detail="YEARLY_FORECAST_JSON_NOT_FOUND")

    report_json = STORE.get_report_output(rid, "yearly_forecast")
    if not isinstance(report_json, dict):
        if job.get("status") == "error":
            raise HTTPException(
                status_code=410,
                detail=job.get("error") or "YEARLY_FORECAST_JSON_UNAVAILABLE",
            )
        raise HTTPException(status_code=409, detail="YEARLY_FORECAST_JSON_NOT_READY")

    return JSONResponse(
        content=report_json,
        headers={
            "Cache-Control": "private, no-store",
            "X-Report-Id": rid,
            "X-Report-Status": str(job.get("status", "unknown")),
        },
    )


@router.get("/{rid}/monthly-forecast.json")
def download_monthly_forecast_json(rid: str):
    """Return the monthly forecast JSON used to render the queued PDF."""

    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if job.get("product") != "monthly_forecast_report_pdf":
        raise HTTPException(status_code=404, detail="MONTHLY_FORECAST_JSON_NOT_FOUND")

    report_json = STORE.get_report_output(rid, "monthly_forecast")
    if not isinstance(report_json, dict):
        if job.get("status") == "error":
            raise HTTPException(
                status_code=410,
                detail=job.get("error") or "MONTHLY_FORECAST_JSON_UNAVAILABLE",
            )
        raise HTTPException(status_code=409, detail="MONTHLY_FORECAST_JSON_NOT_READY")

    return JSONResponse(
        content=report_json,
        headers={
            "Cache-Control": "private, no-store",
            "X-Report-Id": rid,
            "X-Report-Status": str(job.get("status", "unknown")),
        },
    )


@router.get("/{rid}/transit-timeline.json")
def download_transit_timeline_json(rid: str):
    """Return the calculated Western or Vedic event data used by the PDF."""
    job = _get_report_job(rid)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if job.get("product") != "transit_timeline_report_pdf":
        raise HTTPException(status_code=404, detail="TRANSIT_TIMELINE_JSON_NOT_FOUND")

    report_json = STORE.get_report_output(rid, "transit_timeline")
    if not isinstance(report_json, dict):
        if job.get("status") == "error":
            raise HTTPException(
                status_code=410,
                detail=job.get("error") or "TRANSIT_TIMELINE_JSON_UNAVAILABLE",
            )
        raise HTTPException(status_code=409, detail="TRANSIT_TIMELINE_JSON_NOT_READY")

    return JSONResponse(
        content=report_json,
        headers={
            "Cache-Control": "private, no-store",
            "X-Report-Id": rid,
            "X-Report-Status": str(job.get("status", "unknown")),
        },
    )

