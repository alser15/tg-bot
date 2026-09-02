"""Агент: Planner -> Executor -> Analyzer цикл и точка входа с очередью.

Перенесено из telegram-bot (src/agent/*). Агент ограничен по шагам
(max_steps), роли обмениваются строгими JSON-контрактами, а невалидный
вывод роли безопасно проваливает прогон.
"""

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from .contracts import (
    ContractError,
    parse_json_retry,
    validate_analyzer_output,
    validate_executor_output,
    validate_plan_output,
)
from .prompts import (
    build_analyzer_prompt,
    build_executor_prompt,
    build_planner_prompt,
    correction_append,
)
from .skills import restrict_plan_skills, selected_skills, skill_catalogue, AgentSkill
from .tools import format_latest_observation, format_observations, RegistryToolRunner

logger = logging.getLogger(__name__)

# Максимум попыток на структурированный вывод роли (аналогично telegram-bot).
MAX_STRUCTURED_ATTEMPTS = 2


def current_datetime() -> dict:
    """Доверенное время: UTC iso + локальный таймзон (аналог context.ts)."""
    now_utc = datetime.now(timezone.utc)
    local = now_utc.astimezone()
    tz_name = local.tzinfo.tzname(local) if local.tzinfo else "local"
    return {"iso": now_utc.isoformat(), "timeZone": tz_name}


def _create_state(
    run_id: str,
    user_prompt: str,
    plan: dict,
    history: list,
    now: dict,
) -> dict:
    return {
        "run_id": run_id,
        "user_prompt": user_prompt,
        "current_dt": now,
        "history": history,
        "plan": plan,
        "observations": [],
        "step": 0,
    }


class Planner:
    """Строит план и выбирает нужные скиллы."""

    def __init__(self, llm: Callable[[str], str]) -> None:
        self._llm = llm

    def create_plan(self, user_prompt: str, history: list, now: dict, skills: list[AgentSkill]) -> dict:
        base = build_planner_prompt(user_prompt, history, now, skill_catalogue(skills))
        for attempt in range(1, MAX_STRUCTURED_ATTEMPTS + 1):
            prompt = base if attempt == 1 else (
                base + "\nYour previous response was invalid. Return only a JSON object matching the required schema."
            )
            response = self._llm(prompt)
            try:
                parsed = parse_json_retry(response, validate_plan_output)
                return parsed["plan"]
            except ContractError:
                if attempt == MAX_STRUCTURED_ATTEMPTS:
                    raise
        raise ContractError("Planner did not produce a valid response")


class Executor:
    """Выбирает следующее действие: tool_call или answer_draft."""

    def __init__(self, llm: Callable[[str], str]) -> None:
        self._llm = llm

    def execute(self, state: dict, available_tools: list, skills: list[AgentSkill]) -> dict:
        tool_names = [tool["name"] for tool in available_tools]
        base = build_executor_prompt(
            state,
            available_tools,
            [
                {"name": s.name, "description": s.description, "instructions": s.instructions}
                for s in selected_skills(skills, state["plan"]["selectedSkills"])
            ],
            format_observations(state["observations"]),
            tool_names,
        )
        retry_reason: str | None = None
        for attempt in range(1, MAX_STRUCTURED_ATTEMPTS + 1):
            if attempt == 1:
                prompt = base
            else:
                prompt = correction_append(
                    base,
                    f"The previous response was rejected: {retry_reason or 'It could not be used.'}\n"
                    f"Return exactly one valid JSON object and nothing else. For a tool_call, tool.name must be one of {tool_names}. "
                    f"A selected skill name is never a tool name. For exec, command must be a single line without literal \\n characters or line-continuation backslashes.",
                )
            response = self._llm(prompt)
            try:
                output = parse_json_retry(response, validate_executor_output)
            except ContractError:
                if attempt == MAX_STRUCTURED_ATTEMPTS:
                    raise
                retry_reason = "The response was not valid JSON."
                continue
            correction = _output_correction(output, tool_names, state)
            if correction is None:
                return output
            if attempt == MAX_STRUCTURED_ATTEMPTS:
                raise ContractError(f"Executor returned an unusable tool call: {correction}")
            retry_reason = correction
        raise ContractError("Executor did not produce a valid response")


