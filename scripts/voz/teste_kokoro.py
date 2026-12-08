"""Gera amostras .wav em pt-BR com o Kokoro-82M, na CPU.

    .venv-voz/bin/python scripts/voz/teste_kokoro.py ["outra frase"]

Saída em logs/voz/.
"""
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro import KModel, KPipeline

REPO = "hexgrad/Kokoro-82M"
SAIDA = Path(__file__).resolve().parents[2] / "logs" / "voz"
FRASE = ("Boa noite, senhor. A luz do quarto está apagada e o ventilador ligado. "
         "Deseja mais alguma coisa antes de dormir?")
# (arquivo, voz, velocidade). bm_george é britânica: experimento fora do idioma dela.
AMOSTRAS = [
    ("pf_dora", "pf_dora", 1.0),
    ("pm_alex", "pm_alex", 1.0),
    ("pm_alex_lento", "pm_alex", 0.9),
    ("pm_santa", "pm_santa", 0.9),
    ("bm_george_experimento", "bm_george", 0.9),
]


def main():
    frase = sys.argv[1] if len(sys.argv) > 1 else FRASE
    SAIDA.mkdir(parents=True, exist_ok=True)
    pipeline = KPipeline(lang_code="p", repo_id=REPO, model=KModel(repo_id=REPO).eval())
    for nome, voz, velocidade in AMOSTRAS:
        inicio = time.perf_counter()
        audio = np.concatenate([r.audio.numpy() for r in pipeline(frase, voice=voz, speed=velocidade)])
        gasto = time.perf_counter() - inicio
        arquivo = SAIDA / f"{nome}.wav"
        sf.write(arquivo, audio, 24000)
        print(f"{arquivo.name}: {len(audio) / 24000:.1f}s de áudio em {gasto:.1f}s")


if __name__ == "__main__":
    main()
