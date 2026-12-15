"""Interview preparation (docs/INTERVIEW.md): one record per interview, each with its question bank.

    resume-studio-data/interview/interviews.json
        {"next": 3, "interviews": [{id: "I1", app: "A3", created, updated,
                                    questions: [{cat, q, a, status, follow_ups: [{q, a, status?, follow_ups…}]}]}]}

An interview belongs to an application of the tracker (`app`, jobhunt/store.py): its company, role, description and
booked rounds come from there and are never copied. The general preparation ("G", `app` "") is always there and needs
no application. The questions an interviewer asks about one resume entry are not kept here: they stay on the entry
(`interview` in resume.yaml), so they serve every application the entry goes out with.

A question is addressed by its path, the way entry questions are: [2] is the third question, [2, 0] its first
follow-up. `cat` (only on a question, not on a follow-up) is one of CATS; `status` is how ready the user is with it.
Standard library only: scripts/interview.py uses it without the window."""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from core.atomic import replace
from core.i18n import t

CATS = ("intro", "tech", "behavior", "company", "reverse")
STATUS = ("todo", "weak", "ready")
GENERAL = "G"
MAX_Q, MAX_A = 2000, 20000
MAX_DEPTH = 6


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- one list of questions (here or on an entry)
def _path(path: Any) -> list[int]:
    if isinstance(path, str):
        path = [p for p in path.replace(",", ".").split(".") if p.strip()]
    try:
        out = [int(p) for p in path or []]
    except (TypeError, ValueError):
        raise ValueError(t("A question is named by its number, such as 2 or 2.0"))
    if not out or any(i < 0 for i in out) or len(out) > MAX_DEPTH:
        raise ValueError(t("A question is named by its number, such as 2 or 2.0"))
    return out


def node(items: list, path: Any) -> Any:
    """The question at `path` ([2, 0]: the first follow-up of the third question)."""
    p = _path(path)
    cur: Any = None
    for n, i in enumerate(p):
        xs = items if n == 0 else (cur.get("follow_ups") or [])
        if i >= len(xs):
            raise KeyError(t("That question isn't there any more"))
        cur = xs[i]
    return cur


def _status(v: Any) -> str:
    s = str(v or "todo").strip()
    if s not in STATUS:
        raise ValueError(t("Unknown status “{value}”: use one of {all}", value=s, all=", ".join(STATUS)))
    return s


def clean(item: Any, *, top: bool, cats: bool, depth: int = 0) -> dict:
    """A question as it is kept: what the AI or the window sent, checked. `cats`: this list sorts questions by `cat`."""
    if not isinstance(item, dict):
        raise ValueError(t("A question is an object with q (the question) and a (the answer)"))
    out: dict = {"q": str(item.get("q") or "").strip()[:MAX_Q], "a": str(item.get("a") or "").strip()[:MAX_A]}
    if top and cats:
        cat = str(item.get("cat") or "").strip()
        if cat not in CATS:
            raise ValueError(t("Unknown category “{value}”: use one of {all}", value=cat or "?", all=", ".join(CATS)))
        out = {"cat": cat, **out}
    if item.get("status") not in (None, "", "todo"):
        out["status"] = _status(item.get("status"))
    ups = item.get("follow_ups") or []
    if ups and depth < MAX_DEPTH - 1:
        out["follow_ups"] = [clean(x, top=False, cats=cats, depth=depth + 1) for x in ups]
    return out


def add(items: list, new: list, path: Any = None, *, cats: bool) -> int:
    """Questions at the end of the list, or follow-ups of the question at `path`."""
    if not isinstance(new, list):
        new = [new]
    if path in (None, "", []):
        made = [clean(x, top=True, cats=cats) for x in new]
        items.extend(made)
    else:
        p = _path(path)
        q = node(items, p)
        made = [clean(x, top=False, cats=cats, depth=len(p)) for x in new]
        if "follow_ups" not in q or q["follow_ups"] is None:
            q["follow_ups"] = []
        q["follow_ups"].extend(made)
    return len(made)


