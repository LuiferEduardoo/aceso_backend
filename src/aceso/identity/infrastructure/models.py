from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from aceso.identity.domain.api_keys import API_KEY_NAME_MAX_LENGTH, Scope
from aceso.shared.infrastructure.db import Base, IdMixin, TimestampMixin

_KNOWN_SCOPES = ", ".join(f"'{scope.value}'" for scope in Scope)


class UserModel(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)

    __table_args__ = (Index("uq_users_email_lower", func.lower(email), unique=True),)


class ApiKeyModel(IdMixin, TimestampMixin, Base):
    __tablename__ = "api_keys"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    prefix: Mapped[str] = mapped_column(Text, unique=True)
    key_hash: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            f"length(name) BETWEEN 1 AND {API_KEY_NAME_MAX_LENGTH}", name="name_length"
        ),
        CheckConstraint("cardinality(scopes) >= 1", name="scopes_not_empty"),
        CheckConstraint(f"scopes <@ ARRAY[{_KNOWN_SCOPES}]::text[]", name="scopes_known"),
    )
