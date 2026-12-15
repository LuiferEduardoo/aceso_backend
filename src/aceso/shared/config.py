import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://aceso:aceso@localhost:5442/aceso"
    # Schema that holds the app tables. Managed hosts (e.g. Filess.io) may not let the
    # role create tables in "public"; set it to a schema the role owns (created if missing).
    database_schema: str = "public"

    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    fernet_key: str = ""

    storage_backend: Literal["local", "s3"] = "local"
    upload_dir: Path = Path("uploads")
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_bucket: str = ""
    s3_region: str = "auto"
    max_upload_bytes: int = 5 * 1024 * 1024

    strava_client_id: str = ""
    strava_client_secret: str = ""
    strava_redirect_uri: str = "http://localhost:8000/running/strava/callback"

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/planner/google/callback"

    # Web app the browser returns to after OAuth callbacks (no trailing slash needed).
    frontend_url: str = "http://localhost:5173"

    # Browser origins allowed by CORS: comma-separated list, or "*" for any origin.
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    # Transactional email (Brevo). Without an API key, emails are logged instead of sent.
    brevo_api_key: str = ""
    email_from_address: str = ""
    email_from_name: str = "Aceso"

    password_reset_token_expire_minutes: int = 30

    # IANA zone that defines "calendar days" (agenda, ranges, all-day events, "today").
    timezone: str = "America/Bogota"

    @field_validator("database_schema")
    @classmethod
    def _valid_schema_name(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]{0,62}", value):
            raise ValueError(f"Invalid database schema name '{value}'")
        return value

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone '{value}'") from exc
        return value


def parse_cors_origins(value: str) -> list[str]:
    """Split CORS_ORIGINS into origins; ["*"] means any origin."""
    origins = [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]
    return ["*"] if "*" in origins else origins


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
