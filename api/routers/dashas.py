from fastapi import APIRouter, HTTPException
from ..schemas import DashaComputeRequest, DashaComputeResponse
from ..services.dashas_vimshottari import (
    SIDEREAL_YEAR_DAYS,
    VIMSHOTTARI_METHOD_VERSION,
    VIMSHOTTARI_SOURCE_REFERENCE_IDS,
    compute_vimshottari,
)
from ..services.ephem import normalize_ayanamsha

router = APIRouter(prefix="/v1/dashas", tags=["dashas"])

@router.post("/compute", response_model=DashaComputeResponse)
def compute_dashas(req: DashaComputeRequest):
    # Force Vedic assumptions regardless of chart_input.system (dashas are Vedic)
    chart_options = req.chart_input.options or {}
    requested_ayanamsha = chart_options.get("ayanamsha", req.options.ayanamsha)
    try:
        ayan = normalize_ayanamsha(requested_ayanamsha)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    periods = compute_vimshottari(req.chart_input.model_dump(), levels=req.options.levels, ayanamsha=ayan)
    return DashaComputeResponse(
        meta={
            "system": "vedic",
            "ayanamsha": ayan,
            "levels": req.options.levels,
            "method_version": VIMSHOTTARI_METHOD_VERSION,
            "sidereal_year_days": SIDEREAL_YEAR_DAYS,
            "boundary_convention": "Exact UTC half-open intervals [start_utc, end_utc); legacy start/end fields are calendar dates.",
            "source_reference_ids": VIMSHOTTARI_SOURCE_REFERENCE_IDS,
        },
        periods=periods
    )
