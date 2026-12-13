import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.database.session import get_db
from app.schemas.health import HealthResponse, LivenessResponse, ReadinessResponse
from app.services.llm_service import check_llm_availability

logger = logging.getLogger(__name__)

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse, summary="Check API and database health")
def health_check(session: Annotated[Session, Depends(get_db)]) -> HealthResponse:
    _check_database(session)
    return HealthResponse(status="ok", database="connected")


@router.get("/health/live", response_model=LivenessResponse, summary="Check API process liveness")
def liveness_check() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get(
    "/ready", response_model=ReadinessResponse, summary="Check database and provider readiness"
)
async def readiness_check(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
) -> ReadinessResponse:
    _check_database(session)
    provider_status = await check_llm_availability(request.app.state.settings)
    return ReadinessResponse(
        status="ready",
        database="connected",
        llm_provider=provider_status,
    )


def _check_database(session: Session) -> None:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("Database health check failed", extra={"error_type": type(exc).__name__})
        raise AppException(
            status_code=503,
            code="database_unavailable",
            message="The database is temporarily unavailable.",
        ) from exc
