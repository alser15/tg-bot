"""Валидация строгих JSON-контрактов ролей агента.

Аналог zod-схем в telegram-bot (src/agent/types.ts). Каждый вызов роли
возвращает ровно один JSON-объект нужной формы; невалидный вывод не
интерпретируется, а приводит к ошибке/повтору.
"""

from typing import Any, Callable, TypeVar

T = TypeVar("T")

# Статусы шага плана.
_PLAN_STATUSES = {"pending", "in_progress", "completed"}


class ContractError(ValueError):
    """Некорректный контрактный ответ роли (не валидный JSON/схема)."""


def _is_record(value: Any) -> bool:
    return isinstance(value, dict)


def validate_agent_plan(value: Any) -> dict:
    """Проверяет объект плана: steps + selectedSkills."""
    if not _is_record(value):
        raise ContractError("plan должен быть объектом")
    steps = value.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ContractError("plan.steps должен быть непустым списком")
    for step in steps:
        if not _is_record(step):
            raise ContractError("элемент plan.steps должен быть объектом")
        if not isinstance(step.get("description"), str) or not step["description"]:
            raise ContractError("step.description обязателен")
        if step.get("status") not in _PLAN_STATUSES:
            raise ContractError("step.status должен быть pending|in_progress|completed")
    selected = value.get("selectedSkills", [])
    if not isinstance(selected, list) or not all(isinstance(s, str) and s for s in selected):
        raise ContractError("plan.selectedSkills должен быть списком строк")
    return {"steps": steps, "selectedSkills": selected}


def validate_plan_output(value: Any) -> dict:
    """Проверяет вывод Planner: {"type":"plan","plan":{...}}."""
    if not _is_record(value) or value.get("type") != "plan":
        raise ContractError("Planner должен вернуть {type:'plan', plan:{...}}")
    return {"type": "plan", "plan": validate_agent_plan(value.get("plan"))}


def validate_executor_output(value: Any) -> dict:
    """Проверяет вывод Executor: tool_call или answer_draft."""
    if not _is_record(value):
        raise ContractError("Executor должен вернуть JSON-объект")
    kind = value.get("type")
    if kind == "tool_call":
        tool = value.get("tool")
        if not _is_record(tool):
            raise ContractError("tool_call.tool должен быть объектом")
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            raise ContractError("tool_call.tool.name обязателен")
        if "input" in tool and not _is_record(tool["input"]):
            raise ContractError("tool_call.tool.input должен быть объектом")
        return {"type": "tool_call", "tool": {"name": name, "input": tool.get("input") or {}}}
    if kind == "answer_draft":
        response = value.get("response")
        if not isinstance(response, str) or not response:
            raise ContractError("answer_draft.response обязателен")
        return {"type": "answer_draft", "response": response}
    raise ContractError("Executor должен вернуть tool_call или answer_draft")


def validate_analyzer_output(value: Any) -> dict:
    """Проверяет вывод Analyzer: final или continue."""
    if not _is_record(value):
        raise ContractError("Analyzer должен вернуть JSON-объект")
    kind = value.get("type")
    if kind == "final":
        response = value.get("response")
        if not isinstance(response, str) or not response:
            raise ContractError("final.response обязателен")
        return {"type": "final", "response": response}
    if kind == "continue":
        result = {"type": "continue"}
        if "plan" in value and value["plan"] is not None:
            result["plan"] = validate_agent_plan(value["plan"])
        return result
    raise ContractError("Analyzer должен вернуть final или continue")


def parse_json_retry(text: str, validator: Callable[[Any], T]) -> T:
    """Парсит JSON и валидирует, с одной узкой коррекцией и повторной попыткой.

    Некоторые модели экранируют апострофы (\') внутри JSON-строк — это не
    валидная JSON-последовательность, поэтому JSON.parse в telegram-bot
    восстанавливает её (\\' -> '). Повторяем то же самое здесь.
    """
    for candidate in (text, text.replace("\\'", "'")):
        try:
            parsed = _loads(candidate)
        except ContractError:
            continue
        return validator(parsed)
    raise ContractError("Роль вернула невалидный JSON")


def _loads(text: str) -> Any:
    import json

    try:
        return json.loads(text)
    except (ValueError, TypeError):
        raise ContractError("Невалидный JSON") from None
