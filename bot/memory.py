"""Память диалога: SQLite-хранилище и политика окна контекста.

Перенесено из telegram-bot (src/memory/*). Каждое user-сообщение и ответ
ассистента сохраняются в SQLite; модели отдаётся только окно из последних
max_messages, укладывающихся в max_context_chars.
"""

import json
import os
import sqlite3
import time
from pathlib import Path

_USER_ROLES = {"user", "assistant"}


class SqliteMemoryStorage:
    """SQLite-адаптер bounded-истории сообщений по conversation_id."""

    def __init__(self, database_path: str) -> None:
        if database_path != ":memory:":
            Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(database_path)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_conversation_id_id "
            "ON conversation_messages (conversation_id, id DESC)"
        )
        self._conn.commit()

    def read_recent(self, conversation_id: str, limit: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT role, content FROM conversation_messages "
            "WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]

    def append(self, conversation_id: str, messages: list[dict]) -> None:
        now = int(time.time() * 1000)
        self._conn.execute("BEGIN")
        try:
            for message in messages:
                if message["role"] not in _USER_ROLES:
                    raise ValueError(f"Недопустимая роль сообщения: {message['role']}")
                self._conn.execute(
                    "INSERT INTO conversation_messages (conversation_id, role, content, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (conversation_id, message["role"], message["content"], now),
                )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def close(self) -> None:
        self._conn.close()


class ConversationMemory:
    """Применяет политику удержания контекста (аналог ConversationMemory)."""

    def __init__(self, storage: SqliteMemoryStorage, max_messages: int, max_context_chars: int = 96_000) -> None:
        self._storage = storage
        self._max_messages = max_messages
        self._max_context_chars = max_context_chars

    def recall(self, conversation_id: str) -> list[dict]:
        messages = self._storage.read_recent(conversation_id, self._max_messages)
        remaining = self._max_context_chars
        context: list[dict] = []
        for message in reversed(messages):
            size = len(json.dumps(message))
            if size > remaining:
                break
            context.insert(0, message)
            remaining -= size
        return context

    def remember(self, conversation_id: str, messages: list[dict]) -> None:
        if not messages:
            return
        self._storage.append(conversation_id, messages)
