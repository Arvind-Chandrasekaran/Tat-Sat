from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import media
from app.auth import jwks_url
from app.config import Settings, load_settings
from app.database import create_engine
from app.errors import register_error_handlers
from app.signing_keys import SigningKeys
from app.storage import Storage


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
    app = FastAPI(title="Post Creator", lifespan=lifespan)
    app.state.settings = settings or load_settings()
    register_error_handlers(app)
    app.include_router(media.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
