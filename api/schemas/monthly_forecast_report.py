"""Queued monthly forecast PDF request schema."""

from __future__ import annotations

from typing import Optional

from pydantic import Field

from .forecasts import MonthlyForecastRequest
from .reports import Branding


class MonthlyForecastQueuedReportRequest(MonthlyForecastRequest):
    """Existing monthly forecast input plus asynchronous report metadata."""

    name: Optional[str] = Field(
        default=None,
        description="Customer name printed on the monthly report cover.",
    )
    place_label: Optional[str] = Field(
        default=None,
        description="Reader-facing birthplace label printed on the report cover.",
    )
    llm: bool = Field(
        default=False,
        description=(
            "When true, generate explanatory prose for monthly report Sections 01–06 from the "
            "calculated chart and contact evidence. Planetary positions, dates, houses and timing "
            "remain calculation-backed. When false, use the deterministic interpretation wording."
        ),
    )

    customer_id: Optional[str] = Field(
        default=None,
        description="Optional opaque customer ID used to scope report storage.",
    )
    idempotency_key: Optional[str] = Field(
        default=None,
        description="Optional key for safely retrying the same report request.",
    )
    branding: Optional[Branding] = None
