"""Interview preparation (docs/INTERVIEW.md): one record per interview, each with its question bank.

    resume-studio-data/interview/interviews.json
        {"next": 3, "next_session": 4,
         "interviews": [{id: "I1", app: "A3", created, updated,
                         questions: [{cat, q, a, status, asked: ["一面"], follow_ups: [{q, a, status?, follow_ups…}]}],
                         sessions: [{id: "S1", kind: "mock" | "real", at, round, notes, summary, score,
                                     items: [{q, a, ref, score, went, feedback}]}]}]}

`sessions` are what happened: a mock interview the AI ran in the chat (`mock`: each answer scored 1-5 with feedback,
an overall score out of 100), or the user's review of a real round (`real`: the questions actually asked, how each
went, the user's own `notes`; the AI's `summary` and `feedback` beside them, never over them). An item's `ref` names the
bank question it was about: "3" or "3.0" in the interview, "EXP-002/1" on an entry. `asked` on a question: the real
rounds it came up in.

An interview belongs to an application of the tracker (`app`, jobhunt/store.py): its company, role, description and
booked rounds come from there and are never copied. The general preparation ("G", `app` "") is always there and needs
no application. The questions an interviewer asks about one resume entry are not kept here: they stay on the entry
(`interview` in resume.yaml), so they serve every application the entry goes out with.

A question is addressed by its path, the way entry questions are: [2] is the third question, [2, 0] its first
follow-up. `cat` (only on a question, not on a follow-up) is one of CATS; `status` is how ready the user is with it.
Standard library only: scripts/interviews.py uses it without the window."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from core.atomic import replace
from core.i18n import t

CATS = ("intro", "tech", "behavior", "company", "reverse")
STATUS = ("todo", "weak", "ready")
KINDS = ("mock", "real")
WENT = ("good", "ok", "poor")
MAX_ITEMS = 60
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
    asked = _asked(item.get("asked"))
    if asked:
        out["asked"] = asked
    ups = item.get("follow_ups") or []
    if ups and depth < MAX_DEPTH - 1:
        out["follow_ups"] = [clean(x, top=False, cats=cats, depth=depth + 1) for x in ups]
    return out


def _asked(v: Any) -> list[str]:
    """The real rounds a question came up in: a list of short names, each once."""
    if v in (None, "", []):
        return []
    xs = v if isinstance(v, list) else [v]
    out: list[str] = []
    for x in xs:
        x = str(x or "").strip()[:40]
        if x and x not in out:
            out.append(x)
    return out[:10]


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
    if "asked" in fields:
        asked = _asked(fields["asked"])
        if asked:
            q["asked"] = asked
        else:
            q.pop("asked", None)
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


_REF = re.compile(r"(?:(.+)/)?(\d+(?:\.\d+)*)")


def ref_after(ref: str, gone: list[int], entry: str = "") -> str:
    """A record's link to a bank question once the one at `gone` is deleted: links count places, so those behind it
    move up one, and a link to what went is dropped (""). `entry`: the entry the list belongs to, "" the interview's."""
    m = _REF.fullmatch(ref)
    if not m or (m[1] or "") != entry:
        return ref
    p, k = [int(x) for x in m[2].split(".")], len(gone) - 1
    if p[:k] != gone[:k] or len(p) <= k or p[k] < gone[k]:
        return ref
    if p[k] == gone[k]:
        return ""
    p[k] -= 1
    return (entry + "/" if entry else "") + ".".join(map(str, p))


def _move_refs(iv: dict, gone: list[int], entry: str = "") -> bool:
    changed = False
    for it in (x for s in iv["sessions"] for x in s.get("items") or []):
        if it.get("ref"):
            to = ref_after(it["ref"], gone, entry)
            if to != it["ref"]:
                changed = True
                if to:
                    it["ref"] = to
                else:
                    del it["ref"]
    return changed


def count(items: list) -> int:
    """Every question and follow-up."""
    return sum(1 + count(x.get("follow_ups") or []) for x in items or [])


# ---------------------------------------------------------------- what happened: mock interviews and real rounds
def _score(v: Any, top: int) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        raise ValueError(t("A score is a number from {low} to {high}", low=1 if top == 5 else 0, high=top))
    if not (0 if top == 100 else 1) <= n <= top:
        raise ValueError(t("A score is a number from {low} to {high}", low=1 if top == 5 else 0, high=top))
    return n


def clean_item(item: Any) -> dict:
    """One question of a session: what was asked, what the user said, how it went."""
    if not isinstance(item, dict):
        raise ValueError(t("Each question of a record is an object with q (what was asked)"))
    out: dict = {"q": str(item.get("q") or "").strip()[:MAX_Q], "a": str(item.get("a") or "").strip()[:MAX_A]}
    ref = str(item.get("ref") or "").strip()[:80]
    if ref:
        out["ref"] = ref
    sc = _score(item.get("score"), 5)
    if sc is not None:
        out["score"] = sc
    went = str(item.get("went") or "").strip()
    if went:
        if went not in WENT:
            raise ValueError(t("Unknown value “{value}”: use one of {all}", value=went, all=", ".join(WENT)))
        out["went"] = went
    fb = str(item.get("feedback") or "").strip()[:MAX_A]
    if fb:
        out["feedback"] = fb
    return out


