"""Wires the pieces together. Run with: uvicorn app.main:create_app --factory"""

from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from redis.asyncio import Redis
from sqlalchemy import make_url
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.exceptions import HTTPException

from app import errors
from app.api import router
from app.auth import TokenVerifier, supabase_signing_key
from app.config import Settings
from app.observability import (
    RequestGuard, configure_logging, error_response, log_failure,
)
from app.rate_limit import RateLimiter
from app.service import PostService
from app.storage import UploadSigner, supabase_bucket


@dataclass
class Dependencies:
    sessions: async_sessionmaker[AsyncSession]
    posts: PostService
    verifier: TokenVerifier
    limiter: RateLimiter
    signer: UploadSigner
    post_limit_per_minute: int
    upload_limit_per_minute: int


@asynccontextmanager
async def production_dependencies(settings: Settings):
    url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql+psycopg")
    connect_args = {"connect_timeout": 5, "prepare_threshold": None}
    if "sslmode" not in url.query:
        connect_args["sslmode"] = "require"
    engine = create_async_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=0,
        pool_timeout=5,
        pool_pre_ping=True,
        pool_recycle=1800,
        hide_parameters=True,
        connect_args=connect_args,
    )
    redis = Redis.from_url(str(settings.redis_url), socket_timeout=0.5, socket_connect_timeout=0.5)
    http_client = httpx.AsyncClient(timeout=5)
    project_url = str(settings.supabase_project_url).rstrip("/")
    issuer = f"{project_url}/auth/v1"
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield Dependencies(
            sessions=sessions,
            posts=PostService(sessions),
            verifier=TokenVerifier(
                issuer, supabase_signing_key(f"{issuer}/.well-known/jwks.json")
            ),
            limiter=RateLimiter(redis),
            signer=UploadSigner(
                supabase_bucket(
                    project_url, settings.supabase_service_key.get_secret_value(), http_client
                )
            ),
            post_limit_per_minute=settings.post_limit_per_minute,
            upload_limit_per_minute=settings.upload_limit_per_minute,
        )
    finally:
        await http_client.aclose()
        await redis.aclose()
        await engine.dispose()


async def _app_error(_request, exc: errors.AppError):
    return error_response(exc)


async def _invalid_request(_request, exc: RequestValidationError):
    # Field names and reasons only. The submitted values are never sent back.
    fields = [
        {
            "field": ".".join(str(p) for p in e["loc"]).encode("utf-8", "replace").decode(),
            "reason": e["msg"],
        }
        for e in exc.errors()
    ]
    return error_response(errors.InvalidRequest(), fields=fields)


async def _http_error(_request, exc: HTTPException):
    return error_response(errors.HttpError(exc.status_code, str(exc.detail), exc.headers))


async def _database_unavailable(_request, exc: Exception):
    log_failure(exc)
    return error_response(errors.DependencyUnavailable())


def create_app(dependencies: Dependencies | None = None) -> FastAPI:
    """Pass dependencies to replace the real services, as the tests do."""
    settings = None if dependencies else Settings()
    docs = bool(settings and settings.enable_docs)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if dependencies:
            app.state.deps = dependencies
            yield
            return
        async with production_dependencies(settings) as built:
            app.state.deps = built
            yield

    configure_logging()
    app = FastAPI(
        title="Post Creator",
        lifespan=lifespan,
        docs_url="/api-reference" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.include_router(router)
    app.add_middleware(RequestGuard)
    app.add_exception_handler(errors.AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(HTTPException, _http_error)
    for database_error in (OperationalError, InterfaceError, PoolTimeout):
        app.add_exception_handler(database_error, _database_unavailable)
    return app
