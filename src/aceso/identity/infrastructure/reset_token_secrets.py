import hashlib
import secrets

from aceso.identity.domain.password_reset import GeneratedResetToken


class Sha256ResetTokenSecrets:
    """Reset tokens are 256-bit random strings, so a fast SHA-256 digest is enough to store.

    Lookup is by digest (unique index), so the plaintext never touches the database.
    """

    def generate(self) -> GeneratedResetToken:
        plaintext = secrets.token_urlsafe(32)
        return GeneratedResetToken(plaintext=plaintext, token_hash=self.digest(plaintext))

    def digest(self, plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()
