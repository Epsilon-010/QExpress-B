"""Composition root: builds the FastAPI app and registers the routers."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.shared.infrastructure.config import Settings, get_settings
from app.shared.infrastructure.http import health
from app.shared.infrastructure.http.problems import PROBLEM_RESPONSES, install_problem_handlers

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="QExpress API", version="0.1.0")
    install_problem_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    api = APIRouter(prefix=API_PREFIX, responses=PROBLEM_RESPONSES)
    api.include_router(health.router)
    app.include_router(api)
    return app


def app() -> FastAPI:
    """Factory for `uvicorn app.main:app --factory`."""
    return create_app()
