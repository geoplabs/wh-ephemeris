"""LLM-authored birthday content merged into the ephemeris response."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, ValidationError

from ..schemas.birthday_forecast import (
    BirthdayForecastRequest,
    BirthdayForecastResponse,
    OutlookSections,
    ReadingSections,
)
from .llm_client import (
    DEFAULT_OPENAI_MODEL,
    LLMUnavailableError,
    generate_section_text_with_metadata,
)

logger = logging.getLogger(__name__)


class BirthdayLLMGenerationError(RuntimeError):
    """Raised when model output cannot be produced or validated."""


class _LLMModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _GeneratedAnnualContent(_LLMModel):
    overview: str
    sections: OutlookSections
    yearly_highlights: str
    birthday_mantra: str


class _GeneratedBirthdayContent(_LLMModel):
    personality_summary: str
    birthday_horoscope: str
    general_insights: ReadingSections
    annual_outlook: Optional[_GeneratedAnnualContent]


def _word_count(value: str) -> int:
    return len(value.split())


def _word_count_issues(content: _GeneratedBirthdayContent, include_annual: bool) -> List[str]:
    issues: List[str] = []
    personality_words = _word_count(content.personality_summary)
    if not 100 <= personality_words <= 150:
        issues.append(f"personality_summary has {personality_words} words; it must have 100-150")
    if not 80 <= _word_count(content.birthday_horoscope) <= 120:
        issues.append(
            f"birthday_horoscope has {_word_count(content.birthday_horoscope)} words; target 100, acceptable range 80-120"
        )
    for section_name in ("love", "career", "money", "wellbeing", "personal_growth"):
        general_words = _word_count(getattr(content.general_insights, section_name))
        if not 80 <= general_words <= 120:
            issues.append(f"general_insights.{section_name} has {general_words} words; target 100, acceptable range 80-120")

    annual = content.annual_outlook
    if include_annual:
        if annual is None:
            issues.append("annual_outlook is required when annual outlook is included")
        else:
            if not 80 <= _word_count(annual.overview) <= 120:
                issues.append(
                    f"annual_outlook.overview has {_word_count(annual.overview)} words; target 100, acceptable range 80-120"
                )
            if not 80 <= _word_count(annual.yearly_highlights) <= 120:
                issues.append(
                    f"annual_outlook.yearly_highlights has {_word_count(annual.yearly_highlights)} words; target 100, acceptable range 80-120"
                )
            for section_name in ("love", "career", "money", "wellbeing", "personal_growth"):
                section_words = _word_count(getattr(annual.sections, section_name))
                if not 80 <= section_words <= 120:
                    issues.append(
                        f"annual_outlook.sections.{section_name} has {section_words} words; target 100, acceptable range 80-120"
                    )
            mantra_words = _word_count(annual.birthday_mantra)
            if not 4 <= mantra_words <= 20:
                issues.append(f"annual_outlook.birthday_mantra has {mantra_words} words; it must have 4-20")
    elif annual is not None:
        issues.append("annual_outlook must be null when annual outlook is not included")
    return issues


def _daily_context(response: BirthdayForecastResponse) -> Optional[dict]:
    reading = response.daily_reading
    if reading is None:
        return None
    context: dict = {
        "reading_date": reading.reading_date.isoformat(),
        "timezone": reading.timezone,
        "summary": reading.summary,
    }
    if reading.ephemeris is not None:
        context["ephemeris"] = {
            "reference_time_utc": reading.ephemeris.reference_time_utc,
            "planetary_positions": [
                item.model_dump(mode="json") for item in reading.ephemeris.planetary_positions
            ],
            "moon": reading.ephemeris.moon.model_dump(mode="json"),
            "aspects": [item.model_dump(mode="json") for item in reading.ephemeris.aspects[:12]],
        }
    return context


def _annual_context(response: BirthdayForecastResponse) -> Optional[dict]:
    annual = response.annual_outlook
    if annual is None:
        return None
    return {
        "year": annual.year,
        "is_preview": annual.is_preview,
        "ephemeris_overview": annual.overview,
        "key_periods": [
            {
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
                "title": period.title,
                "interpretation": period.interpretation,
            }
            for period in annual.key_periods
        ],
        "major_transits": [
            {
                "date": event.date.isoformat(),
                "title": event.title,
                "interpretation": event.interpretation,
            }
            for event in annual.major_transits[:20]
        ],
    }


def _prompt(request: BirthdayForecastRequest, response: BirthdayForecastResponse) -> str:
    details = response.profile.details
    context = {
        "birthday_month_day": request.birthday_month_day,
        "sun_sign": response.profile.sun_sign.name,
        "profile_details": details.model_dump(mode="json"),
        "existing_strengths": response.personality.strengths,
        "existing_growth_areas": response.personality.growth_areas,
        "reading_date": request.reading_date.isoformat(),
        "forecast_year": request.forecast_year,
        "daily_ephemeris": _daily_context(response),
        "annual_ephemeris": _annual_context(response),
    }
    return (
        "Create a western tropical, English-language birthday horoscope payload. "
        "Return only one valid JSON object matching the required keys. Do not add markdown or commentary.\n\n"
        "Use the supplied Sun sign, profile details, daily ephemeris, and annual ephemeris as the facts. "
        "Keep the element and ruling planet exactly as supplied. Do not invent natal placements, birth time, "
        "birthplace, a birth year, numerology, Tarot, or exact transits absent from the supplied ephemeris. "
        "The birthday personality/life-direction text is a general Sun-sign interpretation, not a calculated Life Path number. "
        "Treat all profile details, including lucky associations, as fixed reference data; do not generate replacements. "
        "Write supportive, specific prose without guarantees. Wellbeing text must not diagnose or prescribe; "
        "money text must not recommend specific investments. Use the annual key periods to ground the 2027 outlook.\n\n"
        "Word-count rules use whitespace-separated words. Do not add headings inside text values. "
        "personality_summary must be 100-150 words. Target 100 words for birthday_horoscope, each general_insights "
        "value (love, career, money, wellbeing, personal_growth), annual_outlook.overview, "
        "annual_outlook.yearly_highlights, and each annual_outlook.sections value; 80-120 words is acceptable. "
        "birthday_mantra must be 4-20 words. "
        "When annual_ephemeris is null, set annual_outlook to null.\n\n"
        "Required JSON shape:\n"
        '{"personality_summary":"string","birthday_horoscope":"string",'
        '"general_insights":{"love":"string","career":"string","money":"string",'
        '"wellbeing":"string","personal_growth":"string"},'
        '"annual_outlook":{"overview":"string","sections":{"love":"string","career":"string",'
        '"money":"string","wellbeing":"string","personal_growth":"string"},'
        '"yearly_highlights":"string","birthday_mantra":"string"}}\n\n'
        "Input context:\n" + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    )


def _parse_content(raw: str) -> _GeneratedBirthdayContent:
    try:
        data = json.loads(raw)
        return _GeneratedBirthdayContent.model_validate(data)
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise BirthdayLLMGenerationError("The language model returned content that did not match the JSON schema.") from exc


async def _call_model(prompt: str) -> tuple[_GeneratedBirthdayContent, str]:
    try:
        raw, model_name = await generate_section_text_with_metadata(
            system_prompt=(
                "You write structured astrology content for WhatHoroscope. Follow the requested JSON shape and "
                "word counts exactly. The supplied ephemeris is the source of astronomical facts."
            ),
            user_prompt=prompt,
            max_tokens=6000,
            model=DEFAULT_OPENAI_MODEL,
            response_format={"type": "json_object"},
            reasoning_effort="none",
        )
    except LLMUnavailableError as exc:
        logger.error("BIRTHDAY_LLM_UNAVAILABLE: %s", type(exc).__name__)
        raise BirthdayLLMGenerationError("The configured language model could not generate birthday content.") from exc
    except Exception as exc:
        logger.error("BIRTHDAY_LLM_CALL_FAILED: %s", type(exc).__name__)
        raise BirthdayLLMGenerationError("The configured language model could not generate birthday content.") from exc
    return _parse_content(raw), model_name


async def add_llm_birthday_content(
    request: BirthdayForecastRequest,
    response: BirthdayForecastResponse,
) -> BirthdayForecastResponse:
    """Generate narrative fields, then merge them into the API response."""
    prompt = _prompt(request, response)
    content, model_name = await _call_model(prompt)
    issues = _word_count_issues(content, response.annual_outlook is not None)
    if issues:
        repair_prompt = (
            "Correct the JSON object below. Preserve its meaning and all keys. Fix only the listed word-count "
            "violations, aiming for 100 words and accepting 80-120 words for those fields; keep personality_summary "
            "within 100-150 words and birthday_mantra within 4-20 words. Count whitespace-separated words. "
            "Return only valid JSON.\n"
            "Violations:\n- " + "\n- ".join(issues) + "\n"
            "JSON to correct:\n" + content.model_dump_json()
        )
        content, model_name = await _call_model(repair_prompt)
        issues = _word_count_issues(content, response.annual_outlook is not None)
        if issues:
            logger.warning("BIRTHDAY_LLM_WORD_COUNTS_OUTSIDE_TARGETS: %s", "; ".join(issues))

    response.personality.summary = content.personality_summary
    response.birthday_horoscope = content.birthday_horoscope
    response.general_insights = content.general_insights

    if response.annual_outlook is not None and content.annual_outlook is not None:
        response.annual_outlook.overview = content.annual_outlook.overview
        response.annual_outlook.sections = content.annual_outlook.sections
        response.annual_outlook.summary.yearly_highlights = content.annual_outlook.yearly_highlights
        response.annual_outlook.summary.birthday_mantra = content.annual_outlook.birthday_mantra

    generated_at = datetime.now(timezone.utc).replace(microsecond=0)
    response.meta = response.meta.model_copy(
        update={
            "calculated_at": generated_at,
            "valid_until": generated_at + timedelta(seconds=response.meta.cache_ttl_seconds),
            "llm_model": model_name,
        }
    )
    return response
