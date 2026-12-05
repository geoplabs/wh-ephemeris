from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Annotated, Optional, List, Dict, Any, Literal

from .charts import ChartInput
from .viewmodels import HeaderVM, RemedyVM, VedicExtrasVM
from .reports import Branding


class ProductOptions(BaseModel):
    """Fixed style supported by the deterministic karma/spiritual products."""

    tone: Literal["professional"] = "professional"
    length: Literal["medium"] = "medium"
    language: Literal["en"] = "en"

    model_config = ConfigDict(extra="forbid")


class ProductRequest(BaseModel):
    chart_input: ChartInput
    name: Optional[str] = Field(default=None, max_length=160)
    place_label: Optional[str] = Field(default=None, max_length=240)
    options: ProductOptions = Field(default_factory=ProductOptions)
    include_remedies: bool = True

    @field_validator("chart_input")
    @classmethod
    def validate_chart_input(cls, chart: ChartInput) -> ChartInput:
        # Reuse the engine's wall-time validation, including ambiguous and
        # nonexistent DST times, before a calculation can turn it into a 500.
        from ..services.ephem import AYANAMSHA_MAP, to_utc_datetime
        from ..services.houses import HOUSE_CODE_MAP

        try:
            to_utc_datetime(chart.date, chart.time, chart.place.tz)
        except OverflowError as exc:
            raise ValueError("Birth date/time is outside the supported UTC range.") from exc

        options = dict(chart.options or {})
        supported_options = {
            "house_system": HOUSE_CODE_MAP,
            "lunar_node": {"true", "mean"},
        }
        if chart.system == "vedic":
            supported_options["ayanamsha"] = AYANAMSHA_MAP
        for key, supported in supported_options.items():
            if key not in options:
                continue
            value = options[key]
            if key == "ayanamsha" and value is None:
                options[key] = "lahiri"
                continue
            if not isinstance(value, str) or value.strip().casefold() not in supported:
                raise ValueError(
                    f"Unsupported chart option {key}; choose from {', '.join(sorted(supported))}."
                )
            options[key] = value.strip().casefold()
        if "zodiac" in options:
            expected = "sidereal" if chart.system == "vedic" else "tropical"
            if options["zodiac"] != expected:
                raise ValueError(f"{chart.system} product charts use the {expected} zodiac.")
        # Keep opaque owner identifiers and other extension options intact.
        return chart.model_copy(
            update={"options": options if chart.options is not None else None}
        )

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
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
                "include_remedies": True,
            }
        }
    )


class CareerForecastOptions(BaseModel):
    """Options supported by the career forecast narrative."""

    model_config = ConfigDict(extra="forbid")

    tone: Literal["professional", "warm", "direct"] = Field(
        default="professional",
        description="Narrative voice: professional, warm, or direct.",
    )
    length: Literal["short", "medium", "long"] = Field(
        default="medium",
        description=(
            "Narrative detail. Short keeps the chart interpretation concise; "
            "long adds practical reflection prompts."
        ),
    )
    language: Literal["en"] = Field(
        default="en",
        description="English is currently the only supported language.",
    )
    career_interpretive_tradition: Literal["traditional", "modern"] = Field(
        default="traditional",
        description=(
            "Western career-signature method. The modern method is available only "
            "for Western tropical charts; Vedic charts always use the separate Jyotisha rule set."
        ),
    )


class CareerHistoryEntry(BaseModel):
    """User-reported role history, including explicit current-role markers."""

    profession: Optional[str] = Field(default=None, max_length=160)
    job_title: Optional[str] = Field(default=None, max_length=160)
    title: Optional[str] = Field(default=None, max_length=160)
    current: Optional[bool] = Field(default=None, strict=True)
    is_current: Optional[bool] = Field(default=None, strict=True)

    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


CareerOptionLabel = Annotated[str, Field(min_length=1, max_length=160)]
CareerComparisonOptions = (
    Annotated[List[CareerOptionLabel], Field(max_length=6)]
    | Annotated[str, Field(min_length=1, max_length=1000)]
)


