"""The stylesheets' cascade: a rule for a narrow window or pane must come after the plain rule it changes.

2026-12-29: the preview toolbar's narrow rules stood above the plain ones for the same selectors, so they never applied
and the toolbar broke over three rows. Both kinds have the same weight; the later one wins.
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def dead_rules(css: str) -> list[str]:
    """Declarations inside @media/@container that a later plain rule for the same selector overrides."""
    s = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m[0]), css, flags=re.S)
    rules: list[tuple[int, str, str, set[str]]] = []

    def walk(a: int, b: int, ctx: str) -> None:
        while (j := s.find("{", a, b)) >= 0:
            head = s[a:j].split(";")[-1].strip()
            depth, k = 1, j + 1
            while depth and k < b:
                depth += {"{": 1, "}": -1}.get(s[k], 0)
                k += 1
            if re.match("@(media|container)", head):
                walk(j + 1, k - 1, head)
            elif not head.startswith("@"):
                props = {p.split(":")[0].strip() for p in s[j + 1:k - 1].split(";") if ":" in p and "!important" not in p}
                rules.extend((s.count("\n", 0, j) + 1, ctx, " ".join(sel.split()), props)
                             for sel in re.split(r",(?![^(]*\))", head))
            a = k

    walk(0, len(s), "")
    return [f"line {n}: {sel} {sorted(p & p2)} under {ctx} is overridden at line {n2}"
            for i, (n, ctx, sel, p) in enumerate(rules) if ctx
            for n2, ctx2, sel2, p2 in rules[i + 1:] if not ctx2 and sel2 == sel and p & p2]


def test_no_narrow_rule_is_overridden_by_a_later_plain_one():
    assert dead_rules("@media (max-width: 9px) { .a { top: 0; } }\n.a { top: 1px; }")   # it can tell
    for f in ("style.css", "chat.css", "looks.css"):
        assert not dead_rules((WEB / f).read_text(encoding="utf-8")), f


def test_no_fold_shows_the_browsers_own_triangle():
    """Every <summary> the window draws has its own mark: the browser's is hidden for it."""
    css = "".join((WEB / f).read_text(encoding="utf-8") for f in ("style.css", "chat.css", "looks.css"))
    for cls in ("fact-fold", "hist-diff", "co-site-proof", "post-closed", "iv-sec", "iv-basis", "rep-sec", "thought", "tool-group"):
        assert re.search(re.escape(cls) + r"[^{}]*summary[^{}]*::-webkit-details-marker\s*\{\s*display: none", css), cls
