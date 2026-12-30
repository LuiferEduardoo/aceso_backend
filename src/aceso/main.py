import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.routing import Route

from aceso.gym.api.catalog import images_router as gym_catalog_images_router
from aceso.gym.api.catalog import router as gym_catalog_router
from aceso.gym.api.exercises import router as gym_exercises_router
from aceso.gym.api.routines import router as gym_routines_router
from aceso.gym.api.sessions import session_exercises_router, sessions_router, sets_router
from aceso.health.api.router import router as health_router
from aceso.identity.api.api_keys import router as api_keys_router
from aceso.identity.api.passwords import router as passwords_router
from aceso.identity.api.router import router as auth_router
from aceso.mcp.runtime import McpRuntime
from aceso.mcp.server import MCP_PATH, McpApp, create_mcp_app
from aceso.planner.api.calendar import agenda_router, events_router
from aceso.planner.api.google import router as planner_google_router
from aceso.planner.api.habits import router as planner_habits_router
from aceso.planner.api.resolutions import router as planner_resolutions_router
from aceso.planner.api.tasks import router as planner_tasks_router
from aceso.planner.infrastructure.google_sync_job import PeriodicJob, build_google_sync_job
from aceso.running.api.plans import planned_runs_router, plans_router
from aceso.running.api.strava import activities_router, strava_router
from aceso.shared.api.errors import register_error_handlers
from aceso.shared.config import get_settings, parse_cors_origins
from aceso.shared.infrastructure.db import get_sessionmaker

logger = logging.getLogger(__name__)


def _add_cors(app: FastAPI) -> None:
    origins = parse_cors_origins(get_settings().cors_origins)
    allow_any = origins == ["*"]
    app.add_middleware(
        CORSMiddleware,
        # with credentials a literal "*" is rejected by browsers, so echo any origin instead
        allow_origins=[] if allow_any else origins,
        allow_origin_regex=".*" if allow_any else None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )


def _start_google_sync_job() -> PeriodicJob | None:
    settings = get_settings()
    if not settings.google_sync_enabled:
        return None
    try:
        job = build_google_sync_job(settings, get_sessionmaker())
    except Exception:
        # A misconfiguration (e.g. no FERNET_KEY) must not keep the API from starting.
        logger.exception("Periodic Google sync disabled: could not be configured")
        return None
    job.start()
    return job


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    mcp: McpApp = app.state.mcp
    google_sync_job = _start_google_sync_job()
    try:
        async with mcp.lifespan():
            yield
    finally:
        if google_sync_job is not None:
            await google_sync_job.stop()


def _mount_mcp(app: FastAPI) -> None:
    """Remote MCP server at exactly /mcp (a plain route, so no /mcp/ redirect).

    It authenticates API keys itself and enforces each tool's scope, so it is not an
    APIRoute guarded by `require_module_scope`. The runtime reads `dependency_overrides`
    live, so overrides made after app creation (tests) apply to MCP tools as well.
    """
    mcp = create_mcp_app(McpRuntime(app.dependency_overrides))
    app.state.mcp = mcp
    app.router.routes.append(Route(MCP_PATH, endpoint=mcp.asgi, include_in_schema=False))


def create_app() -> FastAPI:
    app = FastAPI(title="Aceso API", version="0.1.0", lifespan=lifespan)
    _add_cors(app)
    register_error_handlers(app)
    app.include_router(auth_router)
    app.include_router(passwords_router)
    app.include_router(api_keys_router)
    app.include_router(gym_exercises_router)
    app.include_router(gym_catalog_router)
    app.include_router(gym_catalog_images_router)
    app.include_router(gym_routines_router)
    app.include_router(sessions_router)
    app.include_router(session_exercises_router)
    app.include_router(sets_router)
    app.include_router(health_router)
    app.include_router(plans_router)
    app.include_router(planned_runs_router)
    app.include_router(strava_router)
    app.include_router(activities_router)
    app.include_router(planner_habits_router)
    app.include_router(planner_tasks_router)
    app.include_router(planner_resolutions_router)
    app.include_router(events_router)
    app.include_router(agenda_router)
    app.include_router(planner_google_router)

    _mount_mcp(app)

    @app.get("/healthz", tags=["system"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
