from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.clients.database import create_engine
from app.clients.storage import Storage
from app.core.config import Settings, load_settings
from app.core.errors import register_error_handlers
from app.routes import health, media, posts
from app.security.auth import jwks_url
from app.security.signing_keys import SigningKeys

# The largest valid post, fully JSON-escaped, is about 136 KB. Media is not sent here.
MAX_BODY_BYTES = 256 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    # None of these touches the network, so startup works while Supabase is down.
    engine = create_engine(settings)
    app.state.sessions = async_sessionmaker(engine, expire_on_commit=False)
    app.state.signing_keys = SigningKeys(jwks_url(str(settings.supabase_project_url)))
    storage = Storage(
        str(settings.supabase_project_url), settings.supabase_service_key
    )
    app.state.storage = storage
    try:
        yield
    finally:
        await storage.close()
        await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(
        title="Post Creator",
        lifespan=lifespan,
        docs_url="/api-reference",
        max_body_size=MAX_BODY_BYTES,
    )
    app.state.settings = settings or load_settings()
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(media.router)
    app.include_router(posts.router)

    return app


"""
Run the application with : PYTHONPATH=../database .venv/bin/uvicorn app.main:create_app --factory --reload
This enables it access the modules in ../database directory 
"""