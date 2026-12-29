"""Where the data lives, and when .venv counts as ready."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import _bootstrap  # noqa: E402


def test_default_data_is_in_documents_not_the_cwd_nor_the_app(tmp_path, monkeypatch):
    """2026-12-29: the user's data was kept among the code by default (<skill>/data)."""
    from core import places
    monkeypatch.chdir(tmp_path)
    (tmp_path / "resume.yaml").write_text("someone else's file", encoding="utf-8")
    monkeypatch.delenv("RESUME_STUDIO_DATA", raising=False)
    monkeypatch.setenv("RESUME_STUDIO_PREFS", str(tmp_path / "prefs"))
    monkeypatch.delenv("RESUME_STUDIO_LIBRARY", raising=False)
    monkeypatch.setattr(places, "OLD_DATA", tmp_path / "none")
    monkeypatch.setattr(places, "OLDEST_DATA", tmp_path / "none.yaml")
    assert _bootstrap.resolve_data(None) == places.documents() / "Resume Studio" / "resume.yaml"
    assert not places.inside_app(places.data_home()) and not places.inside_app(places.default_local())


def test_explicit_data_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUME_STUDIO_DATA", str(tmp_path / "env.yaml"))
    assert _bootstrap.resolve_data(None) == (tmp_path / "env.yaml").resolve()
    assert _bootstrap.resolve_data(str(tmp_path / "arg.yaml")) == (tmp_path / "arg.yaml").resolve()


def test_venv_needs_a_matching_stamp(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text("jinja2\n", encoding="utf-8")
    venv = tmp_path / ".venv"
    py = venv / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    monkeypatch.setattr(_bootstrap, "REQUIREMENTS", req)
    monkeypatch.setattr(_bootstrap, "STAMP", venv / ".installed")
    monkeypatch.setattr(_bootstrap, "venv_python", lambda windowed=False: py)

    assert not _bootstrap.venv_ready()                    # interrupted install: no stamp
    (venv / ".installed").write_text(_bootstrap._requirements_hash(), encoding="utf-8")
    assert _bootstrap.venv_ready()
    req.write_text("jinja2\npywebview\n", encoding="utf-8")
    assert not _bootstrap.venv_ready()                    # requirements changed: update


def test_the_launchers_startup_window_is_told_and_waited_for(monkeypatch):
    # 2026-11-11: Resume Studio.exe shows a startup window from the click until the app's window is ready
    import ctypes
    import os
    import threading
    import time
    if os.name != "nt":
        return
    k = ctypes.windll.kernel32
    k.CreateEventW.restype = ctypes.c_void_p
    name = f"Local\\ResumeStudio.Start.test{os.getpid()}"
    ready, go = (k.CreateEventW(None, True, False, name + s) for s in (".ready", ".go"))
    monkeypatch.setenv(_bootstrap.SPLASH_ENV, name)
    done = threading.Event()
    t = threading.Thread(target=lambda: (_bootstrap.splash_done(), done.set()))
    t.start()
    assert k.WaitForSingleObject(ctypes.c_void_p(ready), 3000) == 0          # told it is ready
    time.sleep(0.2)
    assert not done.is_set()                                                 # waits for the foreground
    k.SetEvent(ctypes.c_void_p(go))
    assert done.wait(3)
    assert _bootstrap.SPLASH_ENV not in os.environ                           # once: children don't inherit it
    _bootstrap.splash_done()                                                 # and a second call is nothing
    for h in (ready, go):
        k.CloseHandle(ctypes.c_void_p(h))


def test_without_the_launcher_nothing_waits(monkeypatch):
    import time
    monkeypatch.delenv(_bootstrap.SPLASH_ENV, raising=False)
    t = time.monotonic()
    _bootstrap.splash_done()
    monkeypatch.setenv(_bootstrap.SPLASH_ENV, "Local\\ResumeStudio.Start.nobody")   # the launcher is gone
    _bootstrap.splash_done()
    assert time.monotonic() - t < 2   # well under the 3 s splash_done waits for a launcher that answers
