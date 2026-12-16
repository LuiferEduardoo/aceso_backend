import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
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

    # Rotating refresh tokens, delivered as an httpOnly cookie (see identity/api/refresh_cookie.py).
    # Sliding idle lifetime, renewed on every rotation.
    refresh_token_expire_days: int = Field(default=30, gt=0)
    # Absolute lifetime of a login (token family), counted from the login itself.
    refresh_session_max_days: int = Field(default=180, gt=0)
    # An already rotated token presented within this window is a benign race, not theft.
    refresh_token_reuse_grace_seconds: int = Field(default=10, ge=0)
    refresh_cookie_name: str = Field(default="aceso_refresh", min_length=1)
    refresh_cookie_secure: bool = True
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_path: str = "/"
    # Empty means a host-only cookie (sent back only to the API host).
    refresh_cookie_domain: str = ""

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

    # Automatic Google Calendar sync: a periodic background job plus a sync scheduled after
    # every planner write. The manual POST /planner/google/sync works either way.
    google_sync_enabled: bool = True
    # How often the periodic job runs; also the base of the per-user failure backoff.
    google_sync_interval_minutes: int = Field(default=5, ge=1)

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

    @field_validator("refresh_cookie_samesite", mode="before")
    @classmethod
    def _lowercase_samesite(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _samesite_none_requires_secure(self) -> "Settings":
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError("REFRESH_COOKIE_SAMESITE=none requires REFRESH_COOKIE_SECURE=true")
        return self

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
