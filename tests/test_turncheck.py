"""An AI's edit to the data file keeps a copy of the text before it, and a reply that broke the file is sent back
to the same chat to fix (2026-12-17: an AI edit wrote seven entries twice, with nothing kept to go back to and
nothing said to the AI)."""
from __future__ import annotations

import time

from core.watcher import FileWatcher
from resume import turncheck
from resume.service import Studio


def outside_copies(data_file):
    return sorted((data_file.parent / "resume-studio-data" / "history").glob("*-outside.yaml"))


def watcher_for(st):
    w = FileWatcher(st.store.path, st.store.digest_text, lambda d: None, before=st.store.keep_outside)
    w._check()   # what the file holds when the window starts
    return w


def written_twice(text: str, entry_id: str) -> str:
    """The text with one entry written again right after itself, as a text edit can do."""
    lines = text.splitlines(keepends=True)
    start = next(i for i, ln in enumerate(lines) if ln.strip() == f"- id: {entry_id}")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("- id: ") or not lines[i].startswith(" "))
    return "".join(lines[:end] + lines[start:end] + lines[end:])


def test_an_outside_edit_keeps_the_text_before_it(data_file):
    st = Studio(data_file)
    w = watcher_for(st)
    before = data_file.read_text(encoding="utf-8")
    data_file.write_text(written_twice(before, "EXP-003"), encoding="utf-8")   # an AI's Edit, not the window
    w._check()
    kept = outside_copies(data_file)
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == before


def test_the_windows_own_save_keeps_no_second_copy(data_file):
    st = Studio(data_file)
    w = watcher_for(st)
    doc, _ = st.store.load()
    doc["entries"][0]["notes"] = "changed in the window"
    st.store.save(doc)   # keeps its own copy, as before
    w._check()
    assert outside_copies(data_file) == []


class FakeChats:
    def __init__(self):
        self.on_turn, self.on_end, self.sent = [], [], []

    def send(self, chat_id, text, shown=None):
        self.sent.append((chat_id, text, shown))

    def reply(self, chat_id, edit=None, ok=True, cancelled=False):
        for fn in self.on_turn:
            fn(chat_id, True)
        if edit:
            edit()
        for fn in self.on_end:
            fn(chat_id, ok, cancelled)
        for fn in self.on_turn:
            fn(chat_id, False)
        time.sleep(0.6)   # the follow-up goes out a moment after the reply ends


def test_a_reply_that_writes_an_entry_twice_is_sent_back(data_file):
    st = Studio(data_file)
    chats = FakeChats()
    turncheck.watch(st, chats)
    text = data_file.read_text(encoding="utf-8")
    chats.reply("c1", lambda: data_file.write_text(written_twice(text, "EXP-003"), encoding="utf-8"))
    assert len(chats.sent) == 1
    chat_id, told, shown = chats.sent[0]
    assert chat_id == "c1" and "EXP-003" in told and "EXP-003" in shown
    assert "delete the other" in told and "delete the other" not in shown   # the instruction is the agent's only


def test_what_is_not_the_replys_doing_is_left_alone(data_file):
    st = Studio(data_file)
    chats = FakeChats()
    turncheck.watch(st, chats)
    text = data_file.read_text(encoding="utf-8")
    broken = written_twice(text, "EXP-003")
    chats.reply("c1", lambda: data_file.write_text(broken, encoding="utf-8"), cancelled=True, ok=False)
    assert chats.sent == []   # stopped by the user: nothing is sent by itself
    chats.reply("c2", lambda: data_file.write_text(broken.replace("Solo developer", "Founder"), encoding="utf-8"))
    assert chats.sent == []   # the file was already wrong before this reply
    chats.reply("c3")
    assert chats.sent == []   # the file was not touched


def test_a_file_the_reply_left_unreadable_is_sent_back(data_file):
    st = Studio(data_file)
    chats = FakeChats()
    turncheck.watch(st, chats)
    chats.reply("c1", lambda: data_file.write_text("entries: [\n  - id: EXP-001\n", encoding="utf-8"))
    assert len(chats.sent) == 1


def test_sent_back_twice_at_most_in_a_row(data_file):
    st = Studio(data_file)
    chats = FakeChats()
    turncheck.watch(st, chats)
    text = data_file.read_text(encoding="utf-8")
    for n, eid in enumerate(["EXP-003", "EXP-002", "EXP-001"]):
        cur = data_file.read_text(encoding="utf-8")
        chats.reply("c1", lambda c=cur, e=eid: data_file.write_text(written_twice(c, e), encoding="utf-8"))
    assert len(chats.sent) == 2
    assert text   # the sample data had all three entries
