"""Request and response models for the general birthday forecast API."""

from __future__ import annotations

from datetime import date as Date, datetime
from typing import List, Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BirthdayForecastRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "birthday_month_day": "12-15",
                "reading_date": "2026-12-15",
                "forecast_year": 2027,
                "timezone": "Asia/Kolkata",
                "zodiac_system": "western_tropical",
                "locale": "en",
                "include_daily_reading": True,
                "include_annual_outlook": True,
                "include_ephemeris": True,
                "llm": True,
            }
        },
    )

    birthday_month_day: str = Field(
        description="Birthday as MM-DD; 02-29 is accepted. This is not a birth year."
    )
    reading_date: Date = Field(description="Local calendar date for the daily reading.")
    forecast_year: int = Field(
        strict=True,
        ge=1,
        le=9998,
        description="Explicit calendar year covered by the annual outlook.",
    )
    timezone: str = Field(description="IANA timezone used to define local dates.")
    zodiac_system: Literal["western_tropical"] = "western_tropical"
    locale: Literal["en"] = "en"
    include_daily_reading: bool = True
    include_annual_outlook: bool = True
    include_ephemeris: bool = True
    llm: bool = Field(
        default=False,
        description="Generate narrative and lucky associations with the configured LLM when true.",
    )

    @field_validator("reading_date")
    @classmethod
    def validate_reading_date(cls, value: Date) -> Date:
        if value == Date.max:
            raise ValueError("reading_date must allow the following local calendar day to be represented.")
        return value

    @field_validator("birthday_month_day")
    @classmethod
    def validate_birthday_month_day(cls, value: str) -> str:
        if not isinstance(value, str) or len(value) != 5 or value[2] != "-":
            raise ValueError("birthday_month_day must use MM-DD format.")
        month_text, day_text = value.split("-", 1)
        if not (month_text.isdigit() and day_text.isdigit()):
            raise ValueError("birthday_month_day must use MM-DD format.")
        month, day = int(month_text), int(day_text)
        try:
            # 2000 is a leap year so February 29 remains a valid birthday.
            Date(2000, month, day)
        except ValueError as exc:
            raise ValueError("birthday_month_day is not a valid calendar date.") from exc
        return f"{month:02d}-{day:02d}"

    @field_validator("timezone")
    @classmethod
    def validate_iana_timezone(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("timezone must be an IANA timezone name.")
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown IANA timezone: {value}.") from exc
        return value


class BirthdayApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BirthdaySign(BirthdayApiModel):
    name: str
    system: Literal["western_tropical"]
    basis: Literal["month_day_range"]
    is_cusp_date: bool


class BirthdaySignDetails(BirthdayApiModel):
    element: str
    ruling_planet: str
    lucky_days: List[str]
    lucky_colors: List[str]
    lucky_numbers: List[int]
    lucky_plants: List[str]
    lucky_animals: List[str]
    association_basis: str


class BirthdayProfile(BirthdayApiModel):
    birthday_month_day: str
    sun_sign: BirthdaySign
    details: BirthdaySignDetails


class BirthdayPersonality(BirthdayApiModel):
    summary: str
    ruling_planet: str
    strengths: List[str]
    growth_areas: List[str]


class ReadingSections(BirthdayApiModel):
    love: str
    career: str
    money: str
    wellbeing: str
    personal_growth: str


class PlanetaryPosition(BirthdayApiModel):
    body: str
    longitude: float
    sign: str
    degree_in_sign: float
    retrograde: bool


class MoonSummary(BirthdayApiModel):
    phase: str
    illumination_percent: float
    sign: str


class BirthdayEvent(BirthdayApiModel):
    kind: str
    date: Date
    title: str
    exact_time_utc: Optional[str] = None
    body: Optional[str] = None
    body1: Optional[str] = None
    body2: Optional[str] = None
    aspect: Optional[str] = None
    orb: Optional[float] = None
    motion: Optional[str] = None
    sign: Optional[str] = None
    phase: Optional[str] = None
    interpretation: str


class DailyAspect(BirthdayApiModel):
    body1: str
    body2: str
    aspect: str
    orb: float
    motion: Literal["applying", "separating", "exact", "stationary"]
    exact_time_utc: Optional[str] = None


class DailyEphemeris(BirthdayApiModel):
    reference_time_utc: str
    planetary_positions: List[PlanetaryPosition]
    moon: MoonSummary
    aspects: List[DailyAspect]
    events: List[BirthdayEvent]


class DailyReading(BirthdayApiModel):
    reading_date: Date
    timezone: str
    summary: str
    sections: ReadingSections
    ephemeris: Optional[DailyEphemeris] = None


class AnnualSummary(BirthdayApiModel):
    yearly_highlights: str
    birthday_mantra: str


class OutlookSections(BirthdayApiModel):
    love: str
    career: str
    money: str
    wellbeing: str
    personal_growth: str


class QuarterOutlook(BirthdayApiModel):
    quarter: Literal["Q1", "Q2", "Q3", "Q4"]
    start_date: Date
    end_date: Date
    summary: str
    sections: OutlookSections
    events: List[BirthdayEvent] = Field(default_factory=list)


class MonthOutlook(BirthdayApiModel):
    month: int = Field(ge=1, le=12)
    start_date: Date
    end_date: Date
    theme: str
    summary: str
    events: List[BirthdayEvent] = Field(default_factory=list)


class KeyPeriod(BirthdayApiModel):
    start_date: Date
    end_date: Date
    title: str
    interpretation: str
    events: List[BirthdayEvent] = Field(default_factory=list)


class AnnualOutlook(BirthdayApiModel):
    year: int
    is_preview: bool = False
    overview: str
    summary: AnnualSummary
    sections: OutlookSections
    quarters: List[QuarterOutlook]
    months: List[MonthOutlook]
    key_periods: List[KeyPeriod]
    major_transits: List[BirthdayEvent]
    events: List[BirthdayEvent]


class BirthdayForecastMeta(BirthdayApiModel):
    calculated_at: datetime
    valid_until: datetime
    cache_ttl_seconds: int = Field(ge=0)
    llm_model: Optional[str] = None


class BirthdayForecastResponse(BirthdayApiModel):
    schema_version: Literal["1.0"] = "1.0"
    profile: BirthdayProfile
    personality: BirthdayPersonality
    birthday_horoscope: Optional[str] = None
    general_insights: ReadingSections
    daily_reading: Optional[DailyReading] = None
    annual_outlook: Optional[AnnualOutlook] = None
    meta: BirthdayForecastMeta
