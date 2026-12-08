"""
Ponto de entrada do Atlas.

    python main.py "corrija o bug de paginação no projeto X"
    python main.py                # abre modo interativo (REPL)
"""
from __future__ import annotations

import sys

import yaml

from atlas.core.agent import Agent
from atlas.core.llm_client import LLMClient
from atlas.memory.db import Database
from atlas.tools.code_tools import register_code_tools
from atlas.tools.file_tools import register_file_tools
from atlas.tools.shell import register_shell_tool
from atlas.vision.screen_parser import register_vision_tool


from atlas.config import load_config


def bootstrap(cfg: dict) -> Agent:
    from atlas.bootstrap import bootstrap as create_runtime
    from atlas.security.approvals import console_approve
    return create_runtime(cfg, console_approve).agent


def main():
    cfg = load_config()
    agent = bootstrap(cfg)

    if len(sys.argv) > 1:
        task = " ".join(sys.argv[1:])
        print(agent.run(task))
        return

    print("Atlas pronto. Digite a tarefa (ou 'sair' para encerrar).")
    history = None
    while True:
        task = input("\n> ").strip()
        if task.lower() in {"sair", "exit", "quit"}:
            break
        if not task:
            continue
        answer, history = agent.run_turn(task, history=history)
        print(answer)


if __name__ == "__main__":
    main()
