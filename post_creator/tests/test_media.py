import json
import logging
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import storage as app_storage
from app.config import Settings
from app.main import create_app
from app.media import media_path
from app.signing_keys import SigningKeys
from app.storage import Storage
from tests.auth_fakes import JwksServer, SigningKey
from tests.conftest import VALID_ENV
from tests.database import LocalDatabase
from tests.storage_fakes import SIGN_PREFIX, TOKEN, StorageServer

KEY = "sb_secret_s3cret-service-key"


@pytest.fixture
def server(jwks: JwksServer) -> Iterator[StorageServer]:
    # The jwks fixture has already removed any proxy settings.
    server = StorageServer()
    yield server
    server.close()


def build_app(database: LocalDatabase, **overrides: str):
    values = {name.lower(): value for name, value in VALID_ENV.items()}
    return create_app(
        Settings(**values | {"database_url": database.service_url} | overrides)
    )


@pytest.fixture
def connect(
    database: LocalDatabase, jwks: JwksServer
) -> Iterator[Callable[..., TestClient]]:
    """Start the app with its Storage client pointed at the given URL."""
    opened = []

    def start(url: str, key: str = KEY) -> TestClient:
        client = TestClient(build_app(database), raise_server_exceptions=False)
        client.__enter__()
        storage = Storage(url, SecretStr(key))
        opened.append((client, storage))
        client.app.state.signing_keys = SigningKeys(jwks.url)
        client.app.state.storage = storage
        return client

    yield start
    for client, storage in opened:
        client.portal.call(storage.close)
        client.__exit__(None, None, None)


@pytest.fixture
def client(connect: Callable[..., TestClient], server: StorageServer) -> TestClient:
    return connect(server.url)


@pytest.fixture
def user(make_user: Callable[..., uuid.UUID]) -> uuid.UUID:
    return make_user()


def upload_url(client: TestClient, token: str):
    return client.post(
        "/media/upload-url", headers={"Authorization": f"Bearer {token}"}
    )


def assert_unavailable(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json() == {
        "error": {
            "code": "storage_unavailable",
            "message": "The service is temporarily unavailable.",
        }
    }


def assert_no_secrets(text: str) -> None:
    assert KEY not in text
    assert TOKEN not in text


def test_media_path_is_canonical() -> None:
    user_id, media_id = uuid.uuid4(), uuid.uuid4()

    path = media_path(uuid.UUID(str(user_id).upper()), media_id)

    assert path == f"{user_id}/{media_id}"
    assert path == path.lower()


@pytest.mark.parametrize("key", [KEY, "eyJhbGciOiJIUzI1NiJ9.legacy.service-key"])
def test_upload_url(
    connect: Callable[..., TestClient],
    server: StorageServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    caplog: pytest.LogCaptureFixture,
    key: str,
) -> None:
    client = connect(server.url, key)

    with caplog.at_level(logging.DEBUG):
        response = upload_url(client, signing_key.token(user))

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert set(body) == {"media_id", "upload_url", "token"}
    media_id = uuid.UUID(body["media_id"])
    assert media_id.version == 4
    assert body["media_id"] == str(media_id)
    assert body["token"] == TOKEN
    path = f"post_media/{user}/{media_id}"
    assert body["upload_url"] == f"{server.url}{SIGN_PREFIX}{path}?token={TOKEN}"

    [request] = server.requests
    assert request.path == f"{SIGN_PREFIX}{path}"
    assert request.headers["apikey"] == key
    assert request.headers["Authorization"] == f"Bearer {key}"
    assert "x-upsert" not in request.headers
    assert key not in caplog.text + response.text
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("suffix", ["", "/"])
def test_upload_url_has_no_double_slashes(
    connect: Callable[..., TestClient],
    server: StorageServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    suffix: str,
) -> None:
    client = connect(server.url + suffix)

    url = upload_url(client, signing_key.token(user)).json()["upload_url"]

    assert url.startswith(f"{server.url}{SIGN_PREFIX}")
    assert "//" not in url.removeprefix("http://")


def test_each_call_gives_a_new_media_id(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    token = signing_key.token(user)

    ids = {upload_url(client, token).json()["media_id"] for _ in range(5)}

    assert len(ids) == 5


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({}, "missing_token"),
        ({"Authorization": "Bearer garbage"}, "invalid_token"),
    ],
)
def test_unauthenticated(
    client: TestClient, server: StorageServer, headers: dict, code: str
) -> None:
    response = client.post("/media/upload-url", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == code
    assert server.requests == []


def test_inactive_user(
    client: TestClient,
    server: StorageServer,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
) -> None:
    response = upload_url(client, signing_key.token(make_user("deactivated")))

    assert response.status_code == 403
    assert server.requests == []


def error_body(status: str, error: str) -> bytes:
    """Storage's error format, with secrets in it to prove none of it is passed on."""
    message = f"{KEY} {TOKEN}"
    return json.dumps(
        {"statusCode": status, "error": error, "message": message}
    ).encode()


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, error_body("500", "Internal")),
        (502, f"<html>{KEY} {TOKEN}</html>".encode()),
        (503, b""),
        # Storage often answers 400 and puts the real status in the body.
        (400, error_body("403", "Unauthorized")),
        (401, error_body("401", "Unauthorized")),
        (403, b'{"message": "Invalid API key"}'),
        (404, error_body("404", "Bucket not found")),
        (429, error_body("429", "Too Many Requests")),
        (400, b"[1]"),
        (302, b""),
        (200, b""),
        (200, f"not json {TOKEN}".encode()),
        (200, b"\xff\xfe\xff"),
        (200, b"[]"),
        (200, b"null"),
        (200, b"{}"),
        (200, b'{"url": 5}'),
        (200, b'{"url": null}'),
        (200, b'{"url": "/object/upload/sign/post_media/a"}'),
        (200, b'{"url": "/object/upload/sign/post_media/a?token="}'),
    ],
)
def test_bad_storage_response(
    client: TestClient,
    server: StorageServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    caplog: pytest.LogCaptureFixture,
    status: int,
    body: bytes,
) -> None:
    server.status, server.body = status, body

    with caplog.at_level(logging.DEBUG):
        response = upload_url(client, signing_key.token(user))

    assert_unavailable(response)
    assert "Storage unavailable" in caplog.text
    assert_no_secrets(caplog.text + response.text)