def edit(items: list, path: Any, fields: dict, *, cats: bool) -> Any:
    q = node(items, path)
    if "q" in fields:
        q["q"] = str(fields["q"] or "")[:MAX_Q]
    if "a" in fields:
        q["a"] = str(fields["a"] or "")[:MAX_A]
    if "status" in fields:
        s = _status(fields["status"])
        if s == "todo":
            q.pop("status", None)
        else:
            q["status"] = s
    if "cat" in fields and cats and len(_path(path)) == 1:
        c = str(fields["cat"] or "")
        if c not in CATS:
            raise ValueError(t("Unknown category “{value}”: use one of {all}", value=c or "?", all=", ".join(CATS)))
        q["cat"] = c
    return q


def remove(items: list, path: Any) -> None:
    p = _path(path)
    node(items, p)   # there, or KeyError
    parent = items if len(p) == 1 else node(items, p[:-1])["follow_ups"]
    del parent[p[-1]]
    if len(p) > 1 and not parent:
        node(items, p[:-1]).pop("follow_ups", None)


def count(items: list) -> int:
    """Every question and follow-up."""
    return sum(1 + count(x.get("follow_ups") or []) for x in items or [])


# ---------------------------------------------------------------- the file
class Interviews:
    def __init__(self, state_dir: Path) -> None:
        self.dir = Path(state_dir) / "interview"
        self.path = self.dir / "interviews.json"
        self.lock = threading.RLock()

    def signature(self) -> Any:
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            raise ValueError(t("{path} can't be read; fix or delete it", path=str(self.path)))
        if not isinstance(data, dict):
            data = {}
        data.setdefault("next", 1)
        ivs = data.setdefault("interviews", [])
        if not any(x.get("id") == GENERAL for x in ivs):
            ivs.insert(0, {"id": GENERAL, "app": "", "created": "", "updated": "", "questions": []})
        for x in ivs:
            x.setdefault("questions", [])
        return data

    def _save(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        replace(tmp, self.path)

    def all(self) -> list[dict]:
        with self.lock:
            return self._load()["interviews"]

    @staticmethod
    def _find(data: dict, iid: str) -> dict:
        r = str(iid or "").strip()
        hit = next((x for x in data["interviews"] if x["id"] == r), None) \
            or next((x for x in data["interviews"] if r and x.get("app") == r), None)   # its application's id works too
        if not hit:
            raise KeyError(t("No interview “{ref}”", ref=r))
        return hit

    def get(self, iid: str) -> dict:
        with self.lock:
            return self._find(self._load(), iid)

    def open_for(self, app: str) -> tuple[dict, bool]:
        """The interview of an application: the one there is, or a new one. (record, made now)"""
        a = str(app or "").strip()
        if not a:
            raise ValueError(t("Name the application"))
        with self.lock:
            data = self._load()
            hit = next((x for x in data["interviews"] if x.get("app") == a), None)
            if hit:
                return hit, False
            iv = {"id": f"I{data['next']}", "app": a, "created": now(), "updated": now(), "questions": []}
            data["next"] += 1
            data["interviews"].append(iv)
            self._save(data)
            return iv, True

    def delete(self, iid: str) -> None:
        with self.lock:
            data = self._load()
            iv = self._find(data, iid)
            if iv["id"] == GENERAL:
                raise ValueError(t("The general preparation can't be deleted"))
            data["interviews"].remove(iv)
            self._save(data)

    def _change(self, iid: str, fn) -> Any:
        with self.lock:
            data = self._load()
            iv = self._find(data, iid)
            out = fn(iv["questions"])
            iv["updated"] = now()
            self._save(data)
            return out

    def add(self, iid: str, items: list, path: Any = None) -> int:
        return self._change(iid, lambda qs: add(qs, items, path, cats=True))

    def edit(self, iid: str, path: Any, fields: dict) -> dict:
        return self._change(iid, lambda qs: dict(edit(qs, path, fields, cats=True)))

    def remove(self, iid: str, path: Any) -> None:
        self._change(iid, lambda qs: remove(qs, path))
