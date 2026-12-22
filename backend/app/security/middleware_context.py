import base64
import json

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.log_context import user_id_var


def _extract_sub_unverified(token: str) -> str | None:
    """Extract sub from JWT payload without verifying signature."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        padding = 4 - len(parts[1]) % 4
        padded = parts[1] + "=" * (padding % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        raw_sub = payload.get("sub")
        if raw_sub is not None and str(raw_sub).isdigit():
            return str(raw_sub)
    except Exception:
        pass
    return None


class LogContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        user_id = None
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
            user_id = _extract_sub_unverified(token)

        # Set contextvar (defaults to None if not extracted, but filter sets "guest")
        token = user_id_var.set(user_id)
        try:
            response = await call_next(request)
            return response
        finally:
            user_id_var.reset(token)
