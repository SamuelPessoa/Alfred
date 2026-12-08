"""
Transcrição de voz local via faster-whisper (CTranslate2 — roda bem em
CPU, mais rápido ainda com GPU). O modelo só é carregado na primeira
transcrição (lazy), não no boot do servidor — assim subir a interface
web continua rápido mesmo se o Whisper nunca for usado na sessão.
"""
from __future__ import annotations

import threading

_models = {}
_model_lock = threading.Lock()


def _load_cublas12() -> None:
    """CTranslate2 4.x é compilado para CUDA 12 e procura libcublas.so.12,
    mas o venv de voz traz o CUDA 13 do PyTorch. O pacote pip
    nvidia-cublas-cu12 fornece a lib; carregá-la aqui evita depender de
    LD_LIBRARY_PATH em quem sobe o serviço."""
    import ctypes
    from pathlib import Path
    try:
        import nvidia.cublas
    except ImportError:
        return
    for folder in nvidia.cublas.__path__:
        for name in ("libcublasLt.so.12", "libcublas.so.12"):
            lib = Path(folder) / "lib" / name
            if lib.exists():
                ctypes.CDLL(str(lib), mode=ctypes.RTLD_GLOBAL)


def _get_model(model_size: str, device: str, compute_type: str):
    key = (model_size, device, compute_type)
    with _model_lock:
        if key not in _models:
            if device != "cpu":
                _load_cublas12()
            from faster_whisper import WhisperModel
            _models.clear()  # keep only the selected model resident
            _models[key] = WhisperModel(model_size, device=device, compute_type=compute_type)
        return _models[key]


def transcribe(
    audio_path: str,
    model_size: str = "small",
    device: str = "cpu",
    compute_type: str = "int8",
    language: str = "pt",
) -> str:
    model = _get_model(model_size, device, compute_type)
    segments, _info = model.transcribe(audio_path, language=language, vad_filter=True)
    return " ".join(seg.text.strip() for seg in segments).strip()
