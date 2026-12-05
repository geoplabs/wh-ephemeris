"""Interpretation-backed data preparation for queued monthly horoscope PDFs."""

from __future__ import annotations

from typing import Any

from ..schemas.forecasts import MonthlyForecastResponse
from .monthly_horoscope import build_monthly_horoscope_report


# Preserve the existing Western fingerprint so Vedic-only interpretation and
# layout fixes do not invalidate/requeue unchanged Western reports.
MONTHLY_FORECAST_REPORT_PIPELINE_VERSION = "monthly-horoscope-report-sections-00-07-v32"
VEDIC_MONTHLY_FORECAST_REPORT_PIPELINE_VERSION = "monthly-horoscope-report-sections-00-07-vedic-v38"


async def build_monthly_forecast_report(
    chart_input: dict[str, Any],
    options: dict[str, Any],
    *,
    name: str | None = None,
    place_label: str | None = None,
    llm: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build calculated monthly events and a shared Sections 00–07 reader model.

    The underlying transit selection is the same one used by
    ``/v1/forecasts/monthly``. The returned JSON keeps its established
    ``meta/events/highlights`` fields and adds the interpreted ``sections``.
    """
    report, pdf_context = await build_monthly_horoscope_report(
        chart_input,
        options,
        name=name,
        place_label=place_label,
        llm=llm,
    )
    response = MonthlyForecastResponse(
        meta=report.get("meta") or {},
        events=report.get("events") or [],
        highlights=report.get("highlights") or [],
    ).model_dump(mode="json")
    response["sections"] = report.get("sections") or {}
    return response, pdf_context

