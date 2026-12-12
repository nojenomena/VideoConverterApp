import sys
from pathlib import Path

from ytconv import paths


def test_source_run_uses_project_root(monkeypatch):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    root = paths.resource_dir()
    assert (root / "config.json").is_file()
    assert (root / "ytconv").is_dir()


def test_exe_run_uses_pyinstaller_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.resource_dir() == tmp_path


def test_icon_found_when_present(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.ico").write_bytes(b"ico")
    assert paths.icon_path() == tmp_path / "assets" / "app.ico"


def test_icon_missing_is_none(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.icon_path() is None