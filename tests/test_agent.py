import json
from copy import deepcopy
from threading import Event
from types import SimpleNamespace as NS

import pytest

from atlas.core.agent import Agent
from atlas.core.runtime import compact_context, summarized_context
from atlas.config import load_config
from atlas.tools.registry import ToolRegistry


class Call:
    def __init__(self, name, args, call_id="call_1"):
        self.id = call_id
        self.function = NS(name=name, arguments=args if isinstance(args, str) else json.dumps(args))

    def model_dump(self):
        return {"id": self.id, "type": "function", "function": vars(self.function)}


def response(text="", calls=None, finish="stop"):
    return NS(choices=[NS(message=NS(content=text, tool_calls=calls), finish_reason=finish)])


def verdict(status="completed", reason="Verificado"):
    return response(json.dumps({"status": status, "reason": reason}))


class ScriptedLLM:
    vision_capable = True

    def __init__(self, script):
        self.script = iter(script)
        self.requests = []

    def chat(self, messages, tools=None, image_path=None):
        self.requests.append({"messages": deepcopy(messages), "tools": tools, "image_path": image_path})
        item = next(self.script)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def setup(tmp_path):
    def make(script, **settings):
        cfg = {"agent": {"max_steps_per_task": 20, "retry_delay_seconds": 0, **settings},
               "learning": {"trajectories_path": str(tmp_path / "trajectory.jsonl")}}
        tools = ToolRegistry()
        llm = ScriptedLLM(script)
        agent = Agent(cfg, llm, tool_registry=tools)
        events = []
        return agent, tools, llm, events
    return make


def register(tools, fn, name="work"):
    tools.register({"type": "function", "function": {"name": name, "parameters": {"type": "object"}}})(fn)


def outcome(events):
    return next(e["outcome"] for e in reversed(events) if e["type"] == "task_finished")


def test_promising_to_work_does_not_finish_task(setup):
    agent, tools, llm, events = setup([
        response("Vou corrigir isso."), verdict("continue", "Ainda não executou"),
        response(calls=[Call("work", {})]), response("Corrigido e testado."), verdict(),
    ])
    calls = []
    register(tools, lambda: calls.append(1) or {"passed": True})
    answer, history = agent.run_turn("Corrija o bug", on_event=events.append)
    assert calls == [1]
    assert answer == "Corrigido e testado."
    assert outcome(events) == "success"
    assert len([e for e in events if e["type"] == "final"]) == 1
    assert history[-1]["content"] == answer
    record = json.loads(open(agent.logger.path).readline())
    assert record["outcome"] == "success" and record["steps"][-1]["type"] == "final"


def test_failure_is_observed_then_corrected(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call("work", {"fixed": False}, "c1")]),
        response(calls=[Call("work", {"fixed": True}, "c2")]),
        response("Testes passaram."), verdict(),
    ])
    register(tools, lambda fixed: {"exit_code": 0 if fixed else 1, "passed": fixed})
    agent.run_turn("Corrija e teste", on_event=events.append)
    assert '"exit_code": 1' in llm.requests[1]["messages"][-1]["content"]
    assert outcome(events) == "success"


def test_malformed_or_non_object_arguments_never_execute(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call("work", '{"command":"delete"', "bad1"), Call("work", '[]', "bad2")]),
        response(calls=[Call("work", {}, "good")]), response("Feito"), verdict(),
    ])
    calls = []
    register(tools, lambda: calls.append(1) or {"ok": True})
    _, history = agent.run_turn("Faça", on_event=events.append)
    assert calls == [1]
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ["bad1", "bad2", "good"]
    assert json.loads(history[3]["content"])["ok"] is False


def test_truncated_tool_output_is_not_executed(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call("work", {})], finish="length"),
        response(calls=[Call("work", {})]), response("Feito"), verdict(),
    ])
    calls = []
    register(tools, lambda: calls.append(1) or {"ok": True})
    agent.run_turn("Faça")
    assert calls == [1]


def test_pending_plan_prevents_success(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call("update_plan", {"steps": [{"description": "Testar", "status": "pending"}]})]),
        response("Feito"), verdict(),
        response(calls=[Call("update_plan", {"steps": [{"description": "Testar", "status": "completed"}]})]),
        response("Feito e verificado"), verdict(),
    ])
    agent.run_turn("Execute", on_event=events.append)
    assert len([e for e in events if e["type"] == "verification_result"]) == 2
    assert outcome(events) == "success"
    assert any("etapas pendentes" in m.get("content", "") for m in llm.requests[3]["messages"])


