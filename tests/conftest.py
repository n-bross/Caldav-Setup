import asyncio

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_todo_kalender.db"
    monkeypatch.setenv("TODO_KALENDER_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setenv("TODO_KALENDER_HOME_ASSISTANT_WEBHOOK_SECRET", "test-secret")

    from todo_kalender.config import get_settings

    get_settings.cache_clear()

    from todo_kalender.database import reset_database_connection

    asyncio.run(reset_database_connection())

    from todo_kalender.main import app

    with TestClient(app) as test_client:
        yield test_client

    # Teardown: don't leak this test's engine or cached settings into later tests.
    from todo_kalender import database

    asyncio.run(database.engine.dispose())
    monkeypatch.undo()
    get_settings.cache_clear()
