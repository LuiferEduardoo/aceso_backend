import json
import logging

import httpx
import pytest

from aceso.shared.domain.email import EmailMessage
from aceso.shared.domain.errors import IntegrationError
from aceso.shared.infrastructure.email import BrevoEmailSender, LoggingEmailSender

MESSAGE = EmailMessage(
    to="runner@example.com", subject="Hello", text="Plain body", html="<p>HTML body</p>"
)


def sender(
    transport: httpx.MockTransport, from_address: str = "noreply@aceso.test"
) -> BrevoEmailSender:
    return BrevoEmailSender("brevo-key", from_address, "Aceso", transport=transport)


async def test_brevo_sends_transactional_email() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(201, json={"messageId": "<id@smtp-relay.brevo.com>"})

    await sender(httpx.MockTransport(handler)).send(MESSAGE)

    [request] = requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.brevo.com/v3/smtp/email"
    assert request.headers["api-key"] == "brevo-key"
    assert request.headers["accept"] == "application/json"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {
        "sender": {"name": "Aceso", "email": "noreply@aceso.test"},
        "to": [{"email": "runner@example.com"}],
        "subject": "Hello",
        "htmlContent": "<p>HTML body</p>",
        "textContent": "Plain body",
    }


@pytest.mark.parametrize("status_code", [400, 401, 500])
async def test_brevo_error_response_raises_integration_error(status_code: int) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(status_code, json={"code": "invalid_parameter", "message": "x"})
    )
    with pytest.raises(IntegrationError):
        await sender(transport).send(MESSAGE)


async def test_brevo_network_error_raises_integration_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(IntegrationError):
        await sender(httpx.MockTransport(handler)).send(MESSAGE)


async def test_brevo_requires_sender_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call Brevo")

    with pytest.raises(IntegrationError):
        await sender(httpx.MockTransport(handler), from_address="").send(MESSAGE)


async def test_logging_sender_logs_the_email(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        await LoggingEmailSender().send(MESSAGE)
    assert "runner@example.com" in caplog.text
    assert "Plain body" in caplog.text
