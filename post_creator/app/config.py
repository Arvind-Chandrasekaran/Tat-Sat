"""Settings from the environment, validated at startup so a bad deploy fails immediately."""

from pathlib import Path

from pydantic import Field, HttpUrl, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env", extra="ignore"
    )

    database_url: SecretStr
    supabase_project_url: HttpUrl
    supabase_service_key: SecretStr
    redis_url: RedisDsn

    db_pool_size: int = Field(default=5, ge=1, le=50)
    post_limit_per_minute: int = Field(default=30, ge=1)
    upload_limit_per_minute: int = Field(default=20, ge=1)
    enable_docs: bool = False
