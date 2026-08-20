"""Загрузка конфигурации бота из переменных окружения и файла .env.

Файл .env читается вручную (stdlib), чтобы не подключать внешние
библиотеки для интеграции.
"""

import os
from pathlib import Path

# Корень проекта - родительская директория пакета bot/.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_PATH = _PROJECT_ROOT / ".env"


def _load_dotenv(path: Path = _ENV_PATH) -> None:
    """Подмешивает переменные из файла .env в окружение процесса.

    Существующие переменные окружения имеют приоритет и не перезаписываются.
    """
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


class Config:
    """Иммутабельная конфигурация бота, читаемая из .env / окружения."""

    def __init__(self) -> None:
        _load_dotenv()
        self.bot_token: str = self._require("BOT_TOKEN")
        self.model_name: str = os.environ.get("MODEL_NAME", "qwen3:1.7b")
        self.ollama_host: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        self.poll_timeout: int = int(os.environ.get("POLL_TIMEOUT", "30"))

    @staticmethod
    def _require(name: str) -> str:
        """Возвращает значение обязательной переменной или прерывает запуск."""
        value = os.environ.get(name)
        if not value:
            raise RuntimeError(
                f"Не найдена переменная {name}. "
                f"Скопируйте .env.example в .env и укажите токен."
            )
        return value
