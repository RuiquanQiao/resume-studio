"""How long each part of a start took, kept for the last starts in <this computer's part>/logs/startup.jsonl.

"It opens slowly" can then be answered from the start that was slow: a step that took long on the clock and little of
the processor (`cpu`) was waiting for its turn, as when other programs keep every core busy; one that took both is
the app's own work."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

KEEP = 40
_marks: list[tuple[str, float, float]] = []
_done = False


def _began() -> float:
    """When this process was created, on time.time()'s clock."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        t = [wintypes.FILETIME() for _ in range(4)]
        if k.GetProcessTimes(k.GetCurrentProcess(), *t):
            return ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600
    return time.time()


BEGAN = _began()


def mark(step: str) -> None:
    """The start has come this far."""
    if not _done:
        _marks.append((step, round(time.time() - BEGAN, 2), round(time.process_time(), 2)))


def finish(folder: Path) -> dict | None:
    """The window is up: write the start down. Once per run."""
    global _done
    if _done or not _marks:
        return None
    _done = True
    entry = {"at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(BEGAN)), "total": _marks[-1][1],
             "steps": [{"step": s, "at": at, "cpu": cpu} for s, at, cpu in _marks]}
    path = folder / "logs" / "startup.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding="utf-8").splitlines()[-(KEEP - 1):] if path.exists() else []
        path.write_text("\n".join([*old, json.dumps(entry, ensure_ascii=False)]) + "\n", encoding="utf-8")
    except OSError:
        pass   # a full disk or a locked file: the window opens all the same
    return entry
