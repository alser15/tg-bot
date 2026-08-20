"""Управление локальной моделью и сервером Ollama.

Перед стартом проверяем, запущен ли локальный HTTP-сервер Ollama; если нет -
запускаем его. Затем проверяем наличие нужной модели и при необходимости
скачиваем её, выводя прогресс загрузки в логи.
"""

import logging
import subprocess
import time

from bot.ollama_client import OllamaClient

logger = logging.getLogger(__name__)

_STARTUP_TIMEOUT_SECONDS = 30.0


def start_ollama_server(ollama: OllamaClient) -> subprocess.Popen | None:
    """Запускает локальный сервер Ollama, если он ещё не запущен.

    Возвращает объект процесса, если сервер запущен этим вызовом, или None,
    если Ollama уже работал (например, поднят через brew services) - тогда
    останавливать его не нужно.
    """
    if ollama.is_reachable():
        logger.info("Сервер Ollama уже запущен по адресу %s", ollama.host)
        return None

    logger.info("Сервер Ollama не запущен - поднимаю процесс 'ollama serve'...")
    process = subprocess.Popen(
        ["ollama", "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if ollama.is_reachable():
            logger.info("Сервер Ollama готов и принимает запросы")
            return process
        time.sleep(0.5)

    process.terminate()
    raise RuntimeError(
        f"Не удалось запустить сервер Ollama за {_STARTUP_TIMEOUT_SECONDS:.0f} секунд."
    )


def stop_ollama_server(process: subprocess.Popen | None) -> None:
    """Останавливает сервер Ollama, если он был запущен этим скриптом.

    Если процесс равен None (сервер существовал до запуска бота) - ничего
    не делаем, чтобы не трогать чужой/системный процесс.
    """
    if process is None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
    logger.info("Сервер Ollama остановлен")


def ensure_model(ollama: OllamaClient) -> None:
    """Гарантирует наличие модели у локального сервера Ollama.

    Если модели нет - скачивает её через /api/pull, логируя каждый шаг.
    Подразумевается, что сервер уже запущен (см. start_ollama_server).
    """
    if ollama.has_model():
        logger.info("Модель %s уже установлена локально", ollama.model)
        return

    logger.info("Модель %s не найдена - начинаем скачивание...", ollama.model)
    for progress_line in ollama.pull(ollama.model):
        logger.info("[download %s] %s", ollama.model, progress_line)

    logger.info("Модель %s успешно загружена", ollama.model)
