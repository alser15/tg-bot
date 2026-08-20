"""HTTP-клиент для Telegram Bot API.

Реализован только на стандартной библиотеке (urllib): long polling
через getUpdates и отправка ответов через sendMessage.
"""

import json
from typing import Any, Optional

import urllib.request


class TelegramClient:
    """Тонкий HTTP-клиент для работы с методами Telegram Bot API."""

    def __init__(self, token: str) -> None:
        """Сохраняет токен и формирует базовый URL API."""
        self._api_url = f"https://api.telegram.org/bot{token}"

    def _post(self, method: str, payload: Optional[dict] = None) -> dict:
        """Выполняет POST-запрос к методу Telegram Bot API и возвращает результат."""
        data = json.dumps(payload or {}).encode("utf-8")
        request = urllib.request.Request(
            self._api_url + method,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            body = json.loads(response.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API вернул ошибку: {body}")
        return body

    def get_updates(self, offset: Optional[int] = None, timeout: int = 30) -> list[Any]:
        """Получает новые обновления через long polling.

        Переданный offset подтверждает все более ранние update_id, поэтому
        каждое сообщение обрабатывается ровно один раз (без истории).
        """
        payload = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        return self._post("/getUpdates", payload).get("result", [])

    def send_message(self, chat_id: int, text: str) -> dict:
        """Отправляет текстовое сообщение в указанный чат."""
        return self._post("/sendMessage", {"chat_id": chat_id, "text": text})
