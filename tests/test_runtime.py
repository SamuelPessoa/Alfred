import json
from atlas.core.runtime import compact_context, observation
from atlas.tools.registry import ToolRegistry


def test_context_compaction_preserves_task_plan_and_tool_pairs():
    messages = [{"role": "system", "content": "system"}, {"role": "user", "content": "important goal"}]
    for n in range(12):
        messages += [{"role": "assistant", "tool_calls": [{"id": str(n)}]},
                     {"role": "tool", "tool_call_id": str(n), "content": "x" * 1000}]
    compacted = compact_context(messages, 5000, "important goal", [{"description": "check", "status": "pending"}])
    assert len(json.dumps(compacted)) < len(json.dumps(messages))
    assert "important goal" in compacted[1]["content"] and "pending" in compacted[1]["content"]
    ids = {c["id"] for m in compacted for c in m.get("tool_calls", [])}
    assert {m["tool_call_id"] for m in compacted if m["role"] == "tool"} == ids
    assert len(messages) == 26


def test_large_observation_is_valid_json_with_exit_status_and_tail():
    raw = observation({"exit_code": 1, "stdout": "x" * 20000 + "important failure"}, 6000)
    parsed = json.loads(raw)
    assert parsed["exit_code"] == 1 and parsed["truncated"]
    assert "important failure" in parsed["tail"]
    assert len(raw) < 6500


def test_registry_registration_is_idempotent_and_copies_schemas():
    tools = ToolRegistry()
    schema = {"function": {"name": "test", "parameters": {"type": "object"}}}
    tools.register(schema)(lambda: "old")
    tools.register(schema)(lambda: "new")
    assert len(tools.schemas) == 1 and tools.dispatch("test", {}) == "new"
    tools.schemas[0]["function"]["name"] = "mutated"
    assert tools.schemas[0]["function"]["name"] == "test"
    assert tools.schemas[0]["type"] == "function"
    assert tools.dispatch("missing", {})["ok"] is False
    assert tools.dispatch("test", [])["ok"] is False
