from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.database.base import Base
from app.main import create_app


@pytest.fixture
def application(tmp_path) -> Iterator:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        allowed_hosts=["testserver"],
        request_max_bytes=1_024,
        vector_store_path=str(tmp_path / "vectors"),
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    yield app
    Base.metadata.drop_all(app.state.engine)
    app.state.engine.dispose()


@pytest.fixture
def client(application) -> Iterator[TestClient]:
    with TestClient(application, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def authenticated_client(client: TestClient) -> TestClient:
    email = f"phase9-{uuid4()}@example.com"
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    )
    assert response.status_code == 201
    client.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})
    client.authenticated_user_id = UUID(response.json()["user"]["id"])
    return client
