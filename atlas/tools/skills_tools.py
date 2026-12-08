"""Tool wrappers so the agent can register discovered skills via tool_call.

This exposes a single function-style tool `register_skill` that the LLM
can call (via function-calling) to persist a skill's metadata. The tool
stores only non-secret metadata; do NOT pass raw credentials here.
"""
from __future__ import annotations

import json
from typing import Any

from atlas.tools.registry import registry


def register_skill_tools(skill_registry):
    schema = {
        "name": "register_skill",
        "description": "Persist non-secret metadata about a discovered capability so the agent can reuse it.",
        "function": {
            "name": "register_skill",
            "description": "Register a skill with name, description and JSON metadata (no secrets).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Unique skill name"},
                    "description": {"type": "string", "description": "Short description"},
                    "metadata": {"type": "string", "description": "JSON string with non-secret metadata (endpoints, scopes, notes)"},
                    "tags": {"type": "string", "description": "Comma-separated tags"},
                },
                "required": ["name"]
            }
        }
    }

    @registry.register(schema)
    def register_skill(name: str, description: str = "", metadata: str = "{}", tags: str = "") -> dict[str, Any]:
        try:
            meta = json.loads(metadata) if metadata else {}
        except Exception:
            meta = {"raw": metadata}

        sid = skill_registry.add_skill(name=name, description=description, metadata=meta, tags=tags)
        return {"ok": True, "skill_id": sid, "message": f"skill '{name}' registered"}

    @registry.register({"type": "function", "function": {
        "name": "list_skills", "description": "Lista habilidades salvas para reutilizá-las na tarefa atual.",
        "parameters": {"type": "object", "properties": {}},
    }})
    def list_skills():
        return {"skills": skill_registry.list_skills()}

    @registry.register({"type": "function", "function": {
        "name": "get_skill", "description": "Consulta os detalhes e metadados de uma habilidade salva pelo nome.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    }})
    def get_skill(name: str):
        skill = skill_registry.find_by_name(name)
        return {"skill": skill} if skill else {"ok": False, "error": "Habilidade não encontrada."}
