"""Mede prefill e geração (tok/s) do modelo servido pelo Ollama.

    .venv/bin/python scripts/bench_llm.py

Use antes e depois de mexer em clocks, limite de energia ou motor de
inferência. Referência (RTX 4060, Qwen3.5 4B Q4_K_M, 30/11/2026):
geração ~72 tok/s, prefill ~2760 tok/s com ~16k tokens de prompt.
"""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from atlas.config import load_config  # noqa: E402

cfg = load_config()["model"]
BASE = cfg["api_base"].removesuffix("/v1").rstrip("/")


def run(prompt, n):
    body = {"model": cfg["served_name"], "messages": [{"role": "user", "content": prompt}],
            "stream": False, "think": False,
            "options": {"num_predict": n, "num_ctx": cfg.get("context_tokens", 32768), "temperature": 0}}
    req = urllib.request.Request(BASE + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=600))
    return (r["prompt_eval_count"], r["prompt_eval_count"] / (r["prompt_eval_duration"] / 1e9),
            r["eval_count"] / (r["eval_duration"] / 1e9))


run("Oi", 8)  # aquece e carrega o modelo
_, _, decode = run("Escreva uma história curta sobre um robô.", 300)
tokens, prefill, decode_long = run("Linha de log do agente: executou ls e obteve vários arquivos. " * 900
                                   + "\nResuma em uma frase.", 100)
print(f"geração (contexto curto): {decode:.1f} tok/s")
print(f"prefill ({tokens} tokens):  {prefill:.0f} tok/s")
print(f"geração (contexto longo): {decode_long:.1f} tok/s")
