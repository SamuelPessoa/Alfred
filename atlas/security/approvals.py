from __future__ import annotations

import json
import time
import uuid
from copy import deepcopy
from threading import Event, Lock

# Reads are permitted only inside the folder granted by the user.
READ_TOOLS = {"read_file", "list_files", "search_files", "list_skills", "get_skill", "search_memory", "search_documents", "rea_investigation_guide", "web_search", "read_web_page"}


class ApprovalManager:
    def __init__(self, timeout: float = 300):
        self.timeout = timeout
        self._pending = {}
        self._grants = set()
        self._lock = Lock()

    def request(self, name: str, arguments: dict, emit, cancel: Event, timeout=None, scope=None) -> bool:
        if name in READ_TOOLS:
            return True
        with self._lock:
            if scope is not None and scope in self._grants:
                return not cancel.is_set()
        request_id = uuid.uuid4().hex
        seconds = min(self.timeout, timeout) if timeout is not None else self.timeout
        item = {"id": request_id, "tool": name, "arguments": deepcopy(arguments),
                "expires_at": time.time() + seconds, "scope": scope}
        entry = {"public": item, "event": Event(), "approved": False}
        with self._lock:
            self._pending[request_id] = entry
        emit({"type": "approval_requested", **item})
        deadline = time.monotonic() + seconds
        try:
            while not cancel.is_set() and time.monotonic() < deadline:
                if entry["event"].wait(min(.2, max(0, deadline - time.monotonic()))):
                    return entry["approved"] and not cancel.is_set() and time.monotonic() < deadline
            return False
        finally:
            with self._lock:
                self._pending.pop(request_id, None)
            emit({"type": "approval_closed", "id": request_id})

    def pending(self):
        with self._lock:
            return [deepcopy(e["public"]) for e in self._pending.values()]

    def resolve(self, request_id: str, approved: bool, remember: bool = False) -> bool:
        if type(approved) is not bool or type(remember) is not bool:
            raise ValueError("A decisão deve ser booleana.")
        with self._lock:
            entry = self._pending.get(request_id)
            if entry is None or entry["event"].is_set() or time.time() >= entry["public"]["expires_at"]:
                return False
            if approved and remember and entry["public"]["scope"] is not None:
                self._grants.add(entry["public"]["scope"])
            entry["approved"] = approved
            entry["event"].set()
            return True

    def revoke(self):
        with self._lock:
            self._grants.clear()

    def revoke_scope(self, scope: str | None):
        with self._lock:
            self._grants.discard(scope)



def console_approve(name, arguments, emit, cancel, timeout=None):
    if name in READ_TOOLS:
        return True
    if cancel.is_set():
        return False
    print(f"\nAtlas solicita permissão: {name}\n{json.dumps(arguments, ensure_ascii=False, indent=2)}")
    try:
        return input("Permitir esta ação uma vez? [s/N] ").strip().lower() in {"s", "sim"}
    except (EOFError, KeyboardInterrupt):
        return False
