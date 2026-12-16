from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, status

from aceso.identity.api.deps import (
    OpaqueTokenSecretsDep,
    PasswordHasherDep,
    RefreshTokenRepositoryDep,
    ResetTokenRepositoryDep,
    SessionUserIdDep,
    UserRepositoryDep,
)
from aceso.identity.api.schemas import Message, PasswordChange, PasswordForgot, PasswordReset
from aceso.identity.application.passwords import (
    ChangePassword,
    RequestPasswordReset,
    ResetPassword,
)
from aceso.shared.api.deps import EmailSenderDep, SettingsDep
from aceso.shared.api.email import BackgroundEmailSender

FORGOT_PASSWORD_MESSAGE = (
    "If an account exists for that email, a password reset link has been sent to it."
)

router = APIRouter(prefix="/auth/password", tags=["auth"])


@router.post("/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: PasswordChange,
    user_id: SessionUserIdDep,
    users: UserRepositoryDep,
    hasher: PasswordHasherDep,
    reset_tokens: ResetTokenRepositoryDep,
    refresh_tokens: RefreshTokenRepositoryDep,
) -> None:
    """Change the password of the logged-in user (requires a session, not an API key).

    Every access token issued before the change is revoked, including the one used for this
    request, and so is every refresh token: the client must log in again with the new
    password. API keys keep working.
    """
    await ChangePassword(users, hasher, reset_tokens, refresh_tokens).execute(
        user_id, payload.current_password, payload.new_password
    )


@router.post("/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    payload: PasswordForgot,
    background_tasks: BackgroundTasks,
    users: UserRepositoryDep,
    reset_tokens: ResetTokenRepositoryDep,
    secrets: OpaqueTokenSecretsDep,
    emails: EmailSenderDep,
    settings: SettingsDep,
) -> Message:
    """Email a single-use password reset link.

    The response is the same whether or not the email belongs to an account. Requesting a
    new link invalidates the previous ones.
    """
    await RequestPasswordReset(
        users,
        reset_tokens,
        secrets,
        BackgroundEmailSender(background_tasks, emails),
        reset_url=f"{settings.frontend_url.rstrip('/')}/reset-password",
        expires_in=timedelta(minutes=settings.password_reset_token_expire_minutes),
    ).execute(payload.email)
    return Message(detail=FORGOT_PASSWORD_MESSAGE)


@router.post("/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    payload: PasswordReset,
    users: UserRepositoryDep,
    hasher: PasswordHasherDep,
    reset_tokens: ResetTokenRepositoryDep,
    secrets: OpaqueTokenSecretsDep,
    refresh_tokens: RefreshTokenRepositoryDep,
) -> None:
    """Set a new password with a token from the reset email.

    Invalid, expired and already used tokens are rejected alike. Existing sessions (access
    and refresh tokens) are revoked.
    """
    await ResetPassword(users, hasher, reset_tokens, secrets, refresh_tokens).execute(
        payload.token, payload.new_password
    )
