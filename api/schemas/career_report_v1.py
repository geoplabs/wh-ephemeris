"""Strict, versioned L3 contract for a generated career report.

The larger PDF view model remains backwards compatible. This contract is an
additive, normalized integrity envelope with an explicit evidence allowlist.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


CAREER_REPORT_SCHEMA_VERSION = "career-report-v1"
CAREER_REPORT_GENERATOR_VERSION = "career-report-integrity-1.0.2"


class StrictContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ChartMetadata(StrictContractModel):
    birth_time_precision: Literal["verified", "approximate", "unknown"]
    settings_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    astrological_system: str
    zodiac: str
    house_system: Optional[str]
    ayanamsha: Optional[str]
    chart_availability: Dict[str, Literal["calculated", "unavailable", "not_applicable"]]
    generated_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class ChartFact(StrictContractModel):
    fact_id: str = Field(min_length=1)
    chart: Literal["D1", "D9", "D10", "dasha", "transit"]
    kind: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    calculation_source: str = Field(min_length=1)
    value: Any
    evidence_ids: List[str] = Field(default_factory=list)


class SelfReportedFact(StrictContractModel):
    fact_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    value: str
    source: Literal["user_supplied", "system_observation"] = "user_supplied"


class ReportClaim(StrictContractModel):
    claim_id: str = Field(min_length=1)
    claim_type: str = Field(min_length=1)
    verdict: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    chart_fact_ids: List[str] = Field(default_factory=list)
    rule_ids: List[str] = Field(default_factory=list)
    supporting_rule_ids: List[str] = Field(default_factory=list)
    contrary_rule_ids: List[str] = Field(default_factory=list)
    chart_scope: List[Literal["D1", "D9", "D10", "dasha", "transit"]] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    uncertainty: str = Field(min_length=1)
    tradition_source_or_internal_rule_ref: str = Field(min_length=1)
    source_reference_ids: List[str] = Field(default_factory=list)


class YogaCondition(StrictContractModel):
    condition_id: str = Field(min_length=1)
    status: Literal["met", "not_met", "unavailable"]
    chart_fact_ids: List[str] = Field(default_factory=list)


class YogaAssessment(StrictContractModel):
    yoga_id: str = Field(min_length=1)
    status: Literal["present", "absent", "uncertain"]
    rule_ids: List[str] = Field(min_length=1)
    chart_fact_ids: List[str] = Field(default_factory=list)
    conditions: List[YogaCondition] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_formation_evidence(self) -> "YogaAssessment":
        if self.status == "present" and not self.conditions:
            raise ValueError("a present yoga must list its checked formation conditions")
        if self.status == "present" and self.conditions and any(item.status != "met" for item in self.conditions):
            raise ValueError("a present yoga must have all reported required conditions met")
        if self.status == "absent" and self.conditions and not any(item.status == "not_met" for item in self.conditions):
            raise ValueError("an absent yoga must identify at least one unmet condition")
        return self


class ArchetypeAssessment(StrictContractModel):
    id: str = Field(min_length=1)
    verdict: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    evidence_claim_ids: List[str] = Field(default_factory=list)


class CareerDimension(StrictContractModel):
    verdict: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    evidence_claim_ids: List[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class GoalSpecificAnalysis(StrictContractModel):
    self_reported_goal: Optional[str]
    goal_source: Literal["user_supplied", "not_supplied"]
    natal_evidence_unchanged: Literal[True]
    profession_alignment: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    achievement_alignment: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    evidence_claim_ids: List[str] = Field(default_factory=list)
    probability_note: Optional[str] = None


class TimingWindow(StrictContractModel):
    status: Literal["calculated", "unavailable", "no_window"]
    window_start: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    window_end: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    evidence_claim_ids: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_window(self) -> "TimingWindow":
        for boundary in (self.window_start, self.window_end):
            if boundary is not None:
                date.fromisoformat(boundary)
        if self.status == "calculated" and (not self.window_start or not self.window_end):
            raise ValueError("calculated timing requires both window boundaries")
        if self.status != "calculated" and (self.window_start or self.window_end):
            raise ValueError("unavailable/no-window timing cannot carry event dates")
        if self.window_start and self.window_end and self.window_start > self.window_end:
            raise ValueError("timing window start must not follow end")
        return self


class ExecutiveSummary(StrictContractModel):
    main_finding: str = Field(min_length=1)
    verdict: Literal["supported", "mixed", "not_supported", "insufficient_data"]
    main_finding_claim_ids: List[str] = Field(min_length=1)
    strengths: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    next_steps: List[str] = Field(default_factory=list)


class ReportSection(StrictContractModel):
    section_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    source_kind: Literal["astrological", "self_reported", "methodology"]
    technical_evidence_refs: List[str] = Field(min_length=1)
    claims: List[str] = Field(default_factory=list)
    disclaimer: Optional[str] = None


class Uncertainty(StrictContractModel):
    birth_time_warning: str = Field(min_length=1)
    limitations: List[str] = Field(min_length=1)


class Trace(StrictContractModel):
    rule_set_version: str = Field(min_length=1)
    generator_version: str = Field(min_length=1)
    source_fact_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    timing_fact_hash: Optional[str] = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    prompt_version: str = Field(min_length=1)
    narrative_model: Optional[str]
    narrative_temperature: Optional[float]
    allowed_rule_ids: List[str] = Field(default_factory=list)
    allowed_claim_ids: List[str] = Field(default_factory=list)
    allowed_reference_ids: List[str] = Field(default_factory=list)
    rule_reference_map: Dict[str, List[str]] = Field(default_factory=dict)


class CareerReportV1(StrictContractModel):
    brand: Literal["WhatHoroscope"] = "WhatHoroscope"
    report_type: Literal["career"] = "career"
    schema_version: Literal["career-report-v1"] = CAREER_REPORT_SCHEMA_VERSION
    chart_metadata: ChartMetadata
    chart_facts: List[ChartFact]
    self_reported_facts: List[SelfReportedFact] = Field(default_factory=list)
    yogas: List[YogaAssessment]
    career_archetypes: List[ArchetypeAssessment]
    career_dimensions: Dict[str, CareerDimension]
    goal_specific_analysis: GoalSpecificAnalysis
    timing: List[TimingWindow]
    executive_summary: ExecutiveSummary
    sections: List[ReportSection] = Field(min_length=10)
    claims: List[ReportClaim]
    uncertainty: Uncertainty
    trace: Trace


# Consumers and tests use this generated JSON Schema as the single source of
# truth; Pydantic's `extra=forbid` emits `additionalProperties: false`.
CAREER_REPORT_V1_JSON_SCHEMA = CareerReportV1.model_json_schema()
