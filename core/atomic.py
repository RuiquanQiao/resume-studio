"""Putting a freshly written file in place of the old one (write to x.tmp, then swap).

On Windows the swap fails with "Access is denied" while anything has the target open for a moment: another
thread of the app reading it, the window's watcher, an editor, a virus scanner. A save that failed there lost the
user's change (a chat's message answered 500 on CI, 2026-12-02), so every swap waits briefly and tries again.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

WAITS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8)   # about 1.6 s in all before the last try's error is let through


def replace(tmp: str | Path, target: str | Path) -> None:
    for wait in WAITS:
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, target)
