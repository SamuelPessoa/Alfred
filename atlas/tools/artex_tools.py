"""Native ARTEX integration: the agent drives the self-hosted ARTEX pentest
platform (create tasks, poll status, pull findings) through its REST API.

ARTEX runs as its own service (default http://localhost:8787). It authenticates
with a username (fixed "ARTEX") and the console password, which returns a JWT
sent as `Authorization: Bearer <jwt>` on every call. We cache the JWT in the
provider store and re-login on 401.

Only used for authorized security testing on targets the operator owns or has
written permission to test. ARTEX itself enforces scope rules, approval gates
and budgets on top of this.
"""
from __future__ import annotations

import threading
from typing import Any

import httpx

from atlas.tools.registry import registry

ARTEX_USERNAME = "ARTEX"
_TIMEOUT = 20


class ArtexClient:
    def __init__(self, store):
        self._store = store
        self._lock = threading.Lock()

    def _cfg(self) -> dict:
        return self._store.artex()

    def enabled(self) -> bool:
        c = self._cfg()
        return bool(c.get("enabled") and c.get("base_url"))

    def _login(self, base: str, password: str) -> str | None:
        try:
            r = httpx.post(f"{base}/api/auth/login",
                           json={"username": ARTEX_USERNAME, "password": password},
                           timeout=_TIMEOUT)
            if r.status_code == 200:
                tok = r.json().get("token")
                if tok:
                    self._store.set_artex_token(tok)
                    return tok
        except (httpx.HTTPError, ValueError):
            pass
        return None

    def _request(self, method: str, path: str, **kwargs) -> tuple[Any, str | None]:
        """Returns (json_or_text, error). Handles token refresh on 401."""
        c = self._cfg()
        base = (c.get("base_url") or "").rstrip("/")
        if not base:
            return None, "ARTEX não configurado (defina a URL nas configurações)."
        token = c.get("token")
        password = c.get("password")

        def call(tok: str | None):
            headers = {"Authorization": f"Bearer {tok}"} if tok else {}
            return httpx.request(method, f"{base}{path}", headers=headers, timeout=_TIMEOUT, **kwargs)

        try:
            with self._lock:
                resp = call(token)
                if resp.status_code == 401 and password:
                    token = self._login(base, password)
                    if not token:
                        return None, "Falha de autenticação no ARTEX (senha incorreta ou setup não concluído)."
                    resp = call(token)
        except httpx.HTTPError as exc:
            return None, f"ARTEX inacessível em {base}: {exc}"
        if resp.status_code == 401:
            return None, "Não autorizado pelo ARTEX. Configure a senha do console nas configurações."
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error", resp.text)
            except ValueError:
                detail = resp.text
            return None, f"ARTEX respondeu {resp.status_code}: {detail}"
        try:
            return resp.json(), None
        except ValueError:
            return resp.text, None

    # ---- high-level operations --------------------------------------------
    def health(self) -> dict:
        c = self._cfg()
        base = (c.get("base_url") or "").rstrip("/")
        if not base:
            return {"ok": False, "configured": False, "error": "sem URL"}
        try:
            r = httpx.get(f"{base}/api/health", timeout=5)
            return {"ok": r.status_code == 200 and r.json().get("ok") is True,
                    "configured": True, "authed": bool(c.get("token"))}
        except (httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "configured": True, "error": str(exc)}

    def create_task(self, description: str, goal: str, seed_first_intent: bool = False) -> dict:
        body = {"description": description, "goal": goal}
        if seed_first_intent:
            body["seed_first_intent"] = True
        data, err = self._request("POST", "/api/tasks", json=body)
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "task": data}

    def get_task(self, task_id: str) -> dict:
        data, err = self._request("GET", f"/api/tasks/{task_id}")
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "task": data}

    def list_tasks(self) -> dict:
        data, err = self._request("GET", "/api/tasks")
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "tasks": data}

    def list_findings(self, task_id: str | None = None) -> dict:
        path = "/api/exploration/findings"
        if task_id:
            path += f"?task={task_id}"
        data, err = self._request("GET", path)
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "findings": data}

    def control_task(self, task_id: str, action: str) -> dict:
        data, err = self._request("POST", f"/api/tasks/{task_id}/control", json={"action": action})
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "result": data}


def register_artex_tools(client: ArtexClient):
    """Register ARTEX tools only when the integration is enabled."""
    @registry.register({"type": "function", "function": {
        "name": "artex_create_task",
        "description": (
            "Cria uma tarefa de pentest autônomo no ARTEX para um alvo AUTORIZADO "
            "(que o usuário possui ou tem permissão por escrito para testar). O ARTEX "
            "planeja e executa com ferramentas reais, respeitando escopo e aprovações. "
            "Informe uma descrição curta e um objetivo claro com o alvo. Retorna o id da tarefa."),
        "parameters": {"type": "object", "properties": {
            "description": {"type": "string", "description": "Nome/descrição curta da tarefa"},
            "goal": {"type": "string", "description": "Objetivo do teste, incluindo o alvo (domínio, IP ou app)"},
            "seed_first_intent": {"type": "boolean", "description": "Começar a executar imediatamente, sem rodada de planejamento (útil em alvos simples/CTF)"},
        }, "required": ["description", "goal"]},
    }})
    def artex_create_task(description: str, goal: str, seed_first_intent: bool = False) -> dict:
        return client.create_task(description, goal, seed_first_intent)

    @registry.register({"type": "function", "function": {
        "name": "artex_task_status",
        "description": "Consulta o estado de uma tarefa do ARTEX (progresso, status, métricas). Use o id retornado por artex_create_task.",
        "parameters": {"type": "object", "properties": {
            "task_id": {"type": "string", "description": "Id da tarefa"},
        }, "required": ["task_id"]},
    }})
    def artex_task_status(task_id: str) -> dict:
        return client.get_task(task_id)

    @registry.register({"type": "function", "function": {
        "name": "artex_list_findings",
        "description": "Lista os achados (vulnerabilidades) do ARTEX. Sem task_id, lista todos; com task_id, só os daquela tarefa. Cada achado traz severidade, status e evidência.",
        "parameters": {"type": "object", "properties": {
            "task_id": {"type": "string", "description": "Opcional: id da tarefa para filtrar"},
        }},
    }})
    def artex_list_findings(task_id: str | None = None) -> dict:
        return client.list_findings(task_id)

    @registry.register({"type": "function", "function": {
        "name": "artex_list_tasks",
        "description": "Lista as tarefas existentes no ARTEX, com id, descrição e status.",
        "parameters": {"type": "object", "properties": {}},
    }})
    def artex_list_tasks() -> dict:
        return client.list_tasks()

    @registry.register({"type": "function", "function": {
        "name": "artex_control_task",
        "description": "Controla uma tarefa do ARTEX: pausar, retomar ou parar. action = pause | resume | stop.",
        "parameters": {"type": "object", "properties": {
            "task_id": {"type": "string"},
            "action": {"type": "string", "enum": ["pause", "resume", "stop"]},
        }, "required": ["task_id", "action"]},
    }})
    def artex_control_task(task_id: str, action: str) -> dict:
        return client.control_task(task_id, action)
