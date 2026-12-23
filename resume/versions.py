"""Versions of a subset: what it said at a moment the user chose, kept like commits.

A subset's resume depends on the shared library (entries, profile, section titles), so a version
freezes everything the subset renders: its own settings plus the visible layer of the entries it
picks, in every resume language. The fact layer (notes, evidence) and the mock interview are left
out: they are private and never part of what an employer got. The subset's name (`label`) and its
linked postings are kept but don't count as a change: renaming a subset doesn't make a new version.

Versions live next to the data file, one JSON file per subset in `resume-studio-data/subsets/`, oldest first,
numbered 1, 2, 3… They stay when a subset is deleted (an application may still point at one).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from core.i18n import t
from core.store import fingerprint, merge_into, to_plain

from . import model, skills
from core.atomic import replace as atomic_replace

FACT_KEYS = ("notes", "evidence", "interview")
SKILL_PICKS = ("show_skills", "hide_skills")   # live in the subset, kept in a version as what they made it show
UNCOUNTED = ("id", "label", "postings", "posting")   # kept with a version, but not what makes it different


_NOT_IN_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_DEVICES = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)   # Windows opens a device, not a file


def file_name(subset_id: str) -> str:
    """A subset's id as a file name: letters of every script stay (算法 is 算法.pdf). An id no file can be called
    exactly gets a short mark of its own, so two ids never share a file ("a/b" is not "a_b")."""
    name = _NOT_IN_NAMES.sub("_", subset_id).strip().rstrip(". ")[:80].rstrip(". ")
    if name and _DEVICES.fullmatch(name):
        name = "_" + name
    if name == subset_id:
        return name
    return f"{name or 'subset'}-{hashlib.sha1(subset_id.encode('utf-8')).hexdigest()[:6]}"


def old_file_name(subset_id: str) -> str:
    """The name before 2026-12-24: every run of other characters was one "_", so 算法 and 后端 shared a history."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", subset_id) or "subset"


def _visible(item: Any) -> dict:
    return {k: v for k, v in to_plain(item or {}).items() if k not in FACT_KEYS}


def content(doc: Any, subset: Any) -> dict:
    """What `subset` renders right now, independent of the rest of the file."""
    sub = to_plain(subset)
    by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
    picked = [by_id[str(i)] for i in sub.get("entries") or [] if str(i) in by_id]
    chosen = [_visible(e) for e in picked]
    used = {str(e.get("section")) for e in chosen}
    if isinstance(sub.get("layout"), dict):   # the bullet length range guides the writing; it prints nothing
        sub["layout"] = {k: v for k, v in sub["layout"].items() if k not in ("bullet_min", "bullet_max")}
    c = {"subset": {k: v for k, v in sub.items() if k not in ("postings", "posting", *SKILL_PICKS)},
         "profile": _visible(doc.get("profile")),
         "sections": [to_plain(s) for s in doc.get("sections") or [] if str(s.get("id")) in used],
         "entries": chosen}
    # a list section shows only the skills the chosen entries back (resume/skills.py): what each of its lines
    # shows is kept, when it isn't every item, since the version holds the chosen entries and not the library
    everywhere = skills.backed(doc, list(doc.get("entries") or []))
    shown = {}
    for e in picked:
        if skills.is_list(doc, e):
            items = to_plain(skills.visible(doc, sub, e, picked, everywhere))
            if items != to_plain(e.get("tech") or []):
                shown[str(e.get("id"))] = items
    if shown:
        c["skills_shown"] = shown
    return c


def digest(c: dict) -> str:
    return fingerprint({**c, "subset": {k: v for k, v in c["subset"].items() if k not in UNCOUNTED}})


def shape(c: dict) -> list:
    """What a version's major number is made of: which entries it picks, in what order, and how its sections
    are ordered and hidden."""
    s = c.get("subset") or {}
    used = {str(e.get("section")) for e in c.get("entries") or []}
    hidden = {str(x) for x in s.get("hide_sections") or []}
    order = [i for i in model.section_order({"sections": c.get("sections") or []}, s) if i in used and i not in hidden]
    return [[str(x) for x in s.get("entries") or []], order]


