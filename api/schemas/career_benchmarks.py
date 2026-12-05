"""Schema for a future licensed, reliability-rated career chart comparison set.

No benchmark records are currently bundled or used by the primary assessment.
"""

from datetime import date, time
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, HttpUrl, model_validator


class CareerBenchmarkRecord(BaseModel):
    name: str = Field(max_length=160)
    profession_archetype: str = Field(max_length=100)
    achievement_archetype: Optional[str] = Field(default=None, max_length=100)
    cohort_role: Literal["target", "comparison"]
    birth_date: date = Field(description="Local birth date from a documented source")
    birth_time: Optional[time] = Field(default=None, description="Local birth time, if documented")
    birthplace: Optional[str] = Field(default=None, max_length=240)
    source: HttpUrl
    birth_data_reliability: Literal["AA", "A", "B", "C", "DD", "unknown"]
    astrological_system: Literal["western", "vedic"]
    zodiac: Literal["tropical", "sidereal"]
    house_system: Optional[str] = Field(default=None, max_length=80)
    calculated_chart_features: Dict[str, Any] = Field(default_factory=dict)
    comparison_group_id: str = Field(max_length=120)
    dataset_id: str = Field(max_length=120)
    license_reference: str = Field(max_length=300)

    @property
    def eligible_for_house_comparison(self) -> bool:
        """House-based comparisons require a documented time and strong rating."""
        return self.birth_time is not None and self.birth_data_reliability in {"AA", "A"}


class CareerBenchmarkDataset(BaseModel):
    """Dataset envelope for a future licensed comparison cohort."""

    dataset_id: str = Field(max_length=120)
    version: str = Field(max_length=80)
    source: HttpUrl
    license_reference: str = Field(max_length=300)
    target_cohort: str = Field(max_length=160)
    comparison_cohort: str = Field(max_length=160)
    astrological_system: Literal["western", "vedic"]
    zodiac: Literal["tropical", "sidereal"]
    house_system: Optional[str] = Field(default=None, max_length=80)
    records: List[CareerBenchmarkRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def records_match_dataset_method(self):
        expected_zodiac = "tropical" if self.astrological_system == "western" else "sidereal"
        if self.zodiac != expected_zodiac:
            raise ValueError("Benchmark dataset system and zodiac must use a supported compatible pair")
        for record in self.records:
            if (
                record.dataset_id != self.dataset_id
                or record.astrological_system != self.astrological_system
                or record.zodiac != self.zodiac
                or (self.house_system and record.house_system and record.house_system != self.house_system)
            ):
                raise ValueError("Benchmark records must match their dataset's ID and astrological method")
        if self.records and not {record.cohort_role for record in self.records}.issuperset({"target", "comparison"}):
            raise ValueError("A benchmark cohort requires both target-profession and comparison-group records")
        return self


class CareerBenchmarkComparison(BaseModel):
    """Status and compatibility metadata for the optional benchmark layer."""

    status: Literal["not_configured", "unavailable", "available"] = "not_configured"
    dataset_id: Optional[str] = None
    dataset_version: Optional[str] = None
    target_cohort: Optional[str] = None
    comparison_cohort: Optional[str] = None
    records_used: int = Field(default=0, ge=0)
    astrological_system: Optional[Literal["western", "vedic"]] = None
    zodiac: Optional[Literal["tropical", "sidereal"]] = None
    house_system: Optional[str] = None
    compatibility_note: Optional[str] = None
    finding: Optional[Dict[str, Any]] = None
    limitation: str = (
        "Benchmark comparisons are independent of curated traditional rules and are omitted until a licensed,"
        " reliability-rated, method-compatible cohort is configured."
    )

