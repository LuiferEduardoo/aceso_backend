from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str


class EmailSender(Protocol):
    """Port for outgoing transactional email (Brevo in production, a logger in development)."""

    async def send(self, message: EmailMessage) -> None: ...
