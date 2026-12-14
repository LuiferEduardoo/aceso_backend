from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

from aceso.identity.domain.api_keys import API_KEY_NAME_MAX_LENGTH, ApiKey, Scope

# Password policy shared by registration, password change and password reset.
Password = Annotated[str, Field(min_length=8, max_length=128)]


class UserCreate(BaseModel):
    email: EmailStr
    password: Password


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: Password


class PasswordForgot(BaseModel):
    email: EmailStr


class PasswordReset(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: Password


class Message(BaseModel):
    detail: str


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    created_at: datetime


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


ApiKeyName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=API_KEY_NAME_MAX_LENGTH),
]

_SCOPES_DESCRIPTION = (
    "Permissions as `<module>:<access>`. GET/HEAD requests need `read`; every other "
    "method needs `write`. `write` does not imply `read`: grant both for full access. "
    "Duplicates are ignored."
)


class ApiKeyCreate(BaseModel):
    name: ApiKeyName
    scopes: list[Scope] = Field(min_length=1, description=_SCOPES_DESCRIPTION)
    expires_at: AwareDatetime | None = Field(
        default=None, description="Optional expiry; must be in the future."
    )


class ApiKeyUpdate(BaseModel):
    name: ApiKeyName | None = None
    scopes: list[Scope] | None = Field(
        default=None, min_length=1, description="Replaces the key's scopes. " + _SCOPES_DESCRIPTION
    )


class ApiKeyRead(BaseModel):
    id: int
    name: str
    prefix: str
    scopes: list[Scope]
    expires_at: datetime | None
    created_at: datetime
    last_used_at: datetime | None

    @classmethod
    def from_entity(cls, api_key: ApiKey) -> Self:
        assert api_key.id is not None and api_key.created_at is not None
        return cls(
            id=api_key.id,
            name=api_key.name,
            prefix=api_key.prefix,
            scopes=sorted(api_key.scopes),
            expires_at=api_key.expires_at,
            created_at=api_key.created_at,
            last_used_at=api_key.last_used_at,
        )


class ApiKeyCreatedRead(ApiKeyRead):
    key: str = Field(
        description="Plaintext key, send it as the `X-API-Key` header. It is shown only once."
    )
