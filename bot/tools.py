"""Инструменты агента, их реестр и исполнитель.

Перенесено из telegram-bot (src/tools/*). Наблюдения соответствуют типу
ToolObservation: {'type':'success','output':str} | {'type':'failure','error':str}.
В отличие от telegram-bot (Docker-песочница), здесь exec выполняется
локально через subprocess с policy-проверкой, таймаутом и обрезкой вывода.
"""

import datetime as _dt
import json
import subprocess
from typing import Any

# Лимиты форматирования наблюдений (аналог tool-result.ts).
MAX_OBSERVATION_CONTEXT_CHARS = 24_000
MAX_SINGLE_OBSERVATION_CHARS = 12_000
TRUNCATION_SUFFIX = "\n… [truncated for agent context]"


class Tool:
    """Базовый интерфейс инструмента: definition + execute."""

    definition: dict[str, Any] = {}

    def execute(self, tool_input: Any) -> dict[str, Any]:
        raise NotImplementedError


class ToolRegistry:
    """Явный allow-list инструментов, доступных агенту."""

    def __init__(self, tools: list[Tool]) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            name = tool.definition["name"]
            if name in self._tools:
                raise ValueError(f"Duplicate tool registration: {name}")
            self._tools[name] = tool

    def available_tools(self) -> list[dict[str, Any]]:
        return [tool.definition for tool in self._tools.values()]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)


