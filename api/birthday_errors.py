"""Shared JSON error contract for the server-to-server birthday endpoint."""

from __future__ import annotations

from typing import Any, Optional


BIRTHDAY_ENDPOINT_PATH = "/v1/forecasts/birthday"


def is_birthday_endpoint(path: str) -> bool:
    return path.rstrip("/") == BIRTHDAY_ENDPOINT_PATH


def birthday_error_payload(
    code: str,
    message: str,
    details: Optional[Any] = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return {"error": error}
