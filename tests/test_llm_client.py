import json
import httpx
from openai import OpenAI
from atlas.core.llm_client import LLMClient


def test_images_keep_tool_ids_and_history_and_work_in_review(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    image = tmp_path / "sample.png"
    image.write_bytes(b"test-image")
    client = LLMClient({"model": {"served_name": "test", "api_base": "http://localhost/v1", "vision_capable": True}})
    requests = []
    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "x", "object": "chat.completion", "created": 0, "model": "test", "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})
    client._client = OpenAI(base_url="http://local/v1", api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    history = [{"role": "user", "content": "See"}, {"role": "assistant", "content": "", "tool_calls": [{"id": "call1", "type": "function", "function": {"name": "see_screen", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": "call1", "content": "{}"}]
    client.chat(history, image_path=str(image))
    sent = requests[-1]["messages"]
    assert sent[-2]["tool_call_id"] == "call1"
    assert sent[-1]["role"] == "user"
    assert sent[-1]["content"][1]["type"] == "image_url"
    assert history[-1]["role"] == "tool" and len(history) == 3
    history.append({"role": "user", "content": "saved image", "_image_paths": [str(image)]})
    client.chat(history)
    assert "_image_paths" not in requests[-1]["messages"][-1]
    assert requests[-1]["messages"][-1]["content"][1]["type"] == "image_url"


def test_structured_review_uses_configured_budget_and_no_sdk_retries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = LLMClient({"model": {"served_name": "test", "api_base": "http://localhost/v1", "review_max_tokens": 777}})
    assert client._client.max_retries == 0
    captured = []
    def handle(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "r", "object": "chat.completion", "created": 0, "model": "test", "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"status":"completed","reason":"ok"}'}, "finish_reason": "stop"}]})
    client._client = OpenAI(base_url="http://local/v1", api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    client.chat([{"role": "user", "content": "Review"}], response_format={"type": "json_object"})
    assert captured[0]["response_format"] == {"type": "json_object"}
    assert captured[0]["max_tokens"] == 777 and captured[0]["temperature"] == 0


def test_ollama_tool_continuation_keeps_order_and_user_query(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = LLMClient({'model': {'served_name': 'alfred:latest', 'api_base': 'http://localhost:11434/v1'}})
    sent = []
    def post(url, json, timeout):
        sent.append(json)
        return httpx.Response(200, json={'message': {'role': 'assistant', 'content': 'ok'}, 'done_reason': 'stop'})
    monkeypatch.setattr(httpx, 'post', post)
    history = [
        {'role': 'system', 'content': 'instructions'},
        {'role': 'user', 'content': 'Analise este arquivo'},
        {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c1', 'type': 'function', 'function': {'name': 'read_file', 'arguments': '{"path":"file"}'}}]},
        {'role': 'tool', 'tool_call_id': 'c1', 'content': '{"content":"data"}'},
    ]
    result = client.chat(history)
    roles = [m['role'] for m in sent[0]['messages']]
    assert roles == ['system', 'user', 'assistant', 'tool', 'user']
    assert 'Analise este arquivo' in sent[0]['messages'][-1]['content']
    assert sent[0]['messages'][2]['tool_calls'][0]['function']['arguments'] == {'path': 'file'}
    assert history[-1]['role'] == 'tool'
    assert result.choices[0].message.content == 'ok'


def test_ollama_template_error_recovers_with_bounded_observations(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = LLMClient({'model': {'served_name': 'alfred:latest', 'api_base': 'http://localhost:11434/v1'}})
    sent = []
    def post(url, json, timeout):
        sent.append(json)
        if len(sent) == 1:
            return httpx.Response(500, json={'error': {'message': 'Jinja Exception: No user query found in messages.'}})
        return httpx.Response(200, json={'message': {'role': 'assistant', 'content': 'continue'}, 'done_reason': 'stop'})
    monkeypatch.setattr(httpx, 'post', post)
    history = [
        {'role': 'system', 'content': 'instructions'},
        {'role': 'user', 'content': 'Goal'},
        {'role': 'assistant', 'tool_calls': [{'id': 'c1', 'type': 'function', 'function': {'name': 'read_file', 'arguments': '{}'}}]},
        {'role': 'tool', 'tool_call_id': 'c1', 'content': 'observation'},
    ]
    answer = client.chat(history)
    assert len(sent) == 2
    assert [m['role'] for m in sent[1]['messages']] == ['system', 'user']
    assert 'Goal' in sent[1]['messages'][-1]['content']
    assert 'observation' in sent[1]['messages'][-1]['content']
    assert answer.choices[0].message.content == 'continue'


def test_invalid_model_tool_json_gets_one_corrected_generation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = LLMClient({'model': {'served_name': 'alfred:latest', 'api_base': 'http://localhost:11434/v1'}})
    sent = []
    def post(url, json, timeout):
        sent.append(json)
        if len(sent) == 1:
            return httpx.Response(500, json={'error': 'llama-server returned invalid tool call arguments: unexpected end of JSON input'})
        return httpx.Response(200, json={'message': {'role': 'assistant', 'content': 'ok'}, 'done_reason': 'stop'})
    monkeypatch.setattr(httpx, 'post', post)
    answer = client.chat([{'role': 'user', 'content': 'Inspect'}], tools=[{'type': 'function', 'function': {'name': 'inspect', 'parameters': {'type': 'object'}}}])
    assert len(sent) == 2
    assert sent[1]['messages'][-1]['role'] == 'user'
    assert 'não foi executada' in sent[1]['messages'][-1]['content']
    assert answer.choices[0].message.content == 'ok'
