"""Where things of the user's live: never in the app's own folder (docs/DATA.md).

The app is a cloned repository: whatever lies among its code can be committed, zipped or deleted with it. So

- the user's data (the data file, resume-studio-data/, exports/) is a folder in Documents, like any program's files;
- what belongs to this computer (preferences, installed plugins, the profile of the app's browser with its sign-ins,
  the window's own storage, logs) is `~/.resume-studio`, beside `~/.claude` and `~/.codex`. Not %APPDATA%: the scripts
  an agent runs from a packaged desktop app would write to that app's private copy of it, which the window never sees.

Both places can be changed in Settings → Data. Standard library only: scripts/_bootstrap.py reads it before the venv."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = "resume.yaml"
NAME = "Resume Studio"
# where older versions kept them, inside the app's folder (moved out by the window's next start: core/relocate.py)
OLD_LOCAL = ROOT / ".local"
OLD_DATA = ROOT / "data"
OLDEST_DATA = ROOT / FILE
POINTER = "location.json"     # in the default place: {"path": where it is instead, "next": where the next start moves it}


def documents() -> Path:
    """The user's Documents folder, wherever they have put it."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
        docs = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        out = ctypes.c_wchar_p()
        ask = ctypes.windll.shell32.SHGetKnownFolderPath
        ask.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        try:
            if ask(ctypes.byref(docs), 0, None, ctypes.byref(out)) == 0 and out.value:
                return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    elif sys.platform != "darwin":
        try:
            for line in (Path.home() / ".config" / "user-dirs.dirs").read_text(encoding="utf-8").splitlines():
                if line.startswith("XDG_DOCUMENTS_DIR="):
                    p = Path(line.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home())))
                    if p.is_absolute() and p != Path.home():
                        return p
        except OSError:
            pass
    return Path.home() / "Documents"


def data_home() -> Path:
    """The folder of the user's data when they chose no other."""
    env = os.environ.get("RESUME_STUDIO_LIBRARY")
    return Path(env).expanduser() if env else documents() / NAME


def default_local() -> Path:
    return Path.home() / ".resume-studio"


def pointer() -> dict:
    try:
        d = json.loads((default_local() / POINTER).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def point(**fields: str | None) -> None:
    d = {k: v for k, v in {**pointer(), **fields}.items() if v}
    p = default_local() / POINTER
    if d:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        p.unlink(missing_ok=True)


def local_home() -> Path:
    """This computer's part: $RESUME_STUDIO_PREFS > the place picked in Settings > ~/.resume-studio, or the app's
    own folder while an older version's part still lies there."""
    env = os.environ.get("RESUME_STUDIO_PREFS")
    if env:
        return Path(env)
    picked = pointer().get("path")
    home = Path(picked) if picked else default_local()
    if not (home / "prefs.json").is_file() and has_old_local():
        return OLD_LOCAL
    return home


def has_old_local() -> bool:
    return (OLD_LOCAL / "prefs.json").is_file() or (OLD_LOCAL / "browser").is_dir()


def default_data() -> Path:
    """The data file when none was chosen: the one in Documents, or an older version's while it still lies in the
    app's folder (and there is none in Documents)."""
    new = data_home() / FILE
    if not new.is_file():
        for old in (OLD_DATA / FILE, OLDEST_DATA):
            if old.is_file():
                return old
    return new


def inside_app(p: Path) -> bool:
    return Path(p).resolve().is_relative_to(ROOT)
