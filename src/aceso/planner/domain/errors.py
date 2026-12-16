from aceso.shared.domain.errors import IntegrationError, InvalidOperationError, NotFoundError


class SyncTokenExpiredError(IntegrationError):
    """Google answered 410 Gone: the incremental sync token is no longer valid."""


class RemoteEventMissingError(IntegrationError):
    """The Google event we tried to change no longer exists (404/410)."""


class GoogleScopeNotGrantedError(InvalidOperationError):
    """The user finished the Google consent screen without granting Calendar access."""


class GoogleNotConnectedError(NotFoundError):
    """The user has no stored Google credentials (never connected or disconnected)."""


class GoogleReauthorizationRequiredError(InvalidOperationError):
    """Google rejected our credentials (revoked/expired consent): the user must connect again."""


class GoogleRateLimitedError(IntegrationError):
    """Google throttled us (429 or a 403 rate/quota reason): back off, do not retry now."""