class CareerProfessionalContext(BaseModel):
    """Optional user-reported context; never inferred from chart placements."""

    current_profession: Optional[str] = Field(default=None, max_length=120)
    industry: Optional[str] = Field(default=None, max_length=120)
    current_industry: Optional[str] = Field(default=None, max_length=120)
    current_job_title: Optional[str] = Field(default=None, max_length=120)
    career_stage: Optional[str] = Field(default=None, max_length=120)
    years_experience: Optional[int] = Field(default=None, ge=0, le=70, strict=True)
    current_responsibilities: Optional[str] = Field(default=None, max_length=700)
    desired_profession: Optional[str] = Field(default=None, max_length=160)
    desired_role: Optional[str] = Field(default=None, max_length=160)
    target_role: Optional[str] = Field(default=None, max_length=160)
    target_profession: Optional[str] = Field(default=None, max_length=160)
    transition_type: Optional[str] = Field(default=None, max_length=160)
    target_industry: Optional[str] = Field(default=None, max_length=120)
    career_evidence: List[Annotated[str, Field(min_length=1, max_length=400)]] = Field(
        default_factory=list,
        max_length=8,
        description="User-reported work samples, results, responsibilities, or feedback relevant to the goal.",
    )
    primary_aspiration: Optional[str] = Field(default=None, max_length=500)
    preferred_path: Optional[str] = Field(
        default=None,
        max_length=160,
        description="User's preferred career direction, in their own words.",
    )
    career_options: List[CareerOptionLabel] = Field(
        default_factory=list,
        max_length=6,
        description=(
            "Optional professions or career archetypes to compare symbolically. "
            "These are user-selected comparison options, not a real-world ranking."
        ),
    )
    compare_professions: Optional[CareerComparisonOptions] = None
    comparison_professions: Optional[CareerComparisonOptions] = None
    career_history: (
        Annotated[List[CareerHistoryEntry], Field(max_length=20)]
        | Annotated[str, Field(max_length=4000)]
        | None
    ) = Field(
        default=None,
        description="User-reported role records or a short history in the user's own words.",
    )
    location_preference: Optional[str] = Field(default=None, max_length=200)
    constraints: List[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list,
        max_length=8,
        description="User-reported limits or conditions that should shape career guidance.",
    )
    preferences: List[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list,
        max_length=8,
        description="User-reported work or opportunity preferences.",
    )
    success_criteria: Optional[str] = Field(
        default=None,
        max_length=300,
        description="The user's own definition of progress over the selected horizon.",
    )
    career_questions: List[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list,
        max_length=5,
        description="Up to five career questions, each no longer than 500 characters.",
    )
    planning_horizon: Optional[str] = Field(
        default=None,
        max_length=80,
        description=(
            "User-selected career question horizon: 6, 12, or 24 months, or three years. "
            "Promotion, job-change and financial event assessments use this horizon. "
            "The separate monthly career forecast always covers the next 24 months."
        ),
    )

    @field_validator("planning_horizon")
    @classmethod
    def validate_planning_horizon(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return value
        from ..services.career_signatures import normalize_planning_horizon

        normalized, _ = normalize_planning_horizon(value)
        if normalized is None:
            raise ValueError("Choose a planning horizon of 6, 12, or 24 months, or three years.")
        return value

    # Keep profession-specific context supplied by the user even when it is not
    # represented by a standard field (for example, target market or role format).
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


class CareerForecastRequest(ProductRequest):
    """Career forecast input; Western charts default to Whole Sign houses."""

    options: CareerForecastOptions = Field(default_factory=CareerForecastOptions)
    professional_context: Optional[CareerProfessionalContext] = None
    llm: bool = Field(
        default=False,
        description=(
            "Generate an additional personalized interpretation with the configured "
            "LLM. When false, the forecast remains deterministic and makes no LLM call."
        ),
    )

    @field_validator("chart_input")
    @classmethod
    def default_western_career_house_system(cls, chart: ChartInput) -> ChartInput:
        if chart.system != "western":
            return chart
        chart_options = dict(chart.options or {})
        chart_options.setdefault("house_system", "whole_sign")
        return chart.model_copy(update={"options": chart_options})

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "chart_input": {
                    "system": "vedic",
                    "date": "1990-08-18",
                    "time": "14:32:00",
                    "time_known": True,
                    "place": {
                        "lat": 17.385,
                        "lon": 78.4867,
                        "tz": "Asia/Kolkata",
                    },
                    "options": {
                        "ayanamsha": "lahiri",
                        "house_system": "whole_sign",
                    },
                },
                "name": "Sample User",
                "place_label": "Hyderabad, India",
                "options": {
                    "tone": "professional",
                    "length": "medium",
                    "language": "en",
                },
                "include_remedies": True,
                "include_dasha": True,
                "llm": False,
            }
        }
    )
    include_dasha: bool = Field(
        default=True,
        description=(
            "For Vedic charts, include Vimshottari periods overlapping the next "
            "three years as timing context when the birth time is known. Unknown "
            "birth times and Western charts return no dasha periods. This does "
            "not predict specific career events. Monthly transit timing is calculated "
            "independently of this flag for both JSON and PDF outputs."
        ),
    )


