"""Reader-facing Western house-system terminology shared by career sections."""

from __future__ import annotations

from typing import Optional


_HOUSE_SYSTEMS = {
    "whole_sign": "Whole Sign",
    "placidus": "Placidus",
    "koch": "Koch",
    "regiomontanus": "Regiomontanus",
    "campanus": "Campanus",
}


def normalize_house_system(value: Optional[str]) -> str:
    text = str(value or "placidus").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "wholesign": "whole_sign", "whole_signs": "whole_sign",
        "whole_sign_house": "whole_sign", "whole_sign_houses": "whole_sign",
        "w": "whole_sign", "p": "placidus", "k": "koch",
        "r": "regiomontanus", "c": "campanus",
    }
    text = aliases.get(text, text)
    return text if text in _HOUSE_SYSTEMS else "placidus"


def house_system_name(value: Optional[str]) -> str:
    return _HOUSE_SYSTEMS[normalize_house_system(value)]


def midheaven_house_relationship(value: Optional[str]) -> str:
    """Describe the MC's house relationship without conflating systems."""
    system = normalize_house_system(value)
    if system == "whole_sign":
        return (
            "With Whole Sign houses, the Midheaven is a separate angle for public direction; "
            "it can fall in a sign-house other than the 10th house."
        )
    return (
        f"With {house_system_name(system)} houses, the Midheaven forms the 10th-house cusp "
        "and also marks public direction."
    )
