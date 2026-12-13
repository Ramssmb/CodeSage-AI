from fastapi import Body, Request
from sqlalchemy.exc import SQLAlchemyError

from app.database.session import get_db


def test_health_checks_database_and_security_headers(client) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-request-id"]


def test_liveness_and_readiness_distinguish_optional_provider(client) -> None:
    live = client.get("/api/health/live")
    ready = client.get("/api/ready")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "database": "connected",
        "llm_provider": "not_configured",
    }


def test_unknown_route_uses_standard_error_envelope(client) -> None:
    response = client.get("/api/not-a-route")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "http_error"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


def test_host_header_is_restricted(client) -> None:
    response = client.get("/api/health", headers={"host": "attacker.example"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_host"


def test_validation_error_does_not_echo_user_input(application, client) -> None:
    def endpoint(value: int) -> dict[str, int]:
        return {"value": value}

    application.add_api_route("/_test/validation", endpoint, methods=["GET"])
    response = client.get("/_test/validation", params={"value": "not-an-integer"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"
    assert "not-an-integer" not in response.text


def test_unexpected_error_is_sanitized(application, client) -> None:
    def endpoint(_request: Request):
        raise RuntimeError("sensitive database credential")

    application.add_api_route("/_test/unexpected", endpoint, methods=["GET"])
    response = client.get("/_test/unexpected")

    assert response.status_code == 500
    assert "sensitive database credential" not in response.text
    assert response.json()["error"]["code"] == "internal_server_error"


def test_request_body_size_is_limited(application, client) -> None:
    def endpoint(payload: str = Body(...)) -> dict[str, int]:
        return {"length": len(payload)}

    application.add_api_route("/_test/body", endpoint, methods=["POST"])
    response = client.post("/_test/body", content=b"x" * 1_025)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


def test_health_reports_database_unavailable(application, client) -> None:
    class UnavailableSession:
        def execute(self, _statement):
            raise SQLAlchemyError("connection details must not be returned")

    def unavailable_database():
        yield UnavailableSession()

    application.dependency_overrides[get_db] = unavailable_database
    response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "connection details" not in response.text