def _output_correction(output: dict, tool_names: list[str], state: dict) -> str | None:
    if output["type"] == "answer_draft" and _has_pending_plan_after_successful_tool(state):
        return (
            "The current plan still has pending work after a successful tool call. "
            "Make the next required tool call instead of drafting a final answer."
        )
    if output["type"] != "tool_call":
        return None
    name = output["tool"]["name"]
    if name not in tool_names:
        return f"tool.name must be one of {tool_names}"
    if name != "exec":
        return None
    command = output["tool"]["input"].get("command")
    if not isinstance(command, str):
        return "exec.command must be a string"
    if "\n" in command or command.rstrip().endswith("\\"):
        return "exec.command must be a single line without literal \\n characters or line-continuation backslashes"
    return None


def _has_pending_plan_after_successful_tool(state: dict) -> bool:
    has_success = any(
        obs["type"] == "tool" and obs["result"]["type"] == "success"
        for obs in state["observations"]
    )
    has_pending = any(step["status"] != "completed" for step in state["plan"]["steps"])
    return has_success and has_pending


class AgentLoop:
    """Один ограниченный по шагам прогон Planner -> Executor -> Analyzer."""

    def __init__(
        self,
        llm: Callable[[str], str],
        max_steps: int,
        tool_runner: RegistryToolRunner | None = None,
        skills: list[AgentSkill] | None = None,
        run_id_factory: Callable[[], str] = lambda: __import__("uuid").uuid4().hex,
    ) -> None:
        self._llm = llm
        self._max_steps = max_steps
        self._tool_runner = tool_runner
        self._skills = skills or []
        self._run_id_factory = run_id_factory
        self._planner = Planner(llm)
        self._executor = Executor(llm)

    def run(self, user_prompt: str, history: list | None = None) -> dict:
        run_id = self._run_id_factory()
        history = history or []
        now = current_datetime()
        available_tools = self._tool_runner.available_tools() if self._tool_runner else []

        plan = restrict_plan_skills(
            self._planner.create_plan(user_prompt, history, now, self._skills),
            self._skills,
        )
        state = _create_state(run_id, user_prompt, plan, history, now)

        for step in range(1, self._max_steps + 1):
            executor_output = self._executor.execute(state, available_tools, self._skills)
            observation = self._observe(step, executor_output, available_tools)
            state["observations"].append(observation)
            state["step"] = step

            analyzer_output = self._analyze(state, observation)
            if analyzer_output["type"] == "final":
                return {"response": analyzer_output["response"], "steps": step}
            if "plan" in analyzer_output and analyzer_output["plan"] is not None:
                state["plan"] = restrict_plan_skills(analyzer_output["plan"], self._skills)

        raise RuntimeError(f"Agent step limit reached ({self._max_steps})")

    def _observe(self, step: int, output: dict, available_tools: list) -> dict:
        if output["type"] == "answer_draft":
            return {"step": step, "type": "answer_draft", "response": output["response"]}

        call = output["tool"]
        if not any(tool["name"] == call["name"] for tool in available_tools):
            return {
                "step": step,
                "type": "tool",
                "call": call,
                "result": {"type": "failure", "error": f"Tool is not available: {call['name']}"},
            }
        if self._tool_runner is None:
            return {
                "step": step,
                "type": "tool",
                "call": call,
                "result": {"type": "failure", "error": "No tool runner is configured"},
            }
        try:
            result = self._tool_runner.run(call["name"], call["input"])
        except Exception:  # noqa: BLE001 - сбой инструмента не должен убивать прогон
            result = {"type": "failure", "error": "Tool execution failed"}
        return {"step": step, "type": "tool", "call": call, "result": result}

    def _analyze(self, state: dict, observation: dict) -> dict:
        base = build_analyzer_prompt(
            state,
            state["current_dt"],
            [
                {"name": s.name, "description": s.description, "instructions": s.instructions}
                for s in selected_skills(self._skills, state["plan"]["selectedSkills"])
            ],
            format_observations(state["observations"]),
            format_latest_observation(observation),
        )
        for attempt in range(1, MAX_STRUCTURED_ATTEMPTS + 1):
            prompt = base if attempt == 1 else correction_append(
                base,
                "The previous response was invalid. Analyzer cannot call tools. Return exactly one JSON object with type \"final\" or \"continue\" and nothing else.",
            )
            response = self._llm(prompt)
            try:
                return parse_json_retry(response, validate_analyzer_output)
            except ContractError:
                if attempt == MAX_STRUCTURED_ATTEMPTS:
                    raise
        raise ContractError("Analyzer returned an invalid response")


