import traceback
from pathlib import Path

import pytest

from app.core.config import ENV_FILE, ConfigError, Settings, load_settings
from app.main import create_app
from tests.conftest import VALID_ENV

SECRET = "s3cret-marker"


def startup_error() -> str:
    """Start the app, expect failure, and return everything a traceback would print."""
    with pytest.raises(ConfigError) as caught:
        create_app()
    error = caught.value
    # Nothing chained: the original exceptions hold the submitted values.
    assert error.__cause__ is None
    assert error.__context__ is None
    return "".join(traceback.format_exception(error))


def test_valid_settings_load_and_hide_secrets(valid_env: None) -> None:
    settings = load_settings()

    assert settings.database_url.get_secret_value() == VALID_ENV["DATABASE_URL"]
    assert "dummy-password" not in repr(settings)
    assert "dummy-service-key" not in repr(settings)


@pytest.mark.parametrize("name", VALID_ENV)
def test_missing_setting_is_named(
    valid_env: None, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.delenv(name)

    output = startup_error()

    assert name in output
    for value in VALID_ENV.values():
        assert value not in output


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_URL", ""),
        ("DATABASE_URL", f"not a url {SECRET}"),
        ("DATABASE_URL", f"mysql://user:{SECRET}@localhost/db"),
        ("DATABASE_URL", f"postgresql://user:{SECRET}@localhost:port/db"),
        ("DATABASE_URL", f"postgresql://user:pw@localhost:{SECRET}/db"),
        ("DATABASE_URL", f"postgresql:///{SECRET}"),
        ("SUPABASE_PROJECT_URL", ""),
        ("SUPABASE_PROJECT_URL", f"http://{SECRET}.supabase.co"),
        ("SUPABASE_PROJECT_URL", f"not a url {SECRET}"),
        ("SUPABASE_PROJECT_URL", f"https://{SECRET} bad host"),
        ("SUPABASE_SERVICE_KEY", ""),
        ("SUPABASE_SERVICE_KEY", "   "),
    ],
)
def test_bad_setting_is_named_without_its_value(
    valid_env: None, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    output = startup_error()

    assert name in output
    assert SECRET not in output
    assert "dummy-password" not in output
    assert "dummy-service-key" not in output


def test_env_file_is_a_fallback_and_extras_are_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    lines = [f"{name}={value}" for name, value in VALID_ENV.items()]
    env_file.write_text("\n".join([*lines, "UNRELATED=1"]))
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    monkeypatch.setenv("SUPABASE_PROJECT_URL", "https://from-shell.supabase.co")

    settings = load_settings()

    assert settings.supabase_service_key.get_secret_value() == "dummy-service-key"
    assert settings.supabase_project_url.host == "from-shell.supabase.co"


def test_env_file_path_does_not_depend_on_working_directory() -> None:
    assert ENV_FILE == Path(__file__).resolve().parent.parent / ".env"
