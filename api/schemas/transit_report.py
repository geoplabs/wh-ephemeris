from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .charts import ChartInput
from .reports import Branding


def _add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


class TransitReportWindow(BaseModel):
    start: date = Field(alias="from", description="Inclusive start date in the birth-location timezone.")
    end: date = Field(alias="to", description="Inclusive end date in the birth-location timezone.")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def validate_timeline(self) -> "TransitReportWindow":
        if self.end < self.start:
            raise ValueError("window.to must be on or after window.from")
        minimum_end = _add_months(self.start, 6) - timedelta(days=1)
        if self.end < minimum_end:
            raise ValueError("The transit report timeline must cover at least six calendar months.")
        return self


class TransitReportOptions(BaseModel):
    step_days: int = Field(default=1, ge=1, le=7)
    transit_bodies: list[str] | None = Field(
        default=None,
        description=(
            "Transit planets to include. When omitted, Western reports use Mars, Jupiter, Saturn, Uranus, Neptune, and Pluto; "
            "Vedic reports use Jupiter, Saturn, Mars, Rahu, and Ketu with sign-based Gochar and Graha Drishti rules. "
            "Every included Vedic graha receives the full seventh-sign aspect; Mars, Jupiter, and Saturn also receive their special full aspects."
        ),
    )
    natal_targets: list[str] | None = Field(
        default=None,
        description=(
            "Optional Western natal planets or angles, or Vedic natal grahas, to scan. "
            "Vedic reports default to the seven classical natal grahas. Birth-time-dependent points are omitted when time_known is false."
        ),
    )
    aspect_types: list[Literal["conjunction", "opposition", "square", "trine", "sextile", "quincunx"]] = Field(
        default_factory=lambda: ["conjunction", "opposition", "square", "trine", "sextile", "quincunx"]
    )
    orb_deg: float = Field(default=3.0, gt=0, le=10)

    model_config = ConfigDict(extra="forbid")


class TransitReportRequest(BaseModel):
    chart_input: ChartInput
    window: TransitReportWindow
    options: TransitReportOptions = Field(default_factory=TransitReportOptions)
    llm: bool = Field(
        default=True,
        description="Generate evidence-grounded interpretations for the report overview and selected transit windows.",
    )
    name: str | None = Field(default=None, max_length=160)
    place_label: str | None = Field(default=None, max_length=240)
    customer_id: str | None = Field(default=None, min_length=1, max_length=255)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    branding: Branding | None = None

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        json_schema_extra={
            "example": {
                "chart_input": {
                    "system": "western",
                    "date": "1984-01-24",
                    "time": "06:06:10",
                    "time_known": True,
                    "place": {"lat": 26.197807, "lon": 91.79959, "tz": "Asia/Kolkata"},
                    "options": {"house_system": "whole_sign"},
                },
                "window": {"from": "2027-01-01", "to": "2027-06-30"},
                "options": {"step_days": 1, "orb_deg": 3.0},
                "llm": True,
                "name": "Sample User",
                "place_label": "Guwahati, India",
            }
        },
    )

    @model_validator(mode="after")
    def validate_location_timezone(self) -> "TransitReportRequest":
        try:
            ZoneInfo(self.chart_input.place.tz)
        except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
            raise ValueError("chart_input.place.tz must be a valid IANA timezone") from exc
        return self
