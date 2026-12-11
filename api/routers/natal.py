from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, Dict, Any

from ..schemas.charts import ChartInput
from ..schemas.interpret import NatalOptions
from ..schemas.natal_report import NatalReportRequest
from ..schemas.reports import ReportSubmissionStatus
from ..schemas.viewmodels import NatalViewModel
from ..services.orchestrators.natal_full import build_viewmodel

router = APIRouter(prefix="/v1/natal", tags=["natal"])


class FullNatalRequest(BaseModel):
    chart_input: ChartInput
    name: Optional[str] = None
    place_label: Optional[str] = None
    options: NatalOptions = Field(default_factory=NatalOptions)
    include_interpretation: bool = True
    include_remedies: bool = True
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
                "name": "Sample User",
                "place_label": "Hyderabad, India",
                "include_interpretation": True,
                "include_remedies": True,
                "include_dasha": True,
            }
        }
    )


@router.post("/full", response_model=NatalViewModel)
def full_natal(req: FullNatalRequest):
    try:
        vm = build_viewmodel(
            req.chart_input.model_dump(),
            name=req.name,
            place_label=req.place_label,
            include_interpretation=req.include_interpretation,
            include_remedies=req.include_remedies,
            include_dasha=req.include_dasha,
            interpretation_options=req.options.model_dump(exclude_none=True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return vm


class FullNatalReportRequest(FullNatalRequest):
    branding: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None
    llm: bool = False


@router.post(
    "/full/report",
    response_model=ReportSubmissionStatus,
    status_code=202,
    include_in_schema=False,
)
async def full_natal_report(
    request: Request, req: FullNatalReportRequest
) -> ReportSubmissionStatus:
    """Backward-compatible alias for the queued /v1/products/natal/report API."""
    from .products import natal_report_pdf

    request = NatalReportRequest.model_validate(
        {
            "chart_input": req.chart_input.model_dump(mode="json", exclude_none=True),
            "name": req.name,
            "place_label": req.place_label,
            "options": req.options.model_dump(exclude_none=True),
            "include_interpretation": req.include_interpretation,
            "include_remedies": req.include_remedies,
            "include_dasha": req.include_dasha,
            "llm": req.llm,
            "branding": req.branding,
            "idempotency_key": req.idempotency_key,
        }
    )
    return await natal_report_pdf(request, request_model)