# Numbers are given only to what went out, and nobody types them (2026-11-15). The major number moves when the
# shape (entries, their order, the sections' order) differs from the last one sent; the minor one counts the
# different wordings sent under that major: v2.3 is the third. A send that says what an earlier one said is
# that earlier version again. A copy kept without being sent (before going back to a version) has no number.
def sent_order(vs: list[dict]) -> list[dict]:
    """The versions that went out, in the order they first went out (a copy sent later comes last)."""
    return sorted((v for v in vs if v.get("sent")), key=lambda v: (str(v.get("sent_at") or v.get("at") or ""), v["n"]))


def names(vs: list[dict]) -> dict[int, str]:
    out, major, minor, prev = {}, 0, 0, None
    for v in sent_order(vs):
        sh = shape(v.get("content") or {})
        if prev is None or sh != prev:
            major, minor = major + 1, 0
        minor += 1
        out[v["n"]] = f"{major}.{minor}"
        prev = sh
    return out


def next_name(vs: list[dict], c: dict, same: int | None = None) -> str:
    """The number `c` goes out as: the sent version it says exactly, or the next one."""
    named = names(vs)
    if same is not None and same in named:
        return named[same]
    sent = sent_order(vs)
    if not sent:
        return "1.1"
    major, _, minor = named[sent[-1]["n"]].partition(".")
    if shape(sent[-1].get("content") or {}) != shape(c):
        return f"{int(major) + 1}.1"
    return f"{major}.{int(minor) + 1}"


def as_doc(c: dict) -> dict:
    """A version as a data file of its own, so the normal view and renderer can show it."""
    sub = {**c["subset"], "_shown": c.get("skills_shown") or {}}
    return {"profile": c["profile"], "sections": c["sections"], "entries": c["entries"], "subsets": [sub]}


