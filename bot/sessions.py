"""Сессии диалога: активная сессия на область (телеграм-чат x пользователь).

Перенесено из telegram-bot (src/sessions/*). Команда /new ротирует сессию,
чтобы предыдущий контекст больше не подставлялся модели.
"""

import sqlite3
import time
import uuid
from pathlib import Path


class SqliteSessionStore:
    """SQLite-адаптер активной сессии каждой области."""

    def __init__(self, database_path: str) -> None:
        if database_path != ":memory:":
            Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(database_path)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS active_sessions (
                scope_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        self._conn.commit()

    def get_active(self, scope_id: str) -> dict | None:
        row = self._conn.execute(
            "SELECT scope_id, session_id FROM active_sessions WHERE scope_id = ?",
            (scope_id,),
        ).fetchone()
        if row is None:
            return None
        return {"scopeId": row[0], "id": row[1]}

    def set_active(self, session: dict) -> None:
        self._conn.execute(
            """
            INSERT INTO active_sessions (scope_id, session_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(scope_id) DO UPDATE SET
                session_id = excluded.session_id,
                updated_at = excluded.updated_at
            """,
            (session["scopeId"], session["id"], int(time.time() * 1000)),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class PersistentSessionManager:
    """Управляет сессиями: получает активную или создаёт новую (аналог в telegram-bot)."""

    def __init__(self, store: SqliteSessionStore) -> None:
        self._store = store

    def get_active_session(self, scope_id: str) -> dict:
        existing = self._store.get_active(scope_id)
        if existing is not None:
            return existing
        return self.create_session(scope_id)

    def create_session(self, scope_id: str) -> dict:
        session = {"id": uuid.uuid4().hex, "scopeId": scope_id}
        self._store.set_active(session)
        return session

    def close(self) -> None:
        self._store.close()
