"""Shared paths and desktop defaults without modifying the source config."""
from __future__ import annotations
import os
from pathlib import Path
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_config(path: str | None = None) -> dict:
    path = Path(path or os.environ.get("ATLAS_CONFIG", PROJECT_ROOT / "config.yaml")).resolve()
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    data_dir = os.environ.get("ATLAS_DATA_DIR")
    if data_dir:
        base = Path(data_dir).resolve()
        base.mkdir(parents=True, exist_ok=True)
        overrides = base / "settings.yaml"
        if overrides.exists():
            for key, value in (yaml.safe_load(overrides.read_text()) or {}).items():
                if key in {"model", "rag", "audio"} and isinstance(value, dict):
                    cfg[key].update(value)
        cfg["database"]["url"] = "sqlite:///" + str(base / "atlas.db")
        cfg["rag"].setdefault("backend", "lexical")
        cfg["agent"]["workspace_dir"] = str(base / "workspace")
        cfg["vision"]["screenshot_dir"] = str(base / "screens")
        cfg["learning"]["trajectories_path"] = str(base / "logs" / "trajectories.jsonl")
        cfg["web"]["host"] = "127.0.0.1"
    else:
        base = path.parent
        for section, key in [("agent", "workspace_dir"), ("vision", "screenshot_dir"), ("learning", "trajectories_path")]:
            cfg[section][key] = str((base / cfg[section][key]).resolve())
    cfg["data_dir"] = str(base)
    cfg.setdefault("security", {}).setdefault("require_approval", True)
    return cfg
