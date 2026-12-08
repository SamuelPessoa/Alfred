"""
Transmissão contínua da tela.

Diferente da ferramenta see_screen (que o modelo chama pontualmente pra
"olhar" antes de decidir algo), isto é um loop de fundo que captura a
tela periodicamente e publica cada frame no screen_events bus — é o que
alimenta a visualização ao vivo na interface web ("ver o que ele está
fazendo"), independente de o agente estar ou não com uma tarefa rodando.
"""
from __future__ import annotations

import asyncio
import base64
import io
import threading
import time

import mss
from PIL import Image

from atlas.web.events import screen_events


class ScreenStreamer:
    def __init__(self, fps: float = 1.0, max_width: int = 1000, quality: int = 55, monitor_index: int = 0):
        self.interval = 1.0 / max(fps, 0.1)
        self.max_width = max_width
        self.quality = quality
        self.monitor_index = monitor_index
        self._running = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._running.is_set()

    def start(self) -> None:
        if self.is_running:
            return
        self._running.set()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running.clear()

    def _loop(self) -> None:
        with mss.mss() as sct:
            monitor = sct.monitors[self.monitor_index]
            while self.is_running:
                t0 = time.time()
                try:
                    shot = sct.grab(monitor)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    if img.width > self.max_width:
                        ratio = self.max_width / img.width
                        img = img.resize((self.max_width, int(img.height * ratio)))
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=self.quality)
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    screen_events.publish({"type": "frame", "data": b64, "ts": time.time()})
                except Exception as exc:
                    screen_events.publish({"type": "error", "message": str(exc)})
                elapsed = time.time() - t0
                time.sleep(max(0.0, self.interval - elapsed))


streamer = ScreenStreamer()
