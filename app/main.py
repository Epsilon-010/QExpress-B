"""Composition root: builds the FastAPI app and registers the routers."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.modules.audit.infrastructure import router as audit
from app.modules.auth.infrastructure import router as auth
from app.modules.customers.infrastructure import router as customers
from app.modules.orders.infrastructure import router as orders
from app.modules.tracking.infrastructure import router as tracking
from app.modules.users.infrastructure import router as users
from app.modules.vehicles.infrastructure import router as vehicles
from app.modules.workers.infrastructure import router as workers
from app.shared.infrastructure.config import Settings, get_settings
from app.shared.infrastructure.database import connection_turns
from app.shared.infrastructure.http import health
from app.shared.infrastructure.http.middleware import BodyLimit, RequestLimit, SecurityHeaders
from app.shared.infrastructure.http.problems import PROBLEM_RESPONSES, install_problem_handlers

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # The map of the API helps its developers and whoever looks for a way in, so production does not serve it.
    openapi_url = None if settings.environment == "production" else "/openapi.json"
    app = FastAPI(title="QExpress API", version="0.1.0", openapi_url=openapi_url)
    # Dependencies read the settings this app was built with, not the process-wide ones.
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.connection_turns = connection_turns()
    install_problem_handlers(app)
    # The last one added runs first: the headers also go on what the two limits refuse.
    app.add_middleware(BodyLimit)
    app.add_middleware(RequestLimit, max_requests=settings.requests_per_minute)
    app.add_middleware(SecurityHeaders)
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
    api.include_router(auth.router)
    api.include_router(users.router)
    api.include_router(workers.router)
    api.include_router(customers.router)
    api.include_router(vehicles.router)
    api.include_router(orders.concepts_router)
    api.include_router(orders.router)
    api.include_router(orders.receptions_router)
    api.include_router(audit.router)
    api.include_router(tracking.router)
    app.include_router(api)
    return app


def app() -> FastAPI:
    """Factory for `uvicorn app.main:app --factory`."""
    return create_app()
