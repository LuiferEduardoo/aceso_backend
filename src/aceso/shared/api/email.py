import logging

from fastapi import BackgroundTasks

from aceso.shared.domain.email import EmailMessage, EmailSender

logger = logging.getLogger(__name__)


class BackgroundEmailSender:
    """Defers sending until after the response, so delivery time and failures never reach
    the caller. Failures are logged."""

    def __init__(self, background_tasks: BackgroundTasks, sender: EmailSender) -> None:
        self._background_tasks = background_tasks
        self._sender = sender

    async def send(self, message: EmailMessage) -> None:
        self._background_tasks.add_task(self._deliver, message)

    async def _deliver(self, message: EmailMessage) -> None:
        try:
            await self._sender.send(message)
        except Exception:
            logger.exception("Failed to send email %r", message.subject)
