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


def _as_int(name: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    """Читает переменную окружения как положительное целое с дефолтом."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name} должно быть целым числом, получено: {raw!r}") from None
    if value < minimum:
        raise RuntimeError(f"{name} должно быть не меньше {minimum}, получено: {value}")
    if maximum is not None and value > maximum:
        raise RuntimeError(f"{name} должно быть не больше {maximum}, получено: {value}")
    return value


class Config:
    """Иммутабельная конфигурация бота, читаемая из .env / окружения."""

    def __init__(self) -> None:
        _load_dotenv()
        self.bot_token: str = self._require("BOT_TOKEN")
        self.model_name: str = os.environ.get("MODEL_NAME", "qwen3:1.7b")
        self.ollama_host: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        self.poll_timeout: int = _as_int("POLL_TIMEOUT", 30, minimum=0)

        # Параметры генерации Ollama (аналогично OLLAMA_* в telegram-bot).
        self.num_predict: int = _as_int("OLLAMA_NUM_PREDICT", 1024)
        self.ollama_timeout_ms: int = _as_int("OLLAMA_TIMEOUT_MS", 30_000)

        # Параметры агента.
        self.agent_max_steps: int = _as_int("AGENT_MAX_STEPS", 8, maximum=8)

        # Память диалога (SQLite).
        self.memory_sqlite_path: str = os.environ.get(
            "MEMORY_SQLITE_PATH", "data/memory/conversations.sqlite"
        )
        self.memory_max_messages: int = _as_int("MEMORY_MAX_MESSAGES", 1000, maximum=10_000)
        self.memory_max_context_chars: int = _as_int(
            "MEMORY_MAX_CONTEXT_CHARS", 96_000, minimum=1_000, maximum=200_000
        )

        # Инструмент exec (локальный subprocess).
        self.exec_timeout_ms: int = _as_int("EXEC_TIMEOUT_MS", 30_000, maximum=120_000)
        self.exec_max_output_bytes: int = _as_int(
            "EXEC_MAX_OUTPUT_BYTES", 32_768, minimum=1_024, maximum=1_048_576
        )
        self.exec_max_command_chars: int = _as_int("EXEC_MAX_COMMAND_CHARS", 8192)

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
