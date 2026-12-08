import json
import datetime as dt
from threading import Event

import pytest
from fastapi.testclient import TestClient

from atlas.web import app as web
from atlas.core.agent import Agent
from atlas.tools.registry import ToolRegistry
from test_agent import Call, ScriptedLLM, register, response, verdict


class MemoryChatStore:
    def __init__(self):
        self.conversations = {}
        self.messages = {}

    def create_conversation(self, title="Nova conversa"):
        key = max(self.conversations, default=0) + 1
        self.conversations[key] = {"id": key, "title": title, "created_at": dt.datetime.utcnow()}
        self.messages[key] = []
        return key

    def list_conversations(self): return list(self.conversations.values())
    def checkpoint_identity(self, key):
        if key not in self.conversations: raise KeyError(key)
        return f"test-conversation-{key}-{self.conversations[key]['created_at'].timestamp()}", self.conversations[key]["created_at"]
    def get_messages(self, key): return list(self.messages[key])
    def add_message(self, key, role, content): self.messages[key].append({"role": role, "content": content})
    def maybe_set_title(self, key, text): self.conversations[key]["title"] = text[:60]
    def delete_conversation(self, key):
        del self.conversations[key]
        del self.messages[key]


@pytest.fixture
def web_client(tmp_path, monkeypatch):
    store = MemoryChatStore()
    tools = ToolRegistry()
    llm = ScriptedLLM([response("Olá!"), verdict(), response("Lembro da conversa."), verdict()])
    agent = Agent({"agent": {"retry_delay_seconds": 0}, "learning": {"trajectories_path": str(tmp_path / "runs.jsonl")}}, llm, tool_registry=tools)
    monkeypatch.setattr(web, "bootstrap_agent", lambda: (agent, store))
    monkeypatch.setattr(web, "HISTORY_DIR", tmp_path / "histories")
    monkeypatch.setattr(web, "_raw_histories", {})
    monkeypatch.setattr(web, "_busy", False)
    monkeypatch.setattr(web, "_active_conversation_id", None)
    monkeypatch.setattr(web, "_cancel_event", Event())
    with TestClient(web.app) as client:
        yield client, agent, tools, llm


def url(path): return f"{path}?token={web.token}"


def receive_until_idle(ws):
    events = []
    for _ in range(40):
        event = ws.receive_json()
        events.append(event)
        if event["type"] == "worker_idle": return events
    raise AssertionError("worker never released task")


def test_web_roundtrip_checkpoint_reload_and_auth(web_client):
    client, agent, tools, llm = web_client
    assert client.get("/api/status").status_code == 401
    cid = client.post(url("/api/conversations")).json()["id"]
    with client.websocket_connect(url("/ws/events")) as ws:
        assert client.post(url("/api/task"), data={"task": "Oi", "conversation_id": cid}).json()["ok"]
        events = receive_until_idle(ws)
        assert next(e for e in events if e["type"] == "final")["outcome"] == "success"
        assert client.get(url("/api/status")).json()["busy"] is False
        saved = web.HISTORY_DIR / f"{web._chat_store.checkpoint_identity(cid)[0]}.json"
        assert saved.exists()
        assert json.loads(saved.read_text())[-1]["content"] == "Olá!"
        web._raw_histories.clear()  # simulate loss of process-local history
        assert client.post(url("/api/task"), data={"task": "Continue", "conversation_id": cid}).json()["ok"]
        receive_until_idle(ws)
        assert any(m.get("content") == "Olá!" for m in llm.requests[2]["messages"])
    assert len(client.get(url(f"/api/conversations/{cid}/messages")).json()["messages"]) == 4
    assert client.delete(url(f"/api/conversations/{cid}")).json()["ok"]
    assert not saved.exists()


def test_cancel_endpoint_and_busy_guard(web_client):
    client, agent, tools, llm = web_client
    started, release = Event(), Event()
    def work():
        started.set()
        assert release.wait(5)
        return {"ok": True}
    register(tools, work)
    agent.llm = ScriptedLLM([response(calls=[Call("work", {})])])
    cid = client.post(url("/api/conversations")).json()["id"]
    with client.websocket_connect(url("/ws/events")) as ws:
        client.post(url("/api/task"), data={"task": "Faça", "conversation_id": cid})
        try:
            assert started.wait(5)
            assert client.get(url("/api/status")).json()["conversation_id"] == cid
            assert not client.post(url("/api/task"), data={"task": "Outra", "conversation_id": cid}).json()["ok"]
            assert client.delete(url(f"/api/conversations/{cid}")).status_code == 409
            assert client.post(url("/api/task/cancel")).json()["ok"]
        finally:
            release.set()
        events = receive_until_idle(ws)
        assert next(e for e in events if e["type"] == "final")["outcome"] == "cancelled"
    assert not client.post(url("/api/task/cancel")).json()["ok"]


def test_disconnected_socket_releases_idle_subscription(monkeypatch):
    import asyncio
    from atlas.web.events import EventBus
    bus = EventBus()
    monkeypatch.setattr(web, 'agent_events', bus)
    class DisconnectedSocket:
        query_params = {'token': web.token}
        async def accept(self): pass
        async def receive(self): return {'type': 'websocket.disconnect'}
        async def send_text(self, text): raise AssertionError('No events expected')
    async def check():
        bus.bind_loop(asyncio.get_running_loop())
        await asyncio.wait_for(web.ws_events(DisconnectedSocket()), timeout=1)
        assert not bus._subscribers
    asyncio.run(check())


def test_new_chat_ignores_legacy_history_with_reused_number(web_client):
    client, agent, tools, llm = web_client
    cid = client.post(url('/api/conversations')).json()['id']
    web.HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    (web.HISTORY_DIR / f'{cid}.json').write_text(json.dumps([
        {'role': 'system', 'content': 'old'},
        {'role': 'user', 'content': 'Unfinished goal from another chat'},
    ]))
    with client.websocket_connect(url('/ws/events')) as ws:
        assert client.post(url('/api/task'), data={'task': 'New goal', 'conversation_id': cid}).json()['ok']
        receive_until_idle(ws)
    request = json.dumps(llm.requests[0]['messages'])
    assert 'New goal' in request
    assert 'Unfinished goal from another chat' not in request
    identity, _ = web._chat_store.checkpoint_identity(cid)
    assert (web.HISTORY_DIR / f'{identity}.json').exists()


def test_unknown_conversation_is_rejected(web_client):
    client, agent, tools, llm = web_client
    response = client.post(url('/api/task'), data={'task': 'New goal', 'conversation_id': 999})
    assert response.status_code == 404
    assert llm.requests == []


def test_cancel_during_socket_cleanup_stays_inside_its_scope(monkeypatch):
    import anyio
    from atlas.web.events import EventBus

    class Socket:
        query_params = {'token': web.token}
        async def accept(self): pass
        async def receive(self): return {'type': 'websocket.disconnect'}
        async def send_text(self, text): pass

    async def check():
        scope = anyio.CancelScope()
        class Bus(EventBus):
            def unsubscribe(self, queue):
                super().unsubscribe(queue)
                scope.cancel()  # the server cancels while the handler is cleaning up
        monkeypatch.setattr(web, 'agent_events', Bus())
        with scope:
            await web.ws_events(Socket())

    anyio.run(check)