def clean_session(b: Any, *, kind: str | None = None) -> dict:
    if not isinstance(b, dict):
        raise ValueError(t("A record is an object with items (the questions)"))
    k = str(kind or b.get("kind") or "mock")
    if k not in KINDS:
        raise ValueError(t("Unknown value “{value}”: use one of {all}", value=k, all=", ".join(KINDS)))
    items = b.get("items") or []
    if not isinstance(items, list):
        raise ValueError(t("A record is an object with items (the questions)"))
    out: dict = {"kind": k, "at": str(b.get("at") or now())[:19], "items": [clean_item(x) for x in items[:MAX_ITEMS]]}
    for f, n in (("round", 60), ("notes", MAX_A), ("summary", MAX_A)):
        v = str(b.get(f) or "").strip()[:n]
        if v:
            out[f] = v
    sc = _score(b.get("score"), 100)
    if sc is not None:
        out["score"] = sc
    return out


def merge_review(old: dict, new: dict) -> dict:
    """The AI's pass over a record: the user's words stay. Items it numbers (`n`) get its feedback and ref; items with
    no number are new and go at the end; the summary and score are its own fields, beside the user's notes."""
    items = old.setdefault("items", [])
    for x in new.get("items") or []:
        if not isinstance(x, dict):
            raise ValueError(t("Each question of a record is an object with q (what was asked)"))
        n = x.get("n")
        if n in (None, ""):
            items.append(clean_item(x))
            continue
        try:
            it = items[int(n)]
        except (TypeError, ValueError, IndexError):
            raise KeyError(t("The record has no question {n}", n=n))
        got = clean_item({**it, **{k: x[k] for k in ("feedback", "ref", "score") if k in x}})
        it.update({k: got[k] for k in ("feedback", "ref", "score") if k in got})
        if not it.get("went") and x.get("went"):
            it["went"] = clean_item({"q": "-", "went": x["went"]})["went"]
    for f in ("summary",):
        v = str(new.get(f) or "").strip()
        if v:
            old[f] = v[:MAX_A]
    sc = _score(new.get("score"), 100)
    if sc is not None:
        old["score"] = sc
    if not old.get("round") and new.get("round"):
        old["round"] = str(new["round"]).strip()[:60]
    return old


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
        data.setdefault("next_session", 1)
        ivs = data.setdefault("interviews", [])
        if not any(x.get("id") == GENERAL for x in ivs):
            ivs.insert(0, {"id": GENERAL, "app": "", "created": "", "updated": "", "questions": []})
        for x in ivs:
            x.setdefault("questions", [])
            x.setdefault("sessions", [])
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
            iv = {"id": f"I{data['next']}", "app": a, "created": now(), "updated": now(), "questions": [], "sessions": []}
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
        def run(data: dict, iv: dict) -> None:
            remove(iv["questions"], path)
            _move_refs(iv, _path(path))
        self._session_change(iid, run)

    def entry_removed(self, eid: str, path: Any) -> bool:
        """A question of a resume entry was deleted (resume.yaml): every record that links to that entry's follows."""
        with self.lock:
            data = self._load()
            if not any([_move_refs(iv, _path(path), eid) for iv in data["interviews"]]):   # a list: each is moved
                return False
            self._save(data)
            return True

    # ---- sessions
    def _session_change(self, iid: str, fn) -> Any:
        with self.lock:
            data = self._load()
            iv = self._find(data, iid)
            out = fn(data, iv)
            iv["updated"] = now()
            self._save(data)
            return out

    @staticmethod
    def _session(iv: dict, sid: str) -> dict:
        hit = next((x for x in iv["sessions"] if x.get("id") == str(sid or "").strip()), None)
        if not hit:
            raise KeyError(t("No record “{ref}”", ref=sid))
        return hit

    def add_session(self, iid: str, body: dict, *, kind: str | None = None) -> dict:
        def run(data: dict, iv: dict) -> dict:
            s = {"id": f"S{data['next_session']}", **clean_session(body, kind=kind)}
            if s["kind"] == "real" and not iv.get("app"):
                raise ValueError(t("A real round belongs to an application's interview, not the general preparation"))
            data["next_session"] += 1
            iv["sessions"].append(s)
            return s
        return self._session_change(iid, run)

    def edit_session(self, iid: str, sid: str, fields: dict) -> dict:
        """The user's own edit: round, date, notes, the items as they typed them."""
        def run(data: dict, iv: dict) -> dict:
            s = self._session(iv, sid)
            got = clean_session({**s, **fields}, kind=s["kind"])
            for f in ("round", "notes", "summary"):
                if f in fields and f not in got:
                    s.pop(f, None)
            s.update({k: v for k, v in got.items() if k != "kind"})
            return s
        return self._session_change(iid, run)

    def review(self, iid: str, sid: str, body: dict) -> dict:
        """The AI's pass over a record (merge_review): the user's words stay."""
        return self._session_change(iid, lambda data, iv: merge_review(self._session(iv, sid), body))

    def delete_session(self, iid: str, sid: str) -> None:
        def run(data: dict, iv: dict) -> None:
            iv["sessions"].remove(self._session(iv, sid))
        self._session_change(iid, run)
