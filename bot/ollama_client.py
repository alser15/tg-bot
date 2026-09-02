"""HTTP-клиент для локальной LLM, поднятой через Ollama.

Ollama предоставляет локальный HTTP API (по умолчанию localhost:11434).
Используем только стандартную библиотеку urllib, без SDK.
"""

import json
from typing import Iterator, Optional

import urllib.error
import urllib.request


class OllamaClient:
    """Тонкий HTTP-клиент для Ollama API: генерация, проверка и скачивание модели."""

    def __init__(self, host: str, model: str) -> None:
        """Сохраняет адрес сервера и имя используемой модели."""
        self.host = host.rstrip("/")
        self.model = model

    def _post(self, path: str, payload: dict) -> dict:
        """Выполняет POST-запрос и возвращает JSON-ответ целиком."""
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.host + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    def is_reachable(self) -> bool:
        """Проверяет, запущен ли сервер Ollama и отвечает ли он на запросы."""
        try:
            urllib.request.urlopen(self.host + "/api/tags", timeout=2)
            return True
        except (urllib.error.URLError, urllib.error.HTTPError):
            return False

    def _get(self, path: str) -> dict:
        """Выполняет GET-запрос и возвращает JSON-ответ."""
        with urllib.request.urlopen(self.host + path, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def has_model(self, name: Optional[str] = None) -> bool:
        """Проверяет, есть ли модель name (или self.model) у локального сервера."""
        target = name or self.model
        tags = self._get("/api/tags")
        return any(tag.get("name") == target for tag in tags.get("models", []))

    def generate(self, prompt: str, name: Optional[str] = None, num_predict: Optional[int] = None) -> str:
        """Отправляет одиночный промпт в модель и возвращает текстовый ответ.

        Каждый вызов создаёт новый контекст (stream=False, без истории).
        num_predict ограничивает длину ответа (аналог OLLAMA_NUM_PREDICT).
        """
        payload = {"model": name or self.model, "prompt": prompt, "stream": False}
        if num_predict is not None:
            payload["options"] = {"num_predict": num_predict}
        body = self._post("/api/generate", payload)
        return body.get("response", "").strip()

    def pull(self, name: Optional[str]) -> Iterator[str]:
        """Скачивает модель, отдавая по одному сообщению о прогрессе.

        Эндпоинт /api/pull со stream=True отдаёт JSON через newline - каждую
        строку разбираем отдельно и логируем статус либо процент загрузки.
        """
        payload = {"model": name or self.model, "stream": True}
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.host + "/api/pull",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            for raw_line in response:
                chunk = json.loads(raw_line)
                status = chunk.get("status", "")
                completed = chunk.get("completed")
                total = chunk.get("total")
                if completed is not None and total:
                    percent = round(completed / total * 100, 1)
                    yield f"{status}: {percent}%"
                else:
                    yield status
