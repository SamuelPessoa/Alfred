from atlas.security.access import WorkspaceAccess
from atlas.tools.registry import ToolRegistry
from atlas.tools import rea_tools


def test_rea_only_reads_selected_workspace_and_uses_bounded_cli(monkeypatch, tmp_path):
    workspace = WorkspaceAccess(str(tmp_path / "default"))
    selected = tmp_path / "selected"
    selected.mkdir()
    (selected / "sample.js").write_text("module.exports = 1")
    workspace.select(str(selected))
    tool_registry = ToolRegistry()
    monkeypatch.setattr(rea_tools, "registry", tool_registry)
    monkeypatch.setattr(rea_tools, "rea_command", lambda: ["rea"])
    calls = []

    def fake_execute(command, cwd, timeout):
        calls.append((command, cwd, timeout))
        return {"exit_code": 0, "stdout": "Evidence: sample.js", "stderr": ""}

    monkeypatch.setattr(rea_tools, "execute", fake_execute)
    rea_tools.register_rea_tools(workspace)
    rejected = tool_registry.dispatch("rea_inspect", {"path": "../outside", "kind": "javascript"})
    assert rejected["ok"] is False and rejected["requires_folder_access"] is True
    assert calls == []
    result = tool_registry.dispatch("rea_inspect", {"path": "sample.js", "kind": "javascript"})
    assert result["ok"] is True and "sample.js" in result["evidence"]
    assert calls[0][0][1] == "analyze-javascript-application"
    assert calls[0][1] == str(selected)
    assert calls[0][2] == 180
