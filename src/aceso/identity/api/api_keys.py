from typing import Annotated

from fastapi import APIRouter, Path, status

from aceso.identity.api.deps import ApiKeyRepositoryDep, ApiKeySecretsDep, SessionUserIdDep
from aceso.identity.api.schemas import (
    ApiKeyCreate,
    ApiKeyCreatedRead,
    ApiKeyRead,
    ApiKeyUpdate,
)
from aceso.identity.application.api_keys import (
    CreateApiKey,
    DeleteApiKey,
    ListApiKeys,
    UpdateApiKey,
)

router = APIRouter(prefix="/auth/api-keys", tags=["auth"])

ApiKeyId = Annotated[int, Path(ge=1)]

_SESSION_ONLY = "Requires a user session (bearer token); API keys get 403."


@router.post("", status_code=status.HTTP_201_CREATED, description=_SESSION_ONLY)
async def create_api_key(
    payload: ApiKeyCreate,
    user_id: SessionUserIdDep,
    keys: ApiKeyRepositoryDep,
    secrets: ApiKeySecretsDep,
) -> ApiKeyCreatedRead:
    created = await CreateApiKey(keys, secrets).execute(
        user_id, payload.name, payload.scopes, payload.expires_at
    )
    read = ApiKeyRead.from_entity(created.api_key)
    return ApiKeyCreatedRead(**read.model_dump(), key=created.plaintext)


@router.get("", description=_SESSION_ONLY + " Newest first; plaintext keys are never listed.")
async def list_api_keys(user_id: SessionUserIdDep, keys: ApiKeyRepositoryDep) -> list[ApiKeyRead]:
    return [ApiKeyRead.from_entity(key) for key in await ListApiKeys(keys).execute(user_id)]


@router.patch("/{api_key_id}", description=_SESSION_ONLY + " Rename or reassign scopes.")
async def update_api_key(
    api_key_id: ApiKeyId,
    payload: ApiKeyUpdate,
    user_id: SessionUserIdDep,
    keys: ApiKeyRepositoryDep,
) -> ApiKeyRead:
    api_key = await UpdateApiKey(keys).execute(
        user_id, api_key_id, name=payload.name, scopes=payload.scopes
    )
    return ApiKeyRead.from_entity(api_key)


@router.delete(
    "/{api_key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    description=_SESSION_ONLY + " Revokes the key immediately.",
)
async def delete_api_key(
    api_key_id: ApiKeyId, user_id: SessionUserIdDep, keys: ApiKeyRepositoryDep
) -> None:
    await DeleteApiKey(keys).execute(user_id, api_key_id)
