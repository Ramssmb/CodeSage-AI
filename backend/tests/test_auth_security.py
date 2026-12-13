from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from sqlalchemy import select

from app.models.auth import AuthRateLimit


def _register(client, email: str) -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    )
    assert response.status_code == 201
    return response.json()


def test_invalid_expired_and_revoked_tokens_are_rejected(application, client) -> None:
    account = _register(client, "token-security@example.com")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    assert client.get("/api/auth/me", headers=headers).status_code == 200

    expired = jwt.encode(
        {
            "sub": account["user"]["id"],
            "iss": application.state.settings.app_name,
            "iat": datetime.now(UTC) - timedelta(hours=2),
            "exp": datetime.now(UTC) - timedelta(hours=1),
            "jti": str(uuid4()),
        },
        application.state.settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code
        == 401
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401
    )

    logout = client.post("/api/auth/logout", headers=headers)
    assert logout.status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_login_rate_limit_is_generic_and_applies_to_email_bucket(application, client) -> None:
    application.state.settings.auth_login_email_attempts = 2
    for _ in range(2):
        response = client.post(
            "/api/auth/login",
            json={"email": "unknown-account@example.com", "password": "incorrect-password"},
        )
        assert response.status_code == 401

    limited = client.post(
        "/api/auth/login",
        json={"email": "unknown-account@example.com", "password": "incorrect-password"},
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["message"] == (
        "Too many authentication attempts. Try again later."
    )
    assert limited.headers["retry-after"] == str(
        application.state.settings.auth_login_rate_window_seconds
    )
    with application.state.session_factory() as session:
        keys = list(session.scalars(select(AuthRateLimit.key_hash)))
    assert keys and all("unknown-account@example.com" not in key for key in keys)


def test_registration_rate_limit_applies_to_email_bucket(application, client) -> None:
    application.state.settings.auth_registration_email_attempts = 2
    registration = {
        "email": "registration-throttle@example.com",
        "password": "a-secure-test-password",
    }
    assert client.post("/api/auth/register", json=registration).status_code == 201
    assert client.post("/api/auth/register", json=registration).status_code == 409
    limited = client.post("/api/auth/register", json=registration)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "auth_rate_limited"