class Agent:
    """Транспортно-нейтральный агент с глобальной очередью «один запрос».

    Аналог Agent в telegram-bot: единственная admitted LLM-работа одновременно;
    при занятости сообщение всё равно записывается в память и возвращается busy.
    """

    def __init__(
        self,
        llm: Callable[[str], str],
        max_steps: int,
        tool_runner: RegistryToolRunner | None = None,
        skills: list[AgentSkill] | None = None,
        memory: Any | None = None,
        sessions: Any | None = None,
        run_id_factory: Callable[[], str] = lambda: __import__("uuid").uuid4().hex,
    ) -> None:
        self._loop = AgentLoop(llm, max_steps, tool_runner, skills, run_id_factory)
        self._memory = memory
        self._sessions = sessions
        self._request_in_flight = threading.Lock()

    def respond(self, prompt: str, conversation_id: str | None = None) -> dict:
        run_id = self._run_id()
        memory_conversation_id = self._resolve_memory_conversation_id(conversation_id, run_id)
        if not self._request_in_flight.acquire(blocking=False):
            self._remember(memory_conversation_id, [{"role": "user", "content": prompt}], run_id)
            return {"type": "busy"}
        try:
            history = self._recall(memory_conversation_id, run_id)
            self._remember(memory_conversation_id, [{"role": "user", "content": prompt}], run_id)
            result = self._loop.run(prompt, history)
            self._remember(
                memory_conversation_id,
                [{"role": "assistant", "content": result["response"]}],
                run_id,
            )
            logger.info("Agent run completed", extra={"run_id": run_id, "steps": result["steps"]})
            return {"type": "success", "response": result["response"]}
        except Exception:  # noqa: BLE001
            logger.exception("Agent run failed", extra={"run_id": run_id})
            return {"type": "failure"}
        finally:
            self._request_in_flight.release()

    def start_new_conversation(self, conversation_id: str | None) -> bool:
        if not conversation_id or self._sessions is None:
            return False
        try:
            self._sessions.create_session(conversation_id)
            return True
        except Exception:  # noqa: BLE001
            logger.exception("Conversation session operation failed")
            return False

    def remember_assistant_message(self, conversation_id: str | None, response: str) -> None:
        mem_id = self._resolve_memory_conversation_id(conversation_id, self._run_id())
        self._remember(mem_id, [{"role": "assistant", "content": response}], self._run_id())

    def _resolve_memory_conversation_id(self, scope_id: str | None, run_id: str) -> str | None:
        if not scope_id or self._sessions is None:
            return scope_id
        try:
            return self._sessions.get_active_session(scope_id)["id"]
        except Exception:  # noqa: BLE001
            logger.exception("Conversation session operation failed", extra={"run_id": run_id})
            return None

    def _recall(self, conversation_id: str | None, run_id: str) -> list:
        if not conversation_id or self._memory is None:
            return []
        try:
            return self._memory.recall(conversation_id)
        except Exception:  # noqa: BLE001
            logger.exception("Conversation memory read failed", extra={"run_id": run_id})
            return []

    def _remember(self, conversation_id: str | None, messages: list[dict], run_id: str) -> None:
        if not conversation_id or self._memory is None:
            return
        try:
            self._memory.remember(conversation_id, messages)
        except Exception:  # noqa: BLE001
            logger.exception("Conversation memory write failed", extra={"run_id": run_id})

    @staticmethod
    def _run_id() -> str:
        import uuid

        return uuid.uuid4().hex
