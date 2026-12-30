"""The web application. Run with: uvicorn app.main:create_app --factory"""

import json
from http import HTTPStatus

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app.config import Settings
from app.errors import AppError


def error_response(status: int, code: str, message: str, headers=None, **extra) -> Response:
    # json.dumps escapes everything outside ASCII, so odd characters in field names are safe.
    body = json.dumps({"error": {"code": code, "message": message, **extra}})
    return Response(body, status, headers, media_type="application/json")


async def app_error(_: Request, error: AppError) -> Response:
    return error_response(error.status, error.code, error.message)


async def invalid_request(_: Request, error: RequestValidationError) -> Response:
    # Names and reasons only. The submitted values are not repeated.
    fields = [
        {"field": ".".join(map(str, item["loc"])), "reason": item["msg"]}
        for item in error.errors()
    ]
    return error_response(422, "invalid_request", "The request is not valid.", fields=fields)


async def http_error(_: Request, error: HTTPException) -> Response:
    # Raised by the framework, for example for an unknown path.
    code = HTTPStatus(error.status_code).name.lower()
    return error_response(error.status_code, code, str(error.detail), error.headers)


async def unexpected_error(_: Request, __: Exception) -> Response:
    # The server logs the exception itself after this response is sent.
    return error_response(AppError.status, AppError.code, AppError.message)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="Post Creator")
    app.state.settings = settings
    app.add_exception_handler(AppError, app_error)
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(Exception, unexpected_error)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