class Versions:
    def __init__(self, state_dir: Path):
        self.dir = Path(state_dir) / "subsets"
        self.lock = threading.RLock()
        self._tidied: dict[Path, int] = {}   # files looked at by _tidy, as they were then

    def _path(self, subset_id: str) -> Path:
        return self.dir / f"{file_name(subset_id)}.json"

    @staticmethod
    def _load(p: Path) -> dict | None:
        """A history file's content; None when there is no such file or it can't be understood."""
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("versions"), list) else None

    def _owners(self, p: Path, data: dict) -> dict[str, list[dict]]:
        """{subset id: its versions} in a history file: more than one id only in a file two ids shared (old_file_name)."""
        whole = str(data.get("id") or p.stem)
        out: dict[str, list[dict]] = {}
        for v in data["versions"]:
            own = str(((v.get("content") or {}).get("subset") or {}).get("id") or "")
            shared = own and own.casefold() != whole.casefold() and old_file_name(own).casefold() == p.stem.casefold()
            out.setdefault(own if shared else whole, []).append(v)
        return out

    def _split(self, p: Path) -> None:
        """A history file under an old name, or shared by several ids: each id's versions move to its own file. The file
        as it was is kept in `subsets/shared/` when several ids shared it; new files are written before it goes."""
        data = self._load(p)
        if data is None:
            return
        owners = self._owners(p, data)
        if all(self._path(i) == p for i in owners):
            return
        if len(owners) > 1:
            keep = self.dir / "shared" / p.name
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists():
                shutil.copyfile(p, keep)
        stays: tuple[str, list[dict]] | None = None
        for i, vs in owners.items():
            target = self._path(i)
            if target == p:
                stays = (i, vs)
                continue
            there = self._load(target)
            if there is None and target.exists():
                raise OSError(f"{target.name} can't be read")   # never written over: _tidy leaves both files as they are
            have = there["versions"] if there else []
            known = {(v.get("hash"), v.get("at")) for v in have}   # a split cut short is finished, nothing twice
            for v in vs:
                if (v.get("hash"), v.get("at")) not in known:
                    if any(x.get("n") == v.get("n") for x in have):
                        v = {**v, "n": max(x["n"] for x in have) + 1}
                    have = have + [v]
            self._write(i, {**data, "id": i, "versions": sorted(have, key=lambda v: v["n"])})
        if stays:
            self._write(stays[0], {**data, "id": stays[0], "versions": stays[1]})
        else:
            p.unlink()

    def _tidy(self, subset_id: str) -> None:
        """Files from before the id had its own name (file_name) are put right the first time they are looked at."""
        for p in {self._path(subset_id), self.dir / f"{old_file_name(subset_id)}.json"}:
            try:
                if p.exists() and self._tidied.get(p) != p.stat().st_mtime_ns:
                    with self.lock:
                        self._split(p)
                        if p.exists():
                            self._tidied[p] = p.stat().st_mtime_ns
            except OSError:
                pass   # held for a moment: the next look does it

    def _read(self, subset_id: str, to_write: bool = False) -> dict:
        """`to_write`: a file that is there but can't be read is never taken for an empty history and written over."""
        self._tidy(subset_id)
        p = self._path(subset_id)
        data = self._load(p)
        if data is None and to_write and p.exists():
            try:
                p.read_bytes()
            except OSError:
                raise OSError(t("The versions kept for this subset can't be read right now; please try again")) from None
            p.rename(p.with_name(f"{p.name}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}"))   # damaged: set aside, never lost
        return data or {"id": subset_id, "versions": []}

    def has(self, subset_id: str) -> bool:
        """A history is kept under this id (a subset's, or one deleted since)."""
        self._tidy(subset_id)
        return self._path(subset_id).exists()

    def _write(self, subset_id: str, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(subset_id)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        atomic_replace(tmp, p)

    # ---- reading ---------------------------------------------------------
    def all(self, subset_id: str) -> list[dict]:
        return self._read(subset_id)["versions"]

    def get(self, subset_id: str, n: int) -> dict | None:
        v = next((v for v in self.all(subset_id) if v.get("n") == n), None)
        if v is None:   # sent while two ids shared one file, and the other one's by its content
            data = self._load(self.dir / "shared" / f"{old_file_name(subset_id)}.json")
            v = next((v for v in (data or {}).get("versions", []) if v.get("n") == n), None)
            if v is not None:
                (v.get("content") or {}).get("subset", {})["id"] = subset_id
        return v

    def ids(self) -> set[str]:
        """Every subset id that has versions, including subsets deleted since."""
        out = set()
        if self.dir.is_dir():
            for p in self.dir.glob("*.json"):
                data = self._load(p)
                out |= {str((data or {}).get("id") or p.stem), *(self._owners(p, data) if data else ())}
        return out

    def status(self, subset_id: str, current: dict) -> dict:
        """Where the subset stands: its newest version, whether it changed since, and which version
        it says exactly (`same_as`: after going back to v1, it is v1 again, though v2 is newer)."""
        vs = self.all(subset_id)
        last = vs[-1] if vs else None
        h = digest(current)
        same = next((v["n"] for v in reversed(vs) if v.get("hash") == h), None)
        sent = sent_order(vs)
        sent_same = next((v["n"] for v in reversed(sent) if v.get("hash") == h), None)
        # `latest` / `same_as` are running numbers (what an application keeps); `names` are what the window shows
        # for the sent ones (v2.1); `next` is what the subset goes out as now; `last_sent` the last one that went out
        return {"count": len(vs), "latest": last["n"] if last else None,
                "changed": last is None or last.get("hash") != h, "same_as": same,
                "sent_same": sent_same, "last_sent": sent[-1]["n"] if sent else None,
                "last_sent_at": (sent[-1].get("sent_at") or sent[-1].get("at")) if sent else None,
                "names": {str(k): x for k, x in names(vs).items()}, "next": next_name(vs, current, sent_same)}

    def name(self, subset_id: str, n: int) -> str:
        return names(self.all(subset_id)).get(int(n), "")

    @staticmethod
    def summary(v: dict, name: str | None = None) -> dict:
        return {**{k: v.get(k) for k in ("n", "at", "note", "hash", "auto", "sent")}, "name": name or ""}

    # ---- writing ---------------------------------------------------------
    def commit(self, subset_id: str, c: dict, note: str = "", auto: bool = False, sent: bool = False) -> tuple[dict, bool]:
        """Keep `c` as the next version, unless it is the same as the newest one (or, when it goes out, as any
        one: going back to v1 and sending it sends v1). `sent` marks it as gone out. (version, created)"""
        with self.lock:
            data = self._read(subset_id, to_write=True)
            vs = data["versions"]
            h = digest(c)
            same = next((v for v in reversed(vs) if v.get("hash") == h), None)
            if same is not None and (same is vs[-1] or auto or sent):   # nothing new
                if sent and not same.get("sent"):
                    same["sent"], same["sent_at"] = True, time.strftime("%Y-%m-%dT%H:%M:%S")
                    self._write(subset_id, data)
                return same, False
            v = {"n": (vs[-1]["n"] + 1) if vs else 1, "hash": h, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "note": note.strip(), "content": c}
            if auto:
                v["auto"] = True
            if sent:
                v["sent"], v["sent_at"] = True, v["at"]
            vs.append(v)
            data["id"] = subset_id
            self._write(subset_id, data)
            return v, True

    def mark_sent(self, subset_id: str, sends: dict[int, str]) -> bool:
        """Versions an application records as sent ({n: when}), from before versions knew it themselves."""
        with self.lock:
            data = self._read(subset_id, to_write=True)
            changed = False
            for v in data["versions"]:
                if v.get("n") in sends and not v.get("sent"):
                    v["sent"], v["sent_at"] = True, sends[v["n"]] or v.get("at")
                    changed = True
            if changed:
                self._write(subset_id, data)
            return changed

    def set_note(self, subset_id: str, n: int, note: str) -> dict:
        with self.lock:
            data = self._read(subset_id, to_write=True)
            v = next((x for x in data["versions"] if x.get("n") == n), None)
            if v is None:
                raise KeyError(t("Version {n} doesn't exist", n=n))
            v["note"] = note.strip()
            v.pop("auto", None)
            self._write(subset_id, data)
            return v

    def rename(self, old: str, new: str) -> None:
        """A renamed subset keeps its history under the new id."""
        with self.lock:
            data = self._read(old, to_write=True)
            src, target = self._path(old), self._path(new)
            if not data["versions"]:
                return
            if target.exists() and not (src.exists() and target.samefile(src)):   # another subset's: never written over
                raise ValueError(t("ID {id} belonged to a deleted subset whose versions are kept. Please choose another ID", id=new))
            data["id"] = new
            for v in data["versions"]:   # each version renders (and comes back) under the new id
                (v.get("content") or {}).get("subset", {})["id"] = new
            self._write(new, data)
            if src.exists() and not src.samefile(target):   # the same file when only the case of a letter changed
                src.unlink()

    def rename_sections(self, renames: dict[str, str]) -> None:
        """Sections' ids changed in the file ({old: new}): the kept versions follow, or each would read as changed since
        it was sent, and going back to one would add the section a second time."""
        with self.lock:
            for p in list(self.dir.glob("*.json")) if self.dir.is_dir() else []:
                data = self._load(p)
                touched = False
                for v in (data or {}).get("versions", []):
                    c = v.get("content") or {}
                    ids = {str(s.get("id")) for s in c.get("sections") or []}
                    steps = {a: b for a, b in renames.items() if a in ids}
                    if not steps or set(steps.values()) & (ids - set(steps)):
                        continue
                    same = v.get("hash") == digest(c)
                    whole = {**c, "subsets": [c.get("subset") or {}]}
                    for a in steps:
                        model.rename_section(whole, a, "\0" + a)
                    for a, b in steps.items():
                        model.rename_section(whole, "\0" + a, b)
                    if same:
                        v["hash"] = digest(c)
                    touched = True
                if touched:
                    tmp = p.with_name(p.name + ".tmp")
                    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
                    atomic_replace(tmp, p)


# ---- comparing two versions (or a version and now) ---------------------------
def _lines(label: str, value: Any) -> list[str]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, dict):
        return [f"{label} · {lang}: {text}" for lang, text in value.items() if text not in (None, "")]
    if isinstance(value, list):
        return [f"{label}: " + ", ".join(model.tr(x, "en") if isinstance(x, dict) else str(x) for x in value)]
    return [f"{label}: {value}"]


