from pathlib import Path


def test_python_multipart_is_declared():
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    text = requirements.read_text(encoding="utf-8")
    assert "python-multipart" in text
