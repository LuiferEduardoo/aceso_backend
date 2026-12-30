"""Fail-closed guard: API keys must never get implicit full access to a module route."""

from dataclasses import dataclass

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from aceso.identity.api.deps import ModuleScopeGuard, get_current_principal
from aceso.main import create_app

MODULES = {"gym", "health", "running", "planner"}
UNAUTHENTICATED_MODULE_ROUTES = {
    # OAuth providers redirect the browser here without a token; the signed state names the user.
    ("GET", "/running/strava/callback"),
    ("GET", "/planner/google/callback"),
    # Openly licensed pictures, the same for everyone: <img> cannot send a token.
    ("GET", "/gym/catalog/{catalog_id}/images/{version}/{kind}.webp"),
}


@dataclass(frozen=True)
class ModuleRoute:
    module: str
    path: str
    methods: frozenset[str]
    calls: tuple[object, ...]


def _calls(dependant: Dependant) -> list[object]:
    calls: list[object] = []
    for dependency in dependant.dependencies:
        calls.append(dependency.call)
        calls.extend(_calls(dependency))
    return calls


def _module_routes() -> list[ModuleRoute]:
    # Iterate effective route contexts: they flatten included routers and carry the
    # router-level dependencies merged into each route's dependant.
    routes = []
    for context in iter_route_contexts(create_app().routes):
        if not isinstance(context.original_route, APIRoute):
            continue
        module = context.path.split("/")[1]
        if module in MODULES:
            routes.append(
                ModuleRoute(
                    module=module,
                    path=context.path,
                    methods=frozenset(context.methods),
                    calls=tuple(_calls(context.dependant)),
                )
            )
    return routes


def _is_guard(call: object) -> bool:
    return isinstance(call, ModuleScopeGuard)


def test_module_routes_are_discovered() -> None:
    routes = _module_routes()
    assert len(routes) > 40
    assert {route.module for route in routes} == MODULES


def test_every_authenticated_module_route_enforces_a_scope() -> None:
    unguarded = [
        (sorted(route.methods), route.path)
        for route in _module_routes()
        if get_current_principal in route.calls and not any(map(_is_guard, route.calls))
    ]
    assert unguarded == []


def test_scope_guard_matches_the_route_module() -> None:
    for route in _module_routes():
        guards = [call for call in route.calls if isinstance(call, ModuleScopeGuard)]
        assert all(guard.module.value == route.module for guard in guards), route.path


def test_only_the_listed_module_routes_are_unauthenticated() -> None:
    unauthenticated = {
        (method, route.path)
        for route in _module_routes()
        if get_current_principal not in route.calls
        for method in route.methods
    }
    assert unauthenticated == UNAUTHENTICATED_MODULE_ROUTES
