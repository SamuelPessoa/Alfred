"""
Grava cada execução do agente como uma trajetória em JSONL — mesmo
formato de dado usado no dataset de treino do Atlas. Isso é o que
alimenta train_lora.py quando dá acúmulo suficiente de exemplos.
"""
from __future__ import annotations

import json
import os
import time


class TrajectoryLogger:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    def log(self, task: str, steps: list[dict], outcome: str):
        record = {
            "timestamp": time.time(),
            "task": task,
            "steps": steps,
            "outcome": outcome,
        }
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def count(self) -> int:
        if not os.path.exists(self.path):
            return 0
        with open(self.path, "r", encoding="utf-8") as f:
            return sum(1 for _ in f)
