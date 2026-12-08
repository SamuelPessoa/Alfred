import json
from types import SimpleNamespace as NS

import httpx

from atlas.core.agent import Agent, Stopped
from atlas.core.llm_client import LLMClient
from atlas.tools import file_tools
from atlas.tools.registry import ToolRegistry
from test_agent import Call, ScriptedLLM, register, response, verdict


def make_agent(tmp_path, llm, tools=None, **settings):
    cfg = {"agent": {"retry_delay_seconds": 0, **settings}, "learning": {"trajectories_path": str(tmp_path / "t.jsonl")}}
    return Agent(cfg, llm, tool_registry=tools or ToolRegistry())


def fake_stream(monkeypatch, chunks):
    class Response:
        is_error = False
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def iter_lines(self): return (json.dumps(c) for c in chunks)
    monkeypatch.setattr(httpx, "stream", lambda *args, **kwargs: Response())


def test_ollama_stream_joins_text_and_tool_calls(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake_stream(monkeypatch, [
        {"message": {"content": "Ol"}}, {"message": {"content": "á"}},
        {"message": {"content": "", "tool_calls": [{"function": {"name": "work", "arguments": {"a": 1}}}]}},
        {"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 3},
    ])
    client = LLMClient({"model": {"served_name": "m", "api_base": "http://localhost:11434/v1"}})
    pieces = []
    result = client.chat([{"role": "user", "content": "oi"}], on_delta=lambda kind, text: pieces.append((kind, text)))
    assert [t for k, t in pieces if k == "content"] == ["Ol", "á"]
    assert result.choices[0].message.content == "Olá"
    assert json.loads(result.choices[0].message.tool_calls[0].function.arguments) == {"a": 1}
    assert result.usage.prompt_tokens == 10


def test_cancel_during_stream_stops_without_retry(tmp_path):
    from threading import Event
    cancel, calls, events = Event(), [], []

    class Streaming:
        supports_streaming = True
        def chat(self, messages, tools=None, image_path=None, on_delta=None):
            calls.append(1)
            on_delta("content", "parte")
            cancel.set()
            on_delta("content", "resto")

    make_agent(tmp_path, Streaming()).run_turn("Escreva", on_event=events.append, cancel_event=cancel)
    assert len(calls) == 1
    assert [e["text"] for e in events if e["type"] == "delta"] == ["parte"]
    assert events[-1]["outcome"] == "cancelled"
    assert not issubclass(Stopped, Exception)


def test_review_only_after_actions_or_promises(tmp_path):
    llm = ScriptedLLM([response("Oi!")])
    assert make_agent(tmp_path, llm, review="tools").run("oi") == "Oi!"
    assert len(llm.requests) == 1

    llm = ScriptedLLM([response("Vou fazer isso."), verdict("needs_input")])
    make_agent(tmp_path, llm, review="tools").run("faça")
    assert len(llm.requests) == 2

    tools = ToolRegistry()
    register(tools, lambda: {"ok": True})
    llm = ScriptedLLM([response(calls=[Call("work", {})]), response("Feito."), verdict()])
    make_agent(tmp_path, llm, tools, review="tools").run("faça")
    assert len(llm.requests) == 3


def test_stalled_follow_up_keeps_a_single_system_message(tmp_path):
    llm = ScriptedLLM([response("Explico."), verdict()])
    history = [{"role": "system", "content": "old"}, {"role": "user", "content": "a"},
               {"role": "assistant", "content": "Não consegui avançar: x"}]
    make_agent(tmp_path, llm).run_turn("Por quê?", history=history)
    assert [m["role"] for m in llm.requests[0]["messages"]].count("system") == 1


def test_edit_search_and_partial_read(tmp_path, monkeypatch):
    tools = ToolRegistry()
    monkeypatch.setattr(file_tools, "registry", tools)
    file_tools.register_file_tools(str(tmp_path))
    (tmp_path / "a.py").write_text("um\ndois\ntres\ndois\n")
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("dois")
    (tmp_path / "link.txt").symlink_to(outside)
    assert not tools.dispatch("edit_file", {"path": "a.py", "old_text": "dois", "new_text": "x"})["ok"]
    assert tools.dispatch("edit_file", {"path": "a.py", "old_text": "um\n", "new_text": "zero\n"})["ok"]
    assert tools.dispatch("read_file", {"path": "a.py", "offset": 2, "limit": 2})["content"] == "dois\ntres\n"
    found = tools.dispatch("search_files", {"query": "DOIS"})["matches"]
    assert [(m["path"], m["line"]) for m in found] == [("a.py", 2), ("a.py", 4)]
