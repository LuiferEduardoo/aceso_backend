"""Email adapters: Brevo transactional API and a logging fallback for development."""

import logging

import httpx

from aceso.shared.domain.email import EmailMessage
from aceso.shared.domain.errors import IntegrationError

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"
REQUEST_TIMEOUT_SECONDS = 10.0

logger = logging.getLogger(__name__)


class BrevoEmailSender:
    """Sends through Brevo's transactional email API (`POST /v3/smtp/email`)."""

    def __init__(
        self,
        api_key: str,
        from_address: str,
        from_name: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._from_address = from_address
        self._from_name = from_name
        self._transport = transport

    async def send(self, message: EmailMessage) -> None:
        if not self._from_address:
            raise IntegrationError("Email sender address is not configured")
        payload = {
            "sender": {"name": self._from_name, "email": self._from_address},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "htmlContent": message.html,
            "textContent": message.text,
        }
        headers = {"api-key": self._api_key, "accept": "application/json"}
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=REQUEST_TIMEOUT_SECONDS
            ) as client:
                response = await client.post(BREVO_SEND_URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise IntegrationError("Could not reach the email provider") from exc
        if not response.is_success:
            raise IntegrationError(f"Email provider rejected the message ({response.status_code})")


class LoggingEmailSender:
    """Logs emails instead of sending them. Used when no email provider is configured."""

    async def send(self, message: EmailMessage) -> None:
        logger.warning(
            "Email delivery is not configured; logging the email instead.\n"
            "To: %s\nSubject: %s\n\n%s",
            message.to,
            message.subject,
            message.text,
        )