def entry_text(e: dict) -> str:
    out: list[str] = []
    for key, label in (("title", t("Name")), ("subtitle", t("Subtitle")), ("location", t("Location")),
                       ("start", t("Start")), ("end", t("End")), ("link", t("Link"))):
        out += _lines(label, e.get(key))
        if key == "end" and e.get("expected"):
            out.append(t("End: expected"))
    if e.get("tech"):
        out.append(f"{t('Tech')}: " + ", ".join(model.tr(x, "en") for x in e["tech"]))
    for b in e.get("bullets") or []:
        if isinstance(b, dict):
            out += [f"• [{lang}] {text if text != '' else t('(hidden)')}" for lang, text in b.items()]
        else:
            out.append(f"• {b}")
    return "\n".join(out)


def subset_text(c: dict) -> str:
    s, out = c["subset"], []
    out += _lines(t("Headline / job target"), s.get("headline"))
    out += _lines(t("Resume language"), s.get("lang"))
    out += _lines(t("Template"), s.get("template"))
    titles = {str(x.get("id")): x.get("title") for x in c.get("sections") or []}
    order = model.section_order({"sections": c.get("sections") or []}, s)
    if order:
        out.append(f"{t('Sections')}: " + " → ".join(model.tr(titles.get(i), s.get("lang") or "en") or i for i in order))
    for key, label in (("hide_sections", t("Hidden sections")), ("hide_contacts", t("Hidden contacts"))):
        out += _lines(label, s.get(key))
    for k, v in sorted((s.get("layout") or {}).items()):
        out.append(f"{t('Layout')} · {k}: {v}")
    return "\n".join(out)


