from __future__ import annotations

from datetime import date as Date
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, PrivateAttr

from .forecasts import YearlyForecastRequest as BaseYearlyForecastRequest
from .reports import Branding


class YearlyForecastRequest(BaseYearlyForecastRequest):
    """Alias to reuse the existing yearly forecast request schema."""

    name: Optional[str] = Field(
        default=None, description="Customer name printed on the personalized report cover."
    )
    place_label: Optional[str] = Field(
        default=None, description="Reader-facing birthplace label printed on the report cover."
    )

    # Keep this switch authoritative for all yearly narrative generation.
    llm: bool = Field(
        default=True,
        description=(
            "When true, use LLM-generated narrative where supported while keeping calculated "
            "placements, event dates, scores, labels, and source data authoritative. When false, "
            "do not make LLM requests and use deterministic narrative fallbacks."
        ),
    )


class YearlyForecastQueuedReportRequest(YearlyForecastRequest):
    """Request for asynchronous yearly forecast JSON and PDF generation."""

    customer_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    branding: Optional[Branding] = None


class EventSummary(BaseModel):
    date: Date
    transit_body: str
    natal_body: Optional[str] = None
    natal_point_type: str = "planet"
    midpoint_of: Optional[str] = None
    midpoint_axis: bool = False
    event_type: str = "transit"
    stream: str = "transit"
    aspect: Optional[str] = None
    score: float
    # Uncapped internal ordering value; never serialized to customer output.
    ranking_score: Optional[float] = Field(default=None, exclude=True)
    raw_note: str = ""
    section: Optional[str] = None
    user_friendly_summary: str = ""
    natal_context: str = ""
    # Internal-only canonical evidence shared by yearly narrative sections.
    interpretation_record: Dict[str, Any] = Field(default_factory=dict, exclude=True)
    canonical_event_id: str = Field(default="", exclude=True)


class TopEventSummary(BaseModel):
    title: str
    date: Optional[Date] = None
    summary: str
    score: Optional[float] = None
    # Uncapped internal ordering value; never serialized to customer output.
    ranking_score: Optional[float] = Field(default=None, exclude=True)
    tags: List[str] = Field(default_factory=list)
    transit_body: str = ""
    natal_body: Optional[str] = None
    aspect: Optional[str] = None
    natal_point_type: str = "planet"
    midpoint_of: Optional[str] = None
    midpoint_axis: bool = False
    # Internal calculation provenance retained for section-level interpretation.
    source_stream: str = Field(default="", exclude=True)
    source_event_type: str = Field(default="", exclude=True)
    source_method: str = Field(default="", exclude=True)
    # Internal-only canonical interpretation shared with other report sections.
    interpretation_record: Dict[str, Any] = Field(default_factory=dict, exclude=True)
    canonical_event_id: str = Field(default="", exclude=True)


class AnnualEvidence(BaseModel):
    date: str
    contact: str
    aspect: Optional[str] = None
    calculated_context: str = ""
    # Reader-facing timing qualification for Section 01 (exact, sampled, or snapshot).
    date_qualification: str = ""
    # Preserve the originating technique through LLM selection and fallback
    # writing, without exposing internal metadata in customer-facing output.
    source_stream: str = Field(default="", exclude=True)
    source_event_type: str = Field(default="", exclude=True)
    source_method: str = Field(default="", exclude=True)
    # Internal-only canonical context included in section prompts, not output.
    interpretation_record: Dict[str, Any] = Field(default_factory=dict, exclude=True)
    canonical_event_id: str = Field(default="", exclude=True)


class YearlyInsight(BaseModel):
    title: str
    explanation: str
    evidence: List[AnnualEvidence] = Field(default_factory=list)


class SignificantMonth(BaseModel):
    month: str
    labels: List[str] = Field(default_factory=list)
    explanation: str
    events: List[AnnualEvidence] = Field(default_factory=list)


class AnnualLifeAreaForecast(BaseModel):
    area: str
    title: str
    natal_basis: List[str] = Field(default_factory=list)
    overview: str
    opportunities: str
    challenges: str
    practical_actions: List[str] = Field(default_factory=list)
    key_periods: List[AnnualEvidence] = Field(default_factory=list)


class AnnualPlannerRecommendation(BaseModel):
    title: str
    action: str


class EclipseSummary(BaseModel):
    date: Date
    kind: str
    sign: Optional[str] = None
    house: Optional[str] = None
    guidance: str = ""  # Specific guidance for THIS eclipse (not general lunation guidance)


class MonthlyEvidenceReference(BaseModel):
    """Calculated event facts referenced by a monthly narrative block.

    These are reader-safe facts, not prompt join IDs. The LLM's private IDs are
    resolved to this shape before the report model is built.
    """

    date: str
    event_type: str = "natal_transit"
    stream: str = "transit"
    transit_body: str = ""
    aspect: str = ""
    natal_body: str = ""
    method_label: Optional[str] = None
    natal_point_type: str = "planet"
    midpoint_of: Optional[str] = None
    midpoint_axis: bool = False
    natal_context: str = ""
    related_dates: List[str] = Field(default_factory=list)
    # Timing is kept separate from the displayed orb. A date with a small orb
    # is not necessarily a verified exact crossing.
    timing_quality: str = "unverified"
    contact_timing: Optional[str] = None
    exact_contact_verified: bool = False
    exact_pass_dates: List[str] = Field(default_factory=list)
    observed_dates: List[str] = Field(default_factory=list)
    window_start_date: Optional[str] = None
    window_end_date: Optional[str] = None
    orb_degrees: Optional[float] = None
    score: Optional[float] = None
    score_kind: str = "personal_natal_contact_strength"
    interpretation: str = ""
    canonical_event_id: str = Field(default="", exclude=True)


