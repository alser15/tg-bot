"""Перевод Telegram-обновлений в вызовы агента и разметку ответов.

Перенесено из telegram-bot (src/telegram/handlers/*.ts).
"""

import logging
import re

from .agent import Agent

logger = logging.getLogger(__name__)

TELEGRAM_MESSAGE_LIMIT = 4096
NEW_COMMAND_RE = re.compile(r"^/new(?:@\w+)?(?:\s|$)")


def get_conversation_id(update: dict) -> str | None:
    """Идентификатор диалога telegram:chatId:userId (аналог getConversationId)."""
    message = update.get("message", {})
    chat_id = (message.get("chat") or {}).get("id")
    from_id = (message.get("from") or {}).get("id")
    if chat_id is None or from_id is None:
        return None
    return f"telegram:{chat_id}:{from_id}"


def split_telegram_message(text: str) -> list[str]:
    """Разбивает текст на куски <=4096 символов, не рвя строки и Unicode-символы.

    Аналог splitTelegramMessage в telegram-bot: стараемся резать по границе
    перевода строки, сохраняя поблочно исходный текст.
    """
    characters = list(text)
    if len(characters) <= TELEGRAM_MESSAGE_LIMIT:
        return [text]

    chunks: list[str] = []
    start = 0
    while len(characters) - start > TELEGRAM_MESSAGE_LIMIT:
        end = start + TELEGRAM_MESSAGE_LIMIT
        for index in range(end, start, -1):
            if characters[index - 1] == "\n":
                end = index
                break
        chunks.append("".join(characters[start:end]))
        start = end

    if start < len(characters):
        chunks.append("".join(characters[start:]))
    return chunks


class TelegramMessageHandler:
    """Обрабатывает текстовые сообщения через агента (аналог message.handler.ts)."""

    def __init__(self, agent: Agent, telegram) -> None:
        self._agent = agent
        self._telegram = telegram

    def handle(self, update: dict) -> None:
        message = update.get("message", {})
        chat_id = (message.get("chat") or {}).get("id")
        text = message.get("text")
        if chat_id is None or not isinstance(text, str) or not text:
            return
        if NEW_COMMAND_RE.match(text):
            return  # обрабатывает CommandHandler

        conversation_id = get_conversation_id(update)
        result = self._agent.respond(text, conversation_id)
        if result["type"] == "busy":
            response = "The model is busy. Please try again shortly."
            self._agent.remember_assistant_message(conversation_id, response)
            self._telegram.send_message(chat_id, response)
            return
        if result["type"] == "failure":
            response = "The model is temporarily unavailable. Please try again shortly."
            self._telegram.send_message(chat_id, response)
            return

        response_text = result["response"] or "The model returned an empty response."
        for chunk in split_telegram_message(response_text):
            self._telegram.send_message(chat_id, chunk)


class TelegramCommandHandler:
    """Обрабатывает команды, меняющие состояние диалога (аналог command.handler.ts)."""

    def __init__(self, agent: Agent, telegram) -> None:
        self._agent = agent
        self._telegram = telegram

    def handle_new_conversation(self, update: dict) -> None:
        chat_id = (update.get("message", {}).get("chat") or {}).get("id")
        created = self._agent.start_new_conversation(get_conversation_id(update))
        response = (
            "Started a new conversation."
            if created
            else "I couldn't start a new conversation. Please try again."
        )
        if chat_id is not None:
            self._telegram.send_message(chat_id, response)
