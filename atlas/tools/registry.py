"""Registry shared by all capability modules; registration is idempotent."""
from __future__ import annotations

from copy import deepcopy
from inspect import signature
from typing import Any, Callable


class ToolRegistry:
    def __init__(self):
        self._fns: dict[str, Callable[..., Any]] = {}
        self._schemas: dict[str, dict] = {}

    def clear(self):
        self._fns.clear()
        self._schemas.clear()

    def register(self, schema: dict):
        def wrapper(fn: Callable[..., Any]):
            name = schema["function"]["name"]
            self._fns[name] = fn
            self._schemas[name] = {"type": "function", "function": deepcopy(schema["function"])}
            return fn
        return wrapper

    @property
    def schemas(self) -> list[dict]:
        return deepcopy(list(self._schemas.values()))

    def dispatch(self, name: str, arguments: dict) -> Any:
        if name not in self._fns:
            return {"ok": False, "error": f"ferramenta desconhecida: {name}"}
        if not isinstance(arguments, dict):
            return {"ok": False, "error": "argumentos devem ser um objeto JSON"}
        try:
            signature(self._fns[name]).bind(**arguments)
            return self._fns[name](**arguments)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


registry = ToolRegistry()
