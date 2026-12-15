import pytest
from httpx import ASGITransport, AsyncClient

from aceso.main import create_app
from aceso.shared.config import get_settings, parse_cors_origins


async def test_health_check() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_parse_cors_origins() -> None:
    assert parse_cors_origins(" https://a.com/ , https://b.com,, ") == [
        "https://a.com",
        "https://b.com",
    ]
    assert parse_cors_origins("https://a.com,*") == ["*"]


async def _preflight(origin: str) -> dict[str, str]:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.options(
            "/auth/me",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "authorization,x-api-key,content-type",
            },
        )
    return dict(response.headers) | {"status": str(response.status_code)}


@pytest.fixture
def cors_origins(monkeypatch: pytest.MonkeyPatch):
    def set_origins(value: str) -> None:
        monkeypatch.setattr(get_settings(), "cors_origins", value)

    return set_origins


async def test_cors_allows_configured_origin(cors_origins) -> None:
    cors_origins("https://app.example.com")
    headers = await _preflight("https://app.example.com")
    assert headers["status"] == "200"
    assert headers["access-control-allow-origin"] == "https://app.example.com"
    assert "PATCH" in headers["access-control-allow-methods"]
    assert "x-api-key" in headers["access-control-allow-headers"].lower()


async def test_cors_rejects_unknown_origin(cors_origins) -> None:
    cors_origins("https://app.example.com")
    headers = await _preflight("https://evil.example.com")
    assert headers["status"] == "400"
    assert "access-control-allow-origin" not in headers


async def test_cors_wildcard_echoes_any_origin(cors_origins) -> None:
    cors_origins("*")
    headers = await _preflight("https://anything.example.com")
    assert headers["access-control-allow-origin"] == "https://anything.example.com"
    assert headers["access-control-allow-credentials"] == "true"
