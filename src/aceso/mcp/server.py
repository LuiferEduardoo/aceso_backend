"""Remote MCP server (Streamable HTTP, stateless) mounted inside the FastAPI app at /mcp."""

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import (
    DEFAULT_MAX_REQUEST_BODY_SIZE,
    TransportSecuritySettings,
)
from starlette.types import ASGIApp

from aceso.gym.application.exercise_photos import base64_length
from aceso.mcp.auth import ApiKeyAuthMiddleware
from aceso.mcp.runtime import McpRuntime
from aceso.mcp.toolkit import ScopedToolkit, ScopeMiddleware
from aceso.mcp.tools import gym, health, planner, running

MCP_PATH = "/mcp"
# Room for the JSON-RPC envelope around a base64 photo of the maximum size.
ENVELOPE_BYTES = 64 * 1024

INSTRUCTIONS = (
    "Aceso is the user's personal sports & health tracker: gym workouts, health metrics "
    "from their watch, running plans and Strava activities, and a planner (calendar, tasks, "
    "habits). Every tool acts on the authenticated user's own data only. Dates are ISO "
    "(YYYY-MM-DD); datetimes are ISO 8601 with a timezone offset."
)


@dataclass(frozen=True)
class McpApp:
    server: MCPServer
    runtime: McpRuntime
    session_manager: StreamableHTTPSessionManager
    asgi: ASGIApp

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        """Must wrap the app's lifetime: the SDK serves every request from this task group."""
        try:
            async with self.session_manager.run():
                yield
        finally:
            await self.runtime.cancel_background_tasks()


@contextmanager
def _keep_root_logging() -> Iterator[None]:
    # MCPServer() calls logging.basicConfig(); the app's logging setup is not the SDK's call.
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


def create_mcp_app(runtime: McpRuntime) -> McpApp:
    with _keep_root_logging():
        server = MCPServer(name="aceso", version="0.1.0", instructions=INSTRUCTIONS)
    toolkit = ScopedToolkit(server, runtime)
    for module in (gym, health, running, planner):
        module.register(toolkit)
    server.middleware.append(ScopeMiddleware(toolkit.required_scopes))

    # Stateless + JSON responses: no server-side sessions, so any replica can serve any
    # request. DNS-rebinding protection targets local servers reached from a browser; this
    # endpoint sits behind API-key auth and is meant for non-browser MCP clients.
    server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        max_request_body_size=max(
            DEFAULT_MAX_REQUEST_BODY_SIZE,
            base64_length(runtime.settings().max_upload_bytes) + ENVELOPE_BYTES,
        ),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    session_manager = server.session_manager
    return McpApp(
        server=server,
        runtime=runtime,
        session_manager=session_manager,
        asgi=ApiKeyAuthMiddleware(session_manager.handle_request, runtime),
    )
