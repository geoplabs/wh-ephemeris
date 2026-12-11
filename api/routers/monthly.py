from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from typing import Optional, Dict, Any

from ..schemas.charts import ChartInput
from ..schemas.monthly_viewmodel import MonthlyViewModel
from ..services.orchestrators.monthly_full import build_viewmodel
from ..jobs.queue import enqueue_report_job_with_access
from ..schemas.reports import ReportSubmissionStatus
from ..services.report_access import (
    InvalidReportIdentity,
    guest_access_path,
    report_submission_identity,
)

router = APIRouter(prefix="/v1/monthly", tags=["monthly"])


class MonthlyFullRequest(BaseModel):
    chart_input: ChartInput
    options: Dict[str, Any]
    name: Optional[str] = None
    place_label: Optional[str] = None
    include_interpretation: bool = True
    include_dasha: bool = True

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "chart_input": {
                    "system": "vedic",
                    "date": "1990-08-18",
                    "time": "14:32:00",
                    "time_known": True,
                    "place": {"lat": 17.385, "lon": 78.4867, "tz": "Asia/Kolkata"},
                    "options": {"ayanamsha": "lahiri", "house_system": "whole_sign"},
                },
                "options": {
                    "year": 2025,
                    "month": 9,
                    "step_days": 1,
                    "transit_bodies": [
                        "Sun",
                        "Mercury",
                        "Venus",
                        "Mars",
                        "Jupiter",
                        "Saturn",
                        "Moon",
                    ],
                    "aspects": {
                        "types": [
                            "conjunction",
                            "opposition",
                            "square",
                            "trine",
                            "sextile",
                        ],
                        "orb_deg": 3.0,
                    },
                },
                "name": "Sample User",
                "place_label": "Hyderabad, India",
                "include_interpretation": True,
                "include_dasha": True,
            }
        }
    )


@router.post("/full", response_model=MonthlyViewModel)
def monthly_full(req: MonthlyFullRequest):
    vm = build_viewmodel(
        req.chart_input.model_dump(),
        req.options,
        name=req.name,
        place_label=req.place_label,
        include_interpretation=req.include_interpretation,
        include_dasha=req.include_dasha,
    )
    return vm


class MonthlyReportRequest(MonthlyFullRequest):
    branding: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None


@router.post("/full/report", response_model=ReportSubmissionStatus)
def monthly_full_report(request: Request, req: MonthlyReportRequest):
    try:
        identity = report_submission_identity(request)
    except InvalidReportIdentity as exc:
        raise HTTPException(
            status_code=401, detail="Invalid registered-account assertion."
        ) from exc
    brand = req.branding or {}
    rid, guest_token = enqueue_report_job_with_access(
        {
            "product": "full_monthly_pdf",
            "monthly_full_request": {
                "chart_input": req.chart_input.model_dump(mode="json"),
                "options": req.options,
                "name": req.name,
                "place_label": req.place_label,
                "include_interpretation": req.include_interpretation,
                "include_dasha": req.include_dasha,
            },
            "branding": brand,
            "idempotency_key": req.idempotency_key,
        },
        owner_scope_hash=identity.owner_scope_hash,
        issue_guest_access=identity.is_guest,
    )
    return ReportSubmissionStatus(
        report_id=rid,
        status="queued",
        download_url=f"/v1/reports/{rid}/download",
        guest_access_url=guest_access_path(rid, guest_token) if guest_token else None,
    )