class CareerForecastReportOptions(CareerForecastOptions):
    """Options for short, medium, and detailed career PDF editions."""

    length: Literal["short", "medium", "long"] = Field(
        default="medium",
        description=(
            "Narrative length for the career PDF: short, medium, or long "
            "(detailed)."
        ),
    )


class CareerForecastReportRequest(CareerForecastRequest):
    """Career forecast request with optional PDF branding and deduplication."""

    options: CareerForecastReportOptions = Field(default_factory=CareerForecastReportOptions)
    llm: bool = Field(
        default=False,
        description=(
            "When true, generate the long-form LLM narrative, personalized reflections, "
            "Western career-field wording, and evidence-checked event-card explanations. "
            "When false, make no LLM calls and use deterministic copy."
        ),
    )
    branding: Optional[Branding] = None
    idempotency_key: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=255,
        description=(
            "Identical requests with the same key reuse the report and reference "
            "date for the current report version. A report-version update refreshes "
            "the PDF. Without a key, identical requests reuse the report for the "
            "current UTC day."
        ),
    )
    customer_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=255,
        description=(
            "Stable opaque customer/account identifier used to scope the stored "
            "PDF path. Existing user_id, profile_id, account_id, or profile_key "
            "values in chart_input.options are also recognized."
        ),
    )
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "chart_input": {
                    "system": "vedic",
                    "date": "1990-08-18",
                    "time": "14:32:00",
                    "time_known": True,
                    "place": {
                        "lat": 17.385,
                        "lon": 78.4867,
                        "tz": "Asia/Kolkata",
                    },
                    "options": {
                        "ayanamsha": "lahiri",
                        "house_system": "whole_sign",
                    },
                },
                "name": "Sample User",
                "place_label": "Hyderabad, India",
                "options": {
                    "tone": "professional",
                    "length": "medium",
                    "language": "en",
                },
                "include_remedies": True,
                "include_dasha": True,
                "branding": {"primary_hex": "#C53030"},
                "idempotency_key": "career-forecast-sample-001",
                "customer_id": "cust_123",
            }
        }
    )


class KarmaPastLifeRequest(ProductRequest):
    pass


class SpiritualGrowthRequest(ProductRequest):
    pass


class CareerTimingPeriod(BaseModel):
    level: Optional[int] = None
    lord: Optional[str] = None
    parent: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    start_utc: Optional[str] = None
    end_utc: Optional[str] = None
    mahadasha: Optional[str] = None
    antardasha: Optional[str] = None
    pratyantardasha: Optional[str] = None
    mahadasha_start: Optional[str] = None
    antardasha_start: Optional[str] = None
    pratyantardasha_start: Optional[str] = None


class CareerPlanetReference(BaseModel):
    name: str
    sign: Optional[str] = None
    house: Optional[int] = None
    retro: Optional[bool] = None


class CareerHouseSection(BaseModel):
    sign: Optional[str] = None
    ruler: Optional[CareerPlanetReference] = None
    occupants: List[str] = Field(default_factory=list)


class CareerInsight(BaseModel):
    theme: str
    supporting_chart_factors: List[str] = Field(default_factory=list)
    interpretation: str
    potential_strength: str
    potential_challenge: str
    practical_implication: str


class CareerProfile(BaseModel):
    house_data_available: bool
    calculation_method: Dict[str, Any] = Field(default_factory=dict)
    career_houses: Dict[str, CareerHouseSection] = Field(default_factory=dict)
    career_planet_positions: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    first_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    fifth_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    # Additive Jyotisha diagnostics; omitted/not applicable for Western charts.
    divisional_charts: Dict[str, Any] = Field(
        default_factory=dict,
        description="Calculated Jyotisha D1/D9/D10 chart data; not applicable to Western charts.",
    )
    birth_time_sensitivity: Dict[str, Any] = Field(
        default_factory=dict,
        description="Sampled stability of D1/D9/D10 Ascendants and house assignments when time uncertainty is supplied.",
    )
    ascendant_sign: Optional[str] = None
    chart_ruler: Optional[CareerPlanetReference] = None
    midheaven_sign: Optional[str] = None
    midheaven_ruler: Optional[CareerPlanetReference] = None
    tenth_house: CareerHouseSection
    seventh_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    sun: Optional[CareerPlanetReference] = None
    saturn: Optional[CareerPlanetReference] = None
    mercury: Optional[CareerPlanetReference] = None
    venus: Optional[CareerPlanetReference] = None
    second_house: CareerHouseSection
    sixth_house: CareerHouseSection
    ninth_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    eleventh_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    twelfth_house: CareerHouseSection = Field(default_factory=CareerHouseSection)
    relevant_aspects: List[Dict[str, Any]] = Field(default_factory=list)
    # Keep these original fields for clients using the first response shape.
    second_house_occupants: List[str] = Field(default_factory=list)
    sixth_house_occupants: List[str] = Field(default_factory=list)


