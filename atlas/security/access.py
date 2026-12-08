from __future__ import annotations

from pathlib import Path
from threading import RLock


class WorkspaceAccess:
    """Only UI-selected roots are accessible. Grants last for this process."""
    def __init__(self, default: str):
        self.default = Path(default).resolve()
        self.default.mkdir(parents=True, exist_ok=True)
        self._active = self.default
        self._roots = {str(self.default)}
        self._lock = RLock()

    @property
    def root(self) -> Path:
        with self._lock:
            return self._active

    def select(self, path: str) -> dict:
        root = Path(path).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Selecione uma pasta existente.")
        with self._lock:
            self._roots.add(str(root))
            self._active = root
        return self.describe()

    def revoke(self, path: str) -> dict:
        root = str(Path(path).expanduser().resolve())
        if root == str(self.default):
            raise ValueError("A pasta interna do Atlas não pode ser revogada.")
        with self._lock:
            self._roots.discard(root)
            if str(self._active) == root:
                self._active = self.default
        return self.describe()

    def resolve(self, path: str = ".") -> Path:
        with self._lock:
            full = (self._active / path).resolve()
            # Tools operate in the active folder, even if other grants exist.
            if not full.is_relative_to(self._active):
                raise PermissionError("Caminho fora da pasta ativa. Selecione essa pasta na interface primeiro.")
            return full

    def describe(self) -> dict:
        with self._lock:
            return {"active": str(self._active), "folders": sorted(self._roots), "scope": "Leitura nesta sessão; alterações e comandos exigem confirmação."}


def workspace_root(workspace) -> str:
    return str(workspace.root if isinstance(workspace, WorkspaceAccess) else Path(workspace).resolve())
