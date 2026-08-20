"""Точка входа Telegram-бота с локальной LLM-моделью.

Поток: сообщение из Telegram -> локальная модель (Ollama) -> ответ обратно.
История диалога не сохраняется: каждое сообщение - отдельный запрос к модели.
"""

import logging
import time

from bot.config import Config
from bot.model_manager import ensure_model, start_ollama_server, stop_ollama_server
from bot.ollama_client import OllamaClient
from bot.telegram_client import TelegramClient

logger = logging.getLogger(__name__)


def run() -> None:
    """Запускает бота: поднимает сервер, проверяет модель и опрашивает Telegram.

    Если сервер Ollama был запущен этим скриптом, при выходе он будет остановлен
    в блоке finally.
    """
    config = Config()
    telegram = TelegramClient(config.bot_token)
    ollama = OllamaClient(config.ollama_host, config.model_name)

    server_process = start_ollama_server(ollama)
    try:
        # До старта убеждаемся, что локальная модель на месте (или скачиваем её).
        ensure_model(ollama)
        logger.info("Бот запущен, слушаю входящие сообщения. Модель: %s", config.model_name)
        _poll_loop(telegram, ollama, config)
    finally:
        stop_ollama_server(server_process)


def _poll_loop(telegram: TelegramClient, ollama: OllamaClient, config: Config) -> None:
    """Бесконечно опрашивает Telegram и обрабатывает входящие сообщения."""
    offset = None
    while True:
        try:
            updates = telegram.get_updates(offset=offset, timeout=config.poll_timeout)
            for update in updates:
                # Подтверждаем обработку, чтобы не получать одно сообщение дважды.
                offset = update["update_id"] + 1
                _handle_update(update, telegram, ollama)
        except Exception as exc:  # noqa: BLE001 - не роняем бот из-за разовых ошибок
            logger.exception("Ошибка при обработке обновления: %s", exc)
            time.sleep(2)


def _handle_update(update: dict, telegram: TelegramClient, ollama: OllamaClient) -> None:
    """Обрабатывает одно обновление: генерирует и отправляет ответ модели."""
    message = update.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = message.get("text")

    # Игнорируем сообщения без текста (фото, стикеры и т.п.).
    if chat_id is None or not text:
        return

    logger.info("Получено сообщение из чата %s: %r", chat_id, text)
    answer = ollama.generate(text)
    telegram.send_message(chat_id, answer)
    logger.info("Ответ модели отправлен в чат %s", chat_id)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run()
