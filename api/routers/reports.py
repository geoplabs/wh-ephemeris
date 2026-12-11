"""Endpoints for report generation and status retrieval."""

import os
import re
import secrets
import hmac
from pathlib import Path

from fastapi import APIRouter, HTTPException, Body, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from ..schemas import ReportCreateRequest, ReportStatus
from ..schemas.reports import ReportListItem, ReportListResponse, ReportSubmissionStatus
from ..jobs.queue import enqueue_report_job_with_access
from ..services.job_store import STORE
from ..services.forecast_reports import _resolve_download_url
from ..services.dynamodb_job_store import DynamoDBReportJobStore
from ..services.report_access import (
    InvalidReportIdentity,
    authorize_report_job,
    guest_access_path,
    report_access_is_enforced,
    report_identity_from_request,
    report_submission_identity,
)


router = APIRouter(prefix="/v1/reports", tags=["reports"])
_REPORT_ID_RE = re.compile(r"^rpt_[a-f0-9]{18}$")


def _get_report_job(rid: str, request: Request | None = None) -> dict | None:
    """Read shared job state and recover older local PDFs if needed."""

    if request is None and report_access_is_enforced():
        # Never let an internal/helper call accidentally skip the durable-mode
        # owner or capability check.
        raise HTTPException(status_code=404, detail="NOT_FOUND")

    job = STORE.get(rid)
    if job:
        if request is not None:
            try:
                allowed = authorize_report_job(request, rid, job, STORE)
            except InvalidReportIdentity as exc:
                raise HTTPException(status_code=401, detail="Invalid registered-account assertion.") from exc
            if not allowed:
                # Do not reveal whether another customer's report ID exists.
                raise HTTPException(status_code=404, detail="NOT_FOUND")
        return job
    if not re.fullmatch(r"rpt_[a-f0-9]{18}", rid):
        return job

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
            if request is not None:
                try:
                    allowed = authorize_report_job(request, rid, recovered, STORE)
                except InvalidReportIdentity as exc:
                    raise HTTPException(
                        status_code=401,
                        detail="Invalid registered-account assertion.",
                    ) from exc
                if not allowed:
                    raise HTTPException(status_code=404, detail="NOT_FOUND")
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


