"""After every AI reply that changed the data file, the window reads the file and sends what the reply broke back
to the same chat, so the AI fixes it in the same piece of work.

Chats edit resume.yaml as text (Claude Code's Edit tool). One such edit wrote seven entries twice, the second time
with another project's tech line and folder spliced in, and nothing said so to the AI (2026-12-17). The window's own
warnings showed it to the user only. Problems the file had before the reply are not this reply's to fix and are
left out; a reply the user stopped is not followed up.
"""
from __future__ import annotations

import threading
from typing import Any

from core.i18n import t

from . import model

AGAIN = 2   # times one chat is sent back by itself in a row; after that the window's warning stands


def problems(store: Any) -> tuple[str | None, list[str]]:
    """(digest of the file, what is wrong with it); a file that can't be read is one problem."""
    try:
        doc, digest = store.load()
    except Exception as e:  # noqa: BLE001 - a broken file is exactly what this looks for
        return None, [t("The file can't be read: {error}", error=str(e).splitlines()[0][:300] if str(e) else type(e).__name__)]
    return digest, model.validate(doc)


def message(found: list[str], path: str) -> tuple[str, str]:
    """(what the agent is told, what the chat shows)."""
    shown = t("The window checked the resume after this reply and found:") + "\n" + "\n".join("- " + x for x in found)
    told = (shown + f"\n\nFix each of these in `{path}` before you stop. Two entries with one ID are one entry written "
            "twice: compare the copies field by field, keep the right text in one of them, and delete the other; check "
            "that its tech line and evidence folders belong to that entry and not to its neighbour. Change nothing else.")
    return told, shown


def watch(studio: Any, chats: Any) -> None:
    """Follow every chat of this data file (core/chat.py on_turn / on_end)."""
    started: dict[str, tuple[str | None, set[str]]] = {}
    sent: dict[str, int] = {}

    def on_turn(chat_id: str, running: bool) -> None:
        if running and chat_id not in started:
            digest, found = problems(studio.store)
            started[chat_id] = (digest, set(found))

    def on_end(chat_id: str, ok: bool, cancelled: bool) -> None:
        before = started.pop(chat_id, None)
        if before is None or cancelled or not ok:
            sent.pop(chat_id, None)
            return
        digest, found = problems(studio.store)
        if digest is not None and digest == before[0]:
            return   # the reply didn't touch the file
        new = [x for x in found if x not in before[1]]
        if not new:
            sent.pop(chat_id, None)
            return
        n = sent.get(chat_id, 0)
        if n >= AGAIN:
            sent.pop(chat_id, None)
            return
        sent[chat_id] = n + 1
        told, shown = message(new, str(studio.store.path))

        def again() -> None:
            try:
                chats.send(chat_id, told, shown=shown)
            except Exception:  # noqa: BLE001 - the chat was archived or another reply began: the warning stands
                sent.pop(chat_id, None)

        # after this reply has ended everywhere (its "done" event goes out right after on_end)
        threading.Timer(0.3, again).start()

    chats.on_turn.append(on_turn)
    chats.on_end.append(on_end)
