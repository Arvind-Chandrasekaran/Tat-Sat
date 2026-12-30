import os

import pytest

from app.config import Settings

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
