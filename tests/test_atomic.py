"""Saving a file by swapping a fresh copy in (core/atomic.py) while Windows refuses the swap for a moment."""
from __future__ import annotations

import os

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
