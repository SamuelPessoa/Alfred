"""
Barramento de eventos.

O agente roda numa thread separada (é código síncrono). Este barramento
permite que essa thread publique eventos ("tool_call", "final", etc.) e
que qualquer número de clientes WebSocket conectados os recebam em tempo
real, via asyncio.Queue por cliente.
"""
from __future__ import annotations

import asyncio
import json


class EventBus:
    def __init__(self):
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Precisa ser chamado uma vez, a partir do loop asyncio principal
        (dentro do startup do FastAPI), pra permitir publish() vindo de
        threads externas."""
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict) -> None:
        """Thread-safe: pode ser chamado tanto da thread do agente quanto
        do próprio loop asyncio."""
        payload = json.dumps(event, ensure_ascii=False, default=str)
        if self._loop is None:
            return
        for q in list(self._subscribers):
            self._loop.call_soon_threadsafe(q.put_nowait, payload)


agent_events = EventBus()
