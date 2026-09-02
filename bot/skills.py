"""Загрузка и отбор доверенных скиллов агента из skills/*/SKILL.md.

Скилл - это управляемая репозиторием markdown-инструкция (аналог
src/agent/skills.ts в telegram-bot). Frontmatter в начале файла задаёт
name и description; тело файла - собственно instructions.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AgentSkill:
    name: str
    description: str
    instructions: str


def _parse_skill(path: Path) -> AgentSkill:
    """Читает SKILL.md: frontmatter --- ... --- и тело как instructions."""
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            _, frontmatter, body = parts
            fields: dict[str, str] = {}
            for raw_line in frontmatter.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                key, _, value = line.partition(":")
                fields[key.strip()] = value.strip()
            name = fields.get("name")
            if not name:
                raise ValueError(f"SKILL.md без поля name: {path}")
            return AgentSkill(
                name=name,
                description=fields.get("description", ""),
                instructions=body.strip(),
            )
    # Файл без frontmatter: имя по директории, описание пустое.
    return AgentSkill(name=path.parent.name, description="", instructions=text.strip())


def load_skills(skills_root: Path) -> list[AgentSkill]:
    """Сканирует skills/*/SKILL.md и возвращает список скиллов."""
    if not skills_root.exists():
        return []
    skills: list[AgentSkill] = []
    for path in sorted(skills_root.glob("*/SKILL.md")):
        skills.append(_parse_skill(path))
    return skills


def skill_catalogue(skills: list[AgentSkill]) -> list[dict[str, Any]]:
    """Каталог имён/описаний для Planning (аналог skillCatalogue)."""
    return [{"name": s.name, "description": s.description} for s in skills]


def selected_skills(skills: list[AgentSkill], selected_names: list[str]) -> list[AgentSkill]:
    """Возвращает скиллы из доверенного каталога по выбранным именам (без дублей)."""
    by_name = {s.name: s for s in skills}
    seen: set[str] = set()
    result: list[AgentSkill] = []
    for name in selected_names:
        skill = by_name.get(name)
        if skill is None or name in seen:
            continue
        seen.add(name)
        result.append(skill)
    return result


def restrict_plan_skills(plan: dict, skills: list[AgentSkill]) -> dict:
    """Отбрасывает имена, которых нет в доверенном каталоге (аналог restrictPlanSkills)."""
    names = [s.name for s in selected_skills(skills, plan["selectedSkills"])]
    return {**plan, "selectedSkills": names}
