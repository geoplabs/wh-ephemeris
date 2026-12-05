from fastapi import APIRouter, Body, HTTPException
from ..schemas import RemediesComputeRequest, RemediesComputeResponse
from ..services.remedies_engine import compute_remedies
from ..services.ephem import normalize_ayanamsha

router = APIRouter(prefix="/v1/remedies", tags=["remedies"])


@router.post("/compute", response_model=RemediesComputeResponse)
def compute_remedies_route(
    req: RemediesComputeRequest = Body(
        ...,
        example={
            "chart_input": {
                "system": "vedic",
                "date": "1990-08-18",
                "time": "14:32:00",
                "time_known": True,
                "place": {"lat": 17.385, "lon": 78.4867, "tz": "Asia/Kolkata"},
            },
            "options": {"allow_gemstones": True},
        },
    )
):
    chart_input = req.chart_input.model_dump()
    if chart_input.get("system") == "vedic":
        chart_options = dict(chart_input.get("options") or {})
        try:
            chart_options["ayanamsha"] = normalize_ayanamsha(
                chart_options.get("ayanamsha")
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        chart_input["options"] = chart_options
    items = compute_remedies(chart_input, allow_gemstones=req.options.allow_gemstones)
    return RemediesComputeResponse(
        meta={"allow_gemstones": req.options.allow_gemstones},
        remedies=items,
    )
