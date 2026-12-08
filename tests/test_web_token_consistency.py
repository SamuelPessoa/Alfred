from pathlib import Path

import yaml


def _read_env_key(path: Path, key: str) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def test_web_token_matches_default_config_and_env():
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    env_token = _read_env_key(root / ".env", "ATLAS_WEB_TOKEN")
    assert config["web"]["token"] == env_token
