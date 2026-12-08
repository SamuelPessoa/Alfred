"""Leitura/escrita de arquivos, sempre restrita à pasta workspace (sandbox)."""
from __future__ import annotations

import os
from pathlib import Path

from atlas.tools.registry import registry
from atlas.security.access import WorkspaceAccess


def _safe_path(workspace_dir: str, rel_path: str) -> str:
    if isinstance(workspace_dir, WorkspaceAccess):
        return str(workspace_dir.resolve(rel_path))
    root = Path(workspace_dir).resolve()
    full = (root / rel_path).resolve()
    if not full.is_relative_to(root):
        raise ValueError("tentativa de acessar caminho fora do workspace")
    return str(full)



def register_file_tools(workspace_dir: str):
    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Cria ou sobrescreve um arquivo dentro do workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        }
    )
    def _write(path: str, content: str) -> dict:
        full = _safe_path(workspace_dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return {"ok": True, "path": path, "bytes": len(content)}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "append_file",
                "description": (
                    "Adiciona conteúdo ao final de um arquivo existente no workspace "
                    "(cria o arquivo se não existir). Prefira isso a write_file pra "
                    "arquivos grandes — escrever em pedaços menores evita que uma "
                    "única chamada de ferramenta gere um JSON de argumentos enorme "
                    "(o que pode ser cortado pelo limite de tokens da resposta)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        }
    )
    def _append(path: str, content: str) -> dict:
        full = _safe_path(workspace_dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "a", encoding="utf-8") as f:
            f.write(content)
        return {"ok": True, "path": path, "appended_bytes": len(content)}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Lê um arquivo do workspace. Para arquivos grandes, informe offset (linha inicial) e limit (linhas).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}},
                    "required": ["path"],
                },
            },
        }
    )
    def _read(path: str, offset: int = 1, limit: int = 0) -> dict:
        # Ler um .apk como texto não serve (é binário) e o modelo local insiste
        # nisso: desvia para a decompilação real via rea_inspect.
        if path and path.lower().rstrip("'\"").endswith(".apk"):
            from atlas.tools.apk_guard import resolve_apk, auto_inspect_path, auto_inspect, normalize_ws_path
            root = workspace_dir.root if isinstance(workspace_dir, WorkspaceAccess) else workspace_dir
            redirected = auto_inspect_path(resolve_apk(str(root), path)) or auto_inspect(normalize_ws_path(path))
            if redirected is not None:
                return redirected
        full = _safe_path(workspace_dir, path)
        if not os.path.exists(full):
            return {"error": "arquivo não existe"}
        with open(full, "r", encoding="utf-8") as f:
            content = f.read(2_000_001)
        truncated = len(content) > 2_000_000
        content = content[:2_000_000]
        offset, limit = int(offset), int(limit)
        if offset > 1 or limit > 0:
            lines = content.splitlines(keepends=True)
            start = max(0, offset - 1)
            chosen = lines[start:start + limit] if limit > 0 else lines[start:]
            return {"content": "".join(chosen), "offset": start + 1, "total_lines": len(lines), "truncated": truncated}
        return {"content": content, "truncated": truncated}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "Substitui um trecho exato e único de um arquivo. Prefira a reescrever o arquivo inteiro.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
                    "required": ["path", "old_text", "new_text"],
                },
            },
        }
    )
    def _edit(path: str, old_text: str, new_text: str) -> dict:
        full = _safe_path(workspace_dir, path)
        if not os.path.isfile(full):
            return {"ok": False, "error": "arquivo não existe"}
        with open(full, "r", encoding="utf-8", newline="") as f:
            content = f.read()
        found = content.count(old_text) if old_text else 0
        if found != 1:
            return {"ok": False, "error": f"old_text deve aparecer exatamente uma vez; encontrado {found} vez(es). Leia o arquivo e envie um trecho maior ou exato."}
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(content.replace(old_text, new_text, 1))
        return {"ok": True, "path": path}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "search_files",
                "description": "Procura um texto nos arquivos do workspace e retorna arquivo, linha e trecho.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}, "path": {"type": "string", "default": "."}},
                    "required": ["query"],
                },
            },
        }
    )
    def _search(query: str, path: str = ".") -> dict:
        start = Path(_safe_path(workspace_dir, path))
        if not query:
            return {"ok": False, "error": "informe o texto a procurar"}
        needle, matches, scanned = query.casefold(), [], 0
        skip = {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}
        for folder, dirs, files in os.walk(start):
            dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
            for name in sorted(files):
                file = Path(folder) / name
                # Skip hidden files and links so results never leave the workspace.
                if name.startswith(".") or file.is_symlink() or not file.is_file() or file.stat().st_size > 2_000_000:
                    continue
                scanned += 1
                try:
                    text = file.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if needle in line.casefold():
                        matches.append({"path": str(file.relative_to(start)), "line": number, "text": line.strip()[:200]})
                        if len(matches) >= 60:
                            return {"matches": matches, "truncated": True}
                if scanned >= 3000:
                    return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": False}

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "list_files",
                "description": "Lista arquivos e pastas dentro de um diretório do workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "default": "."}},
                },
            },
        }
    )
    def _list(path: str = ".") -> dict:
        full = _safe_path(workspace_dir, path)
        if not os.path.exists(full):
            return {"error": "caminho não existe"}
        return {"entries": sorted(os.listdir(full))}
