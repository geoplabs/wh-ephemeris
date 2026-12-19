"""Request contract for a queued Pythagorean numerology report."""

from __future__ import annotations

import unicodedata
from datetime import date
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .reports import Branding


class NumerologyReportRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "birth_date": "1992-09-14",
                "full_birth_name": "Mira Ananya Kapoor",
                "forecast_year": 2027,
                "customer_id": "customer-123",
                "idempotency_key": "numerology-2027-sample-001",
            }
        },
    )

    birth_date: date = Field(description="Full Gregorian birth date, including year.")
    full_birth_name: str = Field(
        min_length=1,
        max_length=120,
        description=(
            "Exact recorded birth-name spelling using Latin A-Z letters. Spaces and punctuation are ignored for calculations. "
            "Confirm any transliteration before submitting a name in another script."
        ),
    )
    forecast_year: int = Field(
        strict=True,
        ge=1,
        le=9998,
        description="Calendar year covered by the Personal Year and monthly forecast.",
    )
    customer_id: Optional[str] = Field(default=None, max_length=200)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)
    branding: Optional[Branding] = None

    @field_validator("full_birth_name")
    @classmethod
    def validate_full_birth_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("full_birth_name must contain Latin A-Z letters.")
        for character in name:
            if character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz":
                continue
            category = unicodedata.category(character)
            if category.startswith(("Z", "P")):
                continue
            if category.startswith("N"):
                raise ValueError("full_birth_name must not contain digits.")
            if category.startswith(("L", "M")):
                raise ValueError(
                    "full_birth_name must use Latin A-Z letters. Confirm transliteration before submitting names with diacritics or in another script."
                )
            raise ValueError("full_birth_name may contain only Latin A-Z letters, spaces, and punctuation.")
        if not any(character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" for character in name):
            raise ValueError("full_birth_name must contain Latin A-Z letters.")
        # Collapse repeated/Unicode whitespace so equivalent spellings produce
        # a single report identity and a clean cover display.
        return " ".join(name.split())
