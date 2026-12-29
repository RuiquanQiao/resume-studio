"""Moving a folder of the user's to another place without losing any of it.

Copied, every copy read back and compared, and only then is the old one taken away: into the recycle bin on Windows,
so it can still be had back. Anything going wrong leaves the old place as it was and removes the half-made copy."""
from __future__ import annotations

import hashlib
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable

# what a browser profile and a checkout make again by themselves, by the folder's name
REBUILT = {"Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache", "GrShaderCache", "ShaderCache",
           "GraphiteDawnCache", "GPUPersistentCache", "component_crx_cache", "extensions_crx_cache", "Crashpad",
           "BrowserMetrics", "optimization_guide_model_store", "WasmTtsEngine", "Safe Browsing", "Snapshots",
           "node_modules", ".next"}


class NotCopied(OSError):
    """A copy did not come out the same as its original."""


def files(src: Path, skip: Callable[[Path], bool] = lambda rel: False) -> Iterable[Path]:
    """Every file under `src`, relative to it; a folder `skip` says yes to is not entered. Links are not followed."""
    stack = [Path()]
    while stack:
        rel = stack.pop()
        with os.scandir(src / rel) as it:
            for e in it:
                r = rel / e.name
                if skip(r):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if not e.is_junction():
                        stack.append(r)
                elif e.is_file(follow_symlinks=False):
                    yield r


def _digest(p: Path) -> bytes:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "blake2b").digest()


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if _digest(src) != _digest(dst):
        raise NotCopied(f"{src} was not copied whole")


def copy_checked(pairs: Iterable[tuple[Path, Path]]) -> int:
    """Copy every (from, to), each compared afterwards; raises on the first that fails."""
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(_copy, a, b) for a, b in pairs]
        try:
            for j in jobs:
                j.result()
        except BaseException:
            for j in jobs:
                j.cancel()
            raise
    return len(jobs)


def discard(paths: list[Path]) -> list[str]:
    """Take the originals away once their copies are complete: the recycle bin on Windows, deleted elsewhere.
    Returns what could not be (held open): the copy is complete either way."""
    left = []
    for p in paths:
        if not p.exists():
            continue
        if os.name == "nt" and _recycle(p) and not p.exists():
            continue
        try:
            _wipe(p)
        except OSError:
            pass
        if p.exists():
            left.append(str(p))
    return left


def _wipe(p: Path) -> None:
    """Remove a file or a folder, read-only files (a git checkout's) included; what is held open stays."""
    def again(fn, path, _exc):
        try:
            os.chmod(path, 0o700)
            fn(path)
        except OSError:
            pass
    if p.is_dir():
        shutil.rmtree(p, onexc=again)
    else:
        p.unlink(missing_ok=True)


def _recycle(p: Path) -> bool:
    import ctypes
    from ctypes import wintypes

    class OP(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("src", ctypes.c_void_p), ("dst", ctypes.c_void_p),
                    ("flags", ctypes.c_ushort), ("aborted", wintypes.BOOL), ("map", ctypes.c_void_p), ("title", ctypes.c_void_p)]
    names = ctypes.create_unicode_buffer(str(p.resolve()) + "\0")     # a list of names, closed by an empty one
    # undoable, asking nothing and showing nothing
    op = OP(func=3, src=ctypes.addressof(names), flags=0x40 | 0x10 | 0x4 | 0x400)
    try:
        return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted
    except OSError:
        return False


def move_local(src: Path, dst: Path) -> list[str]:
    """This computer's part (core/places.py) to `dst`: made beside it first, then named, so a start that is cut off
    leaves either the old place or the whole new one. Returns what stayed behind."""
    keep = dst.is_dir() and {p.name for p in dst.iterdir()} <= {"location.json"}
    if dst.exists() and not keep:
        raise ValueError(f"{dst} is not empty")
    tmp = dst.with_name(dst.name + ".partial")
    _wipe(tmp)
    def skip(rel: Path) -> bool:
        return (rel.parts[0] in ("browser", "webview", "providers") and rel.name in REBUILT
                or rel.parts[0] == "providers" and rel.parts[-2:] == (".cache", "npm")
                # its build is made again; the pointer stays; a lock is not data
                or rel.name in ("career-ops-web.json", "location.json", "lockfile"))
    try:
        tmp.mkdir(parents=True)
        copy_checked((src / r, tmp / r) for r in files(src, skip))
        sync = tmp / "career-ops-sync.json"     # what was last written into the checkout, by its path
        if sync.is_file():
            sync.write_text(repoint(sync.read_text(encoding="utf-8"), src, dst), encoding="utf-8")
        prefs = tmp / "prefs.json"
        if not prefs.is_file():
            prefs.write_text("{}", encoding="utf-8")
        prefs.write_text(repoint(prefs.read_text(encoding="utf-8"), src, dst), encoding="utf-8")
        if keep:
            for p in tmp.iterdir():      # prefs.json last: with it the new place counts
                if p.name != "prefs.json":
                    p.rename(dst / p.name)
            prefs.rename(dst / "prefs.json")
        else:
            tmp.rename(dst)
    except BaseException:
        if keep and not (dst / "prefs.json").exists():
            for p in dst.iterdir():
                if p.name != "location.json":
                    _wipe(p)
        _wipe(tmp)
        raise
    _wipe(tmp)
    if (src / "location.json").exists():     # the default place keeps the word of where it went
        return discard([p for p in src.iterdir() if p.name != "location.json"])
    return discard([src])


def repoint(text: str, old: Path, new: Path) -> str:
    """`text` (JSON or plain) with every full path under `old` naming `new` instead."""
    import json
    for a, b in ((json.dumps(str(old), ensure_ascii=False)[1:-1], json.dumps(str(new), ensure_ascii=False)[1:-1]),
                 (old.as_posix(), new.as_posix())):
        text = text.replace(a, b)
    return text


def slug(cwd: Path) -> str:
    return "".join(c if c.isascii() and c.isalnum() else "-" for c in str(cwd))


def follow_sessions(sessions: Iterable[str], old: Path, new: Path, home: Path | None = None) -> int:
    """Claude Code keeps a conversation under the folder it ran in and looks for it there only: copied to the new
    folder's name, a chat goes on after its data moved. Its own copy at the old name stays Claude Code's."""
    projects = Path(home or os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    src, dst = projects / slug(old), projects / slug(new)
    n = 0
    if src == dst or len(dst.name) > 200:
        return 0
    for sid in sessions:
        f = src / f"{sid}.jsonl"
        if not f.is_file() or (dst / f.name).exists():
            continue
        try:
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / f.name)
            if (src / sid).is_dir():
                shutil.copytree(src / sid, dst / sid, dirs_exist_ok=True)
            n += 1
        except OSError:
            pass     # the chat starts a new session, as it does when a session is gone
    return n
