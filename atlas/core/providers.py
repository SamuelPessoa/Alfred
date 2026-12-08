"""Multi-provider LLM registry and runtime settings store.

The agent historically spoke to a single inference endpoint defined in
config.yaml. This module lets the user register several providers (the local
model plus cloud APIs — DeepSeek, Anthropic, OpenRouter, Gemini, OpenAI),
pick which one is active, optionally pick a second one as a *teammate* for
team mode, and store the ARTEX integration settings. Everything is persisted
as JSON under the data dir so it survives restarts and never touches the
source config.yaml.

Every cloud provider here is reached through the OpenAI-compatible chat API,
which DeepSeek, OpenRouter, OpenAI, Gemini (its OpenAI endpoint) and Anthropic
(its OpenAI-compat endpoint) all expose. So one client speaks to all of them;
only the base URL, key and model name change.
"""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

# Known provider kinds and their sensible defaults. base_url is where the
# OpenAI-compatible /chat/completions lives; keyless marks a local server.
PROVIDER_KINDS: dict[str, dict[str, Any]] = {
    "ollama": {
        "label": "Local (Ollama/compatível)",
        "base_url": "http://localhost:11434/v1",
        "keyless": True,
        "context_tokens": 32768,
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "keyless": False,
        "context_tokens": 128000,
    },
    "anthropic": {
        "label": "Anthropic (Claude)",
        "base_url": "https://api.anthropic.com/v1",
        "keyless": False,
        "context_tokens": 200000,
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "keyless": False,
        "context_tokens": 65536,
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "keyless": False,
        "context_tokens": 128000,
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "keyless": False,
        "context_tokens": 1000000,
    },
    "openai-compatible": {
        "label": "Outro (OpenAI-compatível)",
        "base_url": "",
        "keyless": False,
        "context_tokens": 32768,
    },
}


def _store_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "providers.json"


def default_settings(cfg: dict) -> dict:
    """Seed the store from config.yaml so the current local model shows up as
    the first provider, already active."""
    model = cfg.get("model", {})
    local = {
        "id": "local",
        "name": "Alfred (local)",
        "kind": "ollama",
        "base_url": model.get("api_base", PROVIDER_KINDS["ollama"]["base_url"]),
        "api_key": model.get("api_key", "not-needed-local"),
        "model": model.get("served_name", "alfred:latest"),
        "vision": bool(model.get("vision_capable", False)),
        "context_tokens": int(model.get("context_tokens", 32768)),
        "enabled": True,
    }
    return {
        "providers": [local],
        "primary_id": "local",
        "teammate_id": None,
        "team_mode": False,
        "artex": {
            "enabled": False,
            "base_url": "http://localhost:8787",
            "password": "",
            "token": "",
        },
    }


