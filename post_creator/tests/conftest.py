import os
import sys
import uuid
from collections.abc import Callable, Iterator

import pytest

from app.config import Settings
from tests.auth_fakes import JwksServer, SigningKey
from tests.database import LocalDatabase, build_database

# Importing the shared models must not write into database/.
sys.dont_write_bytecode = True

VALID_ENV = {
    "DATABASE_URL": "postgresql://user:dummy-password@localhost:5432/postgres",
    "SUPABASE_PROJECT_URL": "https://example.supabase.co",
    "SUPABASE_SERVICE_KEY": "dummy-service-key",
}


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
            f"Cannot build the test database (see tests/database.py): {exc}",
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
