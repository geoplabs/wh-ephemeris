from pydantic import BaseModel, Field
from typing import Optional, List, Literal, Dict, Any

System = Literal["western", "vedic"]

class Place(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    tz: str = Field(
        description=(
            "IANA timezone for the birth location, such as 'Asia/Kolkata' or 'UTC'. "
            "Use a timezone name, not an abbreviation such as 'IST'."
        )
    )
    query: Optional[str] = None

class ChartInput(BaseModel):
    system: System
    # Accept these common chart settings at the same level as date/time. They
    # are also supported under ``options``; yearly report generation normalizes
    # both forms and rejects contradictory values instead of silently defaulting.
    zodiac: Optional[str] = None
    house_system: Optional[str] = None
    date: str = Field(description="Birth date in YYYY-MM-DD format at the birth location.")
    time: str = Field(
        description=(
            "Local wall-clock birth time in HH:MM or HH:MM:SS format, interpreted "
            "using place.tz. Do not include a UTC offset in this field."
        )
    )
    time_known: bool = Field(
        default=True,
        description=(
            "Whether a clock time was supplied. This does not describe how accurate "
            "that time is; use birth_time_precision for caller-declared accuracy and "
            "birth_time_uncertainty_minutes for a sensitivity interval."
        ),
    )
    birth_time_precision: Optional[Literal["verified", "approximate", "unknown"]] = Field(
        default=None,
        description=(
            "Caller-declared accuracy of the supplied clock time. This is separate from "
            "time_known, which says whether a time was supplied, and does not change the "
            "point-time chart calculation. Supply birth_time_uncertainty_minutes as well "
            "when a sensitivity interval is known."
        ),
    )
    birth_time_uncertainty_minutes: Optional[int] = Field(
        default=None,
        ge=0,
        le=720,
        description=(
            "Optional maximum uncertainty around a known birth time, in minutes on either side. "
            "Career reports use it to check D1, D9 and D10 Ascendant and house stability. "
            "Omit when no uncertainty interval is known; set time_known=false when the time itself is unknown."
        ),
    )
    place: Place
    options: Optional[dict] = None

class ComputeRequest(ChartInput):
    pass

class BodyOut(BaseModel):
    name: str
    lon: float
    # Ecliptic latitude is retained for techniques such as Graha Yuddha.
    # Additive/optional so existing chart consumers remain compatible.
    lat: Optional[float] = None
    sign: str
    house: Optional[int] = None
    retro: Optional[bool] = None
    speed: Optional[float] = None
    # optional vedic
    nakshatra: Optional[Dict[str,Any]] = None

class MetaOut(BaseModel):
    engine: str = "wh-ephemeris"
    engine_version: str
    zodiac: str
    house_system: str
    ayanamsha: Optional[str] = None
    backend: Optional[str] = None
    timezone: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    lunar_node: Optional[Literal["true", "mean"]] = None
    warnings: Optional[List[str]] = None

class ComputeResponse(BaseModel):
    chart_id: str
    meta: MetaOut
    angles: Optional[dict] = None
    houses: Optional[list] = None
    bodies: List[BodyOut]
    aspects: list
