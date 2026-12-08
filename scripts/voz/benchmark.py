"""Mede Kokoro (CPU x GPU), VRAM com o LLM carregado e faster-whisper na CPU.

    .venv-voz/bin/python scripts/voz/benchmark.py

Precisa das amostras geradas por teste_kokoro.py e do Ollama no ar.
"""
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

import httpx
import torch
from kokoro import KModel, KPipeline

from atlas.audio.whisper_stt import _get_model
from atlas.config import load_config
from atlas.core.gpu import gpu_status, model_placement

REPO = "hexgrad/Kokoro-82M"
FRASE = ("Boa noite, senhor. A luz do quarto está apagada e o ventilador ligado. "
         "Deseja mais alguma coisa antes de dormir?")


def vram():
    return f"{gpu_status()['used_mb']} MB"


def kokoro(device):
    pipeline = KPipeline(lang_code="p", repo_id=REPO, model=KModel(repo_id=REPO).to(device).eval())

    def gerar(velocidade):
        inicio = time.perf_counter()
        for r in pipeline(FRASE, voice="pm_alex", speed=velocidade):
            r.audio.cpu()
        return time.perf_counter() - inicio

    print(f"Kokoro {device}: primeira geração {gerar(1.0):.2f}s")
    tempos = {1.0: [], 0.9: []}
    for _ in range(5):  # alternadas, para ruído da máquina afetar as duas igualmente
        for v in tempos:
            tempos[v].append(gerar(v))
    for v, t in tempos.items():
        print(f"Kokoro {device} velocidade {v}: mediana {statistics.median(t):.2f}s (min {min(t):.2f}, max {max(t):.2f})")
    return pipeline


def main():
    cfg = load_config()
    modelo = cfg["model"]
    base = modelo["api_base"].rstrip("/").removesuffix("/v1")
    kokoro("cpu")
    print("VRAM antes do LLM:", vram())
    r = httpx.post(base + "/api/chat", timeout=120, json={
        "model": modelo["served_name"], "stream": False, "think": False, "keep_alive": "5m",
        "options": {"num_ctx": modelo["context_tokens"]},
        "messages": [{"role": "user", "content": "Diga apenas: pronto."}]})
    r.raise_for_status()
    print("VRAM com o LLM:", vram(), model_placement(modelo))
    if torch.cuda.is_available():
        _pipeline = kokoro("cuda")
        print("VRAM com LLM + Kokoro:", vram(), model_placement(modelo))

    inicio = time.perf_counter()
    whisper = _get_model("small", "cpu", "int8")
    print(f"Whisper small: carga {time.perf_counter() - inicio:.2f}s")
    for nome in ("pm_alex", "pf_dora"):
        arquivo = RAIZ / "logs" / "voz" / f"{nome}.wav"
        tempos = []
        for _ in range(3):
            inicio = time.perf_counter()
            segmentos, info = whisper.transcribe(str(arquivo), language="pt", vad_filter=True)
            texto = " ".join(s.text.strip() for s in segmentos)
            tempos.append(time.perf_counter() - inicio)
        print(f"Whisper {nome}: {info.duration:.1f}s de áudio, mediana {statistics.median(tempos):.2f}s\n  -> {texto}")


if __name__ == "__main__":
    main()
