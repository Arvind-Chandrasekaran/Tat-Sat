"""Every expected failure, each with the status and stable code the client receives."""


class AppError(Exception):
    status = 500
    code = "internal_error"
    message = "Something went wrong."
    headers: dict[str, str] = {}


class Unauthenticated(AppError):
    status, code = 401, "unauthenticated"
    message = "A valid access token is required."
    headers = {"WWW-Authenticate": "Bearer"}


class AuthorNotActive(AppError):
    status, code = 403, "author_not_active"
    message = "This account cannot create posts."


class IdempotencyConflict(AppError):
    status, code = 409, "idempotency_key_reused"
    message = "This Idempotency-Key was already used for a different post."


class InvalidRequest(AppError):
    status, code = 422, "invalid_request"
    message = "The request is invalid."


class PayloadTooLarge(AppError):
    status, code = 413, "payload_too_large"
    message = "The request body is too large."


class ParentPostNotFound(AppError):
    # Same answer for missing, deleted and private, so private posts are not revealed.
    status, code = 422, "parent_post_not_found"
    message = "The post being replied to does not exist."


class MediaNotFound(AppError):
    status, code = 422, "media_not_found"
    message = "One or more media files have not been uploaded."


class UnsupportedMedia(AppError):
    status, code = 422, "unsupported_media_type"
    message = "One or more media files have an unsupported type."


class HttpError(AppError):
    """Routing errors raised by the framework, put in the same shape as ours."""

    def __init__(self, status: int, message: str, headers: dict[str, str] | None):
        super().__init__()
        self.status, self.message = status, message
        self.code = {404: "not_found", 405: "method_not_allowed"}.get(status, "bad_request")
        self.headers = headers or {}


class RateLimited(AppError):
    status, code = 429, "rate_limited"
    message = "Too many requests."

    def __init__(self, retry_after: int):
        super().__init__()
        self.headers = {"Retry-After": str(retry_after)}


class DependencyUnavailable(AppError):
    status, code = 503, "dependency_unavailable"
    message = "The service is temporarily unavailable. Retry with the same Idempotency-Key."
    headers = {"Retry-After": "2"}
