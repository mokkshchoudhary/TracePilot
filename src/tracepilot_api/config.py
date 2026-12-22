from functools import lru_cache
from urllib.parse import quote

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str | None = None
    postgres_user: str = "tracepilot"
    postgres_password: str = ""
    tracepilot_db_host: str = "127.0.0.1"
    tracepilot_db_port: int = 5432
    postgres_db: str = "tracepilot"
    max_body_bytes: int = 262144
    cookie_secure: str = Field(
        default="auto", validation_alias=AliasChoices("TRACEPILOT_COOKIE_SECURE", "COOKIE_SECURE")
    )
    session_idle_hours: int = 12
    session_absolute_days: int = 7
    allowed_origins: str = Field(
        default="http://127.0.0.1:3000,http://localhost:3000",
        validation_alias=AliasChoices("TRACEPILOT_ALLOWED_ORIGINS", "ALLOWED_ORIGINS"),
    )
    redis_url: str = "redis://127.0.0.1:6379/0"
    provider_concurrency: str = "mock=8,openai=2,ollama=2"
    otlp_grace_seconds: int = 30
    otlp_max_staged_spans_per_project: int = 200_000

    @property
    def origin_set(self) -> set[str]:
        return {value.strip() for value in self.allowed_origins.split(",") if value.strip()}

    @property
    def effective_database_url(self) -> str:
        return self.database_url or "postgresql+psycopg://{}:{}@{}:{}/{}".format(
            quote(self.postgres_user),
            quote(self.postgres_password, safe=""),
            self.tracepilot_db_host,
            self.tracepilot_db_port,
            self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
