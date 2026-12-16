from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GeneratedOpaqueToken:
    """A freshly generated opaque token: the plaintext is handed out once, only the hash is stored.

    Used for password reset links and refresh tokens.
    """

    plaintext: str
    token_hash: str