def test_storage_refuses_connections(
    connect: Callable[..., TestClient],
    signing_key: SigningKey,
    user: uuid.UUID,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = connect("http://127.0.0.1:1")

    with caplog.at_level(logging.DEBUG):
        response = upload_url(client, signing_key.token(user))

    assert_unavailable(response)
    assert "Storage unavailable: ConnectError" in caplog.text
    assert_no_secrets(caplog.text + response.text)


def test_storage_timeout(
    connect: Callable[..., TestClient],
    server: StorageServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(app_storage, "TIMEOUT_SECONDS", 0.3)
    client = connect(server.url)
    server.delay = 1
    started = time.monotonic()

    response = upload_url(client, signing_key.token(user))

    assert time.monotonic() - started < 0.9
    assert_unavailable(response)
    assert "Storage unavailable: ReadTimeout" in caplog.text
    assert_no_secrets(caplog.text + response.text)


def test_programming_errors_stay_500(
    client: TestClient,
    signing_key: SigningKey,
    user: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(path: str):
        raise RuntimeError("bug")

    bucket = client.app.state.storage._bucket
    monkeypatch.setattr(bucket, "create_signed_upload_url", broken)

    response = upload_url(client, signing_key.token(user))

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


def test_slow_storage_blocks_nothing_and_holds_no_db_connection(
    client: TestClient,
    server: StorageServer,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    pool = client.app.state.sessions.kw["bind"].pool
    checked_out: list[int] = []
    server.on_request = lambda: checked_out.append(pool.checkedout())
    server.delay = 1
    token = signing_key.token(user)
    started = time.monotonic()

    # More requests than the database pool has connections.
    with ThreadPoolExecutor(12) as threads:
        slow = [threads.submit(upload_url, client, token) for _ in range(12)]
        while len(server.requests) < 12 and time.monotonic() - started < 3:
            time.sleep(0.01)
        health_started = time.monotonic()
        assert client.get("/health").status_code == 200
        assert time.monotonic() - health_started < 0.3
        assert pool.checkedout() == 0
        assert not any(request.done() for request in slow)
        assert {request.result().status_code for request in slow} == {201}

    # One after another, they would take 12 seconds.
    assert time.monotonic() - started < 4
    assert len(checked_out) == 12


def test_concurrent_users_get_their_own_paths(
    client: TestClient,
    server: StorageServer,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
) -> None:
    users = [make_user() for _ in range(10)] * 3
    server.delay = 0.05

    with ThreadPoolExecutor(30) as threads:
        responses = list(
            threads.map(
                lambda user: upload_url(client, signing_key.token(user)), users
            )
        )

    for user, response in zip(users, responses):
        body = response.json()
        path = media_path(user, uuid.UUID(body["media_id"]))
        assert f"/post_media/{path}?" in body["upload_url"]
    assert len({response.json()["media_id"] for response in responses}) == 30


def test_app_uses_the_project_url(database: LocalDatabase) -> None:
    with TestClient(build_app(database)) as client:
        url = str(client.app.state.storage._bucket._base_url)

    assert url == "https://example.supabase.co/storage/v1/"


def test_starts_with_storage_down_and_closes_its_client(
    database: LocalDatabase,
    jwks: JwksServer,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    app = build_app(database, supabase_project_url="https://127.0.0.1:1")

    with TestClient(app) as client:
        client.app.state.signing_keys = SigningKeys(jwks.url)
        assert client.get("/health").status_code == 200
        token = signing_key.token(user, iss="https://127.0.0.1:1/auth/v1")
        assert_unavailable(upload_url(client, token))
        http = client.app.state.storage._http
        assert not http.is_closed

    assert http.is_closed