class ProviderStore:
    """Thread-safe JSON-backed store for providers and integration settings."""

    def __init__(self, data_dir: str | Path, cfg: dict):
        self._path = _store_path(data_dir)
        self._cfg = cfg
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("providers"), list):
                return self._migrate(raw)
        except (OSError, ValueError):
            pass
        data = default_settings(self._cfg)
        self._save(data)
        return data

    def _migrate(self, data: dict) -> dict:
        data.setdefault("primary_id", None)
        data.setdefault("teammate_id", None)
        data.setdefault("team_mode", False)
        data.setdefault("artex", {"enabled": False, "base_url": "http://localhost:8787",
                                   "password": "", "token": ""})
        for p in data["providers"]:
            p.setdefault("vision", False)
            p.setdefault("enabled", True)
            p.setdefault("api_key", "")
            p.setdefault("context_tokens", PROVIDER_KINDS.get(p.get("kind", ""), {}).get("context_tokens", 32768))
        ids = {p["id"] for p in data["providers"]}
        if data["primary_id"] not in ids:
            data["primary_id"] = next((p["id"] for p in data["providers"] if p.get("enabled")), None)
        return data

    def _save(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)  # holds API keys
        except OSError:
            pass
        tmp.replace(self._path)

    # ---- reads -------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def public_snapshot(self) -> dict:
        """Same as snapshot but API keys/passwords masked, for the UI."""
        data = self.snapshot()
        for p in data["providers"]:
            p["has_key"] = bool(p.get("api_key"))
            p["api_key"] = ""
        artex = data.get("artex", {})
        artex["has_password"] = bool(artex.get("password"))
        artex["has_token"] = bool(artex.get("token"))
        artex["password"] = ""
        artex["token"] = ""
        return data

    def get(self, provider_id: str | None) -> dict | None:
        if not provider_id:
            return None
        with self._lock:
            for p in self._data["providers"]:
                if p["id"] == provider_id:
                    return json.loads(json.dumps(p))
        return None

    def primary(self) -> dict | None:
        return self.get(self._data.get("primary_id"))

    def teammate(self) -> dict | None:
        if not self._data.get("team_mode"):
            return None
        tid = self._data.get("teammate_id")
        if tid and tid != self._data.get("primary_id"):
            return self.get(tid)
        return None

    def artex(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data.get("artex", {})))

    # ---- writes ------------------------------------------------------------
    def upsert_provider(self, provider: dict) -> dict:
        kind = provider.get("kind", "openai-compatible")
        defaults = PROVIDER_KINDS.get(kind, PROVIDER_KINDS["openai-compatible"])
        with self._lock:
            pid = provider.get("id") or uuid.uuid4().hex[:12]
            existing = next((p for p in self._data["providers"] if p["id"] == pid), None)
            clean = {
                "id": pid,
                "name": (provider.get("name") or defaults["label"]).strip()[:80],
                "kind": kind,
                "base_url": (provider.get("base_url") or defaults["base_url"]).strip().rstrip("/"),
                "model": (provider.get("model") or "").strip(),
                "vision": bool(provider.get("vision", False)),
                "context_tokens": int(provider.get("context_tokens") or defaults["context_tokens"]),
                "enabled": bool(provider.get("enabled", True)),
            }
            # Keep the stored key when the UI sends an empty one (masked field).
            key = provider.get("api_key")
            if key:
                clean["api_key"] = key
            elif existing:
                clean["api_key"] = existing.get("api_key", "")
            else:
                clean["api_key"] = ""
            if existing:
                existing.update(clean)
            else:
                self._data["providers"].append(clean)
            if not self._data.get("primary_id"):
                self._data["primary_id"] = pid
            self._save(self._data)
            return json.loads(json.dumps(clean))

    def delete_provider(self, provider_id: str) -> bool:
        with self._lock:
            before = len(self._data["providers"])
            self._data["providers"] = [p for p in self._data["providers"] if p["id"] != provider_id]
            if len(self._data["providers"]) == before:
                return False
            if self._data.get("primary_id") == provider_id:
                self._data["primary_id"] = next(
                    (p["id"] for p in self._data["providers"] if p.get("enabled")), None)
            if self._data.get("teammate_id") == provider_id:
                self._data["teammate_id"] = None
            self._save(self._data)
            return True

    def set_roles(self, primary_id: str | None = ..., teammate_id: str | None = ...,
                  team_mode: bool | None = None) -> dict:
        with self._lock:
            ids = {p["id"] for p in self._data["providers"]}
            if primary_id is not ... and primary_id in ids:
                self._data["primary_id"] = primary_id
            if teammate_id is not ...:
                self._data["teammate_id"] = teammate_id if teammate_id in ids else None
            if team_mode is not None:
                self._data["team_mode"] = bool(team_mode)
            self._save(self._data)
            return json.loads(json.dumps(self._data))

    def set_artex(self, artex: dict) -> dict:
        with self._lock:
            current = self._data.setdefault("artex", {})
            current["enabled"] = bool(artex.get("enabled", current.get("enabled", False)))
            if artex.get("base_url"):
                current["base_url"] = artex["base_url"].strip().rstrip("/")
            # Masked fields: keep stored value when blank comes in.
            if artex.get("password"):
                current["password"] = artex["password"]
            if artex.get("token"):
                current["token"] = artex["token"]
            self._save(self._data)
            return json.loads(json.dumps(current))

    def set_artex_token(self, token: str) -> None:
        with self._lock:
            self._data.setdefault("artex", {})["token"] = token
            self._save(self._data)


def provider_to_model_cfg(provider: dict) -> dict:
    """Map a provider record to the model-config shape LLMClient expects."""
    kind = provider.get("kind", "openai-compatible")
    keyless = PROVIDER_KINDS.get(kind, {}).get("keyless", False)
    return {
        "served_name": provider.get("model", ""),
        "api_base": provider.get("base_url", ""),
        "api_key": provider.get("api_key") or ("not-needed-local" if keyless else ""),
        "provider": "ollama" if kind == "ollama" else kind,
        "context_tokens": int(provider.get("context_tokens", 32768)),
        "vision_capable": bool(provider.get("vision", False)),
    }
