from datetime import datetime

from aceso.identity.domain.opaque_tokens import GeneratedOpaqueToken
from aceso.identity.domain.refresh_tokens import RefreshToken


class FakeRefreshTokens:
    def __init__(self) -> None:
        self.tokens: dict[int, RefreshToken] = {}

    async def add(self, token: RefreshToken) -> RefreshToken:
        token.id = len(self.tokens) + 1
        self.tokens[token.id] = token
        return token

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        return next((t for t in self.tokens.values() if t.token_hash == token_hash), None)

    async def mark_rotated(self, token_id: int, rotated_at: datetime) -> bool:
        token = self.tokens[token_id]
        if token.rotated_at is not None or token.revoked_at is not None:
            return False
        token.rotated_at = rotated_at
        return True

    async def revoke_family(self, family_id: str, revoked_at: datetime) -> None:
        for token in self.tokens.values():
            if token.family_id == family_id and token.revoked_at is None:
                token.revoked_at = revoked_at

    async def revoke_all_for_user(self, user_id: int, revoked_at: datetime) -> None:
        for token in self.tokens.values():
            if token.user_id == user_id and token.revoked_at is None:
                token.revoked_at = revoked_at

    def live(self) -> list[RefreshToken]:
        return [t for t in self.tokens.values() if t.revoked_at is None and t.rotated_at is None]


class FakeOpaqueSecrets:
    def __init__(self, label: str = "token") -> None:
        self._label = label
        self._count = 0

    def generate(self) -> GeneratedOpaqueToken:
        self._count += 1
        plaintext = f"{self._label}-{self._count}"
        return GeneratedOpaqueToken(plaintext=plaintext, token_hash=self.digest(plaintext))

    def digest(self, plaintext: str) -> str:
        return f"digest:{plaintext}"