def profile_text(c: dict) -> str:
    p = c.get("profile") or {}
    out = _lines(t("Name"), p.get("name"))
    for x in p.get("contacts") or []:
        label = model.tr(x.get("label"), "en")
        out.append(f"{label}: {model.tr(x.get('value'), 'en')}" + (f" ({model.tr(x.get('url'), 'en')})" if x.get("url") else ""))
    return "\n".join(out)


def compare(old: dict | None, new: dict) -> list[dict]:
    """What differs, as items with a before / after text each (the window shows them as a diff)."""
    lang = str(new["subset"].get("lang") or "en")
    items = []
    a, b = (subset_text(old) if old else ""), subset_text(new)
    if a != b:
        items.append({"kind": "subset", "id": str(new["subset"].get("id")), "name": t("Subset settings"),
                      "status": "changed" if old else "added", "before": a, "after": b})
    a, b = (profile_text(old) if old else ""), profile_text(new)
    if a != b:
        items.append({"kind": "profile", "id": "profile", "name": t("Profile"),
                      "status": "changed" if old else "added", "before": a, "after": b})
    def shown(c: dict | None) -> dict:   # a list line as the version showed it
        s = (c or {}).get("skills_shown") or {}
        return {str(e.get("id")): ({**e, "tech": s[str(e.get("id"))]} if str(e.get("id")) in s else e)
                for e in (c or {}).get("entries") or []}

    before, after = shown(old), shown(new)
    for eid, e in after.items():
        prev = before.get(eid)
        a, b = (entry_text(prev) if prev else ""), entry_text(e)
        if a != b or prev is None:
            items.append({"kind": "entry", "id": eid, "name": model.tr(e.get("title"), lang) or eid,
                          "status": "changed" if prev else "added", "before": a, "after": b})
    for eid, e in before.items():
        if eid not in after:
            items.append({"kind": "entry", "id": eid, "name": model.tr(e.get("title"), lang) or eid,
                          "status": "removed", "before": entry_text(e), "after": ""})
    return items


