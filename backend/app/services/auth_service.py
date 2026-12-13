from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.auth import RevokedToken
from app.models.users import User

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    if stored_hash is None:
        return False
    try:
        return password_hash.verify(password, stored_hash)
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.auth_access_token_expire_minutes)
    token_id = uuid4()
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": settings.app_name,
            "iat": now,
            "exp": expires_at,
            "jti": str(token_id),
        },
        settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )


def get_authenticated_user(token: str, session: Session, settings: Settings) -> User:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.app_name,
            options={"require": ["exp", "iat", "iss", "sub", "jti"]},
        )
        user_id = UUID(payload["sub"])
        token_id = UUID(payload["jti"])
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise AppException(
            401, "authentication_required", "Valid authentication is required."
        ) from None

    revoked = session.get(RevokedToken, str(token_id))
    user = session.get(User, user_id)
    if revoked is not None:
        raise AppException(401, "authentication_required", "Valid authentication is required.")
    if user is None or not user.is_active:
        raise AppException(401, "authentication_required", "Valid authentication is required.")
    return user


def revoke_access_token(token: str, session: Session, settings: Settings) -> None:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.app_name,
            options={"require": ["exp", "iat", "iss", "sub", "jti"]},
        )
        token_id = str(UUID(payload["jti"]))
        expires_at = datetime.fromtimestamp(payload["exp"], UTC)
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise AppException(
            401, "authentication_required", "Valid authentication is required."
        ) from None

    now = datetime.now(UTC)
    session.execute(delete(RevokedToken).where(RevokedToken.expires_at <= now))
    session.merge(RevokedToken(jti=token_id, expires_at=expires_at))
    session.commit()


def register_user(
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str | None,
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password),
        display_name=display_name,
    )
    session.add(user)
    try:
        session.commit()
        session.refresh(user)
    except IntegrityError:
        session.rollback()
        raise AppException(
            409, "email_already_registered", "This email is already registered."
        ) from None
    return user


def authenticate_user(session: Session, *, email: str, password: str) -> User:
    user = session.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        raise AppException(401, "invalid_credentials", "Email or password is incorrect.")
    return user
