from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, field_validator

from app.core.errors import AppError
from app.main import MAX_BODY_BYTES, create_app

SECRET = "s3cret-marker"


class Body(BaseModel):
    """Throwaway request model to exercise the validation handler."""

    model_config = ConfigDict(extra="forbid")

    count: int = 0
    word: str = ""
    tags: dict[str, int] = {}

    @field_validator("word")
    @classmethod
    def reject_word(cls, value: str) -> str:
        # Puts the input in both msg and ctx.
        raise ValueError(f"bad word {value}")


@pytest.fixture
def client(valid_env: None) -> TestClient:
    app = create_app()

    @app.post("/echo")
    async def echo(body: Body) -> None:
        return None

    @app.get("/expected")
    async def expected() -> None:
        raise AppError(409, "already_exists", "It already exists.")

    @app.get("/unexpected")
    async def unexpected() -> None:
        raise RuntimeError(SECRET)

    @app.get("/http-error")
    async def http_error() -> None:
        raise HTTPException(401, detail=SECRET, headers={"WWW-Authenticate": "Bearer"})

    return TestClient(app, raise_server_exceptions=False)


def post_raw(client: TestClient, content: str | bytes | Iterator[bytes]):
    return client.post(
        "/echo", content=content, headers={"Content-Type": "application/json"}
    )


def test_health(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_docs_path(client: TestClient) -> None:
    assert client.get("/api-reference").status_code == 200
    assert client.get("/docs").status_code == 404


def test_app_error(client: TestClient) -> None:
    response = client.get("/expected")

    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "already_exists", "message": "It already exists."}
    }


def test_validation_error_lists_fields_without_values(client: TestClient) -> None:
    response = client.post(
        "/echo", json={"count": SECRET, "word": SECRET, "other": SECRET}
    )

    assert response.status_code == 422
    assert SECRET not in response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["fields"] == [
        {"field": "body.count", "reason": "int_parsing"},
        {"field": "body.word", "reason": "value_error"},
        {"field": "body.other", "reason": "extra_forbidden"},
    ]


@pytest.mark.parametrize(
    "content",
    [
        f'{{"count": "{SECRET}",',
        f'"{SECRET}"',
        r'{"\ud800": 1}',
        r'{"tags": {"\udfff": "x"}}',
        r'{"count": "\ud800"}',
    ],
)
def test_awkward_bodies_give_422(client: TestClient, content: str) -> None:
    response = post_raw(client, content)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert SECRET not in response.text


def test_undecodable_body_uses_the_error_format(client: TestClient) -> None:
    response = post_raw(client, b'{"word": "\xff"}')

    assert response.status_code == 400
    assert response.json() == {
        "error": {"code": "bad_request", "message": "Bad Request"}
    }


TOO_LARGE = {"error": {"code": "content_too_large", "message": "Content Too Large"}}


def test_declared_length_over_the_limit(client: TestClient) -> None:
    response = post_raw(client, b" " * (MAX_BODY_BYTES + 1))

    # Starlette answers this one itself, in plain text.
    assert response.status_code == 413
    assert response.text == "Content Too Large"


def test_chunked_body_over_the_limit(client: TestClient) -> None:
    response = post_raw(client, iter([b" " * MAX_BODY_BYTES, b" "]))

    assert "content-length" not in response.request.headers
    assert response.status_code == 413
    assert response.json() == TOO_LARGE


@pytest.mark.parametrize(("extra", "status"), [(0, 200), (1, 413)])
@pytest.mark.parametrize("chunked", [False, True])
def test_body_at_the_limit(
    client: TestClient, chunked: bool, extra: int, status: int
) -> None:
    content = b"{}".ljust(MAX_BODY_BYTES + extra)

    response = post_raw(client, iter([content]) if chunked else content)

    assert response.status_code == status


@pytest.mark.parametrize(("method", "path"), [("GET", "/health"), ("POST", "/posts")])
def test_oversized_body_is_refused_first(
    client: TestClient, method: str, path: str
) -> None:
    # No token and no database: the size is checked before either is needed.
    response = client.request(method, path, content=b" " * (MAX_BODY_BYTES + 1))

    assert response.status_code == 413


def test_not_found(client: TestClient) -> None:
    response = client.get("/nope")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


def test_method_not_allowed_keeps_allow_header(client: TestClient) -> None:
    response = client.post("/health")

    assert response.status_code == 405
    assert "GET" in response.headers["Allow"]
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_http_error_keeps_headers_and_drops_detail(client: TestClient) -> None:
    response = client.get("/http-error")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"
    assert SECRET not in response.text


def test_unexpected_error_is_generic(client: TestClient) -> None:
    response = client.get("/unexpected")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
        }
    }


def test_unexpected_error_still_reaches_the_server(client: TestClient) -> None:
    # The server logs whatever is re-raised to it.
    with pytest.raises(RuntimeError, match=SECRET):
        TestClient(client.app).get("/unexpected")