# ---- going back to a version --------------------------------------------------
def impact(doc: Any, c: dict) -> dict:
    """What going back to `c` changes beyond the subset itself: the shared things other subsets see."""
    sid = str(c["subset"].get("id"))
    by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
    changed = [e for e in c["entries"] if str(e.get("id")) not in by_id or _visible(by_id[str(e.get("id"))]) != e]
    ids = {str(e.get("id")) for e in changed}
    others = [str(v.get("label") or v.get("id")) for v in doc.get("subsets") or []
              if str(v.get("id")) != sid and not model.is_all(v) and ids & {str(x) for x in v.get("entries") or []}]
    lang = str(c["subset"].get("lang") or "en")
    current_titles = {str(s.get("id")): to_plain(s) for s in doc.get("sections") or []}
    return {"entries": [model.tr(e.get("title"), lang) or str(e.get("id")) for e in changed],
            "back": [model.tr(e.get("title"), lang) or str(e.get("id")) for e in c["entries"] if str(e.get("id")) not in by_id],
            "others": others,
            "profile": _visible(doc.get("profile")) != c["profile"],
            "sections": any(current_titles.get(str(s.get("id"))) != s for s in c["sections"])}


def restore(doc: Any, c: dict) -> None:
    """Make the file render `c` again (in place, so comments survive): the subset's own settings, the
    visible layer of its entries (re-adding any deleted since), the profile and its sections' titles.
    The fact layer, the subset's name and its postings stay as they are now; nothing else is removed."""
    sid = str(c["subset"].get("id"))
    sub = model.get_item(doc, "subset", sid)
    data = {**c["subset"]}
    if sub is None:
        doc.setdefault("subsets", []).append(data)
    else:
        for k in ("label", "postings", "posting"):
            if k in sub:
                data[k] = to_plain(sub[k])
            else:
                data.pop(k, None)
        merge_into(sub, data)
    if doc.get("entries") is None:
        doc["entries"] = []
    for e in c["entries"]:
        cur = model.get_item(doc, "entry", str(e.get("id")))
        if cur is None:
            doc["entries"].append({**e, "notes": "", "evidence": []})
        else:
            merge_into(cur, {**e, **{k: to_plain(cur[k]) for k in FACT_KEYS if k in cur}})
    # its list lines show again what they showed then, whatever the subset's entries back now
    sub = model.get_item(doc, "subset", sid)
    by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
    picked = [by_id[str(i)] for i in sub.get("entries") or [] if str(i) in by_id]
    for k in SKILL_PICKS:
        sub.pop(k, None)
    for e in c["entries"]:
        cur = by_id.get(str(e.get("id")))
        if cur is not None and skills.is_list(doc, cur):
            skills.pin(doc, sub, cur, (c.get("skills_shown") or {}).get(str(e.get("id")), list(e.get("tech") or [])), picked)
    prof = doc.get("profile")
    if prof is None:
        doc["profile"] = dict(c["profile"])
    else:
        before = to_plain(prof.get("contacts") or [])
        merge_into(prof, {**c["profile"], **{k: to_plain(prof[k]) for k in FACT_KEYS if k in prof}})
        model.keep_hidden(doc, before, skip=sid)   # what the other subsets hide stays hidden under the older labels
    if doc.get("sections") is None:
        doc["sections"] = []
    for s in c["sections"]:
        cur = next((x for x in doc["sections"] if str(x.get("id")) == str(s.get("id"))), None)
        if cur is None:
            doc["sections"].append(dict(s))
        else:
            merge_into(cur, dict(s))
