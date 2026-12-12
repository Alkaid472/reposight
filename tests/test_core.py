from pathlib import Path
from reposight import core


def make_repo(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text("def f(x):\n    return x + 1\n")
    (tmp_path / "b.py").write_text("from a import f\nprint(f(1, 2))\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("junk")
    (tmp_path / "img.png").write_bytes(b"\x89PNG\x00\x00")
    return tmp_path


def test_pack_headers_and_skips(tmp_path):
    repo = core.pack(make_repo(tmp_path))
    assert set(repo.files) == {"a.py", "b.py"}
    assert "=== FILE: b.py (2 lines) ===" in repo.text
    assert "2| print(f(1, 2))" in repo.text


def test_verify_citations(tmp_path):
    repo = core.pack(make_repo(tmp_path))
    v = core.verify_citations(repo, "bug at b.py:2 vs a.py:1, fake c.py:9 and a.py:99")
    assert v["verified"] == ["a.py:1", "b.py:2"]
    assert v["unverified"] == ["a.py:99", "c.py:9"]
    assert v["rate"] == 0.5


def test_extract_json():
    assert core.extract_json('text [{"title": "x"}] more') == [{"title": "x"}]


def test_build_messages_contains_whole_repo(tmp_path):
    repo = core.pack(make_repo(tmp_path))
    msgs = core.build_messages(repo, "ask", "what does f do?")
    assert repo.text in msgs[1]["content"] and "what does f do?" in msgs[1]["content"]
