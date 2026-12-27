"""Turn untrusted photo input into verified image bytes, whatever its declared type."""

import base64
import binascii

from aceso.shared.domain.errors import InvalidOperationError

PHOTO_TOO_LARGE = "Photo is too large"


def base64_length(size: int) -> int:
    """Characters needed to encode `size` bytes, padding included."""
    return 4 * ((size + 2) // 3)


def detect_photo_type(content: bytes) -> str:
    """Media type according to the magic bytes."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    raise InvalidOperationError("Photo must be a JPEG, PNG or WEBP image")


def decode_base64_photo(value: str, max_bytes: int) -> bytes:
    """Strictly decode base64, optionally prefixed as a data: URL."""
    payload = value.strip()
    if payload[:5].lower() == "data:":
        header, _, payload = payload.partition(",")
        if not header.lower().endswith(";base64"):
            raise InvalidOperationError("Photo is not valid base64")
    if len(payload) > base64_length(max_bytes):
        raise InvalidOperationError(PHOTO_TOO_LARGE)
    try:
        content = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidOperationError("Photo is not valid base64") from exc
    if len(content) > max_bytes:
        raise InvalidOperationError(PHOTO_TOO_LARGE)
    return content
