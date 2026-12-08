"""Lightweight metrics collector for LLM throughput.

Stores recent tokens/sec samples so the UI can show an average.
"""
from __future__ import annotations

from collections import deque
from threading import Lock
from typing import Deque


class Metrics:
    def __init__(self, maxlen: int = 64):
        self._samples: Deque[float] = deque(maxlen=maxlen)
        self._lock = Lock()

    def record(self, tokens: float, duration_s: float) -> None:
        if duration_s <= 0:
            return
        tps = tokens / duration_s
        with self._lock:
            self._samples.append(tps)

    def average_tps(self) -> float:
        with self._lock:
            if not self._samples:
                return 0.0
            return sum(self._samples) / len(self._samples)


# global metrics instance
metrics = Metrics()
