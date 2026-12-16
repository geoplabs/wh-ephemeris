import os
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

        birthday_endpoint = is_birthday_endpoint(request.url.path)
        auth_enabled = os.getenv("AUTH_ENABLED", "false").lower() == "true"
        # Birthday readings always require a server-side key, even when
        # authentication is disabled for other local API routes.
        if not auth_enabled and not birthday_endpoint:
            return await call_next(request)

        keys = [key.strip() for key in os.getenv("API_KEYS", "").split(",") if key.strip()]
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            if birthday_endpoint:
                return JSONResponse(
                    birthday_error_payload("authentication_required", "Missing bearer API key."),
                    status_code=401,
                )
            return JSONResponse({"detail": "Missing API key"}, status_code=401)
        token = auth.replace("Bearer ", "").strip()
        if token not in keys:
            if birthday_endpoint:
                return JSONResponse(
                    birthday_error_payload("invalid_api_key", "Invalid bearer API key."),
                    status_code=403,
                )
            return JSONResponse({"detail": "Invalid API key"}, status_code=403)

        request.state.api_key = token
        return await call_next(request)
