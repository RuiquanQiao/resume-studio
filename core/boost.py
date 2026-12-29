"""The app's turn at the processor while its window opens (Windows).

Opening takes some three seconds of work in several processes (Python, WebView2's). With every core busy with other
programs' work (a build, a test run), each of these steps queued behind it and the window took ten seconds and more
(2026-12-30). From the start until the window shows, the app's own processes go first, as Windows itself does for
the program in front; then each goes back to what it was."""
from __future__ import annotations

import os
import threading

NORMAL, ABOVE = 0x20, 0x8000
PACE = 0.25         # seconds between two looks for processes WebView2 has started since (a look costs some 10 ms)
LIMIT = 45.0        # a window that never shows doesn't keep this up


class Boost:
    def __init__(self) -> None:
        self._raised: set[int] = set()
        self._over = threading.Event()

    def start(self) -> None:
        if os.name != "nt":
            return
        try:
            self._k = _kernel()
            self._raise(os.getpid())
        except Exception:  # noqa: BLE001 - only speed: the window opens without it
            self._over.set()

    def follow(self) -> None:
        """WebView2 is about to start: its processes too, as they come."""
        if os.name == "nt" and not self._over.is_set():
            threading.Thread(target=self._watch, name="boost", daemon=True).start()

    def stop(self) -> None:
        """The window shows: everyone back to normal."""
        self._over.set()
        for pid in list(self._raised):
            self._set(pid, NORMAL, only_if=ABOVE)
        self._raised.clear()

    def _watch(self) -> None:
        waited = 0.0
        try:
            while not self._over.wait(PACE) and waited < LIMIT:
                waited += PACE
                for pid in _webview_children(self._k, os.getpid()) - self._raised:
                    if not self._over.is_set():
                        self._raise(pid)
        finally:
            self.stop()

    def _raise(self, pid: int) -> None:
        if self._set(pid, ABOVE, only_if=NORMAL):
            self._raised.add(pid)

    def _set(self, pid: int, to: int, only_if: int) -> bool:
        h = self._k.OpenProcess(0x0200 | 0x1000, False, pid)   # SET_INFORMATION | QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            return self._k.GetPriorityClass(h) == only_if and bool(self._k.SetPriorityClass(h, to))
        finally:
            self._k.CloseHandle(h)


def _kernel():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]
    k.GetPriorityClass.argtypes, k.SetPriorityClass.argtypes = [w.HANDLE], [w.HANDLE, w.DWORD]
    k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = w.HANDLE, [w.DWORD, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def _webview_children(k, root: int) -> set[int]:
    """WebView2's processes started by `root`, and those they started."""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD),
                    ("threads", w.DWORD), ("parent", w.DWORD), ("base", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]

    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    e, found = Entry(size=ctypes.sizeof(Entry)), []
    try:
        more = k.Process32FirstW(w.HANDLE(snap), ctypes.byref(e))
        while more:
            if e.name.lower() == "msedgewebview2.exe":
                found.append((e.pid, e.parent))
            more = k.Process32NextW(w.HANDLE(snap), ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    ours: set[int] = set()
    while True:
        new = {pid for pid, parent in found if parent == root or parent in ours} - ours
        if not new:
            return ours
        ours |= new
