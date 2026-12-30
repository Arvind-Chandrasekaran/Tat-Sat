"""
Contains the startup configurations that ensure that requires details like database and object storage secrets are present.
"""


from pathlib import Path
from typing import Annotated

from pydantic import SecretStr, UrlConstraints, ValidationError, field_validator
from pydantic_core import Url
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class ConfigError(Exception):
    """Startup configuration (secrets - database url, object storage url and keys) is missing or malformed."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr
    supabase_project_url: Annotated[Url, UrlConstraints(allowed_schemes=["https"])]
    supabase_service_key: SecretStr

    @field_validator("database_url")
    @classmethod
    def check_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
            valid = url.get_backend_name() == "postgresql" and bool(url.host)
        except Exception:
            valid = False
        # Raised outside the except block: the parser's error quotes the URL.
        if not valid:
            raise ValueError("must be a postgresql:// URL with a host")
        return value

    @field_validator("supabase_service_key")
    @classmethod
    def check_service_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be blank")
        return value


def load_settings() -> Settings:
    """Load settings, reporting failures by name without the submitted values."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = "; ".join(
            f"{str(error['loc'][0]).upper()}: {error['msg']}" for error in exc.errors()
        )
    # Raised outside the except block: the ValidationError holds the raw values.
    raise ConfigError(f"Invalid configuration. {problems}")
