"""Expected failures. Each has the HTTP status and the stable code clients can rely on."""


class AppError(Exception):
    status = 500
    code = "internal_error"
    message = "Something went wrong."
