import os
import sys
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.clients.storage import Storage
from app.core.config import Settings
from app.main import create_app
from app.security.signing_keys import SigningKeys
from tests.support.auth_fakes import JwksServer, SigningKey
from tests.support.database import LocalDatabase, build_database
from tests.support.storage_fakes import StorageServer

# Importing the shared models must not write into database/.
sys.dont_write_bytecode = True

VALID_ENV = {
    "DATABASE_URL": "postgresql://user:dummy-password@localhost:5432/postgres",
    "SUPABASE_PROJECT_URL": "https://example.supabase.co",
    "SUPABASE_SERVICE_KEY": "dummy-service-key",
}
KEY = "sb_secret_s3cret-service-key"


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the developer's shell variables and .env file from every test."""
    for name in list(os.environ):
        if name.upper() in VALID_ENV:
            monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture
def valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALID_ENV.items():
        monkeypatch.setenv(name, value)


@pytest.fixture(scope="session")
def database() -> LocalDatabase:
    try:
        return build_database()
    except Exception as exc:
        pytest.fail(
            f"Cannot build the test database (see tests/support/database.py): {exc}",
            pytrace=False,
        )


@pytest.fixture
def make_user(database: LocalDatabase) -> Callable[..., uuid.UUID]:
    def make(status: str = "active") -> uuid.UUID:
        user_id = uuid.uuid4()
        with database.admin() as admin:
            # A trigger creates the matching domain.users row.
            admin.execute(
                "INSERT INTO auth.users (id, email) VALUES (%s, %s)",
                [user_id, f"{user_id}@example.com"],
            )
            admin.execute(
                "UPDATE domain.users SET status = %s WHERE id = %s", [status, user_id]
            )
        return user_id

    return make


@pytest.fixture(scope="session")
def signing_key() -> SigningKey:
    return SigningKey("current-key")


@pytest.fixture
def jwks(
    signing_key: SigningKey, monkeypatch: pytest.MonkeyPatch
) -> Iterator[JwksServer]:
    # urllib would otherwise send even local requests to a configured proxy.
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    server = JwksServer(signing_key)
    yield server
    server.close()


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


def assert_unavailable(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json() == {
        "error": {
            "code": "storage_unavailable",
            "message": "The service is temporarily unavailable.",
        }
    }
