"""One line appended to a log several fake agent processes share (tests/fake_agents.py, tests/fake_claude.py).

Windows has no atomic append: the C runtime seeks to the end, then writes, so two processes writing at once
overwrote each other's lines and a test read half a line now and then (2026-11-04). Each line is written under a
lock on the file's first byte.
"""
from __future__ import annotations

import json
import os


def append_line(path: str, obj: object) -> None:
    data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, data)
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, data)
    finally:
        os.close(fd)


def read_log(path) -> list[dict]:
    """The log's whole lines, for a test to read while the fake agents write. The writer's lock on the first byte
    refuses a read on Windows for that moment ("Permission denied", CI 2026-12-02): it is read again shortly; a
    line still being written (no newline yet) is left for the next look."""
    import time
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return []
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 0):
        try:
            text = p.read_text(encoding="utf-8")
            break
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)
    whole = text if text.endswith("\n") else text[:text.rfind("\n") + 1]
    return [json.loads(x) for x in whole.splitlines() if x.strip()]


def fake_title(prompt: str) -> str:
    """What the stand-ins answer when asked to name a chat (core/naming.py): the message's start after "AI名 ";
    NONAME in the message: no answer (the ask fails); LATETITLE: the answer takes 1.5 s."""
    import time
    msg = prompt.split("<message>", 1)[-1].split("</message>", 1)[0].strip()
    if "NONAME" in msg:
        return ""
    if "LATETITLE" in msg:
        time.sleep(1.5)
    return "AI名 " + msg[:10]
