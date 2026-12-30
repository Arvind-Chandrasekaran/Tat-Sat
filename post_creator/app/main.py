from fastapi import FastAPI

from app.config import Settings, load_settings
from app.errors import register_error_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="Post Creator")
    app.state.settings = settings or load_settings()
    register_error_handlers(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
