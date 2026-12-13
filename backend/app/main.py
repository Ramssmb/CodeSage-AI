from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.request_logging import RequestLoggingMiddleware
from app.core.security import (
    AllowedHostMiddleware,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from app.database.session import create_database_engine, create_session_factory
from app.scanners.pipeline import ScannerPipeline
from app.services.embedding_service import FastEmbedProvider
from app.services.github_service import create_github_client
from app.services.llm_service import create_llm_provider
from app.services.vector_store import FaissVectorStore


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)
    engine = create_database_engine(
        app_settings.database_url,
        echo=app_settings.sql_echo,
    )
    embedding_provider = FastEmbedProvider(app_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    application = FastAPI(
        title=app_settings.app_name,
        version="0.1.0",
        debug=app_settings.debug,
        lifespan=lifespan,
    )
    application.state.settings = app_settings
    application.state.engine = engine
    application.state.session_factory = create_session_factory(engine)
    application.state.github_client_factory = lambda: create_github_client(app_settings)
    application.state.embedding_provider_factory = lambda: embedding_provider
    application.state.llm_provider_factory = lambda: create_llm_provider(app_settings)
    application.state.scanner_pipeline_factory = lambda: ScannerPipeline(app_settings)
    application.state.vector_store_factory = lambda: FaissVectorStore(
        app_settings.vector_store_path
    )

    application.add_middleware(AllowedHostMiddleware, allowed_hosts=app_settings.allowed_hosts)
    application.add_middleware(
        RequestSizeLimitMiddleware,
        max_body_bytes=app_settings.request_max_bytes,
    )
    application.add_middleware(
        SecurityHeadersMiddleware,
        production=app_settings.app_env == "production",
    )
    application.add_middleware(RequestLoggingMiddleware)
    application.include_router(api_router, prefix=app_settings.api_prefix)
    register_exception_handlers(application)
    return application


app = create_app()
