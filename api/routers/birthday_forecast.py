"""Server-to-server general birthday horoscope endpoint."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from starlette.concurrency import run_in_threadpool

from ..birthday_errors import birthday_error_payload
from ..schemas.birthday_forecast import BirthdayForecastRequest, BirthdayForecastResponse
from ..services.birthday_forecast import (
    EphemerisUnavailable,
    SUPPORTED_YEAR_MAX,
    SUPPORTED_YEAR_MIN,
    UnsupportedForecastYear,
    generate_birthday_forecast,
)
from ..services.birthday_forecast_llm import (
    BirthdayLLMGenerationError,
    add_llm_birthday_content,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/forecasts", tags=["birthday-forecast"])
bearer_auth = HTTPBearer()


@router.post(
    "/birthday",
    dependencies=[Depends(bearer_auth)],
    response_model=BirthdayForecastResponse,
    response_model_exclude_none=True,
    responses={
        401: {"description": "Missing bearer API key."},
        403: {"description": "Invalid bearer API key."},
        422: {"description": "Invalid request or unsupported forecast year."},
        429: {"description": "Rate limit exceeded."},
        502: {"description": "Language-model content generation failed."},
        500: {"description": "Ephemeris calculation failed."},
    },
)
async def birthday_forecast(request: BirthdayForecastRequest, response: Response):
    """Return structured birthday, daily, and annual general horoscope JSON."""
    try:
        result = await run_in_threadpool(generate_birthday_forecast, request)
        if request.llm:
            result = await add_llm_birthday_content(request, result)
        response.headers["Cache-Control"] = f"private, max-age={result.meta.cache_ttl_seconds}"
        response.headers["Expires"] = result.meta.valid_until.strftime("%a, %d %b %Y %H:%M:%S GMT")
        return result
    except UnsupportedForecastYear as exc:
        return JSONResponse(
            status_code=422,
            content=birthday_error_payload(
                "unsupported_forecast_year",
                str(exc),
                {
                    "requested_year": request.forecast_year,
                    "supported_year_min": SUPPORTED_YEAR_MIN,
                    "supported_year_max": SUPPORTED_YEAR_MAX,
                },
            ),
        )
    except EphemerisUnavailable as exc:
        logger.exception("BIRTHDAY_EPHEMERIS_UNAVAILABLE")
        return JSONResponse(
            status_code=500,
            content=birthday_error_payload("calculation_failed", str(exc)),
        )
    except BirthdayLLMGenerationError as exc:
        logger.error("BIRTHDAY_LLM_GENERATION_ERROR")
        return JSONResponse(
            status_code=502,
            content=birthday_error_payload("llm_generation_failed", str(exc)),
        )
    except Exception:
        logger.exception("BIRTHDAY_FORECAST_ERROR")
        return JSONResponse(
            status_code=500,
            content=birthday_error_payload(
                "calculation_failed",
                "The birthday reading could not be calculated.",
            ),
        )