@router.get("", response_model=ReportListResponse)
def list_account_reports(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=64),
) -> ReportListResponse:
    """List report summaries belonging to the verified signed-in account."""
    try:
        owner_scope = report_identity_from_request(request)
    except InvalidReportIdentity as exc:
        raise HTTPException(
            status_code=401, detail="Invalid registered-account assertion."
        ) from exc
    if not owner_scope:
        raise HTTPException(status_code=401, detail="Registered-account identity is required.")
    if not isinstance(STORE, DynamoDBReportJobStore):
        raise HTTPException(status_code=501, detail="ACCOUNT_REPORT_LIST_NOT_CONFIGURED")
    try:
        rows, next_cursor = STORE.list_for_owner(
            owner_scope, limit=limit, cursor=cursor
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid report-list cursor.") from exc
    return ReportListResponse(
        reports=[
            ReportListItem(
                **row,
                download_url=(
                    f"/v1/reports/{row['report_id']}/download"
                    if row["status"] in {"queued", "processing", "done"}
                    else None
                ),
            )
            for row in rows
        ],
        next_cursor=next_cursor,
    )


@router.post("", response_model=ReportSubmissionStatus, status_code=202)
def create_report(
    request: Request,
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
) -> ReportSubmissionStatus:
    """Enqueue a PDF report for rendering."""

    if req.product not in VALID_PRODUCTS:
        raise HTTPException(status_code=400, detail="Invalid product_id")

    try:
        identity = report_submission_identity(request)
    except InvalidReportIdentity as exc:
        raise HTTPException(
            status_code=401, detail="Invalid registered-account assertion."
        ) from exc
    payload = req.model_dump()
    rid, guest_access_token = enqueue_report_job_with_access(
        payload,
        owner_scope_hash=identity.owner_scope_hash,
        issue_guest_access=identity.is_guest,
    )
    status = ReportStatus(
        report_id=rid,
        status="queued",
        download_url=f"/v1/reports/{rid}/download",
    )
    return ReportSubmissionStatus(
        **status.model_dump(),
        guest_access_url=(
            guest_access_path(rid, guest_access_token) if guest_access_token else None
        ),
    )


@router.get("/{rid}", response_model=ReportStatus)
def get_report(rid: str, request: Request) -> ReportStatus:
    job = _get_report_job(rid, request)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")

    url = _report_download_url(rid, job)

    return ReportStatus(
        report_id=rid,
        status=job["status"],
        download_url=url,
        error=job.get("error"),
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


@router.get("/{rid}/open", response_class=HTMLResponse, include_in_schema=False)
def open_guest_report(rid: str) -> HTMLResponse:
    """Serve a data-free shell that reads the bearer token from the URL fragment.

    The fragment never reaches the server. The shell moves it into a request
    header, then the ordinary report routes validate it before returning data.
    """
    if not _REPORT_ID_RE.fullmatch(rid):
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    nonce = secrets.token_urlsafe(18)
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Your report</title><style>html,body{{height:100%;margin:0;font:16px system-ui,sans-serif;color:#19334d}}body{{display:flex;flex-direction:column}}#status{{padding:1rem}}iframe{{border:0;flex:1;width:100%}}</style></head>
<body data-report-id="{rid}"><div id="status" role="status">Opening your report…</div><iframe title="Your report" hidden></iframe>
<script nonce="{nonce}">
(() => {{
  const rid = document.body.dataset.reportId;
  const token = decodeURIComponent(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  const status = document.getElementById("status");
  const frame = document.querySelector("iframe");
  if (!token) {{ status.textContent = "This report link is incomplete. Open the original email link."; return; }}
  const headers = {{"X-Report-Access-Token": token}};
  const fail = () => {{ status.textContent = "This report link is invalid or has been revoked."; }};
  async function poll() {{
    try {{
      const response = await fetch(`/v1/reports/${{rid}}`, {{headers, cache: "no-store"}});
      if (!response.ok) {{ fail(); return; }}
      const job = await response.json();
      if (job.status === "error") {{ status.textContent = "The report could not be generated. Please contact support."; return; }}
      if (job.status !== "done") {{ status.textContent = "Your report is being prepared…"; setTimeout(poll, 2500); return; }}
      const pdf = await fetch(`/v1/reports/${{rid}}/download`, {{headers, cache: "no-store"}});
      if (!pdf.ok) {{ fail(); return; }}
      const objectUrl = URL.createObjectURL(await pdf.blob());
      frame.src = objectUrl; frame.hidden = false; status.remove();
    }} catch (_) {{ status.textContent = "Could not load the report. Check your connection and reload this page."; }}
  }}
  poll();
}})();
</script></body></html>"""
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, private",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex, nofollow",
            "Content-Security-Policy": (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-src blob:; base-uri 'none'; form-action 'none'"
            ),
        },
    )


@router.delete("/{rid}/guest-access")
def revoke_guest_report_access(rid: str, request: Request) -> dict[str, int | bool]:
    """Revoke the presented guest link, or all links as the registered owner."""
    job = _get_report_job(rid, request)
    if not job:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if not isinstance(STORE, DynamoDBReportJobStore):
        raise HTTPException(status_code=501, detail="GUEST_ACCESS_NOT_CONFIGURED")

    token = request.headers.get("X-Report-Access-Token")
    if token:
        return {"revoked": STORE.revoke_guest_access(rid, token)}

    try:
        owner_scope = report_identity_from_request(request)
    except InvalidReportIdentity as exc:
        raise HTTPException(
            status_code=401, detail="Invalid registered-account assertion."
        ) from exc
    stored_scope = job.get("owner_scope_hash")
    if not owner_scope or not stored_scope or not hmac.compare_digest(owner_scope, stored_scope):
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    return {"revoked_count": STORE.revoke_all_guest_access(rid)}


@router.get("/{rid}/download")
def download_report(rid: str, request: Request):
    """Resolve a stable report link after its asynchronous render completes."""
    job = _get_report_job(rid, request)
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
def download_career_report_json(rid: str, request: Request):
    """Return the exact validated career-report-v1 JSON used for the PDF."""

    job = _get_report_job(rid, request)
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
def download_yearly_forecast_json(rid: str, request: Request):
    """Return the interpreted yearly forecast JSON generated for the PDF."""

    job = _get_report_job(rid, request)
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
def download_monthly_forecast_json(rid: str, request: Request):
    """Return the monthly forecast JSON used to render the queued PDF."""

    job = _get_report_job(rid, request)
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

