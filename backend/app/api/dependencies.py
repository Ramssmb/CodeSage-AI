from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.users import User
from app.services.auth_service import get_authenticated_user
from app.services.github_service import GitHubClient

bearer_scheme = HTTPBearer(auto_error=False)


async def get_github_client(request: Request) -> AsyncIterator[GitHubClient]:
    client: GitHubClient = request.app.state.github_client_factory()
    try:
        yield client
    finally:
        await client.aclose()


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[Session, Depends(get_db)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppException(401, "authentication_required", "Valid authentication is required.")
    settings: Settings = request.app.state.settings
    return get_authenticated_user(credentials.credentials, session, settings)