class CareerMonthlyPeriod(BaseModel):
    evidence_id: str
    level: Literal[1, 2, 3]
    lord: str
    career_linked: bool
    start_utc: str
    end_utc_exclusive: str


class CareerMonthlyRemedy(BaseModel):
    id: str
    planet: str
    dates: str
    reason: str
    practice: str
    alternative: str
    evidence_ids: List[str] = Field(default_factory=list)


class CareerForecastMonth(BaseModel):
    index: int = Field(ge=1, le=36)
    label: str
    start_date: str
    end_date: str
    end_date_exclusive: str
    status: Literal["available", "partial", "unavailable", "no_specific_activation"]
    outlook: str
    outlook_label: str
    career_inference_label: Literal["Positive", "Neutral", "Negative", "Unavailable"] = Field(
        default="Unavailable", description="Timing-component label. Consult label_scope; this is not an integrated Vedic career verdict.")
    career_inference_reason: str = "A monthly label was not calculated for this stored report."
    label_heading: str = "Career inference"
    transit_day_breakdown: Dict[str, int] = Field(default_factory=dict)
    summary: str
    themes: List[str] = Field(default_factory=list)
    career_areas: List[str] = Field(default_factory=list)
    period_themes: List[str] = Field(default_factory=list)
    opportunities: List[str] = Field(default_factory=list)
    cautions: List[str] = Field(default_factory=list)
    practical_focus: List[str] = Field(default_factory=list)
    interpretation_paragraphs: List[str] = Field(default_factory=list)
    evidence_ids: List[str] = Field(default_factory=list)
    dasha_periods: List[CareerMonthlyPeriod] = Field(default_factory=list)
    dasha_transit_overlap: bool = False
    remedies: List[CareerMonthlyRemedy] = Field(default_factory=list)
    remedy_status: Optional[Literal["not_requested", "suggested", "no_targeted_remedy"]] = None


class CareerMonthlyForecast(BaseModel):
    version: str
    label_method_version: Optional[str] = None
    label_basis: Dict[str, Any] = Field(default_factory=dict)
    label_scope: Optional[str] = None
    overall_career_assessment_status: Optional[Literal["not_calculated"]] = None
    label_policy_notes: List[str] = Field(default_factory=list)
    label_diagnostics: Dict[str, Any] = Field(default_factory=dict)
    remedy_method_version: Optional[str] = None
    remedies_enabled: bool = False
    remedy_note: Optional[str] = None
    generated_on: str
    window_start: str
    window_end_exclusive: str
    horizon_months: Literal[6, 12, 24, 36] = 24
    month_basis: Literal["rolling_months"] = "rolling_months"
    timezone: Literal["UTC"] = "UTC"
    status: Literal["calculated", "partial", "unavailable"]
    system: str
    career_houses: List[int] = Field(default_factory=list)
    dasha_status: str
    transit_status: str
    transit_method: Dict[str, Any] = Field(default_factory=dict)
    months: List[CareerForecastMonth] = Field(min_length=6, max_length=36)
    evidence: List[Dict[str, Any]] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_horizon_coverage(self):
        expected_indices = list(range(1, self.horizon_months + 1))
        if len(self.months) != self.horizon_months or [month.index for month in self.months] != expected_indices:
            raise ValueError("Monthly career entries must cover the declared planning horizon.")
        return self


class CareerEventCalculation(BaseModel):
    activation: Literal["converging", "partial_activation", "no_activation", "insufficient_data", "transit_only"]
    label: str
    tone: Literal["mixed", "supportive", "demanding", "unrated"]
    criteria: Dict[str, bool]
    evidence_ids: List[str]
    activated_houses: List[int]
    period_lords: List[Dict[str, Any]]
    money_focus: Optional[Literal["income", "commitments", "income_and_commitments", "not_determined"]] = None
    reason: str


class CareerEventWindow(BaseModel):
    id: str
    start_utc: str
    end_utc_exclusive: str
    start_date: str
    end_date: str
    calculation: CareerEventCalculation


