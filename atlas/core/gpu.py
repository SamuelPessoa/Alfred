"""GPU memory through NVML (no nvidia-smi needed) and model placement from Ollama."""
from __future__ import annotations

import ctypes

import httpx


class _Memory(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


_nvml = None


def gpu_status() -> dict:
    global _nvml
    try:
        if _nvml is None:
            library = ctypes.CDLL("libnvidia-ml.so.1")
            if library.nvmlInit_v2() != 0:
                raise OSError("NVML indisponível")
            _nvml = library
        handle, memory, use = ctypes.c_void_p(), _Memory(), _Utilization()
        if (_nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)) != 0
                or _nvml.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)) != 0):
            raise OSError("GPU indisponível")
        load = use.gpu if _nvml.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(use)) == 0 else None
        return {"available": True, "total_mb": memory.total >> 20, "used_mb": memory.used >> 20, "load": load}
    except (OSError, AttributeError):
        return {"available": False, "total_mb": None, "used_mb": None, "load": None}


def model_placement(model_cfg: dict) -> dict | None:
    """How much of the loaded model (weights + context) sits on the GPU."""
    base = model_cfg.get("api_base", "").rstrip("/").removesuffix("/v1")
    try:
        for item in httpx.get(base + "/api/ps", timeout=2).json().get("models", []):
            if item.get("name") == model_cfg.get("served_name") and item.get("size"):
                return {"size_mb": item["size"] >> 20, "gpu_mb": item.get("size_vram", 0) >> 20,
                        "gpu_percent": round(100 * item.get("size_vram", 0) / item["size"])}
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    return None
