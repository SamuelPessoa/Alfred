"""Bounded, local, static REA investigations for the active Atlas workspace."""
from __future__ import annotations

import os
from pathlib import Path
import shutil

from atlas.config import PROJECT_ROOT
from atlas.security.access import WorkspaceAccess, workspace_root
from atlas.tools.execution import execute
from atlas.tools.registry import registry

REA_PACKAGE = PROJECT_ROOT / "integrations" / "rea"
STATIC_OPERATIONS = {
    "artifact": "inspect-artifact",
    "javascript": "analyze-javascript-application",
    "binary": "inspect-binary-layout",
    "managed": "inspect-managed-artifact",
    "go": "inspect-go-binary",
    "android": "inspect-android-package",
}


def rea_command() -> list[str] | None:
    configured = os.environ.get("ATLAS_REA_BIN")
    if configured:
        path = Path(configured).expanduser().resolve()
        return [str(path)] if path.is_file() else None
    local = REA_PACKAGE / "node_modules" / ".bin" / "rea"
    if local.is_file():
        return [str(local)]
    global_rea = shutil.which("rea")
    return [global_rea] if global_rea else None


def register_rea_tools(workspace: WorkspaceAccess):
    @registry.register({"type": "function", "function": {
        "name": "rea_inspect",
        "description": "Usa REA para inspecionar estaticamente um arquivo ou aplicativo da pasta ativa. Retorna evidências e limites da análise; não executa o alvo. Use para investigar uma funcionalidade e cite arquivo, função ou endereço. Tipos: artifact, javascript, binary, managed, go, android.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Caminho relativo ao workspace ativo"},
            "kind": {"type": "string", "enum": list(STATIC_OPERATIONS), "description": "Tipo de análise estática"},
        }, "required": ["path", "kind"]},
    }})
    def rea_inspect(path: str, kind: str) -> dict:
        if kind not in STATIC_OPERATIONS:
            return {"ok": False, "error": "Tipo de análise REA desconhecido."}
        if not path or "\x00" in path or path.startswith("-"):
            return {"ok": False, "error": "Indique um caminho válido da pasta ativa."}
        command = rea_command()
        if not command:
            return {"ok": False, "error": "REA não está instalado. Execute npm ci --prefix integrations/rea na pasta do Atlas."}
        try:
            target = workspace.resolve(path)
        except PermissionError as exc:
            folder = str(Path(path).expanduser().parent) if Path(path).is_absolute() else None
            return {"ok": False, "error": str(exc), "requires_folder_access": True,
                    "requested_folder": folder}
        except (ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        if not target.exists():
            return {"ok": False, "error": "Arquivo ou pasta não encontrado no workspace ativo."}
        result = execute([*command, STATIC_OPERATIONS[kind], str(target), "--format", "md", "--token-limit", "1200"], workspace_root(workspace), timeout=180)
        return {"ok": result["exit_code"] == 0, "operation": STATIC_OPERATIONS[kind],
                "target": str(target), "evidence": result["stdout"],
                "diagnostic": result["stderr"], "exit_code": result["exit_code"]}

    @registry.register({"type": "function", "function": {
        "name": "rea_investigation_guide",
        "description": "Mostra um roteiro curto para investigar uma função de software com evidências, inspirado no REAP. Não executa programas.",
        "parameters": {"type": "object", "properties": {}},
    }})
    def rea_investigation_guide() -> dict:
        return {"steps": [
            "Defina um recurso específico e a pasta autorizada.",
            "Inspecione primeiro o artefato ou aplicativo com rea_inspect.",
            "Ligue entrada, funções, dados, saída e efeitos observáveis.",
            "Separe fatos observados de inferências e lacunas; cite os locais das evidências.",
            "Se implementar algo semelhante, escreva código próprio e teste o comportamento.",
        ], "source": "https://github.com/JoasASantos/REA-Prompts",
                "documentation": "https://rea.tools/"}
