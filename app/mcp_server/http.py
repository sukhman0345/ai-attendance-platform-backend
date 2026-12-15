"""Serves the Attendance MCP server at /mcp inside the API process.

Running in the same process as the REST API is deliberate: with CSV storage, a
second process would hold its own in-memory copy of the data and the two could
overwrite each other's changes. Here every entry point shares one copy.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import json

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.ai import runtime
from app.api.deps import actor_from_authorization
from app.core.exceptions import AppError, AuthenticationError
from app.core.security import Actor
from app.mcp_server.server import SchoolMCP
from app.services.container import Services


ACTOR_KEY = "school_actor"


def identify_from_request(ctx: Any) -> Actor:
    """The signed-in user, checked by MCPEndpoint before the request reached the MCP server."""
    request = getattr(ctx, "request", None)
    actor = request.scope.get("state", {}).get(ACTOR_KEY) if request is not None else None
    if actor is None:
        raise AuthenticationError("Sign in required: send 'Authorization: Bearer <token>'.")
    return actor


async def _send_json(send: Send, status: int, body: dict, headers: list[tuple[bytes, bytes]] = ()) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), *headers]})
    await send({"type": "http.response.body", "body": json.dumps(body).encode()})


class MCPEndpoint:
    """ASGI app registered as the /mcp route. The MCP session manager can only run once per instance,
    so a fresh transport is created each time the API starts (important for tests)."""

    def __init__(self, get_services: Callable[[], Services]) -> None:
        self.mcp = SchoolMCP(get_services, runtime.registry, runtime.store, identify_from_request)
        self._app: ASGIApp | None = None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        app = self.mcp.server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)
        async with self.mcp.server.session_manager.run():
            self._app = app
            try:
                yield
            finally:
                self._app = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._app is None:
            await _send_json(send, 503, {"error": {"code": "unavailable", "message": "MCP server is not running"}})
            return
        # Same access tokens as the REST API. Checked here so an unauthenticated client gets a plain 401.
        try:
            actor = await actor_from_authorization(self.mcp._get_services(), Headers(scope=scope).get("authorization"))
        except AppError as exc:
            await _send_json(send, exc.status_code, {"error": {"code": exc.code, "message": exc.message}},
                             [(b"www-authenticate", b'Bearer realm="school-attendance"')])
            return
        scope.setdefault("state", {})[ACTOR_KEY] = actor
        await self._app(scope, receive, send)