class MonthlyActivation(BaseModel):
    """A selected contact with its customer-facing interpretation."""

    priority: str = "primary"
    evidence: MonthlyEvidenceReference
    interpretation: str


class MonthlyLifeAreaReading(BaseModel):
    """A monthly life area, with evidence when selected or a labeled general reflection."""

    area: str
    priority: str
    interpretation: str
    practical_action: str = ""
    evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)


class MonthlyPracticalAction(BaseModel):
    text: str
    evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)


class MonthlyReaderStory(BaseModel):
    """Structured, evidence-linked Western Section 05 narrative."""

    headline: str = ""
    headline_evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)
    overview_evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)
    primary_activations: List[MonthlyActivation] = Field(default_factory=list)
    secondary_dates: List[MonthlyActivation] = Field(default_factory=list)
    life_areas: List[MonthlyLifeAreaReading] = Field(default_factory=list)
    opportunity: str = ""
    opportunity_evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)
    area_for_care: str = ""
    area_for_care_evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)
    practical_actions: List[MonthlyPracticalAction] = Field(default_factory=list)
    reflection_evidence: List[MonthlyEvidenceReference] = Field(default_factory=list)


class MajorTurningPoint(BaseModel):
    """A ranked, chart-linked turning point in a Western yearly forecast."""

    date: Date
    end_date: Optional[Date] = None
    # Separate verified exact passes of one transit family, if present.
    # These are not a continuous event window.
    exact_pass_dates: List[Date] = Field(default_factory=list)
    exact_pass_timestamps: List[str] = Field(default_factory=list)
    category: str
    title: str
    significance: str
    timing: str
    evidence: str
    affected_areas: List[str] = Field(default_factory=list)
    practical_implication: str
    monthly_context: str = ""
    natal_point_type: str = "planet"
    midpoint_of: Optional[str] = None
    midpoint_axis: bool = False
    # Internal-only canonical evidence shared by yearly narrative sections.
    interpretation_record: Dict[str, Any] = Field(default_factory=dict, exclude=True)
    source_event_ids: List[str] = Field(default_factory=list, exclude=True)


class MonthlySection(BaseModel):
    month: str
    overview: str
    # The structured story is used by the Western yearly PDF when present.
    # The legacy text fields remain for Vedic and older report consumers.
    reader_story: Optional[MonthlyReaderStory] = None
    key_themes: List[str] = Field(default_factory=list)
    key_insight: str = ""
    high_score_days: List[EventSummary] = Field(default_factory=list)
    caution_days: List[EventSummary] = Field(default_factory=list)
    
    # Core life areas (always generated)
    career_and_finance: str  # Work, public life, money, resources (career + money themes)
    love_and_romance: str  # Dating, partnerships, romance (love theme)
    home_and_family: str  # Home, family, roots, community (home_family + community_goals themes)
    health_and_routines: str  # Health, wellness, daily life (health_routines theme)
    
    # Growth areas (combined)
    growth_and_learning: str  # Study, travel, creativity, mindset (study_travel + mindset_communication + creativity_children themes)
    inner_work: str  # Spirituality, inner work, innovation (inner_spiritual + innovation themes)
    
    aspect_grid: List[Dict[str, Any]] = Field(default_factory=list)
    rituals_and_journal: str
    reflection_prompt: str = ""
    planner_actions: List[str] = Field(default_factory=list)


class YearAtGlance(BaseModel):
    heatmap: List[Dict[str, Any]] = Field(default_factory=list)
    top_events: List[TopEventSummary] = Field(default_factory=list)
    commentary: str
    defining_themes: List[YearlyInsight] = Field(default_factory=list)
    opportunities: List[YearlyInsight] = Field(default_factory=list)
    challenges: List[YearlyInsight] = Field(default_factory=list)
    significant_months: List[SignificantMonth] = Field(default_factory=list)


class YearlyForecastReport(BaseModel):
    meta: Dict[str, Any]
    year_at_glance: YearAtGlance
    natal_chart: Dict[str, Any] = Field(default_factory=dict)
    annual_life_forecasts: List[AnnualLifeAreaForecast] = Field(default_factory=list)
    annual_planner_recommendations: List[AnnualPlannerRecommendation] = Field(default_factory=list)
    section_narratives: Dict[str, str] = Field(default_factory=dict)
    llm_narratives_requested: bool = False
    major_turning_points: List[MajorTurningPoint] = Field(default_factory=list)
    eclipse_guidance: str = ""  # Full LLM-generated guide (markdown) - rendered once
    eclipses_and_lunations: List[EclipseSummary] = Field(default_factory=list)
    months: List[MonthlySection]
    appendix_all_events: List[EventSummary] = Field(default_factory=list)
    glossary: Dict[str, str] = Field(default_factory=dict)
    interpretation_index: Dict[str, str] = Field(default_factory=dict)
    # Preserved only for Section 06's internal PDF planner. PrivateAttr is
    # excluded from API/model serialization by design.
    _planner_internal_metadata: Dict[tuple[Any, ...], Any] = PrivateAttr(default_factory=dict)


class YearlyForecastReportResponse(BaseModel):
    report: YearlyForecastReport
    pdf_download_url: str
