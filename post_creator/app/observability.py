"""JSON logs tagged with a request id, and the middleware that guards every request."""

import json
import logging
import re
import time
import traceback
from contextvars import ContextVar
from uuid import uuid4

from starlette.responses import JSONResponse

from app import errors

logger = logging.getLogger("post_creator")
request_id: ContextVar[str] = ContextVar("request_id", default="-")

# Generous for 10,000 characters, even when JSON escapes every one of them.
MAX_BODY_BYTES = 256 * 1024
SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
LOG_FIELDS = ("method", "path", "status", "duration_ms", "user_id", "post_id",
              "error_type", "error_code", "attempt", "stack")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "event": record.getMessage(),
            "request_id": request_id.get(),
        }
        entry |= {f: getattr(record, f) for f in LOG_FIELDS if hasattr(record, f)}
        return json.dumps(entry, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)


def error_response(error: errors.AppError, **extra) -> JSONResponse:
    body = {"code": error.code, "message": error.message, "request_id": request_id.get(), **extra}
    return JSONResponse({"error": body}, status_code=error.status, headers=error.headers)


def log_failure(exc: BaseException) -> None:
    # Type and stack only: database error messages can contain the text of a post.
    logger.error(
        "request_failed",
        extra={
            "error_type": type(exc).__name__,
            "stack": "".join(traceback.format_tb(exc.__traceback__)),
        },
    )


class RequestGuard:
    """Assigns a request id, caps the body size, logs the outcome and hides unexpected errors."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = dict(scope["headers"])
        supplied = headers.get(b"x-request-id", b"").decode("latin-1")
        current = supplied if SAFE_REQUEST_ID.fullmatch(supplied) else uuid4().hex
        token = request_id.set(current)
        started, status = time.perf_counter(), [500]
        response_started = False

        async def send_with_id(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                status[0] = message["status"]
                message["headers"] = [*message["headers"], (b"x-request-id", current.encode())]
            await send(message)

        try:
            body = await self._read_body(receive)
            if body is None:
                await error_response(errors.PayloadTooLarge())(scope, receive, send_with_id)
                return
            replayed = False

            async def replay():
                nonlocal replayed
                if replayed:
                    return await receive()
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}

            await self.app(scope, replay, send_with_id)
        except Exception as exc:
            log_failure(exc)
            if response_started:
                raise
            await error_response(errors.AppError())(scope, receive, send_with_id)
        finally:
            logger.info(
                "request_completed",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status[0],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id.reset(token)

    @staticmethod
    async def _read_body(receive) -> bytes | None:
        """Reads the whole body, or returns None as soon as it exceeds the limit."""
        body = bytearray()
        while True:
            message = await receive()
            body += message.get("body", b"")
            if len(body) > MAX_BODY_BYTES:
                return None
            if not message.get("more_body"):
                return bytes(body)
