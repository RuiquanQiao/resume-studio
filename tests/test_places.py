"""Nothing of the user's is kept in the app's own folder, and moving it out loses nothing (docs/DATA.md)."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import studio as launcher  # noqa: E402

from conftest import SAMPLE  # noqa: E402

from core import places, relocate, server, startgate  # noqa: E402




@pytest.fixture
def old(tmp_path, monkeypatch):
    """An app's folder as an older version left it: the data in data/, this computer's part in .local/."""
    app, home, docs = tmp_path / "app", tmp_path / "home", tmp_path / "docs" / "Resume Studio"
    for name in ("RESUME_STUDIO_PREFS", "RESUME_STUDIO_DATA", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RESUME_STUDIO_LIBRARY", str(docs))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for name, p in (("ROOT", app), ("OLD_LOCAL", app / ".local"), ("OLD_DATA", app / "data"), ("OLDEST_DATA", app / "resume.yaml")):
        monkeypatch.setattr(places, name, p)
    rec = app / "data" / "resume-studio-data"
    put = {app / "data" / "resume.yaml": SAMPLE.read_text(encoding="utf-8"),
           app / "data" / "exports" / "ALL.pdf": "%PDF",
           rec / "hunt" / "companies.json": '{"next": 1, "companies": []}',
           rec / ".cache" / "claude-info.json": "{}",
           rec / "chats" / "index.json": json.dumps([{"id": "c1", "title": "x", "agent": "claude", "session_id": "s-1", "updated": 1}]),
           rec / "chats" / "c1.json": json.dumps({"files": [str(rec / "hunt" / "x.png")]}),
           app / ".local" / "prefs.json": json.dumps({"ui_lang": "zh", "career_ops": {"path": str(app / ".local" / "providers" / "career-ops")}}),
           app / ".local" / "browser" / "Default" / "Cookies": "signed in",
           app / ".local" / "browser" / "Default" / "Code Cache" / "x": "rebuilt",
           app / ".local" / "providers" / "career-ops" / "cv.md": "mine",
           app / ".local" / "providers" / "career-ops" / "node_modules" / "a" / "x.js": "rebuilt",
           home / ".claude" / "projects" / relocate.slug(app / "data") / "s-1.jsonl": "said"}
    for p, text in put.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return app, home, docs


def test_an_older_versions_things_leave_the_apps_folder(old):
    app, home, docs = old
    assert launcher.settle() == docs / "resume.yaml"
    assert list(app.iterdir()) == []                                                 # nothing of the user's among the code
    local = home / ".resume-studio"
    assert places.local_home() == local
    prefs = json.loads((local / "prefs.json").read_text(encoding="utf-8"))
    assert prefs["ui_lang"] == "zh" and prefs["career_ops"]["path"] == str(local / "providers" / "career-ops")
    assert (local / "browser" / "Default" / "Cookies").read_text(encoding="utf-8") == "signed in"
    assert (local / "providers" / "career-ops" / "cv.md").is_file()
    assert not (local / "browser" / "Default" / "Code Cache").exists()                # made again by itself
    rec = docs / "resume-studio-data"
    assert (rec / "hunt" / "companies.json").is_file() and (rec / ".cache" / "claude-info.json").is_file()
    assert (docs / "exports" / "ALL.pdf").read_text(encoding="utf-8") == "%PDF"
    assert json.loads((rec / "chats" / "c1.json").read_text(encoding="utf-8"))["files"] == [str(rec / "hunt" / "x.png")]
    # Claude Code finds the conversation under the new folder, so the chat goes on
    assert (home / ".claude" / "projects" / relocate.slug(docs) / "s-1.jsonl").read_text(encoding="utf-8") == "said"
    assert launcher.settle() == docs / "resume.yaml"                                 # once


def test_a_window_that_has_them_open_keeps_them(old, monkeypatch):
    app, home, docs = old
    monkeypatch.setattr(server, "running_instance", lambda state, expect: "http://127.0.0.1:1/")
    assert launcher.settle() == app / "data" / "resume.yaml"
    assert (app / ".local" / "prefs.json").is_file() and not docs.exists() and not (home / ".resume-studio").exists()


def test_a_copy_that_fails_leaves_everything_where_it_was(old, monkeypatch):
    app, home, docs = old
    before = sorted(p.relative_to(app) for p in app.rglob("*"))
    real = relocate.shutil.copy2

    def bad(src, dst, **kw):
        if Path(src).name in ("Cookies", "ALL.pdf"):
            raise PermissionError("in use")
        return real(src, dst, **kw)
    monkeypatch.setattr(relocate.shutil, "copy2", bad)
    assert launcher.settle() == app / "data" / "resume.yaml"
    kept = sorted(p.relative_to(app) for p in app.rglob("*"))
    assert kept == before and places.local_home() == app / ".local"
    assert not (docs / "resume.yaml").exists() and not (docs / "resume-studio-data").exists()
    assert not (home / ".resume-studio" / "prefs.json").exists() and not (home / ".resume-studio.partial").exists()
    assert "in use" in json.loads((app / ".local" / "prefs.json").read_text(encoding="utf-8"))["move_error"]
    monkeypatch.setattr(relocate.shutil, "copy2", real)
    assert launcher.settle() == docs / "resume.yaml" and list(app.iterdir()) == []   # the next start tries again


def test_a_copy_that_differs_is_not_taken_for_one(tmp_path, monkeypatch):
    (tmp_path / "a").write_text("whole", encoding="utf-8")
    monkeypatch.setattr(relocate.shutil, "copy2", lambda s, d: Path(d).write_text("half", encoding="utf-8"))
    with pytest.raises(relocate.NotCopied):
        relocate.copy_checked([(tmp_path / "a", tmp_path / "b")])


def test_data_already_in_documents_is_never_written_over(old):
    app, home, docs = old
    docs.mkdir(parents=True)
    (docs / "resume-studio-data").mkdir()
    (docs / "resume-studio-data" / "mine.json").write_text("{}", encoding="utf-8")
    assert launcher.settle() == app / "data" / "resume.yaml"                         # said in Settings: leftover
    assert [p.name for p in (docs / "resume-studio-data").iterdir()] == ["mine.json"]


def test_this_computers_part_goes_where_settings_said_and_back(old, tmp_path):
    app, home, docs = old
    launcher.settle()
    away = tmp_path / "D" / "studio"
    places.point(next=str(away))
    launcher.settle()
    assert places.local_home() == away and (away / "browser" / "Default" / "Cookies").is_file()
    assert [p.name for p in (home / ".resume-studio").iterdir()] == ["location.json"]
    places.point(next=str(places.default_local()))
    launcher.settle()
    assert places.local_home() == home / ".resume-studio" and not away.exists()
    assert (home / ".resume-studio" / "prefs.json").is_file() and places.pointer() == {}


def test_settings_lists_what_is_kept_where(old):
    from resume.service import Studio
    from resume.storage import overview

    app, home, docs = old
    studio = Studio(launcher.settle())
    chats = [{"id": "c1", "agent": "claude", "session_id": "s-1"}]
    o = overview(studio, chats, places.local_home())
    assert o["data"]["folder"] == str(docs) and not o["data"]["in_app"] and not o["local"]["in_app"]
    assert len(o["data"]["rows"]) >= 5 and all(r["size"] > 0 and r["name"] for r in o["data"]["rows"] + o["local"]["rows"])
    # every byte in the folder is in one of the rows
    assert sum(r["size"] for r in o["data"]["rows"]) == sum(p.stat().st_size for p in docs.rglob("*") if p.is_file())
    assert o["agents"][0]["folder"] == str(home / ".claude" / "projects" / relocate.slug(docs))


# ---- a start is not held up (2026-12-29: 6 to 21 s from the click to the window)
def test_an_address_nobody_answers_at_costs_nothing(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state = tmp_path / "server.json"
    state.write_text(json.dumps({"url": f"http://127.0.0.1:{port}/", "port": port, "pid": 1}), encoding="utf-8")
    t = time.monotonic()
    assert server.running_instance(state, {"app": "resume-studio"}) is None
    assert time.monotonic() - t < 1


def test_the_agents_are_asked_only_once_the_window_shows():
    startgate.hold()
    passed = threading.Event()
    threading.Thread(target=lambda: (startgate.wait(10), passed.set()), daemon=True).start()
    try:
        assert not passed.wait(0.3)
    finally:
        startgate.release()
    assert passed.wait(5)
