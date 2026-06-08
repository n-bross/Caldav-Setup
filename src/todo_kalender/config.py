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
    public_docs_enabled: bool = False
    caldav_url: str = "http://127.0.0.1:5232"
    caldav_user: str = "tasks"
    caldav_password: str = Field(default="changeme", repr=False)
    caldav_timeout_seconds: float = 10.0
    caldav_sync_interval_seconds: int = Field(default=60, ge=10)
    caldav_sync_pull: bool = True
    caldav_sync_push: bool = True
    caldav_time_log_collection_slug: str = "zeitlog"
    home_assistant_capture_target: str = "task_inbox"
    home_assistant_caldav_collection_path: str = "/tasks/odysseus/"


@lru_cache
def get_settings() -> Settings:
    return Settings()
