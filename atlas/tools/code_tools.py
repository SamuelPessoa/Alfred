"""
Ferramentas de codar/testar. Deliberadamente separadas de shell.py porque
representam uma ação semântica específica do agente (o ciclo
"codar -> testar -> revisar -> corrigir"), o que facilita logar essas
ações separadamente para o dataset de trajetórias de aprendizado.
"""
from __future__ import annotations

import shlex
from atlas.security.access import workspace_root
from atlas.tools.execution import execute
import sys

from atlas.tools.registry import registry


def register_code_tools(workspace_dir: str, timeout: int):
    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "run_python",
                "description": "Executa um arquivo Python dentro do workspace e retorna stdout/stderr.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Caminho relativo do arquivo .py"},
                        "args": {"type": "string", "description": "Argumentos de linha de comando, opcional"},
                    },
                    "required": ["path"],
                },
            },
        }
    )
    def _run_python(path: str, args: str = "") -> dict:
        from atlas.tools.file_tools import _safe_path
        return execute([sys.executable, _safe_path(workspace_dir,path), *shlex.split(args)], workspace_root(workspace_dir), timeout)

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "run_tests",
                "description": (
                    "Roda a suíte de testes (pytest) no workspace ou em um "
                    "caminho específico. Use depois de escrever/alterar código "
                    "para verificar se ainda funciona, e para orientar correções."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "default": ".", "description": "Alvo do pytest"},
                    },
                },
            },
        }
    )
    def _run_tests(path: str = ".") -> dict:
        from atlas.tools.file_tools import _safe_path
        result = execute([sys.executable, "-m", "pytest", _safe_path(workspace_dir,path), "-q"], workspace_root(workspace_dir), timeout)
        result.update(passed=result['exit_code']==0, output=result['stdout']+result['stderr'])
        return result