def test_repeated_failures_replan_then_stop_without_success(setup):
    agent, tools, llm, events = setup([response(calls=[Call("work", {})])] * 4, max_stalled_steps=4)
    register(tools, lambda: {"error": "unavailable"})
    _, history = agent.run_turn("Faça", on_event=events.append)
    assert outcome(events) == "stalled"
    assert any(e["type"] == "replanning" for e in events)
    assert history[-1]["role"] == "assistant"


def test_unlimited_steps_continue_past_old_forty_step_limit(setup):
    script = [response(calls=[Call("work", {"n": n}, f"c{n}")]) for n in range(45)]
    agent, tools, llm, events = setup(script + [response("Completo"), verdict()], max_steps_per_task=0)
    register(tools, lambda n: {"result": n})
    agent.run_turn("Execute 45 etapas", on_event=events.append)
    assert outcome(events) == "success"
    assert len(llm.requests) == 47


def test_cancel_completes_protocol_without_running_remaining_tools(setup):
    cancelled = Event()
    agent, tools, llm, events = setup([response(calls=[Call("work", {}, "c1"), Call("work", {}, "c2")])])
    calls = []
    def work():
        calls.append(1)
        cancelled.set()
        return {"ok": True}
    register(tools, work)
    _, history = agent.run_turn("Faça", cancel_event=cancelled, on_event=events.append)
    assert calls == [1]
    assert outcome(events) == "cancelled"
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ["c1", "c2"]


def test_retry_does_not_repeat_tool_side_effects(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call("work", {})]), RuntimeError("offline"), response("Feito"), verdict(),
    ])
    calls = []
    register(tools, lambda: calls.append(1) or {"ok": True})
    agent.run_turn("Faça", on_event=events.append)
    assert calls == [1]
    assert any(e["type"] == "retry" for e in events)


@pytest.mark.parametrize("status", ["needs_input", "blocked"])
def test_real_blockers_are_not_success(setup, status):
    agent, tools, llm, events = setup([response("Preciso de uma credencial."), verdict(status)])
    agent.run_turn("Consulte a conta", on_event=events.append)
    assert outcome(events) == status


def test_informational_answer_needs_no_tools(setup):
    agent, tools, llm, events = setup([response("Olá!"), verdict()])
    assert agent.run("Oi") == "Olá!"


def test_invalid_review_cannot_mark_success(setup):
    agent, tools, llm, events = setup([response("Feito"), response("não JSON")] * 2, max_stalled_steps=2)
    agent.run_turn("Execute", on_event=events.append)
    assert outcome(events) == "error"
    assert len(llm.requests) == 2  # Invalid review must not trigger unrelated tools.


def test_long_tool_history_stays_below_model_input_budget():
    cfg = load_config()
    llm = NS(context_tokens=cfg["model"]["context_tokens"], max_tokens=cfg["model"]["max_tokens"])
    schemas = [{"type": "function", "function": {"name": "work"}}]
    agent = Agent({**cfg, "learning": {"trajectories_path": "unused.jsonl"}}, llm, tool_registry=ToolRegistry())
    assert agent.context_limit(schemas) / 3 + llm.max_tokens < llm.context_tokens
    budget = 16000
    messages = [{"role": "system", "content": "Instructions"}]
    for index in range(12):
        messages.append({"role": "user", "content": f"Inspect step {index}"})
        messages.append({"role": "assistant", "tool_calls": [{"id": f"step-{index}"}]})
        messages.append({"role": "tool", "tool_call_id": f"step-{index}", "content": "result " * 900})
    view = compact_context(messages, budget, "Current objective", [])
    assert len(json.dumps(view, ensure_ascii=False)) <= budget
    assert "Current objective" in json.dumps(view)
    assert view[-1]["role"] == "tool"


def test_memory_and_checkpoint_outages_do_not_discard_result(setup):
    agent, tools, llm, events = setup([response("Olá!"), verdict()])
    def fail(*args, **kwargs): raise RuntimeError("storage offline")
    agent.memory = NS(retrieve_facts=fail, retrieve_similar_episodes=fail, add_episode=fail)
    answer, _ = agent.run_turn("Oi", on_event=events.append, on_checkpoint=fail)
    assert answer == "Olá!" and outcome(events) == "success"


