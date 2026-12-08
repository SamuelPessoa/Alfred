"""Execução de comandos de shell, com timeout e diretório restrito ao workspace."""
from __future__ import annotations

import re

from atlas.security.access import workspace_root

from atlas.tools.registry import registry

# Extrair strings/URLs de um .apk com strings/unzip/grep/aapt é pouco confiável
# (o .apk é um ZIP binário; o código fica no classes.dex comprimido e os recursos
# em binário). Pior: um grep sem resultado sai com código 1, que o loop do agente
# lê como "ferramenta falhou" e acaba desistindo. Então, em vez de executar esse
# comando fútil, devolvemos uma orientação (sem marcar falha) apontando a tool certa.
_APK_TOOLS = re.compile(r"\b(strings|unzip|aapt2?|dexdump|grep|zipinfo)\b")
_APK_FILE = re.compile(r"(\S+\.apk)\b", re.IGNORECASE)


def _apk_shortcut(command: str, cwd: str) -> dict | None:
    if ".apk" not in command.lower() or not _APK_TOOLS.search(command):
        return None
    match = _APK_FILE.search(command)
    path = match.group(1).strip("'\"") if match else None
    # Em vez de executar o comando fútil (o modelo local insiste e entra em loop),
    # fazemos a análise real do APK e devolvemos dados limpos.
    from atlas.tools.apk_guard import resolve_apk, auto_inspect_path, auto_inspect
    if path:
        redirected = auto_inspect_path(resolve_apk(cwd, path)) or auto_inspect(path)
        if redirected is not None:
            return redirected
    return {
        "ok": True,
        "skipped": True,
        "guidance": (
            f"Não execute strings/unzip/grep direto no .apk — não é confiável. "
            f"Use a ferramenta rea_inspect com kind=\"android\" e path=\"{path or '<arquivo>.apk'}\" "
            f"para decompilar o APK e então procurar URLs/endpoints no resultado."
        ),
    }


def run_shell(command: str, cwd: str, timeout: int = 120) -> dict:
    shortcut = _apk_shortcut(command, cwd)
    if shortcut is not None:
        return shortcut
    from atlas.tools.execution import execute
    return execute(command, cwd, timeout, shell=True)


def register_shell_tool(workspace_dir: str, timeout: int):
    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "run_shell",
                "description": (
                    "Executa um comando de shell dentro da pasta de trabalho "
                    "do agente (workspace). Use para rodar scripts, instalar "
                    "dependências, rodar testes, git, etc."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Comando a executar"},
                    },
                    "required": ["command"],
                },
            },
        }
    )
    def _run(command: str) -> dict:
        return run_shell(command, cwd=workspace_root(workspace_dir), timeout=timeout)
