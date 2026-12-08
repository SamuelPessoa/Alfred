from types import SimpleNamespace
import pytest
from atlas.tools.registry import ToolRegistry
from atlas.tools.file_tools import _safe_path
from atlas.tools import skills_tools


def test_saved_skills_remain_registerable_and_retrievable(monkeypatch):
    tools = ToolRegistry()
    monkeypatch.setattr(skills_tools, 'registry', tools)
    saved = {}
    def add_skill(name, **kwargs):
        saved[name] = {'name': name, **kwargs}
        return 1
    skills = SimpleNamespace(add_skill=add_skill, list_skills=lambda: list(saved.values()), find_by_name=saved.get)
    skills_tools.register_skill_tools(skills)
    assert tools.dispatch('register_skill', {'name': 'Example', 'metadata': '{"steps": ["inspect", "verify"]}'})['ok']
    assert tools.dispatch('get_skill', {'name': 'Example'})['skill']['metadata']['steps'] == ['inspect', 'verify']
    assert len(tools.dispatch('list_skills', {})['skills']) == 1
    assert all(schema['type'] == 'function' for schema in tools.schemas)


def test_workspace_paths_accept_files_but_reject_escape_and_sibling(tmp_path):
    root = tmp_path / 'workspace'
    root.mkdir()
    assert _safe_path(str(root), 'nested/file.txt') == str(root / 'nested/file.txt')
    with pytest.raises(ValueError): _safe_path(str(root), '../workspace-other/file.txt')
    outside = tmp_path / 'outside'
    outside.mkdir()
    (root / 'link').symlink_to(outside)
    with pytest.raises(ValueError): _safe_path(str(root), 'link/file.txt')