def test_history_is_not_mutated_and_images_reach_completion_review(setup):
    original = [{"role": "system", "content": "old"}, {"role": "user", "content": "Olá"}]
    saved = deepcopy(original)
    agent, tools, llm, events = setup([response("Uma imagem"), verdict()])
    checkpoints = []
    _, history = agent.run_turn("Analise", history=original, attachment_paths=["test.png"], on_checkpoint=checkpoints.append)
    assert original == saved
    assert llm.requests[0]["messages"][-1]["_image_paths"] == ["test.png"]
    assert any(m.get("_image_paths") == ["test.png"] for m in llm.requests[1]["messages"])
    assert checkpoints[-1] == history


def test_step_limit_and_exhausted_retries_are_not_success(setup):
    agent, tools, llm, events = setup([response(calls=[Call("work", {})])], max_steps_per_task=1)
    register(tools, lambda: {"ok": True})
    agent.run_turn("Faça", on_event=events.append)
    assert outcome(events) == "step_limit"
    agent, tools, llm, events = setup([RuntimeError("offline")] * 3)
    _, history = agent.run_turn("Faça", on_event=events.append)
    assert outcome(events) == "error" and history[-1]["role"] == "assistant"


def test_deadline_never_runs_a_tool_after_expiry(setup, monkeypatch):
    import atlas.core.agent as module
    clock = [0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    agent, tools, llm, events = setup([response(calls=[Call('work', {})])], task_timeout_seconds=1)
    original = llm.chat
    def delayed(*args, **kwargs):
        reply = original(*args, **kwargs)
        clock[0] = 2
        return reply
    llm.chat = delayed
    calls = []
    register(tools, lambda: calls.append(1))
    agent.run_turn('Faça', on_event=events.append)
    assert outcome(events) == 'timeout' and not calls


def test_screenshot_observation_remains_available_to_next_call_and_review(setup):
    agent, tools, llm, events = setup([
        response(calls=[Call('see_screen', {})]), response('Conferido na tela.'), verdict(),
    ])
    register(tools, lambda: {'image_path': 'screen.png'}, 'see_screen')
    _, history = agent.run_turn('Confira a tela')
    for request in llm.requests[1:]:
        assert any(m.get('_image_paths') == ['screen.png'] for m in request['messages'])
    assert next(m for m in history if m['role'] == 'tool')['tool_call_id'] == 'call_1'


def test_new_chat_does_not_retrieve_other_chat_episodes(setup):
    agent, tools, llm, events = setup([response("ok"), verdict()])
    calls = []
    agent.memory = NS(retrieve_facts=lambda task: [],
                      retrieve_similar_episodes=lambda task: calls.append(task) or ["Continue deleting old project"],
                      add_episode=lambda *a, **k: None)
    assert agent.run("Responda ok") == "ok"
    assert calls == []
    assert "Continue deleting old project" not in json.dumps(llm.requests)


def test_repeated_empty_search_is_not_sent_again_and_explains_failure(setup):
    agent, tools, llm, events = setup([response(calls=[Call("web_search", {"query": "site"}, f"c{i}")]) for i in range(8)],
                                      max_stalled_steps=4)
    calls = []
    def search(query):
        calls.append(query)
        return {"ok": False, "error": "A pesquisa não retornou resultados."}
    register(tools, search, "web_search")
    answer, _ = agent.run_turn("Pesquise", on_event=events.append)
    assert calls == ["site"]
    assert "web_search" in answer and "não retornou resultados" in answer
    assert outcome(events) == "stalled"


def test_new_question_after_stall_receives_previous_error_context(setup):
    agent, tools, llm, events = setup([response("A busca anterior não retornou resultados."), verdict()])
    history = [{"role": "system", "content": "old"},
               {"role": "user", "content": "Pesquise"},
               {"role": "tool", "tool_call_id": "c1", "content": '{"ok": false, "error": "A pesquisa não retornou resultados."}'},
               {"role": "assistant", "content": "Não concluí o objetivo: as últimas tentativas não trouxeram progresso."}]
    answer, _ = agent.run_turn("Por que parou?", history=history, on_event=events.append)
    assert answer == "A busca anterior não retornou resultados."
    assert any("Última falha observada" in m.get("content", "") for m in llm.requests[0]["messages"])
    assert outcome(events) == "success"


def test_folder_access_block_stops_other_tools_and_explains_action(setup):
    agent, tools, llm, events = setup([response(calls=[Call('rea_inspect', {'path': '/tmp/example.apk'}, 'c1'),
                                                      Call('work', {}, 'c2')])])
    actions = []
    register(tools, lambda path: {'ok': False, 'error': 'Caminho fora da pasta ativa.',
                                  'requires_folder_access': True, 'requested_folder': '/tmp'}, 'rea_inspect')
    register(tools, lambda: actions.append(1) or {'ok': True}, 'work')
    answer, history = agent.run_turn('Analise o APK', on_event=events.append)
    assert actions == []
    assert 'Abrir pasta' in answer and '/tmp' in answer
    assert outcome(events) == 'needs_input'
    assert [m['tool_call_id'] for m in history if m['role'] == 'tool'] == ['c1', 'c2']


def long_history():
    history = [{"role": "system", "content": "old"}]
    for index in range(10):
        history.append({"role": "user", "content": f"Pedido {index} " + "x" * 900})
        history.append({"role": "assistant", "content": f"Feito {index}"})
    return history


def test_full_context_is_summarized_once_and_reused_after_reload(setup):
    agent, tools, llm, events = setup([response("PARCIAL"), response("RESUMO UM"), response("Olá"), verdict()],
                                      context_max_chars=8000)
    _, history = agent.run_turn("Primeiro", history=long_history())
    assert "Pedido 0" in llm.requests[0]["messages"][1]["content"]
    # Large histories are folded in chunks, each building on the previous one.
    assert "PARCIAL" in llm.requests[1]["messages"][1]["content"]
    sent = llm.requests[2]["messages"]
    assert "RESUMO UM" in sent[1]["content"] and "Feito 0" not in json.dumps(sent)
    assert "Pedido 0" in sent[1]["content"]  # the first request is always kept verbatim
    assert "_context_summary" not in sent[0]
    assert len(json.dumps(sent, ensure_ascii=False)) <= 8000
    # The full transcript is kept; the summary survives a JSON checkpoint.
    assert any("Pedido 0" in str(m["content"]) for m in history)
    history = json.loads(json.dumps(history))
    agent.llm = again = ScriptedLLM([response("Certo"), verdict()])
    agent.run_turn("Segundo", history=history)
    assert "RESUMO UM" in again.requests[0]["messages"][1]["content"]


@pytest.mark.parametrize("bad", [response(""), response("pela metade", finish="length"), RuntimeError("offline")])
def test_failed_summary_falls_back_to_mechanical_cut(setup, bad):
    attempts = 1
    agent, tools, llm, events = setup([bad, response("Olá"), verdict()],
                                      context_max_chars=8000, llm_retry_attempts=attempts)
    _, history = agent.run_turn("Primeiro", history=long_history(), on_event=events.append)
    assert outcome(events) == "success"
    assert "Histórico anterior (parcial)" in llm.requests[1]["messages"][1]["content"]
    assert "_context_summary" not in history[0]
    assert any(e["type"] == "warning" for e in events)


def test_summary_cannot_rewrite_requests_or_tool_outcomes():
    messages = [{"role": "system", "content": "s"},
                {"role": "user", "content": "Nunca apague a tabela clientes"},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "a", "function": {"name": "run_shell", "arguments": '{"cmd":"psql -f migra.sql"}'}}]},
                {"role": "tool", "tool_call_id": "a", "content": '{"exit_code": 1}'},
                {"role": "user", "content": "[Revisão de conclusão] interno"}]
    messages += [{"role": "user", "content": f"Detalhe {i} " + "z" * 500} for i in range(6)]
    messages += [{"role": "assistant", "content": "y" * 1500} for _ in range(8)]
    view = summarized_context(messages, 8000, "Seguir", [], lambda request: "A migração foi aplicada.")
    block = view[1]["content"]
    assert "Nunca apague a tabela clientes" in block
    assert 'psql -f migra.sql"} -> FALHOU' in block
    assert "interno" not in block and "pode conter erros" in block
    assert len(json.dumps(view, ensure_ascii=False)) <= 8000
