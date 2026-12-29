"""Opening the window: nothing may be waited for that isn't needed, and a busy computer may not hold it up (2026-12-30)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from core import boost, startgate, startlog
from resume.app import create_app
from resume.render import fonts

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def held():
    startgate.hold()
    yield
    startgate.release()


@pytest.fixture
def tex(tmp_path, monkeypatch):
    """A TeX of our own that has every font asked for, and how often it was asked."""
    monkeypatch.setenv("RESUME_STUDIO_PREFS", str(tmp_path / "local"))
    exe = tmp_path / "texlive" / "bin" / "windows" / "kpsewhich.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    asked = []

    def run(cmd, **kw):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "\n".join("/x/" + n for n in cmd[1:]), "")

    monkeypatch.setattr(fonts.shutil, "which", lambda n: str(exe))
    monkeypatch.setattr(fonts.subprocess, "run", run)
    fonts._available.cache_clear()
    yield exe, asked
    fonts._available.cache_clear()


def test_the_first_screen_starts_no_program(tmp_path, tex, held, monkeypatch):
    """A program started before the window shows is one more thing it waits for: the font list alone took 7 s."""
    fonts._available()              # an earlier start
    fonts._available.cache_clear()
    tex[1].clear()
    started = []
    real = subprocess.Popen.__init__
    monkeypatch.setattr(subprocess.Popen, "__init__", lambda self, *a, **k: (started.append(a[0] if a else k.get("args")), real(self, *a, **k))[1])
    inst = create_app(tmp_path / "resume.yaml", window=True, prefs_dir=tmp_path / "local")
    httpd, url = inst.app.start_background(port=18931)
    try:
        for path in ("", "api/state", "api/plugins", "i18n.js", "window.js"):
            urllib.request.urlopen(url + path, timeout=20).read()
        assert started == [] and tex[1] == []
    finally:
        startgate.release()
        httpd.stop()
        inst.shutdown()


def test_tex_is_asked_for_its_fonts_again_only_when_it_changed(tex):
    exe, asked = tex
    have = fonts._available()
    fonts._available.cache_clear()
    assert fonts._available() == have and len(asked) == 1
    lists = exe.parents[2] / "texmf-dist" / "ls-R"      # a package installed since
    lists.parent.mkdir()
    lists.write_text("", encoding="utf-8")
    fonts._available.cache_clear()
    fonts._available()
    assert len(asked) == 2
    fonts._kept_file().write_text("{broken", encoding="utf-8")
    fonts._available.cache_clear()
    assert fonts._available() == have and len(asked) == 3


def test_a_font_found_after_the_window_opened_is_offered_by_this_start(tex, monkeypatch):
    fonts._kept_file().parent.mkdir(parents=True, exist_ok=True)
    fonts._kept_file().write_text(json.dumps({"key": fonts._tex_key(str(tex[0])), "fonts": []}), encoding="utf-8")
    assert "Source Serif 4" not in fonts._available()
    fonts.refresh()
    assert "Source Serif 4" in fonts._available()


@pytest.mark.skipif(os.name != "nt", reason="the registry is Windows'")
def test_the_registry_is_not_read_for_file_types():
    code = ("import _winapi, sys; sys.path.insert(0, '.')\n"
            "def no(*a): raise SystemExit('read the registry')\n"
            "_winapi._mimetypes_read_windows_registry = no\nimport mimetypes; mimetypes._mimetypes_read_windows_registry = no\n"
            "import core.server as s; assert s.guess_type('a.js').endswith('javascript') and s.guess_type('a.woff2') == 'font/woff2'")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_hidden_page_keeps_its_turn_at_the_processor():
    """Chromium runs a hidden page at the lowest priority, and the window is hidden until its page has drawn."""
    src = (ROOT / "scripts" / "studio.py").read_text(encoding="utf-8")
    args = src.index("--disable-renderer-backgrounding")
    assert "hidden=True" in src and args < src.index("webview.start(")
    ours = (ROOT / ".venv" / "Lib" / "site-packages" / "webview" / "platforms" / "edgechromium.py")
    if ours.exists():     # the variable replaces pywebview's own arguments: they have to be repeated
        for flag in re.findall(r"AdditionalBrowserArguments = '([^']+)'", ours.read_text(encoding="utf-8")):
            assert flag in src


@pytest.mark.skipif(os.name != "nt", reason="priority classes are Windows'")
def test_the_app_goes_first_only_until_its_window_shows():
    code = ("import sys, os, time; sys.path.insert(0, '.')\nfrom core.boost import Boost, _kernel\nk = _kernel(); k.GetCurrentProcess.restype = __import__('ctypes').c_void_p\n"
            "own = lambda: k.GetPriorityClass(k.GetCurrentProcess())\nb = Boost(); b.start(); a = own(); b.stop(); print(a, own())")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, creationflags=boost.NORMAL)
    assert r.stdout.split() == [str(boost.ABOVE), str(boost.NORMAL)], r.stderr


@pytest.mark.skipif(os.name != "nt", reason="an open file can be deleted elsewhere")
def test_a_window_opened_right_after_the_last_waits_for_its_browser_to_go(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import studio
    assert studio.wait_for_last_window(tmp_path)            # a first start
    lock = tmp_path / "EBWebView" / "lockfile"
    lock.parent.mkdir()
    held = lock.open("w")
    assert not studio.wait_for_last_window(tmp_path, limit=0.2)   # never for good
    threading.Timer(0.3, held.close).start()
    assert studio.wait_for_last_window(tmp_path, limit=10) and not lock.exists()
    src = (ROOT / "scripts" / "studio.py").read_text(encoding="utf-8")
    assert src.index("if not wait_for_last_window(") < src.index("webview.start(")


def test_each_start_is_written_down_with_its_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(startlog, "_marks", [])
    monkeypatch.setattr(startlog, "_done", False)
    log = tmp_path / "logs" / "startup.jsonl"
    log.parent.mkdir()
    log.write_text("{}\n" * 60, encoding="utf-8")
    startlog.mark("code loaded")
    startlog.mark("window shown")
    startlog.finish(tmp_path)
    startlog.finish(tmp_path)       # once
    lines = log.read_text(encoding="utf-8").splitlines()
    last = json.loads(lines[-1])
    assert len(lines) == startlog.KEEP and [s["step"] for s in last["steps"]] == ["code loaded", "window shown"]
    assert last["total"] >= last["steps"][0]["at"] >= 0
