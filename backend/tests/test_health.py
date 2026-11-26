from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.api.v1 import health as health_module
from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    settings = Settings(
        app_name="WiFiFlow Test API",
        app_env="test",
        cors_origins="http://localhost:3000",
    )
    return TestClient(create_app(settings))


def test_liveness_returns_ok() -> None:
    client = _make_client()
    response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "WiFiFlow Test API"
    assert "X-Request-ID" in response.headers


def test_health_returns_200_when_dependencies_ok(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(health_module, "check_database", lambda _settings: "ok")
    monkeypatch.setattr(health_module, "check_redis", lambda _settings: "ok")

    client = _make_client()
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"database": "ok", "redis": "ok"}


def test_health_returns_503_when_database_unavailable(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(health_module, "check_database", lambda _settings: "unavailable")
    monkeypatch.setattr(health_module, "check_redis", lambda _settings: "ok")

    client = _make_client()
    response = client.get("/api/v1/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {"database": "unavailable", "redis": "ok"}


def test_health_returns_503_when_redis_unavailable(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(health_module, "check_database", lambda _settings: "ok")
    monkeypatch.setattr(health_module, "check_redis", lambda _settings: "unavailable")

    client = _make_client()
    response = client.get("/api/v1/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {"database": "ok", "redis": "unavailable"}


def test_request_id_is_propagated() -> None:
    client = _make_client()
    response = client.get("/api/v1/health/live", headers={"X-Request-ID": "req-12345"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-12345"
