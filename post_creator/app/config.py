"""Settings from the environment, checked at startup so a bad deployment fails immediately."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, HttpUrl, SecretStr, UrlConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).parents[1] / ".env",
        extra="ignore",
        hide_input_in_errors=True,  # a startup error must not print secrets in the logs
    )

    database_url: SecretStr
    supabase_project_url: Annotated[HttpUrl, UrlConstraints(allowed_schemes=["https"])]
    supabase_service_key: SecretStr = Field(min_length=1)

    @field_validator("database_url")
    @classmethod
    def is_postgres(cls, value: SecretStr) -> SecretStr:
        try:
            backend = make_url(value.get_secret_value()).get_backend_name()
        except ArgumentError:
            backend = None
        if backend != "postgresql":
            raise ValueError("must be a postgresql:// URL")
        return value
