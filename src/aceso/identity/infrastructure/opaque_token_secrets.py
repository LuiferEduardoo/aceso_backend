import hashlib
import secrets

from aceso.identity.domain.opaque_tokens import GeneratedOpaqueToken


class Sha256OpaqueTokenSecrets:
    """Opaque tokens (reset links, refresh tokens) are 256-bit random strings.

    That entropy makes a fast SHA-256 digest enough to store them. Lookup is by digest
    (unique index), so the plaintext never touches the database.
    """

    def generate(self) -> GeneratedOpaqueToken:
        plaintext = secrets.token_urlsafe(32)
        return GeneratedOpaqueToken(plaintext=plaintext, token_hash=self.digest(plaintext))

    def digest(self, plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()
