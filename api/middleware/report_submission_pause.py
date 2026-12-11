"""Operator-controlled pause for queued product report submissions."""

from __future__ import annotations

import os

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware


REPORT_SUBMISSION_PATHS = frozenset(
    {
        "/v1/reports",
        "/v1/products/career-forecast/report",
        "/v1/products/yearly-forecast/report",
        "/v1/products/monthly-forecast/report",
        "/v1/products/natal/report",
        "/v1/yearly/full/report",
        "/v1/monthly/full/report",
        "/v1/natal/full/report",
    }
)


def is_report_submission_request(method: str, path: str) -> bool:
    """Return true only for queued PDF submission routes, not read/compute APIs."""
    return method.upper() == "POST" and path.rstrip("/") in REPORT_SUBMISSION_PATHS


def report_submissions_paused() -> bool:
    """Read the operator gate on each request, failing closed on invalid values."""
    value = os.getenv("REPORT_SUBMISSIONS_PAUSED", "false").strip().casefold()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"", "0", "false", "no", "off", "disabled"}:
        return False
    return True


class ReportSubmissionPauseMiddleware(BaseHTTPMiddleware):
    """Reject only report-job creation while leaving health/status/download live."""

    async def dispatch(self, request: Request, call_next):
        if report_submissions_paused() and is_report_submission_request(
            request.method, request.url.path
        ):
            return JSONResponse(
                status_code=503,
                content={
                    "code": "REPORT_SUBMISSIONS_PAUSED",
                    "detail": "Report submissions are temporarily paused for maintenance.",
                },
                headers={"Retry-After": "60", "Cache-Control": "no-store"},
            )
        return await call_next(request)
