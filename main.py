"""Точка входа Telegram-бота с локальной LLM-моделью и агентным циклом.

Поток: сообщение из Telegram -> агент (Planner -> Executor -> Analyzer) ->
ответ обратно. Агент может вызывать инструменты (current_datetime, exec),
использовать скиллы (погода) и учитывает историю диалога из SQLite.
"""

import functools
import logging
import signal
import time
from pathlib import Path

from bot.agent import Agent
from bot.config import Config
from bot.handlers import NEW_COMMAND_RE, TelegramCommandHandler, TelegramMessageHandler
from bot.memory import ConversationMemory, SqliteMemoryStorage
from bot.model_manager import ensure_model, start_ollama_server, stop_ollama_server
from bot.ollama_client import OllamaClient
from bot.sessions import PersistentSessionManager, SqliteSessionStore
from bot.skills import load_skills
from bot.telegram_client import TelegramClient
from bot.tools import CurrentDateTimeTool, ExecTool, RegistryToolRunner, ToolRegistry

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent
_SKILLS_ROOT = _PROJECT_ROOT / "skills"


def _build_agent(config: Config) -> tuple[Agent, SqliteMemoryStorage, SqliteSessionStore]:
    """Композиция зависимостей (аналог main.ts в telegram-bot)."""
    ollama = OllamaClient(config.ollama_host, config.model_name)
    llm = functools.partial(ollama.generate, num_predict=config.num_predict)

    memory_storage = SqliteMemoryStorage(config.memory_sqlite_path)
    memory = ConversationMemory(memory_storage, config.memory_max_messages, config.memory_max_context_chars)

    session_store = SqliteSessionStore(config.memory_sqlite_path)
    sessions = PersistentSessionManager(session_store)

    tools = ToolRegistry(
        [
            CurrentDateTimeTool(),
            ExecTool(
                timeout_ms=config.exec_timeout_ms,
                max_output_bytes=config.exec_max_output_bytes,
                max_command_chars=config.exec_max_command_chars,
            ),
        ]
    )
    tool_runner = RegistryToolRunner(tools)
    skills = load_skills(_SKILLS_ROOT)

    agent = Agent(llm=llm, max_steps=config.agent_max_steps, tool_runner=tool_runner, skills=skills, memory=memory, sessions=sessions)
    return agent, memory_storage, session_store


def _route(update: dict, message_handler: TelegramMessageHandler, command_handler: TelegramCommandHandler) -> None:
    """Направляет текстовое сообщение: команда /new или обычный текст в агента."""
    message = update.get("message", {})
    text = message.get("text")
    if not isinstance(text, str) or not text:
        return  # игнорируем сообщения без текста (фото, стикеры и т.п.)
    if NEW_COMMAND_RE.match(text):
        command_handler.handle_new_conversation(update)
        return
    chat_id = (message.get("chat") or {}).get("id")
    if chat_id is not None:
        logger.info("Получено сообщение из чата %s: %r", chat_id, text)
    message_handler.handle(update)


def run() -> None:
    """Поднимает сервер, проверяет модель, запускает поллинг Telegram."""
    config = Config()
    telegram = TelegramClient(config.bot_token)
    ollama = OllamaClient(config.ollama_host, config.model_name)
    agent, memory_storage, session_store = _build_agent(config)

    message_handler = TelegramMessageHandler(agent, telegram)
    command_handler = TelegramCommandHandler(agent, telegram)

    server_process = start_ollama_server(ollama)
    stop_event = _install_signal_handlers()
    try:
        ensure_model(ollama)
        logger.info("Бот запущен, слушаю входящие сообщения. Модель: %s", config.model_name)
        _poll_loop(telegram, message_handler, command_handler, config, stop_event)
    finally:
        stop_ollama_server(server_process)
        memory_storage.close()
        session_store.close()


def _install_signal_handlers() -> "threading.Event":
    """Устанавливает перехват SIGINT/SIGTERM для корректной остановки."""
    import threading

    stop_event = threading.Event()

    def _handle(signum: int, _frame) -> None:  # noqa: ARG001 - frame не нужен
        logger.info("Received signal %s; stopping bot", signum)
        stop_event.set()
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _handle)
    signal.signal(signal.SIGTERM, _handle)
    return stop_event


def _poll_loop(
    telegram: TelegramClient,
    message_handler: TelegramMessageHandler,
    command_handler: TelegramCommandHandler,
    config: Config,
    stop_event,
) -> None:
    """Бесконечно опрашивает Telegram и обрабатывает входящие сообщения."""
    offset: int | None = None
    while not stop_event.is_set():
        try:
            updates = telegram.get_updates(offset=offset, timeout=config.poll_timeout)
            for update in updates:
                offset = update["update_id"] + 1  # подтверждаем обработку
                _route(update, message_handler, command_handler)
        except KeyboardInterrupt:
            return
        except Exception as exc:  # noqa: BLE001 - не роняем бот из-за разовых ошибок
            logger.exception("Ошибка при обработке обновления: %s", exc)
            time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run()
