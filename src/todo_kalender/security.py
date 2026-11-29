import hmac
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from todo_kalender.config import get_settings


class ApiTokenMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        settings = get_settings()
        if not settings.api_token or not request.url.path.startswith("/api/"):
            return await call_next(request)

        if request.url.path.startswith("/api/ha/"):
            return await call_next(request)

        # Header only: query-string credentials end up in access logs.
        token = request.headers.get("x-todo-kalender-token") or ""
        if not hmac.compare_digest(token.encode(), settings.api_token.encode()):
            return Response("Unauthorized", status_code=401)

        return await call_next(request)
