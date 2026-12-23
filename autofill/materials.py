"""The user's supporting documents (证明材料): the files careers sites ask to upload beside the resume. ID photo,
ID card, student card, transcripts and rankings, language scores, award certificates, qualifications.

Each is a copy of the user's file, kept in the data folder so it goes along with the rest of the data:

    resume-studio-data/materials/materials.json   {"next": 3, "items": [{id: "M1", kind, name, file, date, entry,
                                                   note, sha1, added}]}
    resume-studio-data/materials/<kind>/<name>.<ext>

- `kind` groups them the way upload pages do (KINDS); `name` says what the document is, in the user's words
  (“第十五届蓝桥杯 Python 省三等奖证书”), never the scanner's file name;
- `entry`: the resume entry it proves (an award, a certificate), when there is one;
- the same file added twice is one item (by its SHA-1);
- identity documents (ID card, passport) are sensitive: the AI is given their path to upload them, never their content.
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

from core.atomic import replace as atomic_replace
from core.i18n import t


def _t(text: str) -> str:
    """Marks a name the window translates (scripts/i18n_keys.py collects it); the stored name stays English."""
    return text


# id -> (the name the window shows, what belongs there); in the order upload pages ask for them
KINDS: dict[str, dict[str, Any]] = {
    "photo": {"name": _t("ID photos")},
    "identity": {"name": _t("Identity documents"), "sensitive": True},
    "enrolment": {"name": _t("Enrolment and degree certificates")},
    "transcript": {"name": _t("Transcripts and rankings")},
    "language": {"name": _t("Language test reports")},
    "award": {"name": _t("Award certificates")},
    "qualification": {"name": _t("Qualifications and course certificates")},
    "research": {"name": _t("Research and project certificates")},
    "other": {"name": _t("Other documents")},
}
_DATE = re.compile(r"^\d{4}(-\d{2}){0,2}$")
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Materials:
    def __init__(self, state_dir: Path):
        self.root = Path(state_dir) / "materials"
        self.index = self.root / "materials.json"
        self.lock = threading.RLock()

    # ---- the index -----------------------------------------------------------------------------
    def _raw(self) -> dict:
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        atomic_replace(tmp, self.index)

    def items(self) -> list[dict]:
        """Every document, in the order of KINDS, then by date (newest first) within a kind."""
        out = []
        for i in self._raw().get("items") or []:
            if not isinstance(i, dict) or not i.get("id"):
                continue
            kind = i.get("kind") if i.get("kind") in KINDS else "other"
            p = self.path_of(i)
            out.append({"id": str(i["id"]), "kind": kind, "name": str(i.get("name") or ""), "file": str(i.get("file") or ""),
                        "date": str(i.get("date") or ""), "entry": str(i.get("entry") or ""), "note": str(i.get("note") or ""),
                        "added": i.get("added"), "ext": p.suffix.lower().lstrip("."), "size": p.stat().st_size if p.is_file() else None,
                        "missing": not p.is_file(), "sensitive": bool(KINDS[kind].get("sensitive"))})
        order = list(KINDS)
        out.sort(key=lambda x: (order.index(x["kind"]), -int(re.sub(r"\D", "", x["date"]).ljust(8, "0") or 0), x["name"]))
        return out

    def get(self, mid: str) -> dict:
        m = next((x for x in self.items() if x["id"] == mid), None)
        if m is None:
            raise KeyError(mid)
        return m

    def path_of(self, item: dict) -> Path:
        return self.root / str(item.get("file") or "_")

    # ---- adding, changing, removing ------------------------------------------------------------
    def add(self, src: str | Path, *, kind: str, name: str = "", date: str = "", entry: str = "", note: str = "") -> dict:
        """A copy of `src` kept as a document of `kind`. The same file again is the item already there."""
        src = Path(src)
        if not src.is_file():
            raise ValueError(t("The file “{name}” no longer exists", name=src.name))
        if kind not in KINDS:
            raise ValueError(f"kind is one of: {', '.join(KINDS)}")
        date = str(date or "").strip()
        if date and not _DATE.match(date):
            raise ValueError("a date is YYYY, YYYY-MM or YYYY-MM-DD")
        name = re.sub(r"\s+", " ", str(name or "").strip()) or src.stem
        digest = _sha1(src)
        with self.lock:
            raw = self._raw()
            items = [i for i in raw.get("items") or [] if isinstance(i, dict)]
            same = next((i for i in items if i.get("sha1") == digest), None)
            if same is not None:
                return self.get(str(same["id"]))
            n = int(raw.get("next") or 1)
            mid = f"M{n}"
            dst = self._free(kind, name, src.suffix.lower())
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            items.append({"id": mid, "kind": kind, "name": name, "file": dst.relative_to(self.root).as_posix(), "date": date,
                          "entry": str(entry or ""), "note": str(note or ""), "sha1": digest, "added": time.time()})
            self._write({**raw, "next": n + 1, "items": items})
        return self.get(mid)

    def _free(self, kind: str, name: str, ext: str) -> Path:
        base = _BAD.sub("_", name).strip(" .")[:80] or "document"
        p, n = self.root / kind / f"{base}{ext}", 2
        while p.exists():
            p, n = self.root / kind / f"{base} ({n}){ext}", n + 1
        return p

    def set(self, mid: str, **fields: Any) -> dict:
        """A change to what a document is (name, kind, date, the entry it proves, a note); the file stays as it is,
        moved into its kind's folder and renamed with it."""
        with self.lock:
            raw = self._raw()
            items = [i for i in raw.get("items") or [] if isinstance(i, dict)]
            it = next((i for i in items if i.get("id") == mid), None)
            if it is None:
                raise KeyError(mid)
            if "kind" in fields and fields["kind"] is not None and fields["kind"] not in KINDS:
                raise ValueError(f"kind is one of: {', '.join(KINDS)}")
            if fields.get("date") and not _DATE.match(str(fields["date"]).strip()):
                raise ValueError("a date is YYYY, YYYY-MM or YYYY-MM-DD")
            before = (it.get("kind"), it.get("name"))
            for k in ("kind", "name", "date", "entry", "note"):
                if fields.get(k) is not None:
                    v = re.sub(r"\s+", " ", str(fields[k]).strip()) if k == "name" else str(fields[k]).strip()
                    if k == "name" and not v:
                        raise ValueError(t("A document needs a name"))
                    it[k] = v
            old = self.path_of(it)
            if old.is_file() and (it.get("kind"), it.get("name")) != before:
                new = self._free(it["kind"], it["name"], old.suffix.lower())
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
                it["file"] = new.relative_to(self.root).as_posix()
            self._write({**raw, "items": items})
        return self.get(mid)

    def remove(self, mid: str) -> None:
        """Off the list; the file goes to the data folder's history, never straight away for good."""
        with self.lock:
            raw = self._raw()
            items = [i for i in raw.get("items") or [] if isinstance(i, dict)]
            it = next((i for i in items if i.get("id") == mid), None)
            if it is None:
                raise KeyError(mid)
            p = self.path_of(it)
            if p.is_file():
                keep = self.root.parent / "history" / "materials"
                keep.mkdir(parents=True, exist_ok=True)
                p.rename(keep / f"{int(time.time())}-{mid}-{p.name}")   # two of one name, removed together, both stay
            self._write({**raw, "items": [i for i in items if i.get("id") != mid]})

    # ---- what the AI is told ----------------------------------------------------------------------
    def for_ai(self) -> list[dict]:
        """Every document with the path to upload it; an identity document's content is never to be opened."""
        return [{"id": m["id"], "kind": m["kind"], "name": m["name"], **({"date": m["date"]} if m["date"] else {}),
                 **({"entry": m["entry"]} if m["entry"] else {}), "path": str(self.path_of(m)),
                 **({"sensitive": "upload it only; never open or read it"} if m["sensitive"] else {})}
                for m in self.items() if not m["missing"]]
