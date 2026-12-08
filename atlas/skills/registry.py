"""Simple Skill registry to persist discovered agent capabilities.

Stores non-secret skill metadata in the database using the Skill ORM.
The agent can call the `register_skill` tool to persist a skill.
"""
from __future__ import annotations

import json
from typing import Any

from atlas.memory.db import Database
from atlas.memory.models import Skill


class SkillRegistry:
    def __init__(self, db: Database):
        self.db = db

    def add_skill(self, name: str, description: str = "", metadata: dict | None = None, tags: str = "") -> int:
        meta_text = json.dumps(metadata or {}, ensure_ascii=False)
        with self.db.session() as s:
            skill = s.query(Skill).filter(Skill.name == name).first()
            if skill is None:
                skill = Skill(name=name)
            skill.description = description or ""
            skill.metadata_json = meta_text
            skill.tags = tags
            s.add(skill)
            s.commit()
            return skill.id

    def list_skills(self) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.query(Skill).all()
        return [
            {"id": r.id, "name": r.name, "description": r.description, "metadata": json.loads(r.metadata_json or "{}"), "tags": r.tags}
            for r in rows
        ]

    def find_by_name(self, name: str) -> dict | None:
        with self.db.session() as s:
            r = s.query(Skill).filter(Skill.name == name).first()
        if not r:
            return None
        return {"id": r.id, "name": r.name, "description": r.description, "metadata": json.loads(r.metadata_json or "{}"), "tags": r.tags}
