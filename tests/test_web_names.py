"""The window's scripts share one scope (web/index.html loads them one after another)."""
from __future__ import annotations

import collections
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def test_no_two_scripts_give_the_same_name_to_two_things():
    """Two functions of one name, the later one wins without a word, and a const of a name already taken stops its whole
    script: two changes made side by side each added a `loadFailed` and a `draftOf` (2026-12-24)."""
    where = collections.defaultdict(list)
    for name in re.findall(r'<script src="([\w./-]+\.js)"', (WEB / "index.html").read_text(encoding="utf-8")):
        if not (WEB / name).exists():
            continue                                               # window.js is made by the server
        text = (WEB / name).read_text(encoding="utf-8")
        for m in re.finditer(r"^(?:async )?(?:function\*?|const|let|class) (\w+)", text, re.M):
            where[m[1]].append(name)
    assert len(where) > 500                                        # it does read them
    assert not {k: v for k, v in where.items() if len(v) > 1}