class RegistryToolRunner:
    """Выполняет только инструменты из allow-list (аналог RegistryToolRunner)."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def available_tools(self) -> list[dict[str, Any]]:
        return self._registry.available_tools()

    def run(self, name: str, tool_input: Any) -> dict[str, Any]:
        tool = self._registry.get(name)
        if tool is None:
            return {"type": "failure", "error": f"Tool is not available: {name}"}
        try:
            return tool.execute(tool_input)
        except Exception as exc:  # noqa: BLE001 - любую ошибку инструмента считаем failure
            return {"type": "failure", "error": str(exc)}


class CurrentDateTimeTool(Tool):
    """Возвращает факты о времени из доверенных системных часов."""

    definition = {
        "name": "current_datetime",
        "description": (
            "Returns the current date, day of week, and time from the trusted runtime clock. "
            "Use it for current-date or current-time questions in any language; never calculate these facts yourself."
        ),
        "input": {
            "type": "object",
            "properties": {"locale": {"type": "string", "description": "Optional BCP 47 locale for the display text."}},
        },
    }

    def execute(self, tool_input: Any) -> dict[str, Any]:
        self._validate_input(tool_input)
        now_utc = _dt.datetime.now(_dt.timezone.utc)
        now_local = now_utc.astimezone()
        time_zone = now_local.tzinfo.tzname(now_local) if now_local.tzinfo else "local"
        weekday = now_local.strftime("%A")
        formatted = now_local.strftime("%A, %d %B %Y %H:%M")
        return {
            "type": "success",
            "output": json.dumps({"iso": now_utc.isoformat(), "timeZone": time_zone, "weekday": weekday, "formatted": formatted}),
            "finalResponse": formatted,
        }

    @staticmethod
    def _validate_input(tool_input: Any) -> None:
        if not isinstance(tool_input, dict):
            raise ValueError("current_datetime input must be an object")
        unsupported = set(tool_input) - {"locale"}
        if unsupported:
            raise ValueError(f"current_datetime received an unsupported input field: {sorted(unsupported)}")
        if "locale" in tool_input and (not isinstance(tool_input["locale"], str) or not tool_input["locale"]):
            raise ValueError("current_datetime locale must be a non-empty string")


class ExecTool(Tool):
    """Выполняет одну shell-команду локально через subprocess."""

    def __init__(
        self,
        timeout_ms: int = 30_000,
        max_output_bytes: int = 32_768,
        max_command_chars: int = 8192,
    ) -> None:
        self._timeout = timeout_ms / 1000.0
        self._max_output_bytes = max_output_bytes
        self._max_command_chars = max_command_chars

    definition = {
        "name": "exec",
        "description": (
            "Runs one shell command locally. Use for CLI work and public HTTP requests with curl. "
            "The command is executed on this host with a timeout and bounded output."
        ),
        "input": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "Shell command to run."}},
            "required": ["command"],
        },
    }

    def execute(self, tool_input: Any) -> dict[str, Any]:
        command = self._command_from_input(tool_input)
        policy = self._policy(command)
        if policy is not None:
            return {"type": "failure", "error": json.dumps({"result": "policy_denied", "reason": policy})}

        try:
            proc = subprocess.run(
                ["sh", "-c", command],
                capture_output=True,
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired as exc:
            output = self._bound((exc.stdout or b"") + (exc.stderr or b""))
            return {"type": "failure", "error": json.dumps({"result": "timed_out", "output": output, "truncated": output != ""})}

        output = self._bound((proc.stdout or b"") + (proc.stderr or b""))
        if proc.returncode != 0:
            return {"type": "failure", "error": json.dumps({"result": "failed", "exitCode": proc.returncode, "output": output, "truncated": False})}
        return {
            "type": "success",
            "output": json.dumps({"result": "completed", "exitCode": 0, "output": output, "truncated": False}),
        }

    @staticmethod
    def _command_from_input(tool_input: Any) -> str:
        if not isinstance(tool_input, dict):
            raise ValueError("exec input must be an object")
        unsupported = set(tool_input) - {"command"}
        if unsupported:
            raise ValueError(f"exec received an unsupported input field: {sorted(unsupported)}")
        if not isinstance(tool_input.get("command"), str):
            raise ValueError("exec command must be a string")
        return tool_input["command"]

    def _policy(self, command: str) -> str | None:
        if len(command) > self._max_command_chars:
            return f"command exceeds {self._max_command_chars} characters"
        if "\n" in command:
            return "command must be a single line without literal newline characters"
        if command.rstrip().endswith("\\"):
            return "command must be a single line without shell line-continuation backslashes"
        return None

    def _bound(self, data: bytes) -> str:
        truncated_data = data[: self._max_output_bytes]
        return truncated_data.decode("utf-8", errors="replace")


def format_observations(observations: list[dict], total_limit: int = MAX_OBSERVATION_CONTEXT_CHARS) -> str:
    """Сериализует последние наблюдения в пределах фиксированного бюджета промпта.

    Аналог formatObservations в tool-result.ts: отдельные результаты могут быть
    много больше контекста модели, поэтому обрезаются.
    """
    included: list[dict] = []
    for observation in reversed(observations):
        bounded = _bound_observation(observation)
        candidate = [bounded] + included
        if len(json.dumps(candidate)) > total_limit:
            break
        included.insert(0, bounded)
    return json.dumps(included)


def format_latest_observation(observation: dict) -> str:
    """Форматирует последнее наблюдение для отдельного слота Analyzer."""
    return json.dumps(_bound_observation(observation))


def _bound_observation(observation: dict) -> dict:
    if len(json.dumps(observation)) <= MAX_SINGLE_OBSERVATION_CHARS:
        return observation
    if observation["type"] == "answer_draft":
        return {**observation, "response": _truncate(observation["response"])}
    result = dict(observation["result"])
    if result["type"] == "success":
        if "output" in result:
            result["output"] = _truncate(result["output"])
        if "finalResponse" in result:
            result["finalResponse"] = _truncate(result["finalResponse"])
    else:
        result["error"] = _truncate(result["error"])
    return {**observation, "result": result}


def _truncate(value: str, maximum: int = MAX_SINGLE_OBSERVATION_CHARS) -> str:
    keep = max(0, maximum - len(TRUNCATION_SUFFIX))
    return value[:keep] + TRUNCATION_SUFFIX
