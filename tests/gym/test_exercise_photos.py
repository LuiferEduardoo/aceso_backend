import base64

import pytest

from aceso.gym.application.exercise_photos import decode_base64_photo, detect_photo_type
from aceso.shared.domain.errors import InvalidOperationError


@pytest.mark.parametrize(
    ("content", "media_type"),
    [
        (b"\xff\xd8\xff\xe0rest", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\nrest", "image/png"),
        (b"RIFF\x01\x02\x03\x04WEBPrest", "image/webp"),
    ],
)
def test_detects_type_from_magic_bytes(content: bytes, media_type: str) -> None:
    assert detect_photo_type(content) == media_type


@pytest.mark.parametrize("content", [b"", b"GIF89a", b"<svg/>", b"RIFF\x01\x02\x03\x04WAVE"])
def test_rejects_other_types(content: bytes) -> None:
    with pytest.raises(InvalidOperationError):
        detect_photo_type(content)


@pytest.mark.parametrize("prefix", ["", "data:image/png;base64,", "DATA:;BASE64,"])
def test_decodes_base64_with_optional_data_url(prefix: str) -> None:
    assert decode_base64_photo(prefix + base64.b64encode(b"photo").decode(), 5) == b"photo"


@pytest.mark.parametrize("value", ["a", "ab$=", "cGhv dG8=", "ñandú", "data:image/png,abcd"])
def test_rejects_invalid_base64(value: str) -> None:
    with pytest.raises(InvalidOperationError, match="not valid base64"):
        decode_base64_photo(value, 100)


# 6 bytes encode to the same length as 5; 7 bytes are refused before decoding.
@pytest.mark.parametrize("size", [6, 7])
def test_rejects_oversized_base64(size: int) -> None:
    with pytest.raises(InvalidOperationError, match="too large"):
        decode_base64_photo(base64.b64encode(b"x" * size).decode(), 5)
    with pytest.raises(InvalidOperationError, match="too large"):
        decode_base64_photo("!" * 9, 5)
