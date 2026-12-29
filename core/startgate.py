"""What a start may leave for later: the window shows first.

Each installed agent is asked at every start what it offers (its models, its modes), which starts its command line:
three programs of a hundred megabytes and more, loading while Python, WebView2 and the page load too (2026-12-29).
Whatever nobody looks at in the first second waits here until the page has drawn (`POST /api/drawn`)."""
from __future__ import annotations

import threading

_drawn = threading.Event()
_drawn.set()              # served to a browser, or in a test: nothing to wait for
SETTLE = 0.6              # the page's own first requests (chats, jobs, the preview) come before it


def hold() -> None:
    """A window is about to open."""
    _drawn.clear()


def release() -> None:
    _drawn.set()


def wait(timeout: float = 20) -> None:
    """Return once the window has drawn (or never said so within `timeout`)."""
    if _drawn.is_set():
        return
    _drawn.wait(timeout)
    threading.Event().wait(SETTLE)
