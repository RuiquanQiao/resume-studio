"""The e2e tests' browser (conftest.e2e_browser): the newest chrome-headless-shell in puppeteer's cache."""
import os

from conftest import headless_shell

EXE = "chrome-headless-shell.exe" if os.name == "nt" else "chrome-headless-shell"


def put(cache, folder: str, with_exe: bool = True):
    d = cache / "chrome-headless-shell" / folder / "chrome-headless-shell-win64"
    d.mkdir(parents=True)
    if with_exe:
        (d / EXE).write_bytes(b"")
    return d / EXE


def test_the_newest_version_wins_by_number_not_by_text(tmp_path, monkeypatch):
    monkeypatch.setenv("PUPPETEER_CACHE_DIR", str(tmp_path))
    put(tmp_path, "win64-99.0.1000.5")
    newest = put(tmp_path, "win64-158.0.8127.107")
    put(tmp_path, "win64-127.0.6533.88")
    put(tmp_path, "not-a-version")
    assert headless_shell() == newest


def test_a_version_folder_without_the_program_is_passed_over(tmp_path, monkeypatch):
    monkeypatch.setenv("PUPPETEER_CACHE_DIR", str(tmp_path))
    older = put(tmp_path, "win64-127.0.6533.88")
    put(tmp_path, "win64-158.0.8127.107", with_exe=False)   # a download cut short
    assert headless_shell() == older


def test_no_cache_means_none(tmp_path, monkeypatch):
    monkeypatch.setenv("PUPPETEER_CACHE_DIR", str(tmp_path / "missing"))
    assert headless_shell() is None
