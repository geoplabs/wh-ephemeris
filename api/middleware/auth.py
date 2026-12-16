import os
import re
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ..birthday_errors import birthday_error_payload, is_birthday_endpoint


class APIKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Skip authentication for health check endpoint
        if request.url.path == "/__health":
            return await call_next(request)
        
        # Skip authentication for CORS preflight requests
        if request.method == "OPTIONS":
            return await call_next(request)
            
        auth_enabled = os.getenv("AUTH_ENABLED", "false").strip().casefold() == "true"
        # Birthday readings are an integration endpoint and always require a
        # server-side key, even when authentication is disabled for local APIs.
        if not auth_enabled and not is_birthday_endpoint(request.url.path):
            return await call_next(request)

        # Guest email links open a data-free same-origin shell. Its browser
        # code then sends the fragment capability as a header on the narrowly
        # scoped report status/download routes. The route layer still verifies
        # that token against the report's hashed grant before returning data.
        report_id = r"rpt_[0-9a-f]{18}"
        path = request.url.path
        if request.method == "GET" and re.fullmatch(
            rf"/v1/reports/{report_id}/open", path
        ):
            return await call_next(request)
        capability_path = re.fullmatch(
            rf"/v1/reports/{report_id}(?:/(?:download|career-report\.json|yearly-forecast\.json|monthly-forecast\.json|guest-access))?",
            path,
        )
        if (
            request.method in {"GET", "DELETE"}
            and capability_path
            and request.headers.get("X-Report-Access-Token")
        ):
            return await call_next(request)

        keys = [key.strip() for key in os.getenv("API_KEYS", "").split(",") if key.strip()]
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            if is_birthday_endpoint(request.url.path):
                return JSONResponse(
                    birthday_error_payload("authentication_required", "Missing bearer API key."),
                    status_code=401,
                )
            return JSONResponse({"detail": "Missing API key"}, status_code=401)
        token = auth.replace("Bearer ", "").strip()
        if token not in keys:
            if is_birthday_endpoint(request.url.path):
                return JSONResponse(
                    birthday_error_payload("invalid_api_key", "Invalid bearer API key."),
                    status_code=403,
                )
            return JSONResponse({"detail": "Invalid API key"}, status_code=403)

        request.state.api_key = token
        return await call_next(request)
