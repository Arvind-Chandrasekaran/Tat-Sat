"""
It defines the error tyes that must raised by the route handlers for different scenarios. 
"""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class AppError(Exception):

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


def _error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    fields: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, object] = {"code": code, "message": message}
    if fields is not None:
        error["fields"] = fields
    return JSONResponse({"error": error}, status_code=status_code, headers=headers)


def _field_name(location: tuple[str | int, ...]) -> str:
    name = ".".join(str(part) for part in location)
    # Clients control some of these names, and lone surrogates cannot be sent as UTF-8.
    return name.encode("utf-8", "backslashreplace").decode("utf-8")







async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    return _error_response(
        exc.status_code, exc.code, exc.message, headers=exc.headers
    )


async def _handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Only the error type is returned: pydantic's msg and ctx can quote the input.
    fields = [
        {"field": _field_name(error["loc"]), "reason": error["type"]}
        for error in exc.errors()
    ]
    return _error_response(
        422, "invalid_request", "The request is invalid.", fields=fields
    )


async def _handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    status = HTTPStatus(exc.status_code)
    return _error_response(
        status.value,
        status.phrase.lower().replace(" ", "_"),
        status.phrase,
        headers=exc.headers,
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    # Starlette re-raises after this response, so the server logs the traceback.
    return _error_response(500, "internal_error", "An unexpected error occurred.")






def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
