import hashlib
import hmac
import secrets
import string

from aceso.identity.domain.api_keys import GeneratedApiKey

KEY_NAMESPACE = "aceso"
PREFIX_LENGTH = 8
_PREFIX_ALPHABET = string.ascii_letters + string.digits


class Sha256ApiKeySecrets:
    """Keys look like `aceso_<prefix>_<secret>`.

    The prefix (alphanumeric, so it never contains the `_` separator) is stored in clear
    for lookup. Keys are high-entropy random strings, so a fast SHA-256 digest is enough;
    a slow password hash would only add per-request latency.
    """

    def generate(self) -> GeneratedApiKey:
        prefix = "".join(secrets.choice(_PREFIX_ALPHABET) for _ in range(PREFIX_LENGTH))
        plaintext = f"{KEY_NAMESPACE}_{prefix}_{secrets.token_urlsafe(32)}"
        return GeneratedApiKey(plaintext=plaintext, prefix=prefix, key_hash=self._digest(plaintext))

    def prefix_of(self, plaintext: str) -> str | None:
        parts = plaintext.split("_", 2)
        if len(parts) != 3:
            return None
        namespace, prefix, secret = parts
        valid_prefix = len(prefix) == PREFIX_LENGTH and all(
            char in _PREFIX_ALPHABET for char in prefix
        )
        if namespace != KEY_NAMESPACE or not valid_prefix or not secret:
            return None
        return prefix

    def matches(self, plaintext: str, key_hash: str) -> bool:
        return hmac.compare_digest(self._digest(plaintext), key_hash)

    @staticmethod
    def _digest(plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()
