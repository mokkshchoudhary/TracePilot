from functools import lru_cache
from urllib.parse import quote, urlsplit

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)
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
    metrics_enabled: bool = Field(default=True, validation_alias="TRACEPILOT_METRICS_ENABLED")
    enable_live_providers: bool = Field(
        default=False, validation_alias="TRACEPILOT_ENABLE_LIVE_PROVIDERS"
    )
    ollama_url: str = Field(
        default="http://127.0.0.1:11434", validation_alias="TRACEPILOT_OLLAMA_URL"
    )
    provider_concurrency: str = "mock=8,openai=2,ollama=2"
    otlp_grace_seconds: int = 30
    otlp_max_staged_spans_per_project: int = 200_000
    scheduler_interval_seconds: int = 30
    webhook_url: str | None = Field(default=None, validation_alias="TRACEPILOT_WEBHOOK_URL")
    webhook_allowlist: str = Field(default="", validation_alias="TRACEPILOT_WEBHOOK_ALLOWLIST")
    webhook_secret: str | None = Field(default=None, validation_alias="TRACEPILOT_WEBHOOK_SECRET")
    slack_notifier_enabled: bool = Field(
        default=False, validation_alias="TRACEPILOT_SLACK_NOTIFIER_ENABLED"
    )
    email_notifier_enabled: bool = Field(
        default=False, validation_alias="TRACEPILOT_EMAIL_NOTIFIER_ENABLED"
    )
    snapshot_key: str | None = Field(default=None, validation_alias="TRACEPILOT_SNAPSHOT_KEY")
    tracepilot_mode: str = Field(default="private", validation_alias="TRACEPILOT_MODE")

    @model_validator(mode="after")
    def validate_mode(self):
        if self.tracepilot_mode not in {"private", "demo"}:
            raise ValueError("TRACEPILOT_MODE must be 'private' or 'demo'")
        return self

    @model_validator(mode="after")
    def validate_webhook_destination(self):
        if self.scheduler_interval_seconds < 1:
            raise ValueError("SCHEDULER_INTERVAL_SECONDS must be positive")
        if self.webhook_url:
            parts = urlsplit(self.webhook_url)
            origin = f"{parts.scheme}://{parts.netloc}"
            allowed = {
                item.strip().rstrip("/")
                for item in self.webhook_allowlist.split(",")
                if item.strip()
            }
            if parts.scheme not in {"http", "https"} or not parts.netloc or origin not in allowed:
                raise ValueError(
                    "TRACEPILOT_WEBHOOK_URL origin must appear in TRACEPILOT_WEBHOOK_ALLOWLIST"
                )
            if not self.webhook_secret:
                raise ValueError(
                    "TRACEPILOT_WEBHOOK_SECRET is required when a webhook URL is configured"
                )
        return self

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
