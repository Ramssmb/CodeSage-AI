from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.dependencies import bearer_scheme, get_current_user
from app.core.config import Settings
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.users import User
from app.schemas.auth import AuthTokenRead, LoginRequest, UserCreate, UserRead
from app.services.auth_rate_limit_service import check_auth_rate_limit
from app.services.auth_service import (
    authenticate_user,
    create_access_token,
    register_user,
    revoke_access_token,
)

router = APIRouter(prefix="/auth", tags=["authentication"])


def _token_response(user: User, settings: Settings) -> AuthTokenRead:
    return AuthTokenRead(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.auth_access_token_expire_minutes * 60,
        user=UserRead.model_validate(user, from_attributes=True),
    )


@router.post("/register", response_model=AuthTokenRead, status_code=201)
def register(
    payload: UserCreate,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
) -> AuthTokenRead:
    settings = request.app.state.settings
    check_auth_rate_limit(
        session,
        settings,
        scope="register",
        ip_address=request.client.host if request.client else "unknown",
        email=str(payload.email),
        ip_limit=settings.auth_registration_ip_attempts,
        email_limit=settings.auth_registration_email_attempts,
        window_seconds=settings.auth_registration_rate_window_seconds,
    )
    user = register_user(
        session,
        email=str(payload.email),
        password=payload.password,
        display_name=payload.display_name,
    )
    return _token_response(user, request.app.state.settings)


@router.post("/login", response_model=AuthTokenRead)
def login(
    payload: LoginRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
) -> AuthTokenRead:
    settings = request.app.state.settings
    check_auth_rate_limit(
        session,
        settings,
        scope="login",
        ip_address=request.client.host if request.client else "unknown",
        email=str(payload.email),
        ip_limit=settings.auth_login_ip_attempts,
        email_limit=settings.auth_login_email_attempts,
        window_seconds=settings.auth_login_rate_window_seconds,
    )
    user = authenticate_user(
        session,
        email=str(payload.email),
        password=payload.password,
    )
    return _token_response(user, settings)


@router.post("/logout", status_code=204, summary="Revoke the current access token")
def logout(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(get_current_user)],
) -> Response:
    if credentials is None:
        raise AppException(401, "authentication_required", "Valid authentication is required.")
    revoke_access_token(credentials.credentials, session, request.app.state.settings)
    return Response(status_code=204)


@router.get("/me", response_model=UserRead)
def read_current_user(
    user: Annotated[User, Depends(get_current_user)],
) -> UserRead:
    if not user.is_active:
        raise AppException(401, "authentication_required", "Valid authentication is required.")
    return UserRead.model_validate(user, from_attributes=True)
