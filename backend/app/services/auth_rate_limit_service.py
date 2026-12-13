import hashlib
import hmac
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.auth import AuthRateLimit


def _key_hash(settings: Settings, scope: str, value: str) -> str:
    message = f"{scope}:{value}".encode()
    secret = settings.secret_key.get_secret_value().encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def check_auth_rate_limit(
    session: Session,
    settings: Settings,
    *,
    scope: str,
    ip_address: str,
    email: str,
    ip_limit: int,
    email_limit: int,
    window_seconds: int,
) -> None:
    now = datetime.now(UTC)
    window_start = now - timedelta(seconds=window_seconds)
    session.execute(
        delete(AuthRateLimit).where(AuthRateLimit.window_started_at < now - timedelta(days=1))
    )
    counters = (
        (_key_hash(settings, f"{scope}:ip", ip_address), ip_limit),
        (_key_hash(settings, f"{scope}:email", email.casefold().strip()), email_limit),
    )
    dialect = session.get_bind().dialect.name
    insert = {"sqlite": sqlite_insert, "postgresql": postgres_insert}.get(dialect)
    if insert is None:
        raise RuntimeError(f"Authentication rate limiting is unsupported for {dialect}.")

    over_limit = False
    table = AuthRateLimit.__table__
    for key_hash, limit in counters:
        reset_window = table.c.window_started_at <= window_start
        statement = insert(table).values(
            key_hash=key_hash,
            attempts=1,
            window_started_at=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[table.c.key_hash],
            set_={
                "attempts": case((reset_window, 1), else_=table.c.attempts + 1),
                "window_started_at": case((reset_window, now), else_=table.c.window_started_at),
            },
        ).returning(table.c.attempts)
        over_limit = (session.scalar(statement) or 0) > limit or over_limit
    session.commit()
    if over_limit:
        raise AppException(
            429,
            "auth_rate_limited",
            "Too many authentication attempts. Try again later.",
            headers={"Retry-After": str(window_seconds)},
        )