class CareerEventMonth(BaseModel):
    index: int = Field(ge=1, le=36)
    start_date: str
    end_date: str
    days_by_activation: Dict[str, float]
    converging_days_by_tone: Dict[str, float]
    window_ids: List[str]


class CareerEventAssessment(BaseModel):
    event_id: Literal["promotion", "job_change", "monetary_changes"]
    title: str
    windows: List[CareerEventWindow]
    months: List[CareerEventMonth] = Field(min_length=6, max_length=36)
    converging_window_count: int = Field(ge=0)
    highlight_window_ids: List[str]
    direction: Literal["not_determined"] = "not_determined"
    amount: None = None


class CareerEventForecast(BaseModel):
    version: str
    system: str
    window_start: str
    window_end_exclusive: str
    planning_horizon: Literal["6_months", "12_months", "24_months", "3_years"]
    horizon_months: Literal[6, 12, 24, 36]
    timezone: Literal["UTC"] = "UTC"
    include_dasha: bool
    transit_status: str
    status: Literal["calculated", "partial", "unavailable"]
    unavailable_events: List[str] = Field(default_factory=list)
    contacts: List[Dict[str, Any]]
    periods: List[Dict[str, Any]]
    complementary_timing: Dict[str, Any] = Field(
        default_factory=dict,
        description="Supplementary Western secondary-progression, solar-arc, and solar-return evidence; does not change event labels.",
    )
    method: Dict[str, Any]
    unavailable_reason: Optional[str] = None
    events: List[CareerEventAssessment] = Field(min_length=3, max_length=3)
    reading: List[Dict[str, Any]]
    editorial: Optional[Dict[str, Any]] = Field(default=None, description="Evidence-validated LLM comparisons, when requested, with model provenance.")
    input_hash: str
    evidence_hash: str

    @model_validator(mode="after")
    def validate_horizon_coverage(self):
        expected = {"6_months": 6, "12_months": 12, "24_months": 24, "3_years": 36}[self.planning_horizon]
        if self.horizon_months != expected or any(len(event.months) != expected for event in self.events):
            raise ValueError("Career event window and monthly coverage must match the selected planning horizon.")
        return self


class CareerForecastResponse(BaseModel):
    header: HeaderVM
    career_profile: CareerProfile
    career_insights: List[CareerInsight] = Field(default_factory=list)
    calculation_metadata: Dict[str, Any] = Field(default_factory=dict)
    career_chart: Dict[str, Any] = Field(default_factory=dict)
    chart_svg: Optional[str] = None
    event_forecast: Optional[CareerEventForecast] = Field(
        default=None, description="Promotion, job-change and monetary activation calculations over the requested 6, 12, 24 or 36-month horizon; no outcome probability or salary amount.")
    monthly_forecast: Optional[CareerMonthlyForecast] = Field(
        default=None,
        description=(
            "Calculated career themes for 24 consecutive monthly periods from the report date. "
            "Includes all overlapping transit contacts and three-level Dasha changes when available. "
            "End timestamps are exclusive; these symbolic themes do not predict career events."
        ),
    )
    dasha_timing: List[CareerTimingPeriod] = Field(
        default_factory=list,
        description=(
            "Vimshottari periods overlapping the next three years for Vedic charts; "
            "empty for Western charts, unknown birth times, or when timing is "
            "excluded/unavailable."
        ),
    )
    narrative: Dict[str, str]
    llm_interpretation: Optional[str] = Field(
        default=None,
        description="Additional career interpretation returned when llm=true.",
    )
    llm_used: bool = Field(
        default=False,
        description="Whether an LLM generated llm_interpretation for this response.",
    )
    llm_model: Optional[str] = Field(
        default=None,
        description="Model ID reported by the LLM API when llm_used is true.",
    )
    highlights: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(
        default_factory=list,
        description=(
            "Input limitations that affect interpretation, such as unknown birth "
            "time, unavailable house data, or unsupported dasha timing."
        ),
    )
    vedic_extras: Optional[VedicExtrasVM] = None
    remedies: List[RemedyVM] = Field(default_factory=list)


class KarmaPastLifeResponse(BaseModel):
    header: HeaderVM
    karmic_profile: Dict[str, Any]
    narrative: Dict[str, str]
    highlights: List[str] = Field(default_factory=list)
    remedies: List[RemedyVM] = Field(default_factory=list)


class SpiritualGrowthResponse(BaseModel):
    header: HeaderVM
    spiritual_profile: Dict[str, Any]
    narrative: Dict[str, str]
    highlights: List[str] = Field(default_factory=list)
    remedies: List[RemedyVM] = Field(default_factory=list)
