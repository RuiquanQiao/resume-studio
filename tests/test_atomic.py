"""Saving a file by swapping a fresh copy in (core/atomic.py) while Windows refuses the swap for a moment."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import atomic
from core.chat import ChatStore


def refusing(monkeypatch, times: int) -> list:
    """os.replace answers "Access is denied" `times` times (a reader has the file open), then works."""
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= times:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    return calls


def test_a_chat_is_saved_although_windows_refuses_the_swap_for_a_moment(tmp_path, monkeypatch):
    """CI, 2026-12-02: a message sent while the chat's file was being read answered 500 ("Access is denied" on
    the swap) and the message was lost."""
    store = ChatStore(tmp_path / "chats")
    calls = refusing(monkeypatch, 2)
    store.save_messages("c1", [{"role": "user", "text": "你好"}])
    assert len(calls) == 3 and store.messages("c1")[0]["text"] == "你好"
    assert not list((tmp_path / "chats").glob("*.tmp"))


def test_a_swap_refused_for_good_still_says_so(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a.json"
    src.write_text("{}", encoding="utf-8")
    calls = refusing(monkeypatch, 99)
    with pytest.raises(PermissionError):
        atomic.replace(src, dst)
    assert len(calls) == len(atomic.WAITS) + 1


def test_every_swap_of_a_file_goes_through_the_one_that_tries_again():
    """Four writers had their own os.replace, two of them giving up at the first refusal: career-ops' cv.md, read by
    its owner at that moment, answered 500 (CI, 2026-12-24)."""
    root = Path(atomic.__file__).resolve().parent.parent
    own = [f"{p.relative_to(root).as_posix()}:{n}" for part in ("autofill", "core", "interview", "jobhunt", "jobs", "plugins", "resume")
           for p in (root / part).rglob("*.py") if p != Path(atomic.__file__).resolve()
           for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if "os.replace(" in line.split("#")[0]]
    assert not own, f"use core.atomic.replace: {own}"
