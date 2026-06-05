from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TODO_KALENDER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite+aiosqlite:///./todo_kalender.db"
    init_db_on_startup: bool = True
    default_username: str = "tasks"
    default_display_name: str = "Default User"
    default_timezone: str = "Europe/Berlin"
    api_token: str | None = Field(default=None, repr=False)
    home_assistant_webhook_secret: str | None = Field(default=None, repr=False)
    caldav_url: str = "http://127.0.0.1:5232"
    caldav_user: str = "tasks"
    caldav_password: str = Field(default="changeme", repr=False)
    caldav_timeout_seconds: float = 10.0
    caldav_time_log_collection_slug: str = "zeitlog"


@lru_cache
def get_settings() -> Settings:
    return Settings()
