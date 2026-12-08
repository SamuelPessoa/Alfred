"""
Controle de mouse/teclado (clicar, digitar). Só é registrado se
config.yaml -> agent.allow_screen_control = true, porque dar a um agente
autônomo controle direto do mouse/teclado é um risco real — ele pode
clicar em qualquer coisa na tela. Fica opt-in e explícito.
"""
from __future__ import annotations

import pyautogui

from atlas.tools.registry import registry


def register_screen_control_tools():
    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "click_at",
                "description": "Clica em uma coordenada (x, y) da tela.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                    },
                    "required": ["x", "y"],
                },
            },
        }
    )
    def _click(x: int, y: int) -> dict:
        pyautogui.click(x, y)
        return {"ok": True}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "type_text",
                "description": "Digita texto na posição atual do foco/cursor.",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
        }
    )
    def _type(text: str) -> dict:
        pyautogui.typewrite(text, interval=0.01)
        return {"ok": True}
