from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends

from aceso.identity.api.deps import JwtServiceDep
from aceso.planner.api.sync_trigger import GoogleSyncTrigger
from aceso.planner.application.agenda import Agenda
from aceso.planner.application.calendar import CalendarService
from aceso.planner.application.google_sync_runner import RunGoogleSync
from aceso.planner.application.habits import HabitService, HabitTracking
from aceso.planner.application.resolutions import ResolutionService
from aceso.planner.application.tasks import TaskService
from aceso.planner.domain.ports import (
    CalendarEventRepository,
    GoogleCalendarGateway,
    GoogleCalendarLinkRepository,
    HabitRepository,
    OAuthStateSigner,
    TaskRepository,
)
from aceso.planner.infrastructure.event_repository import SqlAlchemyCalendarEventRepository
from aceso.planner.infrastructure.google_link_repository import (
    SqlAlchemyGoogleCalendarLinkRepository,
)
from aceso.planner.infrastructure.google_sync_job import build_google_sync_runner, google_gateway
from aceso.planner.infrastructure.habit_repository import SqlAlchemyHabitRepository
from aceso.planner.infrastructure.resolution_repository import SqlAlchemyResolutionRepository
from aceso.planner.infrastructure.task_repository import SqlAlchemyTaskRepository
from aceso.shared.api.deps import SessionDep, SessionmakerDep, SettingsDep
from aceso.shared.infrastructure.oauth_state import JwtOAuthStateSigner

GOOGLE_STATE_PURPOSE = "google_oauth_state"


def get_planner_timezone(settings: SettingsDep) -> ZoneInfo:
    return ZoneInfo(settings.timezone)


PlannerTimezoneDep = Annotated[ZoneInfo, Depends(get_planner_timezone)]


def get_habit_service(session: SessionDep) -> HabitService:
    return HabitService(
        SqlAlchemyHabitRepository(session), SqlAlchemyCalendarEventRepository(session)
    )


HabitServiceDep = Annotated[HabitService, Depends(get_habit_service)]


def get_habit_tracking(session: SessionDep, tz: PlannerTimezoneDep) -> HabitTracking:
    return HabitTracking(SqlAlchemyHabitRepository(session), tz=tz)


HabitTrackingDep = Annotated[HabitTracking, Depends(get_habit_tracking)]


def get_task_service(session: SessionDep) -> TaskService:
    return TaskService(
        SqlAlchemyTaskRepository(session), SqlAlchemyCalendarEventRepository(session)
    )


TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]


def get_resolution_service(session: SessionDep) -> ResolutionService:
    return ResolutionService(SqlAlchemyResolutionRepository(session))


ResolutionServiceDep = Annotated[ResolutionService, Depends(get_resolution_service)]


def get_calendar_service(session: SessionDep, tz: PlannerTimezoneDep) -> CalendarService:
    return CalendarService(SqlAlchemyCalendarEventRepository(session), tz=tz)


CalendarServiceDep = Annotated[CalendarService, Depends(get_calendar_service)]


def get_agenda(session: SessionDep, tz: PlannerTimezoneDep) -> Agenda:
    return Agenda(
        SqlAlchemyCalendarEventRepository(session),
        SqlAlchemyTaskRepository(session),
        SqlAlchemyHabitRepository(session),
        tz,
    )


AgendaDep = Annotated[Agenda, Depends(get_agenda)]


def get_calendar_event_repository(session: SessionDep) -> CalendarEventRepository:
    return SqlAlchemyCalendarEventRepository(session)


CalendarEventRepositoryDep = Annotated[
    CalendarEventRepository, Depends(get_calendar_event_repository)
]


def get_google_gateway(settings: SettingsDep) -> GoogleCalendarGateway:
    return google_gateway(settings)


GoogleGatewayDep = Annotated[GoogleCalendarGateway, Depends(get_google_gateway)]


def get_google_state_signer(jwt_service: JwtServiceDep) -> OAuthStateSigner:
    return JwtOAuthStateSigner(jwt_service, GOOGLE_STATE_PURPOSE)


GoogleStateSignerDep = Annotated[OAuthStateSigner, Depends(get_google_state_signer)]


def get_google_link_repository(session: SessionDep) -> GoogleCalendarLinkRepository:
    return SqlAlchemyGoogleCalendarLinkRepository(session)


GoogleLinkRepositoryDep = Annotated[
    GoogleCalendarLinkRepository, Depends(get_google_link_repository)
]


def get_task_repository(session: SessionDep) -> TaskRepository:
    return SqlAlchemyTaskRepository(session)


TaskRepositoryDep = Annotated[TaskRepository, Depends(get_task_repository)]


def get_habit_repository(session: SessionDep) -> HabitRepository:
    return SqlAlchemyHabitRepository(session)


HabitRepositoryDep = Annotated[HabitRepository, Depends(get_habit_repository)]


def get_google_sync_runner(
    settings: SettingsDep, sessionmaker: SessionmakerDep, gateway: GoogleGatewayDep
) -> RunGoogleSync:
    # Own sessions, not the request's: the sync commits progress as it goes.
    return build_google_sync_runner(settings, sessionmaker, gateway)


GoogleSyncRunnerDep = Annotated[RunGoogleSync, Depends(get_google_sync_runner)]


def get_google_sync_trigger(
    background_tasks: BackgroundTasks,
    links: GoogleLinkRepositoryDep,
    settings: SettingsDep,
    sessionmaker: SessionmakerDep,
    gateway: GoogleGatewayDep,
) -> GoogleSyncTrigger:
    return GoogleSyncTrigger(
        background_tasks,
        links,
        lambda: build_google_sync_runner(settings, sessionmaker, gateway),
        enabled=settings.google_sync_enabled,
    )


GoogleSyncTriggerDep = Annotated[GoogleSyncTrigger, Depends(get_google_sync_trigger)]
