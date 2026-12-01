"""Reading resume.yaml while another program writes it in place (core/store.py YamlStore._current)."""
from __future__ import annotations

import shutil
import threading

from conftest import SAMPLE
from core.store import YamlStore


def test_a_file_being_written_in_place_is_read_once_it_is_whole(tmp_path):
    """CI, 2026-12-02: Claude Code's Edit tool (and an editor) write the file in place, emptying it for a moment; a
    render that read it then found no document and answered 500."""
    path = tmp_path / "resume.yaml"
    shutil.copy(SAMPLE, path)
    text = path.read_text(encoding="utf-8")
    store = YamlStore(path)
    path.write_text("", encoding="utf-8")                                     # emptied, the rest still to come
    threading.Timer(0.15, lambda: path.write_text(text, encoding="utf-8")).start()
    doc, digest = store.load()
    assert doc is not None and doc.get("entries"), "read while empty"
    assert digest == store.digest_text(text)


def test_a_file_that_stays_empty_still_reads_as_it_is(tmp_path):
    path = tmp_path / "resume.yaml"
    path.write_text("", encoding="utf-8")
    assert YamlStore(path).load()[0] is None                                   # as before: nothing waits for ever
