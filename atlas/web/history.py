"""Bind model checkpoints to one database row, never to a reusable integer ID."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


def checkpoint_path(directory: Path, identity: str) -> Path:
    return directory / f"{identity}.json"


def _read_messages(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else None
    except (OSError, ValueError):
        return None


def load_checkpoint(directory: Path, identity: str, conversation_id: int,
                    created_at: dt.datetime, visible_messages: list[dict]) -> list[dict] | None:
    current = checkpoint_path(directory, identity)
    if current.exists():
        return _read_messages(current)

    # Legacy checkpoints were named only by integer ID. Reuse is safe only
    # when the saved transcript demonstrably belongs to this existing row.
    old = directory / f"{conversation_id}.json"
    if not old.exists() or not visible_messages:
        return None
    creation = created_at.replace(tzinfo=dt.timezone.utc).timestamp()
    if old.stat().st_mtime < creation - 2:
        return None
    saved = _read_messages(old)
    if not saved:
        return None
    cursor = 0
    for visible in visible_messages:
        role, content = visible.get("role"), visible.get("content")
        match = next((index for index in range(cursor, len(saved))
                      if saved[index].get("role") == role and saved[index].get("content") == content), None)
        if match is None:
            return None
        cursor = match + 1
    return saved
