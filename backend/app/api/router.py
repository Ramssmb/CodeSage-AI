from fastapi import APIRouter

from app.api.routes.analysis import router as analysis_router
from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.health import router as health_router
from app.api.routes.processing import router as processing_router
from app.api.routes.reports import router as reports_router
from app.api.routes.repositories import router as repositories_router
from app.api.routes.reviews import router as reviews_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(dashboard_router)
api_router.include_router(analysis_router)
api_router.include_router(chat_router)
api_router.include_router(health_router)
api_router.include_router(repositories_router)
api_router.include_router(processing_router)
api_router.include_router(reviews_router)
api_router.include_router(reports_router)
