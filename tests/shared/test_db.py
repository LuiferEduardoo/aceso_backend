import pytest
from pydantic import ValidationError

from aceso.shared.config import Settings
from aceso.shared.infrastructure.db import search_path_connect_args


def test_public_schema_keeps_default_search_path() -> None:
    assert search_path_connect_args("public") == {"server_settings": {"search_path": "public"}}


def test_custom_schema_comes_first_and_is_quoted() -> None:
    args = search_path_connect_args("aceso_db")
    assert args == {"server_settings": {"search_path": '"aceso_db", public'}}


@pytest.mark.parametrize("name", ['bad"name', "has space", "1starts_with_digit", ""])
def test_invalid_schema_names_are_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        Settings(jwt_secret="x", database_schema=name)  # type: ignore[call-arg]
