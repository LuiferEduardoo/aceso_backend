"""Scoped MCP tools: each tool declares the API key scope it needs.

`tools/list` only returns the tools the caller's key allows (middleware), and every tool
checks its scope itself before running, so a hidden tool called by name still fails with
a tool error that names the missing scope.
"""

import functools
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server import ServerRequestContext
from mcp.server.context import CallNext, HandlerResult
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from aceso.identity.domain.api_keys import Principal, Scope
from aceso.mcp.auth import acting_as, current_principal, principal_from_scope
from aceso.mcp.runtime import McpRuntime
from aceso.shared.domain.errors import DomainError, InvalidOperationError

type ToolFn = Callable[..., Awaitable[Any]]


class Deleted(BaseModel):
    id: int
    deleted: bool = True


def reject_nulls(changes: dict[str, Any], *fields: str) -> None:
    """Same rule as the REST PATCH endpoints: these fields can be omitted, not nulled."""
    for name in fields:
        if name in changes and changes[name] is None:
            raise InvalidOperationError(f"{name} cannot be null")


def _missing_scope_message(scope: Scope) -> str:
    return f"API key lacks the '{scope.value}' scope required by this tool"


class ScopedToolkit:
    """Registers tools on an MCPServer together with their required scope."""

    def __init__(self, server: MCPServer, runtime: McpRuntime) -> None:
        self.server = server
        self.runtime = runtime
        self.required_scopes: dict[str, Scope] = {}

    def user_id(self) -> int:
        """The authenticated user; the only source of user ids for tools."""
        user_id = current_principal().user.id
        assert user_id is not None
        return user_id

    def tool(
        self, scope: Scope, description: str, *, destructive: bool = False
    ) -> Callable[[ToolFn], ToolFn]:
        read_only = scope.value.endswith(":read")

        def decorator(fn: ToolFn) -> ToolFn:
            @functools.wraps(fn)
            async def guarded(*args: Any, **kwargs: Any) -> Any:
                try:
                    if not current_principal().allows(scope):
                        raise ToolError(_missing_scope_message(scope))
                    return await fn(*args, **kwargs)
                except DomainError as exc:
                    raise ToolError(exc.message) from exc

            name = fn.__name__
            if name in self.required_scopes:
                raise ValueError(f"Duplicate MCP tool '{name}'")
            self.required_scopes[name] = scope
            self.server.add_tool(
                guarded,
                name=name,
                description=description,
                annotations=ToolAnnotations(
                    read_only_hint=read_only,
                    destructive_hint=destructive if not read_only else None,
                ),
            )
            return fn

        return decorator


class ScopeMiddleware:
    """MCP server middleware: exposes the request's principal and enforces tool scopes."""

    def __init__(self, required_scopes: dict[str, Scope]) -> None:
        self._required_scopes = required_scopes

    def _allowed(self, principal: Principal | None, tool_name: str) -> bool:
        scope = self._required_scopes.get(tool_name)
        return principal is not None and scope is not None and principal.allows(scope)

    async def __call__(
        self, ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        request = ctx.request
        principal = principal_from_scope(request.scope) if request is not None else None
        with acting_as(principal):
            result = await call_next(ctx)
        # call_next returns the serialized wire result: {"tools": [{"name": ...}, ...]}.
        if ctx.method == "tools/list" and isinstance(result, dict):
            tools = result.get("tools", [])
            visible = [tool for tool in tools if self._allowed(principal, tool.get("name", ""))]
            return {**result, "tools": visible}
        return result
